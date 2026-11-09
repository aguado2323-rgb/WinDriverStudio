"""Runtimes redistribuibles oficiales (winget) y herramientas de reparación DISM/SFC."""
from __future__ import annotations

from typing import Any

from core.gpu_assistant import WINGET_FLAGS, WINGET_SOURCE, winget_available
from core.process import LogFn, require_admin, run_command

RUNTIMES: list[dict[str, str]] = [
    {"id": "Microsoft.VCRedist.2015+.x64", "name": "Visual C++ 2015-2022 (x64)"},
    {"id": "Microsoft.VCRedist.2015+.x86", "name": "Visual C++ 2015-2022 (x86)"},
    {"id": "Microsoft.DirectX", "name": "DirectX End-User Runtime"},
    {"id": "Microsoft.DotNet.DesktopRuntime.6", "name": ".NET Desktop Runtime 6"},
    {"id": "Microsoft.DotNet.DesktopRuntime.8", "name": ".NET Desktop Runtime 8"},
]


def audit_runtimes(log: LogFn) -> list[dict[str, Any]]:
    if not winget_available():
        log("winget no está disponible. Instala «App Installer» desde Microsoft Store.")
        return [dict(rt, installed=None, upgradable=None) for rt in RUNTIMES]
    upg = run_command(["winget", "upgrade", *WINGET_SOURCE, "--accept-source-agreements", "--include-unknown",
                       "--disable-interactivity"], None, echo=False, timeout=300)
    upgrade_text = upg.output.lower()
    results = []
    for rt in RUNTIMES:
        res = run_command(["winget", "list", "--id", rt["id"], "--exact", *WINGET_SOURCE,
                           "--accept-source-agreements", "--disable-interactivity"], None, echo=False, timeout=180)
        installed = res.ok and rt["id"].lower() in res.output.lower()
        upgradable = installed and rt["id"].lower() in upgrade_text
        state = "actualización disponible" if upgradable else ("instalado" if installed else "no instalado")
        log(f"{rt['name']}: {state}")
        results.append(dict(rt, installed=installed, upgradable=upgradable))
    return results


ALLOWED_IDS = {rt["id"] for rt in RUNTIMES}


def install_runtimes(ids: list[str], log: LogFn) -> dict[str, bool]:
    require_admin("Instalar runtimes")
    unknown = [i for i in ids if i not in ALLOWED_IDS]
    if unknown:
        raise ValueError(f"Paquetes no permitidos: {', '.join(unknown)}")
    outcome: dict[str, bool] = {}
    for package_id in ids:
        res = run_command(["winget", "install", "--id", package_id, "--exact", "--silent", *WINGET_FLAGS], log,
                          timeout=1800)
        if not res.ok and "already installed" in res.output.lower():
            res = run_command(["winget", "upgrade", "--id", package_id, "--exact", "--silent", *WINGET_FLAGS], log,
                              timeout=1800)
        outcome[package_id] = res.ok
    ok = sum(outcome.values())
    log(f"Runtimes: {ok}/{len(ids)} instalados o actualizados.")
    return outcome


def run_dism_restorehealth(log: LogFn) -> int:
    require_admin("DISM /RestoreHealth")
    log("DISM: reparando la imagen de Windows. Puede tardar entre 10 y 30 minutos.")
    return run_command(["dism", "/Online", "/Cleanup-Image", "/RestoreHealth"], log, timeout=5400).returncode


def run_sfc(log: LogFn) -> int:
    require_admin("SFC /scannow")
    log("SFC: comprobando archivos protegidos del sistema…")
    return run_command(["sfc", "/scannow"], log, timeout=5400).returncode


def run_full_repair(log: LogFn) -> dict[str, int]:
    """Orden recomendado por Microsoft: primero DISM, luego SFC."""
    dism = run_dism_restorehealth(log)
    sfc = run_sfc(log)
    return {"dism": dism, "sfc": sfc}
