"""Windows child creation: suspended, assigned to nested jobs, then resumed.

The attribute list restricts this child's inheritance to its three duplicated
standard handles. A concurrent unfiltered inheriting CreateProcess could still
inherit those temporarily inheritable duplicates.
"""
from __future__ import annotations

import ctypes
import msvcrt
import os
import subprocess
import time
from ctypes import wintypes

kernel = ctypes.WinDLL('kernel32', use_last_error=True)
HANDLE = wintypes.HANDLE
DWORD = wintypes.DWORD
SIZE_T = ctypes.c_size_t


def _api(name, restype, *argtypes):
    fn = getattr(kernel, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


CloseHandle = _api('CloseHandle', wintypes.BOOL, HANDLE)
CreateJobObjectW = _api('CreateJobObjectW', HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)
SetInformationJobObject = _api('SetInformationJobObject', wintypes.BOOL, HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD)
AssignProcessToJobObject = _api('AssignProcessToJobObject', wintypes.BOOL, HANDLE, HANDLE)
TerminateJobObject = _api('TerminateJobObject', wintypes.BOOL, HANDLE, wintypes.UINT)
QueryInformationJobObject = _api('QueryInformationJobObject', wintypes.BOOL, HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD, ctypes.c_void_p)
TerminateProcess = _api('TerminateProcess', wintypes.BOOL, HANDLE, wintypes.UINT)
WaitForSingleObject = _api('WaitForSingleObject', DWORD, HANDLE, DWORD)
GetExitCodeProcess = _api('GetExitCodeProcess', wintypes.BOOL, HANDLE, ctypes.POINTER(DWORD))
ResumeThread = _api('ResumeThread', DWORD, HANDLE)
GetCurrentProcess = _api('GetCurrentProcess', HANDLE)
GetStdHandle = _api('GetStdHandle', HANDLE, DWORD)
DuplicateHandle = _api('DuplicateHandle', wintypes.BOOL, HANDLE, HANDLE, HANDLE, ctypes.POINTER(HANDLE), DWORD, wintypes.BOOL, DWORD)
InitializeProcThreadAttributeList = _api('InitializeProcThreadAttributeList', wintypes.BOOL, ctypes.c_void_p, DWORD, DWORD, ctypes.POINTER(SIZE_T))
UpdateProcThreadAttribute = _api('UpdateProcThreadAttribute', wintypes.BOOL, ctypes.c_void_p, DWORD, SIZE_T, ctypes.c_void_p, SIZE_T, ctypes.c_void_p, ctypes.c_void_p)
DeleteProcThreadAttributeList = _api('DeleteProcThreadAttributeList', None, ctypes.c_void_p)


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class BASIC_LIMIT(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong), ('PerJobUserTimeLimit', ctypes.c_longlong),
                ('LimitFlags', DWORD), ('MinimumWorkingSetSize', SIZE_T), ('MaximumWorkingSetSize', SIZE_T),
                ('ActiveProcessLimit', DWORD), ('Affinity', SIZE_T), ('PriorityClass', DWORD), ('SchedulingClass', DWORD)]


class EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [('BasicLimitInformation', BASIC_LIMIT), ('IoInfo', IO_COUNTERS), ('ProcessMemoryLimit', SIZE_T),
                ('JobMemoryLimit', SIZE_T), ('PeakProcessMemoryUsed', SIZE_T), ('PeakJobMemoryUsed', SIZE_T)]


class BASIC_ACCOUNTING(ctypes.Structure):
    _fields_ = [('TotalUserTime', ctypes.c_longlong), ('TotalKernelTime', ctypes.c_longlong),
                ('ThisPeriodTotalUserTime', ctypes.c_longlong), ('ThisPeriodTotalKernelTime', ctypes.c_longlong),
                ('TotalPageFaultCount', DWORD), ('TotalProcesses', DWORD), ('ActiveProcesses', DWORD),
                ('TotalTerminatedProcesses', DWORD)]


