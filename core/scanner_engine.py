"""Inventario de hardware (WMI), actualizaciones de controladores de Windows Update,
lista de exclusión e inventario JSON offline."""
from __future__ import annotations

import datetime as dt
import json
import platform
import socket
from pathlib import Path
from typing import Any

from core.process import LogFn, require_admin, run_command

# Descripciones oficiales de los códigos de error del Administrador de dispositivos
# (https://learn.microsoft.com/windows-hardware/drivers/install/device-manager-error-messages).
CM_ERROR_CODES: dict[int, str] = {
    0: "El dispositivo funciona correctamente.",
    1: "El dispositivo no está configurado correctamente.",
    3: "El controlador puede estar dañado o el sistema tiene poca memoria.",
    9: "Windows no puede identificar este hardware (ID de hardware no válido).",
    10: "No se puede iniciar el dispositivo.",
    12: "No hay suficientes recursos libres para este dispositivo.",
    14: "El dispositivo no funcionará hasta que reinicies el equipo.",
    16: "Windows no puede identificar todos los recursos que usa el dispositivo.",
    18: "Vuelve a instalar los controladores del dispositivo.",
    19: "La información de configuración en el registro está incompleta o dañada.",
    21: "Windows está quitando este dispositivo.",
    22: "El dispositivo está deshabilitado.",
    24: "El dispositivo no está presente, no funciona o no tiene todos sus controladores.",
    28: "Los controladores de este dispositivo no están instalados.",
    29: "El firmware del dispositivo no le proporcionó los recursos necesarios (deshabilitado).",
    31: "Windows no puede cargar los controladores necesarios para este dispositivo.",
    32: "El servicio del controlador está deshabilitado.",
    33: "Windows no puede determinar qué recursos necesita el dispositivo.",
    34: "Windows no puede determinar la configuración del dispositivo.",
    35: "El firmware del sistema no contiene información suficiente para configurarlo.",
    36: "El dispositivo solicita una interrupción PCI pero está configurado para ISA.",
    37: "Windows no puede inicializar el controlador del dispositivo.",
    38: "Una instancia anterior del controlador sigue en memoria.",
    39: "El controlador puede estar dañado o ausente.",
    40: "La entrada del servicio en el registro falta o es incorrecta.",
    41: "Windows cargó el controlador pero no encuentra el dispositivo.",
    42: "Hay un dispositivo duplicado en el sistema.",
    43: "Windows detuvo el dispositivo porque notificó problemas.",
    44: "Una aplicación o servicio ha apagado este dispositivo.",
    45: "El dispositivo no está conectado al equipo.",
    46: "Windows se está apagando y no puede acceder al dispositivo.",
    47: "El dispositivo se preparó para quitarlo de forma segura.",
    48: "El software del dispositivo se bloqueó por problemas conocidos.",
    49: "El subárbol del registro del sistema supera el tamaño máximo.",
    50: "Windows no puede aplicar todas las propiedades del dispositivo.",
    51: "El dispositivo espera a otro dispositivo para iniciarse.",
    52: "Windows no puede comprobar la firma digital de los controladores.",
    53: "El dispositivo está reservado por el depurador del kernel.",
    54: "El dispositivo falló y se está reiniciando.",
    56: "Windows sigue configurando la clase del dispositivo.",
}


def error_description(code: int | None) -> str:
    if code is None:
        return "Estado desconocido."
    return CM_ERROR_CODES.get(int(code), f"Código {code} (consulta la documentación de Microsoft).")


def _wmi_date(value: Any) -> str:
    """Convierte la fecha CIM (yyyymmddHHMMSS.mmmmmm+UUU) a ISO."""
    if not value:
        return ""
    text = str(value)
    try:
        return dt.datetime.strptime(text[:8], "%Y%m%d").date().isoformat()
    except ValueError:
        return text


