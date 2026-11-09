"""Inspector/configurador MSI de dispositivos PCIe, auditoría Authenticode/WHQL y
lanzador de PyInstaller."""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path
from typing import Any

from core.process import LogFn, powershell_json, require_admin, run_command

PCI_ROOT = r"SYSTEM\CurrentControlSet\Enum\PCI"
MSI_SUBKEY = r"Device Parameters\Interrupt Management\MessageSignaledInterruptProperties"
AFFINITY_SUBKEY = r"Device Parameters\Interrupt Management\Affinity Policy"
PRIORITIES = {0: "Sin definir", 1: "Baja", 2: "Normal", 3: "Alta"}


def _clean_desc(value: str) -> str:
    # DeviceDesc suele tener el formato "@oem12.inf,%dev_1234%;Nombre legible".
    return value.split(";")[-1] if value else ""


def _read_value(winreg, key, name):
    try:
        return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def list_msi_devices(log: LogFn) -> list[dict[str, Any]]:
    import winreg

    devices = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PCI_ROOT) as root:
        i = 0
        while True:
            try:
                hwid = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            with winreg.OpenKey(root, hwid) as hw_key:
                j = 0
                while True:
                    try:
                        inst = winreg.EnumKey(hw_key, j)
                    except OSError:
                        break
                    j += 1
                    path = f"{PCI_ROOT}\\{hwid}\\{inst}"
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as dev:
                            name = _clean_desc(str(_read_value(winreg, dev, "FriendlyName")
                                                   or _read_value(winreg, dev, "DeviceDesc") or ""))
                    except OSError:
                        continue
                    msi_supported = limit = priority = None
                    has_msi_key = False
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{path}\\{MSI_SUBKEY}") as k:
                            has_msi_key = True
                            msi_supported = _read_value(winreg, k, "MSISupported")
                            limit = _read_value(winreg, k, "MessageNumberLimit")
                    except OSError:
                        pass
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{path}\\{AFFINITY_SUBKEY}") as k:
                            priority = _read_value(winreg, k, "DevicePriority")
                    except OSError:
                        pass
                    devices.append({
                        "name": name or hwid, "device_id": f"PCI\\{hwid}\\{inst}", "reg_path": path,
                        "msi_capable_key": has_msi_key,
                        "msi_supported": None if msi_supported is None else bool(msi_supported),
                        "message_limit": limit,
                        "priority": PRIORITIES.get(priority if priority is not None else 0, "Sin definir"),
                    })
    devices.sort(key=lambda d: d["name"].lower())
    log(f"PCIe: {len(devices)} dispositivos, {sum(1 for d in devices if d['msi_supported'])} con MSI activo.")
    return devices


_REG_PATH = re.compile(r"^SYSTEM\\CurrentControlSet\\Enum\\PCI\\[A-Za-z0-9&_]{4,200}\\[A-Za-z0-9&_.]{1,200}$")


def validate_reg_path(reg_path: str) -> str:
    """Solo claves de dispositivos PCI: impide escribir en cualquier otra parte del registro."""
    if not _REG_PATH.match(reg_path or ""):
        raise ValueError(f"Ruta de registro no permitida: {reg_path!r}")
    return reg_path


def backup_interrupt_settings(reg_path: str, destination_dir: str, log: LogFn) -> str:
    validate_reg_path(reg_path)
    dest = Path(destination_dir)
    dest.mkdir(parents=True, exist_ok=True)
    safe = reg_path.split("\\")[-2].replace("&", "_")[:60]
    out = dest / f"msi_{safe}_{dt.datetime.now():%Y%m%d_%H%M%S}.reg"
    key = f"HKLM\\{reg_path}\\Device Parameters\\Interrupt Management"
    res = run_command(["reg", "export", key, str(out), "/y"], log)
    if not res.ok:
        raise RuntimeError("No se pudo exportar la clave del registro (¿el dispositivo no tiene Interrupt Management?).")
    log(f"Copia .reg guardada en {out}")
    return str(out)


