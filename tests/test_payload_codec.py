"""Unit tests for ui/payload_codec.py and ui/render.py _v: 2 round-tripping."""

import unittest

from ui.payload_codec import pack_payload, unpack_payload
from ui.render import extract_legacy, render


def _sample_payload(n_months: int = 36) -> dict:
    labels = [f"M{i + 1}" for i in range(n_months)]
    groups = ["< 3M", "3M - 6M", "6M - 10M", "> 10M"]
    m_bdt: list[list[list[float]] | None] = [None] * n_months
    m_bdt[0] = [[0.0, 0.0, 0.0], [120.5, 120.5, 0.0], [80.0, 80.0, 20.0], [500.25, 0.0, 0.0]]
    m_bdt[-1] = [[10.0, 10.0, 10.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [250.0, 50.0, 12.5]]
    m_kl: list[list[list[float]] | None] = [None] * n_months
    m_kl[0] = [[0.0, 0.0, 0.0], [0.12, 0.12, 0.0], [0.08, 0.08, 0.02], [0.5, 0.0, 0.0]]
    m_kl[-1] = [[0.01, 0.01, 0.01], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.25, 0.05, 0.0125]]

    sr_m: list[list[dict | None] | None] = [None] * n_months
    sr_m[0] = [
        None,
        {"lm": 100.0, "o": None, "n": 20.0, "r": 100.0, "rem": "Push", "kl": {"lm": 0.1, "o": None, "n": 0.02, "r": 0.1}},
        {"lm": 200.0, "o": 75.0, "n": 5.0, "r": 125.0, "rem": None, "kl": {"lm": 0.2, "o": 0.075, "n": 0.005, "r": 0.125}},
        {"lm": 100.0, "o": 130.0, "n": 0.0, "r": 0.0, "rem": "Grew", "kl": {"lm": 0.1, "o": 0.13, "n": 0.0, "r": 0.0}},
    ]
    sr_m[-1] = [{"lm": None, "o": None, "n": 50.0, "r": None, "rem": None, "kl": {"lm": None, "o": None, "n": 0.05, "r": None}}, None, None, None]

    return {
        "BATCH": [],
        "MEASURES": {},
        "TRANSFER": {"rows": [], "cols": [], "dest": {}, "snapshot": "2026-08-31", "policy": "v1"},
        "SALESPUSH": {"rows": [], "cols": [], "scenarios": [], "snapshot": "2026-08-31", "policy": "v1"},
        "ACTIONPLANS": {},
        "NOTACTIONABLES": {},
        "STATUS": {
            "labels": labels,
            "groups": groups,
            "categories": ["Good stock", "Actionable"],
            "total": {
                "name": "All towns", "id": "total", "m": m_bdt,
                "kids": [{"name": "Dhaka", "id": "t0", "level": 0, "m": m_bdt, "kids": [
                    {"name": "AlphaBrand", "id": "b0", "level": 1, "town": "Dhaka", "m": m_bdt, "kids": [
                        {"name": "Alpha SKU", "id": "p0", "level": 2, "town": "Dhaka", "brand": "AlphaBrand", "code": "101", "m": m_bdt, "kids": []}
                    ]}
                ]}],
            },
            "total_kl": {
                "name": "All towns", "id": "total", "m": m_kl,
                "kids": [{"name": "Dhaka", "id": "t0", "level": 0, "m": m_kl, "kids": [
                    {"name": "AlphaBrand", "id": "b0", "level": 1, "town": "Dhaka", "m": m_kl, "kids": [
                        {"name": "Alpha SKU", "id": "p0", "level": 2, "town": "Dhaka", "brand": "AlphaBrand", "code": "101", "m": m_kl, "kids": []}
                    ]}
                ]}],
            },
            "facets": [
                {"town": "Dhaka", "brand": "AlphaBrand", "parent": "101", "pdesc": "Alpha SKU", "category": "Good stock", "material": "9001", "m": m_bdt, "m_kl": m_kl},
            ],
        },
        "SERIES": {
            "labels": labels,
            "dates": [f"2026-01-{(i % 28) + 1:02d}" for i in range(n_months)],
            "opening_date": "2025-12-31",
            "start": "Dec",
            "year": 2026,
            "groups": groups,
            "total": [None] * n_months,
            "brands": [],
            "materials": {},
            "regions": {},
            "facets": [
                {"brand": "AlphaBrand", "parent": "101", "mitigation": "Push", "pdesc": "Alpha SKU", "town": "Dhaka", "material": "9001", "m": sr_m},
            ],
            "doh": {
                "date": "2026-08-31",
                "source_months": 12,
                "pairs": [
                    {"t": "Dhaka", "b": "AlphaBrand", "p": "101", "rate": 0.25, "stock": {"> 10M": 0.5, "< 3M": 0.0}},
                    {"t": "Sylhet", "b": "AlphaBrand", "p": "101", "rate": None, "stock": {"3M - 6M": 0.1}},
                ],
                "traces": {},
                "audit": {"months": []},
                "bounds": {},
            },
        },
    }