def list_devices(ignore: list[str] | None, log: LogFn) -> list[dict[str, Any]]:
    """Inventario combinado Win32_PnPEntity + Win32_PnPSignedDriver."""
    import wmi  # type: ignore

    ignored = {x.upper() for x in (ignore or [])}
    conn = wmi.WMI()
    log("Consultando WMI: Win32_PnPSignedDriver…")
    drivers: dict[str, Any] = {}
    for drv in conn.query("SELECT DeviceID, DriverVersion, DriverDate, DriverProviderName, InfName, "
                          "IsSigned, Signer FROM Win32_PnPSignedDriver"):
        if drv.DeviceID:
            drivers[str(drv.DeviceID).upper()] = drv

    log("Consultando WMI: Win32_PnPEntity…")
    devices: list[dict[str, Any]] = []
    for ent in conn.query("SELECT Name, DeviceID, Manufacturer, PNPClass, HardwareID, "
                          "ConfigManagerErrorCode, Status, Present FROM Win32_PnPEntity"):
        device_id = str(ent.DeviceID or "")
        drv = drivers.get(device_id.upper())
        hwids = list(ent.HardwareID or [])
        code = ent.ConfigManagerErrorCode
        devices.append({
            "name": ent.Name or "(sin nombre)",
            "device_id": device_id,
            "manufacturer": ent.Manufacturer or "",
            "class": ent.PNPClass or "",
            "hardware_id": hwids[0] if hwids else "",
            "hardware_ids": hwids,
            "error_code": int(code) if code is not None else None,
            "error_text": error_description(code),
            "status": ent.Status or "",
            "present": bool(ent.Present) if ent.Present is not None else True,
            "driver_version": (drv.DriverVersion if drv else "") or "",
            "driver_date": _wmi_date(drv.DriverDate) if drv else "",
            "driver_provider": (drv.DriverProviderName if drv else "") or "",
            "inf_name": (drv.InfName if drv else "") or "",
            "signed": bool(drv.IsSigned) if drv and drv.IsSigned is not None else None,
            "signer": (drv.Signer if drv else "") or "",
            "ignored": device_id.upper() in ignored,
        })
    devices.sort(key=lambda d: (d["class"].lower(), d["name"].lower()))
    problems = sum(1 for d in devices if d["error_code"] not in (0, None) and not d["ignored"])
    log(f"Inventario: {len(devices)} dispositivos, {problems} con error (sin contar ignorados).")
    return devices


# ---------------------------------------------------------------------------
# Windows Update Agent (Microsoft.Update.Session)
# ---------------------------------------------------------------------------
_SEARCH_CRITERIA = "IsInstalled=0 and Type='Driver' and IsHidden=0"


def _update_searcher():
    import win32com.client  # type: ignore

    session = win32com.client.Dispatch("Microsoft.Update.Session")
    session.ClientApplicationID = "WinDriverStudio"
    searcher = session.CreateUpdateSearcher()
    searcher.ServerSelection = 2  # ssWindowsUpdate: catálogo público de Windows Update
    return session, searcher


def search_driver_updates(ignore: list[str] | None, log: LogFn) -> list[dict[str, Any]]:
    """Lista controladores WHQL disponibles en Windows Update."""
    ignored = {x.upper() for x in (ignore or [])}
    log(f"Windows Update: buscando controladores ({_SEARCH_CRITERIA})… puede tardar varios minutos.")
    _, searcher = _update_searcher()
    result = searcher.Search(_SEARCH_CRITERIA)
    updates: list[dict[str, Any]] = []
    for i in range(result.Updates.Count):
        upd = result.Updates.Item(i)
        hwid = str(getattr(upd, "DriverHardwareID", "") or "")
        entry = {
            "update_id": str(upd.Identity.UpdateID),
            "title": str(upd.Title),
            "provider": str(getattr(upd, "DriverProvider", "") or ""),
            "model": str(getattr(upd, "DriverModel", "") or ""),
            "class": str(getattr(upd, "DriverClass", "") or ""),
            "hardware_id": hwid,
            "date": str(getattr(upd, "DriverVerDate", "") or "")[:10],
            "size_mb": round(float(upd.MaxDownloadSize or 0) / 1_048_576, 1),
        }
        if any(hwid.upper() and hwid.upper() in i_id for i_id in ignored):
            log(f"Omitida por lista de exclusión: {entry['title']}")
            continue
        updates.append(entry)
    log(f"Windows Update: {len(updates)} controladores disponibles.")
    return updates


