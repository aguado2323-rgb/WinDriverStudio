"""Tests de los textos sencillos y del modelo de vista (sin Windows ni Tk)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import explain  # noqa: E402
from core.scanner_engine import CM_ERROR_CODES  # noqa: E402
from tests import demo_data  # noqa: E402
from ui import model  # noqa: E402


class Explanations(unittest.TestCase):
    def test_every_official_code_has_plain_explanation(self):
        for code in CM_ERROR_CODES:
            if code == 0:
                self.assertIsNone(explain.problem_for(0))
                continue
            p = explain.problem_for(code)
            self.assertIsNotNone(p, code)
            self.assertTrue(p.title and p.meaning and p.steps, code)
            self.assertIn(p.severity, ("error", "warning", "info"))
            for a in p.actions:
                self.assertIn(a, ("restart", "update", "remove", "scan"))

    def test_unknown_code_still_explained(self):
        p = explain.problem_for(999)
        self.assertIn("999", p.meaning)

    def test_plain_language_has_no_unexplained_jargon(self):
        banned = ("ConfigManager", "PnP", "IRQ", "HRESULT", "0x")
        for code, p in explain.PROBLEMS.items():
            blob = " ".join((p.title, p.meaning, *p.steps))
            for word in banned:
                self.assertNotIn(word, blob, f"código {code}: «{word}»")

    def test_dates(self):
        self.assertEqual(explain.plain_date("2025-05-28"), "28 de mayo de 2025")
        self.assertIn("2006", explain.age_hint("2006-06-21", 2026))


class ViewModel(unittest.TestCase):
    def setUp(self):
        self.views = model.classify(demo_data.devices(), demo_data.updates())
        self.by_name = {v.name: v for v in self.views}

    def test_statuses(self):
        self.assertEqual(self.by_name["MediaTek Wi-Fi 6E MT7922 160MHz PCIe Adapter"].status, "error")
        self.assertEqual(self.by_name["NVIDIA GeForce RTX 5070 Ti"].status, "update")
        self.assertEqual(self.by_name["Realtek High Definition Audio"].status, "update")
        self.assertEqual(self.by_name["Xbox Wireless Adapter"].status, "ignored")
        self.assertEqual(self.by_name["Mando inalámbrico Xbox"].status, "info")
        self.assertEqual(self.views[0].status, "error")  # lo grave primero

    def test_findings_explain_everything(self):
        items = model.findings(self.views, demo_data.runtimes(), [])
        sev = [f.severity for f in items]
        self.assertEqual(sev.count("error"), 2)  # Wi-Fi (43) y desconocido (28)
        self.assertEqual(sev.count("update"), 3)  # 2 controladores + runtimes
        self.assertIn("info", sev)
        for f in items:
            self.assertTrue(f.title and f.text and f.action and f.target)
        title, sub = model.headline(self.views, items, True)
        self.assertIn("no funcionan bien", title)
        self.assertIn("actualizaciones", title)

    def test_overview_nodes(self):
        nodes = model.overview(demo_data.hardware(), self.views)
        titles = [n.title for n in nodes["left"] + nodes["right"]]
        self.assertIn("Wi-Fi", titles)
        wifi = next(n for n in nodes["right"] if n.title == "Wi-Fi")
        self.assertEqual(wifi.status, "error")
        gpu = nodes["left"][0]
        self.assertEqual(gpu.status, "update")
        self.assertTrue(gpu.target.startswith("device:"))

    def test_detail_facts_include_codes(self):
        v = self.by_name["MediaTek Wi-Fi 6E MT7922 160MHz PCIe Adapter"]
        facts = dict((k, val) for k, val, _ in model.device_facts(v))
        self.assertTrue(facts["Código de Windows"].startswith("43:"))
        self.assertIn("PCI\\VEN_14C3", facts["ID de hardware"])
        self.assertIn("43", model.technical_text(v))


if __name__ == "__main__":
    unittest.main()


class Search(unittest.TestCase):
    def setUp(self):
        self.views = {v.name: v for v in model.classify(demo_data.devices(), demo_data.updates())}

    def test_hardware_id_query_uses_vendor_and_device(self):
        v = self.views["MediaTek Wi-Fi 6E MT7922 160MHz PCIe Adapter"]
        q = model.search_query(v, "ID de hardware", v.raw["hardware_id"])
        self.assertEqual(q, "VEN_14C3&DEV_0616 driver")
        self.assertIn("43", model.search_query(v, "Código de Windows", "43: Windows detuvo…"))
        url = model.google_url(q)
        self.assertTrue(url.startswith("https://www.google.com/search?q="))
        self.assertNotIn("&DEV", url)  # el & va codificado

    def test_open_url_only_https(self):
        from core.process import open_url
        for bad in ("http://x.com", "file:///C:/Windows", 'https://x.com" & calc'):
            with self.assertRaises(ValueError):
                open_url(bad)