def set_msi(reg_path: str, enabled: bool, priority: str, backup_dir: str, log: LogFn) -> bool:
    """Ajusta MSISupported y DevicePriority. Crea antes una copia .reg. Requiere reinicio."""
    import winreg

    require_admin("Configurar MSI")
    validate_reg_path(reg_path)
    if priority not in PRIORITIES.values():
        raise ValueError(f"Prioridad no válida: {priority}")
    try:
        backup_interrupt_settings(reg_path, backup_dir, log)
    except RuntimeError as exc:
        log(f"Aviso: {exc} Se continúa porque la clave se va a crear.")
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, f"{reg_path}\\{MSI_SUBKEY}", 0, access) as k:
        winreg.SetValueEx(k, "MSISupported", 0, winreg.REG_DWORD, 1 if enabled else 0)
    prio_value = {v: k for k, v in PRIORITIES.items()}.get(priority, 0)
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, f"{reg_path}\\{AFFINITY_SUBKEY}", 0, access) as k:
        if prio_value == 0:
            try:
                winreg.DeleteValue(k, "DevicePriority")
            except OSError:
                pass
        else:
            winreg.SetValueEx(k, "DevicePriority", 0, winreg.REG_DWORD, prio_value)
    log(f"MSI {'activado' if enabled else 'desactivado'}, prioridad {priority}. Reinicia para aplicar. "
        "Si el dispositivo falla, importa la copia .reg y reinicia.")
    return True


def audit_signatures(log: LogFn) -> list[dict[str, Any]]:
    """Get-AuthenticodeSignature sobre los .sys de los controladores del sistema."""
    script = r"""
$out = foreach ($d in Get-CimInstance Win32_SystemDriver) {
  $p = $d.PathName
  if (-not $p) { continue }
  $p = $p -replace '^\\\?\?\\','' -replace '^\\SystemRoot', $env:SystemRoot -replace '^System32', "$env:SystemRoot\System32"
  if (-not (Test-Path -LiteralPath $p)) { continue }
  $s = Get-AuthenticodeSignature -LiteralPath $p
  [pscustomobject]@{ Name=$d.DisplayName; Service=$d.Name; Path=$p; State=$d.State;
    Status=$s.Status.ToString(); Signer=if ($s.SignerCertificate) { $s.SignerCertificate.Subject } else { '' } }
}
$out | ConvertTo-Json -Depth 2
"""
    log("Verificando firmas Authenticode de los controladores del sistema…")
    rows = powershell_json(script, log, timeout=900)
    for r in rows:
        signer = str(r.get("Signer", ""))
        if r.get("Status") != "Valid":
            r["Category"] = "Sin firma / no válida"
        elif "Windows Hardware Compatibility Publisher" in signer:
            r["Category"] = "Microsoft WHQL"
        elif "O=Microsoft Corporation" in signer:
            r["Category"] = "Microsoft (integrado)"
        else:
            r["Category"] = "Firmado por el fabricante"
    summary: dict[str, int] = {}
    for r in rows:
        summary[r["Category"]] = summary.get(r["Category"], 0) + 1
    log("Firmas: " + ", ".join(f"{k}: {v}" for k, v in summary.items()))
    return rows


def build_executable(options: dict[str, bool], project_root: str, log: LogFn) -> int:
    if getattr(sys, "frozen", False):
        log("El empaquetador solo funciona desde el código fuente, no desde el ejecutable.")
        return -1
    root = Path(project_root)
    args = [sys.executable, "-m", "PyInstaller", str(root / "main.py"), "--name", "WinDriverStudio",
            "--noconfirm", "--clean", "--collect-all", "customtkinter",
            "--distpath", str(root / "dist"), "--workpath", str(root / "build"), "--specpath", str(root)]
    if options.get("onefile"):
        args.append("--onefile")
    if options.get("windowed"):
        args.append("--windowed")
    if options.get("uac_admin"):
        # Añade al manifiesto requestedExecutionLevel=requireAdministrator: Windows muestra el aviso UAC estándar.
        args.append("--uac-admin")
    res = run_command(args, log, timeout=1800)
    if res.ok:
        log(f"Ejecutable generado en {root / 'dist'}")
    return res.returncode