_RESULT_CODES = {0: "No iniciado", 1: "En curso", 2: "Correcto", 3: "Correcto con errores", 4: "Error", 5: "Cancelado"}


def install_driver_updates(update_ids: list[str], log: LogFn) -> dict[str, Any]:
    """Descarga e instala las actualizaciones seleccionadas usando la API oficial."""
    import win32com.client  # type: ignore

    require_admin("Instalar controladores de Windows Update")
    if not update_ids:
        log("No hay actualizaciones seleccionadas.")
        return {"installed": 0, "reboot_required": False}
    session, searcher = _update_searcher()
    log("Windows Update: preparando la colección de actualizaciones…")
    result = searcher.Search(_SEARCH_CRITERIA)
    wanted = set(update_ids)
    coll = win32com.client.Dispatch("Microsoft.Update.UpdateColl")
    for i in range(result.Updates.Count):
        upd = result.Updates.Item(i)
        if str(upd.Identity.UpdateID) in wanted:
            if not upd.EulaAccepted:
                upd.AcceptEula()
            coll.Add(upd)
            log(f"  + {upd.Title}")
    if coll.Count == 0:
        log("Las actualizaciones seleccionadas ya no están disponibles.")
        return {"installed": 0, "reboot_required": False}

    downloader = session.CreateUpdateDownloader()
    downloader.Updates = coll
    log(f"Descargando {coll.Count} paquete(s)…")
    dres = downloader.Download()
    log(f"Descarga: {_RESULT_CODES.get(dres.ResultCode, dres.ResultCode)}")

    installer = session.CreateUpdateInstaller()
    installer.Updates = coll
    log("Instalando…")
    ires = installer.Install()
    installed = 0
    for i in range(coll.Count):
        r = ires.GetUpdateResult(i)
        status = _RESULT_CODES.get(r.ResultCode, r.ResultCode)
        log(f"  {coll.Item(i).Title}: {status}")
        if r.ResultCode in (2, 3):
            installed += 1
    reboot = bool(ires.RebootRequired)
    log(f"Instalación: {_RESULT_CODES.get(ires.ResultCode, ires.ResultCode)}. "
        f"{'Reinicia el equipo para completar.' if reboot else 'No requiere reinicio.'}")
    return {"installed": installed, "reboot_required": reboot}


# ---------------------------------------------------------------------------
# Inventario offline
# ---------------------------------------------------------------------------
def export_inventory(devices: list[dict[str, Any]], destination: str, log: LogFn) -> str:
    path = Path(destination)
    if path.is_dir() or not path.suffix:
        path.mkdir(parents=True, exist_ok=True)
        path = path / f"inventario_{socket.gethostname()}_{dt.datetime.now():%Y%m%d_%H%M}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "computer": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "device_count": len(devices),
        "devices": devices,
    }
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Inventario exportado a {path}")
    return str(path)


MAX_INVENTORY_BYTES = 25_000_000
_INVENTORY_FIELDS = ("name", "device_id", "manufacturer", "class", "hardware_id", "error_code", "error_text",
                     "status", "present", "driver_version", "driver_date", "driver_provider", "inf_name",
                     "signed", "signer", "ignored")


