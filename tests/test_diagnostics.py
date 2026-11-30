"""Troubleshooting export at its actual HTTP and log-file boundaries."""
import ctypes
import http.client
import json
import logging
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from desktop.clipboard import copy_file, file_drop_data
from desktop.instance import runtime_config
from server.app import make_server
from server.diagnostics import LIMITS, Diagnostics, redact, start_logging, tail
from server.runs import Store
from server.updater import AppControl


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='fsne-diagnostics-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        with patch.dict('os.environ', {'FSNE_SETTINGS_PATH': str(self.root / 'settings.json')}):
            self.store = Store(self.root / 'runs', self.root / 'history', start_worker=False)
        self.addCleanup(self.store.close)
        self.server = make_server(self.store, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.interrupt_connections()
        self.server.server_close()
        self.thread.join(5)

    def request(self, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('GET' if body is None else 'POST', path, body=None if body is None else json.dumps(body), headers=headers or {})
            response = conn.getresponse()
            return response.status, response.getheaders(), json.loads(response.read())
        finally:
            conn.close()

    def test_export_captures_machine_run_error_and_logs_without_private_workbook(self):
        run = self.store.create('Sensitive workbook title')
        run_dir = self.store.path(run['id'])
        (run_dir / 'log.txt').write_text('RuntimeError: failed pipeline token=topsecret\n')
        (run_dir / 'input' / 'private.xlsx').write_bytes(b'PRIVATE_WORKBOOK_DATA')
        self.assertEqual(self.request('/api/does-not-exist?token=hidden')[0], 404)
        with patch.object(self.store, 'latest_ok', side_effect=RuntimeError('broken parser password=hiddenpass')):
            self.assertEqual(self.request('/api/context')[0], 500)
        status, headers, report = self.request('/fsne/api/diagnostics')
        self.assertEqual(status, 200)
        self.assertIn(('Cache-Control', 'no-store'), headers)
        request_id = dict(headers)['X-FSNE-Request-ID']
        self.assertTrue(any(e.get('request_id') == request_id and e['kind'] == 'request_start' for e in report['events']))
        self.assertTrue(report['machine']['system'])
        self.assertIn('polars', report['runtime']['dependencies'])
        self.assertEqual(report['runs']['items'][0]['id'], run['id'])
        self.assertTrue(any(e['kind'] == 'server_error' and e['exception'] == 'RuntimeError' for e in report['events']))
        self.assertTrue(any(e.get('status') == 404 for e in report['events']))
        text = json.dumps(report)
        for private in ('topsecret', 'hiddenpass', '?token=', 'PRIVATE_WORKBOOK_DATA', 'Sensitive workbook title'):
            self.assertNotIn(private, text)
        self.assertIn('failed pipeline', text)

    def test_malformed_request_is_rejected_and_recorded_before_headers_exist(self):
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=3) as connection:
            connection.sendall(b"GET / HTTP/9.0\r\n\r\n")
            with connection.makefile("rb") as stream:
                response = stream.read()
        self.assertIn(b"505", response)
        self.assertTrue(any(event.get("status") == 505 for event in self.server.diagnostics.events))
        self.assertEqual(self.request("/api/diagnostics")[0], 200)

    def test_export_remains_readable_while_stopping_and_does_not_change_revision(self):
        revision = self.store.lifecycle.revision()
        self.store.lifecycle.request_stop(confirm_active=True)
        self.assertEqual(self.request('/api/runs')[0], 503)
        status, _, report = self.request('/api/diagnostics')
        self.assertEqual(status, 200)
        self.assertEqual(report['lifecycle']['state'], 'stopping')
        self.assertEqual(self.store.lifecycle.revision(), revision)

    def test_optional_collector_failure_still_exports_other_sections(self):
        with patch('server.diagnostics.memory', side_effect=PermissionError('blocked')):
            status, _, report = self.request('/api/diagnostics')
        self.assertEqual(status, 200)
        self.assertIn('PermissionError', report['collection_errors']['memory'])
        self.assertIn('runtime', report)

    def test_rotating_log_includes_tracebacks_and_prior_sessions(self):
        handler = start_logging(self.root)
        try:
            try:
                raise ValueError('bad parse api_key=secret123')
            except ValueError:
                logging.getLogger('server.test').exception('Request failed')
            handler.flush()
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()
        text = (self.root / 'diagnostics.jsonl').read_text()
        self.assertIn('Traceback', text)
        self.assertIn('ValueError', text)
        self.assertNotIn('secret123', text)
        control = SimpleNamespace(config=SimpleNamespace(state_dir=self.root, checkout=self.root,
            log_path=self.root / 'backend.log', mode='server', host='127.0.0.1', port=8770),
            build='abc123', page_ready=True, started=False)
        report = Diagnostics().report(self.store, control)
        self.assertEqual(report['app']['build'], 'abc123')
        self.assertIn('Traceback', report['logs'][0]['text'])
        self.assertNotIn('instance', report['app'])
        self.assertLessEqual(handler.maxBytes, 2 * 1024 * 1024)
        self.assertEqual(handler.backupCount, 3)

    def test_limits_are_enforced_and_report_discloses_truncation(self):
        recorder = Diagnostics()
        with patch('server.diagnostics.logging.getLogger'):
            for i in range(LIMITS['events'] + 7):
                recorder.record('test', index=i)
        report = recorder.report(self.store)
        self.assertEqual(len(report['events']), LIMITS['events'])
        self.assertEqual(report['events_dropped'], 7)
        path = self.root / 'large.log'
        path.write_bytes(b'x' * (LIMITS['log_bytes'] + 1))
        data = tail(path)
        self.assertTrue(data['truncated'])
        self.assertEqual(len(data['text']), LIMITS['log_bytes'])

    def test_copy_route_requires_same_origin_current_session_and_local_host(self):
        config = runtime_config(self.root, "server", state_dir=self.root / "state", port=self.server.server_port)
        self.server.app_control = AppControl(config, self.store.lifecycle, "test-instance", self.store.dir, self.store.history_dir)
        headers = {"X-FSNE-Control": "test-instance"}
        with patch("server.diagnostics.copy_file") as native:
            for rejected in ({}, {**headers, "Origin": "https://foreign.test"}, {**headers, "Host": "shared.test"}):
                self.assertEqual(self.request("/fsne/api/app/copy-log", {"browser": {}}, rejected)[0], 403)
            native.assert_not_called()
            code, _, result = self.request("/fsne/api/app/copy-log", {"browser": {"error": "token=private"}}, headers)
            self.assertEqual(code, 200)
            self.assertTrue(result["copied"])
            path = native.call_args.args[0]
            self.assertEqual(path.name, result["filename"])
            payload = json.loads(path.read_text())
            self.assertEqual(payload["app"], "FSNE")
            self.assertTrue(payload["server_available"])
            self.assertNotIn("private", path.read_text())
            self.assertIn("machine", payload["server"])
            self.assertEqual(self.store.lifecycle.revision(), 0)
        with patch("server.diagnostics.copy_file", side_effect=OSError("Clipboard busy")):
            code, _, error = self.request("/fsne/api/app/copy-log", {"browser": {}}, headers)
            self.assertEqual((code, error["error"]), (400, "Clipboard busy"))
        self.assertEqual(len(list((config.state_dir / "diagnostic-exports").glob("*.json"))), 1)

    def test_copy_retention_keeps_the_current_clipboard_file_alive(self):
        control = SimpleNamespace(config=SimpleNamespace(state_dir=self.root / "exports"))
        recorder = Diagnostics()
        with patch.object(recorder, "report", return_value={"machine": {"system": "Windows"}}), patch("server.diagnostics.copy_file") as native:
            for _ in range(12):
                recorder.copy_report(self.store, control, {})
                self.assertTrue(native.call_args.args[0].is_file())
        paths = list((control.config.state_dir / "diagnostic-exports").glob("*.json"))
        self.assertEqual(len(paths), 10)

    def test_clipboard_uses_a_file_drop_and_transfers_memory_ownership_only_on_success(self):
        path = self.root / "log-ü.json"
        path.write_text("{}")
        payload = file_drop_data(path)
        self.assertEqual(struct.unpack("<IiiII", payload[:20]), (20, 0, 0, 0, 1))
        self.assertEqual(payload[20:].decode("utf-16-le"), str(path) + "\0\0")
        for failure in (None, "busy", "set"):
            with self.subTest(failure=failure):
                user, kernel = MagicMock(), MagicMock()
                user.CreateWindowExW.return_value = 123
                user.OpenClipboard.return_value = failure != "busy"
                user.EmptyClipboard.return_value = True
                user.SetClipboardData.return_value = 0 if failure == "set" else 999
                memory = ctypes.create_string_buffer(len(payload))
                kernel.GlobalAlloc.return_value = 999
                kernel.GlobalLock.return_value = ctypes.addressof(memory)
                with patch("desktop.clipboard.os", SimpleNamespace(name="nt")), patch("desktop.clipboard.ctypes.WinDLL", side_effect=[user, kernel], create=True):
                    if failure:
                        with self.assertRaises(OSError):
                            copy_file(path)
                        kernel.GlobalFree.assert_called_once_with(999)
                    else:
                        copy_file(path)
                        user.SetClipboardData.assert_called_once_with(15, 999)
                        kernel.GlobalFree.assert_not_called()
                self.assertEqual(memory.raw, payload)
                user.DestroyWindow.assert_called_once_with(123)
                self.assertEqual(user.CloseClipboard.call_count, 0 if failure == "busy" else 1)

    def test_health_history_samples_once_per_minute_and_survives_probe_errors(self):
        recorder = Diagnostics()
        with patch("server.diagnostics.time.monotonic", return_value=100), patch("server.diagnostics.memory", return_value={"available": 123}):
            recorder.sample_health(self.store)
            recorder.sample_health(self.store)
        self.assertEqual(len(recorder.events), 1)
        self.assertEqual(recorder.events[0]["memory"]["available"], 123)
        self.assertGreater(recorder.events[0]["disk_free_bytes"], 0)
        with patch("server.diagnostics.time.monotonic", return_value=161), patch("server.diagnostics.memory", side_effect=OSError("probe failed")):
            recorder.sample_health(self.store)
        self.assertEqual(recorder.events[-1]["kind"], "health_error")

    def test_redaction_has_positive_controls_for_nested_and_quoted_credentials(self):
        for text in ('token=abc123', '"password": "abc123"', 'Authorization: Bearer abc123',
                     'https://name:abc123@example.test/', '?access_token=abc123&x=1'):
            self.assertNotIn('abc123', str(redact({'detail': text})))
        self.assertEqual(redact({'nested': {'api_key': 'abc123'}, 'status': 500})['status'], 500)
        self.assertNotIn('abc123', str(redact({'nested': {'api_key': 'abc123'}})))


if __name__ == '__main__':
    unittest.main()
