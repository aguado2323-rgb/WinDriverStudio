"""Runtimes redistribuibles oficiales (winget) y herramientas de reparación DISM/SFC."""
from __future__ import annotations

from typing import Any

from core.gpu_assistant import WINGET_FLAGS, winget_available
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
    upg = run_command(["winget", "upgrade", "--accept-source-agreements", "--include-unknown"], None, echo=False)
    upgrade_text = upg.output.lower()
    results = []
    for rt in RUNTIMES:
        res = run_command(["winget", "list", "--id", rt["id"], "--exact", "--accept-source-agreements"],
                          None, echo=False)
        installed = res.ok and rt["id"].lower() in res.output.lower()
        upgradable = installed and rt["id"].lower() in upgrade_text
        state = "actualización disponible" if upgradable else ("instalado" if installed else "no instalado")
        log(f"{rt['name']}: {state}")
        results.append(dict(rt, installed=installed, upgradable=upgradable))
    return results


def install_runtimes(ids: list[str], log: LogFn) -> dict[str, bool]:
    require_admin("Instalar runtimes")
    outcome: dict[str, bool] = {}
    for package_id in ids:
        res = run_command(["winget", "install", "--id", package_id, "--exact", "--silent", *WINGET_FLAGS], log)
        if not res.ok and "already installed" in res.output.lower():
            res = run_command(["winget", "upgrade", "--id", package_id, "--exact", "--silent", *WINGET_FLAGS], log)
        outcome[package_id] = res.ok
    ok = sum(outcome.values())
    log(f"Runtimes: {ok}/{len(ids)} instalados o actualizados.")
    return outcome


def run_dism_restorehealth(log: LogFn) -> int:
    require_admin("DISM /RestoreHealth")
    log("DISM: reparando la imagen de Windows. Puede tardar entre 10 y 30 minutos.")
    return run_command(["DISM.exe", "/Online", "/Cleanup-Image", "/RestoreHealth"], log).returncode


def run_sfc(log: LogFn) -> int:
    require_admin("SFC /scannow")
    log("SFC: comprobando archivos protegidos del sistema…")
    return run_command(["sfc", "/scannow"], log).returncode


def run_full_repair(log: LogFn) -> dict[str, int]:
    """Orden recomendado por Microsoft: primero DISM, luego SFC."""
    dism = run_dism_restorehealth(log)
    sfc = run_sfc(log)
    return {"dism": dism, "sfc": sfc}