def import_inventory(source: str, log: LogFn) -> dict[str, Any]:
    """Abre un inventario exportado. Se trata como dato no confiable: tamaño limitado y solo
    los campos conocidos, convertidos a texto/número."""
    path = Path(source)
    if path.stat().st_size > MAX_INVENTORY_BYTES:
        raise ValueError("El archivo es demasiado grande para ser un inventario.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("devices"), list):
        raise ValueError("El archivo no es un inventario de WinDriverStudio.")
    clean = []
    for d in data["devices"][:20_000]:
        if not isinstance(d, dict):
            continue
        row = {k: d.get(k) for k in _INVENTORY_FIELDS}
        for k, v in row.items():
            if v is not None and not isinstance(v, (int, float, bool)):
                row[k] = str(v)[:500]
        clean.append(row)
    data["devices"] = clean
    log(f"Inventario de {data.get('computer', '?')} ({data.get('generated_at', '?')}): "
        f"{data.get('device_count', len(data['devices']))} dispositivos.")
    return data


def install_local_drivers(folder: str, log: LogFn) -> bool:
    """Instala todos los .inf de una carpeta (y subcarpetas) con pnputil."""
    require_admin("Instalar controladores desde carpeta")
    base = Path(folder)
    if not base.is_dir():
        raise FileNotFoundError(f"La carpeta no existe: {folder}")
    infs = list(base.rglob("*.inf"))
    if not infs:
        log("La carpeta no contiene archivos .inf.")
        return False
    log(f"Encontrados {len(infs)} archivos .inf.")
    # Códigos 0 = OK, 3010 = OK con reinicio, 259 = nada que instalar (ya actualizado).
    res = run_command(["pnputil", "/add-driver", str(base / "*.inf"), "/subdirs", "/install"], log,
                      ok_codes=(0, 259, 3010), timeout=3600)
    if res.returncode == 3010:
        log("Instalado. Reinicia el equipo para completar.")
    return res.returncode in (0, 259, 3010)


# ---------------------------------------------------------------------------
# Resumen del equipo para el esquema de la pantalla «Equipo»
# ---------------------------------------------------------------------------
_WIFI_WORDS = ("wi-fi", "wifi", "wireless", "wlan", "802.11")


def hardware_summary(log: LogFn) -> dict[str, Any]:
    """Piezas principales del equipo, con su PNPDeviceID para cruzarlas con el inventario."""
    import wmi  # type: ignore

    conn = wmi.WMI()
    out: dict[str, Any] = {"cpu": {}, "ram": {}, "board": {}, "disks": [], "gpus": [], "net": [], "audio": []}
    for p in conn.query("SELECT Name, NumberOfCores, NumberOfLogicalProcessors FROM Win32_Processor"):
        out["cpu"] = {"name": " ".join(str(p.Name or "Procesador").split()), "cores": p.NumberOfCores,
                      "threads": p.NumberOfLogicalProcessors}
        break
    total, speed = 0, 0
    for m in conn.query("SELECT Capacity, ConfiguredClockSpeed, Speed FROM Win32_PhysicalMemory"):
        total += int(m.Capacity or 0)
        speed = max(speed, int(m.ConfiguredClockSpeed or m.Speed or 0))
    out["ram"] = {"total_gb": round(total / 1_073_741_824), "speed": speed}
    for b in conn.query("SELECT Manufacturer, Product FROM Win32_BaseBoard"):
        out["board"] = {"manufacturer": (b.Manufacturer or "").strip(), "product": (b.Product or "").strip()}
        break
    for d in conn.query("SELECT Model, Size, PNPDeviceID, MediaType FROM Win32_DiskDrive"):
        out["disks"].append({"name": (d.Model or "Disco").strip(), "device_id": d.PNPDeviceID or "",
                             "size_gb": round(int(d.Size or 0) / 1_000_000_000)})
    for g in conn.query("SELECT Name, PNPDeviceID, AdapterCompatibility FROM Win32_VideoController"):
        out["gpus"].append({"name": g.Name or "Tarjeta gráfica", "device_id": g.PNPDeviceID or "",
                            "maker": g.AdapterCompatibility or ""})
    for n in conn.query("SELECT Name, PNPDeviceID, NetConnectionStatus FROM Win32_NetworkAdapter "
                        "WHERE PhysicalAdapter = TRUE"):
        name = n.Name or "Adaptador de red"
        if not n.PNPDeviceID or n.PNPDeviceID.upper().startswith(("ROOT\\", "SWD\\")):
            continue
        out["net"].append({"name": name, "device_id": n.PNPDeviceID,
                           "kind": "wifi" if any(w in name.lower() for w in _WIFI_WORDS) else "ethernet",
                           "connected": n.NetConnectionStatus == 2})
    for a in conn.query("SELECT Name, PNPDeviceID FROM Win32_SoundDevice"):
        if a.PNPDeviceID and not a.PNPDeviceID.upper().startswith(("ROOT\\", "SWD\\")):
            out["audio"].append({"name": a.Name or "Sonido", "device_id": a.PNPDeviceID})
    log(f"Equipo: {out['cpu'].get('name', '?')}, {out['ram']['total_gb']} GB de memoria, "
        f"{len(out['gpus'])} gráfica(s), {len(out['disks'])} disco(s).")
    return out