class STARTUPINFO(ctypes.Structure):
    _fields_ = [('cb', DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
                ('lpTitle', wintypes.LPWSTR), ('dwX', DWORD), ('dwY', DWORD), ('dwXSize', DWORD),
                ('dwYSize', DWORD), ('dwXCountChars', DWORD), ('dwYCountChars', DWORD),
                ('dwFillAttribute', DWORD), ('dwFlags', DWORD), ('wShowWindow', wintypes.WORD),
                ('cbReserved2', wintypes.WORD), ('lpReserved2', ctypes.c_void_p),
                ('hStdInput', HANDLE), ('hStdOutput', HANDLE), ('hStdError', HANDLE)]


class STARTUPINFOEX(ctypes.Structure):
    _fields_ = [('StartupInfo', STARTUPINFO), ('lpAttributeList', ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [('hProcess', HANDLE), ('hThread', HANDLE), ('dwProcessId', DWORD), ('dwThreadId', DWORD)]


CreateProcessW = _api('CreateProcessW', wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p,
                      ctypes.c_void_p, wintypes.BOOL, DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                      ctypes.POINTER(STARTUPINFO), ctypes.POINTER(PROCESS_INFORMATION))


def _check(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def _close(handle):
    if handle:
        CloseHandle(handle)


def _job():
    handle = _check(CreateJobObjectW(None, None))
    limits = EXTENDED_LIMIT()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if not SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.WinError(ctypes.get_last_error())
        _close(handle)
        raise error
    return handle


def _duplicate(handle):
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise OSError('inherited Windows standard handle is unavailable')
    duplicate = HANDLE()
    current = GetCurrentProcess()
    _check(DuplicateHandle(current, handle, current, ctypes.byref(duplicate), 0, True, 2))
    return duplicate.value


def _standard_handles(spec):
    handles, parent_streams = [], {}
    try:
        for name, std_id in (('stdin', -10), ('stdout', -11), ('stderr', -12)):
            mode = getattr(spec, name)
            if mode == 'inherit':
                source = GetStdHandle(DWORD(std_id).value)
                handles.append(_duplicate(source))
            elif mode == 'capture':
                read_fd, write_fd = os.pipe()
                try:
                    handles.append(_duplicate(msvcrt.get_osfhandle(write_fd)))
                except BaseException:
                    os.close(read_fd)
                    raise
                finally:
                    os.close(write_fd)
                parent_streams[name] = os.fdopen(read_fd, 'rb', buffering=0)
            elif mode == 'discard':
                with open(os.devnull, 'rb' if name == 'stdin' else 'wb') as stream:
                    handles.append(_duplicate(msvcrt.get_osfhandle(stream.fileno())))
            else:
                handles.append(_duplicate(msvcrt.get_osfhandle(getattr(spec, name + '_file').fileno())))
        return handles, parent_streams
    except BaseException:
        for handle in handles:
            _close(handle)
        for stream in parent_streams.values():
            stream.close()
        raise


class WindowsProcess:
    def __init__(self, info, job, streams):
        self.pid = info.dwProcessId
        self._handle = info.hProcess
        self._job = job
        self.stdout = streams.get('stdout')
        self.stderr = streams.get('stderr')

    def wait(self, timeout):
        milliseconds = 0xffffffff if timeout is None else min(0xfffffffe, max(0, int(timeout * 1000)))
        result = WaitForSingleObject(self._handle, milliseconds)
        if result == 258:
            raise TimeoutError('child wait timed out')
        if result != 0:
            raise ctypes.WinError(ctypes.get_last_error())
        code = DWORD()
        _check(GetExitCodeProcess(self._handle, ctypes.byref(code)))
        return code.value

    def terminate_tree(self):
        _check(TerminateJobObject(self._job, 1))
        deadline = time.monotonic() + 5
        while True:
            accounting = BASIC_ACCOUNTING()
            _check(QueryInformationJobObject(self._job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
            if accounting.ActiveProcesses == 0:
                return
            if time.monotonic() >= deadline:
                raise TimeoutError('Windows child job did not drain')
            time.sleep(0.02)

    def close(self):
        if self._handle:
            _close(self._handle)
            self._handle = None
        if self._job:
            _close(self._job)
            self._job = None


class WindowsJob:
    def __init__(self):
        self._job = _job()

    def start(self, spec):
        handles, streams = _standard_handles(spec)
        child_job = None
        info = PROCESS_INFORMATION()
        attributes = None
        initialized = False
        try:
            child_job = _job()
            size = SIZE_T()
            InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            if not size.value:
                raise ctypes.WinError(ctypes.get_last_error())
            buffer = ctypes.create_string_buffer(size.value)
            attributes = ctypes.cast(buffer, ctypes.c_void_p)
            _check(InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
            initialized = True
            handle_array = (HANDLE * len(handles))(*handles)
            _check(UpdateProcThreadAttribute(attributes, 0, 0x20002, handle_array, ctypes.sizeof(handle_array), None, None))
            startup = STARTUPINFOEX()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
            startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = handles
            startup.lpAttributeList = attributes
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(list(spec.argv)))
            environment = ctypes.create_unicode_buffer('\0'.join(f'{k}={v}' for k, v in sorted(spec.env.items(), key=lambda item: item[0].upper())) + '\0\0')
            flags = 0x4 | 0x08000000 | 0x00080000 | 0x400  # suspended, no window, extended startup, unicode env
            _check(CreateProcessW(spec.argv[0], command, None, None, True, flags, ctypes.cast(environment, ctypes.c_void_p),
                                  str(spec.cwd), ctypes.byref(startup.StartupInfo), ctypes.byref(info)))
            _check(AssignProcessToJobObject(self._job, info.hProcess))
            _check(AssignProcessToJobObject(child_job, info.hProcess))
            if ResumeThread(info.hThread) == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error())
            result = WindowsProcess(info, child_job, streams)
            child_job = None
            info.hProcess = None
            streams = {}
            return result
        except BaseException:
            if info.hProcess:
                TerminateProcess(info.hProcess, 1)
                WaitForSingleObject(info.hProcess, 0xffffffff)
            raise
        finally:
            if initialized:
                DeleteProcThreadAttributeList(attributes)
            _close(info.hThread)
            _close(info.hProcess)
            _close(child_job)
            for handle in handles:
                _close(handle)
            for stream in streams.values():
                stream.close()

    def close(self):
        if self._job:
            _close(self._job)
            self._job = None
