"""Perfil de rendimiento reversible: pausa temporal de servicios opcionales,
métricas de memoria y detección de pantalla completa / no molestar."""
from __future__ import annotations

import ctypes
import datetime as dt
import os
from typing import Any

from core.process import IS_WINDOWS, LogFn, require_admin

# Solo servicios opcionales cuya parada temporal no compromete el sistema.
OPTIONAL_SERVICES: dict[str, str] = {
    "SysMain": "SysMain (precarga de apps en memoria)",
    "WSearch": "Windows Search (indexación de archivos)",
    "Spooler": "Cola de impresión",
    "DiagTrack": "Telemetría y experiencias del usuario",
    "WerSvc": "Informe de errores de Windows",
    "MapsBroker": "Administrador de mapas descargados",
    "Fax": "Fax",
}

_STATE = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running",
          5: "continue_pending", 6: "pause_pending", 7: "paused"}


def service_states(log: LogFn) -> dict[str, str]:
    import win32serviceutil  # type: ignore

    states = {}
    for name in OPTIONAL_SERVICES:
        try:
            states[name] = _STATE.get(win32serviceutil.QueryServiceStatus(name)[1], "unknown")
        except Exception:  # noqa: BLE001 - servicio inexistente en esta edición
            states[name] = "missing"
    return states


def pause_services(names: list[str], settings: Any, log: LogFn) -> dict[str, Any]:
    """Detiene los servicios elegidos sin cambiar su tipo de inicio y guarda el estado original."""
    import win32serviceutil  # type: ignore

    require_admin("Pausar servicios")
    names = [n for n in names if n in OPTIONAL_SERVICES]
    previous = {k: v for k, v in settings.load_services_snapshot().get("services", {}).items()
                if k in OPTIONAL_SERVICES}
    states = service_states(log)
    snapshot = {"created_at": dt.datetime.now().isoformat(timespec="seconds"),
                "services": {**previous, **{n: states.get(n, "unknown") for n in names if n not in previous}}}
    settings.save_services_snapshot(snapshot)
    stopped = []
    for name in names:
        if states.get(name) != "running":
            log(f"{name}: ya estaba detenido, no se toca.")
            continue
        try:
            win32serviceutil.StopService(name)
            win32serviceutil.WaitForServiceStatus(name, 1, 20)
            stopped.append(name)
            log(f"{name}: detenido temporalmente.")
        except Exception as exc:  # noqa: BLE001
            log(f"{name}: no se pudo detener ({exc}).")
    log("Estado original guardado en config/services_snapshot.json. Pulsa «Restaurar servicios» al terminar.")
    return {"stopped": stopped}


def restore_services(settings: Any, log: LogFn) -> dict[str, Any]:
    import win32serviceutil  # type: ignore

    require_admin("Restaurar servicios")
    snap = settings.load_services_snapshot().get("services", {})
    if not snap:
        log("No hay ningún estado guardado que restaurar.")
        return {"started": []}
    started = []
    for name, state in snap.items():
        # El snapshot es un archivo editable: solo se arrancan servicios de la lista permitida.
        if name not in OPTIONAL_SERVICES:
            log(f"{name}: no está en la lista de servicios opcionales; se ignora.")
            continue
        if state != "running":
            continue
        try:
            win32serviceutil.StartService(name)
            win32serviceutil.WaitForServiceStatus(name, 4, 20)
            started.append(name)
            log(f"{name}: restaurado.")
        except Exception as exc:  # noqa: BLE001
            log(f"{name}: no se pudo iniciar ({exc}).")
    settings.clear_services_snapshot()
    return {"started": started}


def memory_stats() -> dict[str, float]:
    import psutil  # type: ignore

    vm = psutil.virtual_memory()
    return {"total_gb": round(vm.total / 1_073_741_824, 1), "used_gb": round(vm.used / 1_073_741_824, 1),
            "available_gb": round(vm.available / 1_073_741_824, 1), "percent": vm.percent}


def trim_user_working_sets(log: LogFn) -> dict[str, Any]:
    """Pide a Windows que recorte el working set de los procesos del usuario actual (EmptyWorkingSet).

    Windows vuelve a paginar lo que necesite; el efecto es temporal y no sustituye a cerrar apps.
    """
    import psutil  # type: ignore

    if not IS_WINDOWS:
        return {"trimmed": 0, "freed_mb": 0}
    PROCESS_QUERY_INFORMATION, PROCESS_SET_QUOTA = 0x0400, 0x0100
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    me = psutil.Process().username()
    before = psutil.virtual_memory().available
    trimmed = 0
    for proc in psutil.process_iter(["pid", "username"]):
        if proc.info.get("username") != me or proc.info["pid"] == os.getpid():
            continue
        handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, proc.info["pid"])
        if handle:
            if psapi.EmptyWorkingSet(handle):
                trimmed += 1
            kernel32.CloseHandle(handle)
    freed = max(0, psutil.virtual_memory().available - before) / 1_048_576
    log(f"Memoria de trabajo recortada en {trimmed} procesos del usuario (~{freed:.0f} MB disponibles más).")
    return {"trimmed": trimmed, "freed_mb": round(freed)}


# SHQueryUserNotificationState -> QUERY_USER_NOTIFICATION_STATE
_QUNS = {1: "not_present", 2: "busy", 3: "d3d_fullscreen", 4: "presentation", 5: "accepts", 6: "quiet_time", 7: "app"}


def notification_state() -> str:
    if not IS_WINDOWS:
        return "accepts"
    state = ctypes.c_int(0)
    hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return _QUNS.get(state.value, "accepts") if hr == 0 else "accepts"


def should_stay_quiet() -> bool:
    """True si hay una app a pantalla completa, modo presentación o horas de silencio."""
    return notification_state() in {"busy", "d3d_fullscreen", "presentation", "quiet_time"}
