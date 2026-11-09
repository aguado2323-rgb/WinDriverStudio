"""Tests de regresión de QA y seguridad. Funcionan en Windows (CI) y en Linux."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import process  # noqa: E402
from core import advanced_diagnostics as adv  # noqa: E402
from core import backup_restore as bkp  # noqa: E402
from core import gpu_assistant as gpu  # noqa: E402
from core import performance_profile as perf  # noqa: E402
from core import runtimes_dism as rt  # noqa: E402
from core import scanner_engine as scan  # noqa: E402

PY = sys.executable


class ToolResolution(unittest.TestCase):
    def test_system_tools_are_absolute(self):
        path = Path(process.resolve_tool("pnputil"))
        self.assertTrue(path.is_absolute())
        self.assertEqual(path.name.lower(), "pnputil.exe")

    def test_relative_unknown_names_are_rejected(self):
        for name in ("evil", "evil.exe", ".\\pnputil.exe", "sub/tool"):
            with self.assertRaises(ValueError):
                process.resolve_tool(name)

    def test_absolute_paths_pass_through(self):
        self.assertEqual(process.resolve_tool(PY), PY)

    def test_unknown_command_does_not_run(self):
        res = process.run_command(["calc"], None)
        self.assertEqual(res.returncode, 127)


class RunCommand(unittest.TestCase):
    def setUp(self):
        process.reset_cancel()

    def test_progress_lines_are_throttled_but_kept(self):
        code = "import sys\nfor i in range(0, 1001):\n    sys.stdout.write(f'[==] {i/10:.1f}%\\r')\nprint('fin')"
        logged: list[str] = []
        res = process.run_command([PY, "-c", code], logged.append, echo=False)
        self.assertTrue(res.ok)
        self.assertLess(len(logged), 20, logged[:30])
        self.assertGreater(len(res.output.splitlines()), 1000)
        self.assertEqual(logged[-1], "fin")

    def test_timeout_kills_a_process_that_keeps_writing(self):
        code = "import time\nwhile True:\n    print('x', flush=True)\n    time.sleep(0.05)"
        start = time.monotonic()
        res = process.run_command([PY, "-c", code], None, timeout=1, echo=False)
        self.assertEqual(res.returncode, -1)
        self.assertLess(time.monotonic() - start, 10)

    def test_cancel_stops_running_command(self):
        result: dict = {}

        def worker():
            try:
                process.run_command([PY, "-c", "import time; time.sleep(30)"], None, echo=False)
            except process.CancelledError:
                result["cancelled"] = True

        t = threading.Thread(target=worker)
        t.start()
        time.sleep(1.0)
        process.cancel_all()
        t.join(10)
        process.reset_cancel()
        self.assertTrue(result.get("cancelled"))

    def test_ps_quote_escapes_typographic_quotes(self):
        self.assertEqual(process.ps_quote("a'b’c"), "'a''b’’c'")


class Validators(unittest.TestCase):
    def test_winget_ids(self):
        self.assertEqual(gpu.validate_winget_id("nvidia", "Nvidia.NvidiaApp"), "Nvidia.NvidiaApp")
        for vendor, bad in (("nvidia", "Evil.Package"), ("amd", "Nvidia.Something"),
                            ("intel", "Intel.X; calc"), ("nvidia", "--source evil")):
            with self.assertRaises(ValueError):
                gpu.validate_winget_id(vendor, bad)

    def test_installer_args(self):
        self.assertEqual(gpu.validate_installer_args("-s -clean -noreboot"), ["-s", "-clean", "-noreboot"])
        self.assertEqual(gpu.validate_installer_args(""), [])
        for bad in ("& calc", "C:\\evil.exe", "-s;calc", "/log=C:\\x", "-x|y"):
            with self.assertRaises(ValueError):
                gpu.validate_installer_args(bad)

    def test_instance_ids(self):
        ok = "PCI\\VEN_10DE&DEV_2C05&SUBSYS_00000000&REV_A1\\4&1A2B3C4D&0&0008"
        self.assertEqual(process.validate_instance_id(ok), ok)
        for bad in ("/force", "-x", "", "a"):
            with self.assertRaises(ValueError):
                process.validate_instance_id(bad)

    def test_reg_paths(self):
        ok = "SYSTEM\\CurrentControlSet\\Enum\\PCI\\VEN_10DE&DEV_2C05&SUBSYS_1&REV_A1\\4&1a2b&0&0008"
        self.assertEqual(adv.validate_reg_path(ok), ok)
        for bad in ("SYSTEM\\CurrentControlSet\\Services\\Evil",
                    "SYSTEM\\CurrentControlSet\\Enum\\PCI\\..\\..\\Services\\X\\Y",
                    "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run"):
            with self.assertRaises(ValueError):
                adv.validate_reg_path(bad)

    def test_runtimes_allowlist(self):
        with mock.patch.object(rt, "require_admin"):
            with self.assertRaises(ValueError):
                rt.install_runtimes(["Evil.Package"], lambda _m: None)


class ZipExtraction(unittest.TestCase):
    def _zip(self, entries: dict[str, bytes]) -> zipfile.ZipFile:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        buf.seek(0)
        return zipfile.ZipFile(buf)

    def test_zip_slip_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "restore"
            dest.mkdir()
            for name in ("../evil.txt", f"../{dest.name}_evil/x.inf", "/abs.inf", "C:/Windows/x.inf"):
                with self.assertRaises(ValueError, msg=name):
                    bkp.safe_extract(self._zip({name: b"x"}), dest)

    def test_normal_zip_extracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            bkp.safe_extract(self._zip({"nvidia/nv.inf": b"x"}), Path(tmp))
            self.assertTrue((Path(tmp) / "nvidia" / "nv.inf").exists())


class ShaderCacheDeletion(unittest.TestCase):
    def test_links_are_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside"
            outside.mkdir()
            precious = outside / "precious.txt"
            precious.write_text("no borrar")
            cache = Path(tmp) / "cache"
            cache.mkdir()
            (cache / "a.bin").write_bytes(b"x" * 100)
            try:
                os.symlink(outside, cache / "link", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("No se pueden crear enlaces simbólicos aquí")
            for entry in list(cache.iterdir()):
                gpu._safe_remove(entry)
            self.assertTrue(precious.exists())
            self.assertEqual(list(cache.iterdir()), [])


class UntrustedFiles(unittest.TestCase):
    def test_inventory_is_sanitized(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "inv.json"
            p.write_text(json.dumps({"devices": [{"name": {"x": 1}, "evil": "y", "error_code": 28}, "basura"]}),
                         encoding="utf-8")
            data = scan.import_inventory(str(p), lambda _m: None)
            self.assertEqual(len(data["devices"]), 1)
            dev = data["devices"][0]
            self.assertNotIn("evil", dev)
            self.assertIsInstance(dev["name"], str)
            self.assertEqual(dev["error_code"], 28)

    @unittest.skipUnless(sys.platform == "win32" and process.is_admin(), "Necesita Windows y administrador")
    def test_snapshot_cannot_start_arbitrary_services(self):
        settings = mock.Mock()
        settings.load_services_snapshot.return_value = {"services": {"EvilService": "running"}}
        with mock.patch("win32serviceutil.StartService") as start:
            perf.restore_services(settings, lambda _m: None)
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
