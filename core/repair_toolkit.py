"""Kit de diagnóstico y reparación: dispositivos con error, audio, red, pantalla y
dispositivos desconectados."""
from __future__ import annotations

from typing import Any

from core.process import LogFn, powershell_json, require_admin, run_command, run_powershell, validate_instance_id
from core.scanner_engine import error_description


def error_devices(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [d for d in devices if d.get("error_code") not in (0, None) and not d.get("ignored")]


def restart_device(instance_id: str, log: LogFn) -> bool:
    require_admin("Reiniciar dispositivo")
    res = run_command(["pnputil", "/restart-device", validate_instance_id(instance_id)], log, ok_codes=(0, 3010),
                      timeout=120)
    return res.returncode in (0, 3010)


def scan_hardware_changes(log: LogFn) -> bool:
    require_admin("Buscar cambios de hardware")
    return run_command(["pnputil", "/scan-devices"], log).ok


def restart_audio(log: LogFn) -> bool:
    """Detiene Audiosrv, reinicia AudioEndpointBuilder y vuelve a arrancar Audiosrv."""
    require_admin("Reiniciar audio")
    script = (
        "$ErrorActionPreference='Stop'; "
        "Stop-Service -Name Audiosrv -Force; "
        "Restart-Service -Name AudioEndpointBuilder -Force; "
        "Start-Service -Name Audiosrv; "
        "Get-Service Audiosrv,AudioEndpointBuilder | ForEach-Object { $_.Name + ': ' + $_.Status }"
    )
    res = run_powershell(script, log)
    if res.ok:
        log("Subsistema de audio reiniciado.")
    return res.ok


def reset_network(log: LogFn) -> dict[str, bool]:
    require_admin("Restablecer red")
    out = {
        "flushdns": run_command(["ipconfig", "/flushdns"], log).ok,
        "winsock": run_command(["netsh", "winsock", "reset"], log).ok,
    }
    res = run_powershell(
        "Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | "
        "ForEach-Object { Restart-NetAdapter -Name $_.Name -Confirm:$false; 'Reiniciado: ' + $_.Name }", log)
    out["adapters"] = res.ok
    log("Red restablecida. Reinicia el equipo para que el reset de Winsock surta efecto completo.")
    return out


def refresh_displays(log: LogFn) -> int:
    """Reinicia cada adaptador de la clase Display: la pantalla parpadeará unos segundos."""
    require_admin("Refrescar pantalla")
    import wmi  # type: ignore

    conn = wmi.WMI()
    count = 0
    for dev in conn.query("SELECT Name, DeviceID FROM Win32_PnPEntity WHERE PNPClass='Display'"):
        log(f"Reiniciando {dev.Name}…")
        if run_command(["pnputil", "/restart-device", validate_instance_id(dev.DeviceID)], log, ok_codes=(0, 3010),
                       timeout=120).returncode in (0, 3010):
            count += 1
    log(f"{count} adaptador(es) de pantalla reiniciados; Windows vuelve a leer el EDID de los monitores.")
    return count


def list_disconnected_devices(log: LogFn) -> list[dict[str, Any]]:
    rows = powershell_json(
        "Get-PnpDevice | Where-Object { -not $_.Present -or $_.ConfigManagerErrorCode -eq 24 -or "
        "$_.ConfigManagerErrorCode -eq 45 } | Select-Object FriendlyName,InstanceId,Class,"
        "@{n='Code';e={[int]$_.ConfigManagerErrorCode}} | ConvertTo-Json -Depth 2", log)
    devices = [{
        "name": r.get("FriendlyName") or "(sin nombre)",
        "device_id": r.get("InstanceId") or "",
        "class": r.get("Class") or "",
        "error_code": r.get("Code"),
        "error_text": error_description(r.get("Code")),
    } for r in rows if r.get("InstanceId")]
    devices.sort(key=lambda d: (str(d["class"]), str(d["name"])))
    log(f"{len(devices)} dispositivos desconectados o no presentes.")
    return devices


def remove_devices(instance_ids: list[str], log: LogFn) -> dict[str, int]:
    require_admin("Quitar dispositivos desconectados")
    removed, failed = 0, 0
    for iid in instance_ids:
        res = run_command(["pnputil", "/remove-device", validate_instance_id(iid)], log, ok_codes=(0, 3010),
                          timeout=120)
        if res.returncode in (0, 3010):
            removed += 1
        else:
            failed += 1
    log(f"Dispositivos: {removed} quitados, {failed} con error.")
    return {"removed": removed, "failed": failed}