class PayloadCodecTest(unittest.TestCase):
    def test_pack_unpack_roundtrip_and_render_idempotency(self):
        orig = _sample_payload(36)
        packed = pack_payload(orig)
        self.assertEqual(packed["STATUS"]["_v"], 2)
        self.assertEqual(packed["SERIES"]["_v"], 2)
        self.assertEqual(packed["SERIES"]["doh"]["_pv"], 2)
        self.assertNotIn("facets", packed["STATUS"])
        self.assertNotIn("kids", packed["STATUS"]["total"])
        self.assertIn("brand_risk", packed["STATUS"]["total"])
        self.assertNotIn("facets", packed["SERIES"])
        self.assertNotIn("pairs", packed["SERIES"]["doh"])

        unpacked = unpack_payload(packed)
        self.assertEqual(unpacked["STATUS"], orig["STATUS"])
        self.assertEqual(unpacked["SERIES"], orig["SERIES"])

        html1 = render(orig)
        ext1 = extract_legacy(html1)
        self.assertEqual(ext1["STATUS"], orig["STATUS"])
        self.assertEqual(ext1["SERIES"], orig["SERIES"])

        html2 = render(ext1)
        self.assertEqual(html1, html2)

    def test_measure_facets_roundtrip_independently_of_root(self):
        orig = _sample_payload(2)
        facets = orig['SERIES']['facets']
        orig['SERIES']['measure_version'] = 2
        orig['SERIES']['measures'] = {
            'good_stock': {'available': True, 'facets': facets},
            'exposure': {'available': True, 'facets': []},
            'lnd': {'available': False, 'reason': 'Missing saved columns: lnd_fc_kl', 'facets': []},
        }
        packed = pack_payload(orig)
        for measure in packed['SERIES']['measures'].values():
            self.assertEqual(measure['_v'], 2)
            self.assertNotIn('facets', measure)
            self.assertNotIn('labels', measure)
        self.assertEqual(unpack_payload(packed), orig)
        # A legacy or non-packable root does not prevent nested measure roundtripping.
        orig['SERIES']['facets'][0]['extra_field'] = 'preserved'
        packed = pack_payload(orig)
        self.assertNotIn('_v', packed['SERIES'])
        self.assertEqual(unpack_payload(packed), orig)

    def test_unknown_facet_key_safely_skips_packing(self):
        orig = _sample_payload(2)
        orig["STATUS"]["facets"][0]["extra_field"] = "keep-me"
        orig["SERIES"]["facets"][0]["extra_field"] = "keep-me"
        packed = pack_payload(orig)
        self.assertNotIn("_v", packed["STATUS"])
        self.assertNotIn("_v", packed["SERIES"])
        self.assertEqual(packed["STATUS"]["facets"][0]["extra_field"], "keep-me")
        self.assertEqual(packed["SERIES"]["facets"][0]["extra_field"], "keep-me")


if __name__ == "__main__":
    unittest.main()
