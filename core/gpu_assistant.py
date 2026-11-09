"""Asistente de controladores gráficos: detección de GPU, paquetes oficiales vía winget,
instalador local con parámetros oficiales, caché de sombreadores y limpieza del almacén
de controladores."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Any

from core.process import LogFn, powershell_json, ps_quote, require_admin, run_command

WINGET_FLAGS = ["--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]

# Páginas oficiales de descarga por fabricante y perfil.
OFFICIAL_PAGES: dict[str, dict[str, str]] = {
    "nvidia": {
        "gaming": "https://www.nvidia.com/es-es/geforce/drivers/",
        "studio": "https://www.nvidia.com/es-es/studio/drivers/",
    },
    "amd": {
        "gaming": "https://www.amd.com/es/support/download/drivers.html",
        "studio": "https://www.amd.com/es/products/software/pro-graphics.html",
    },
    "intel": {
        "gaming": "https://www.intel.com/content/www/us/en/support/detect.html",
        "studio": "https://www.intel.com/content/www/us/en/support/detect.html",
    },
}


def _vendor_of(text: str) -> str:
    low = text.lower()
    if "nvidia" in low:
        return "nvidia"
    if "amd" in low or "advanced micro devices" in low or "radeon" in low or "ati " in low:
        return "amd"
    if "intel" in low:
        return "intel"
    return "other"


def detect_gpus(log: LogFn) -> list[dict[str, Any]]:
    import wmi  # type: ignore

    conn = wmi.WMI()
    gpus = []
    for vc in conn.query("SELECT Name, AdapterCompatibility, DriverVersion, DriverDate, PNPDeviceID, "
                         "AdapterRAM, VideoProcessor FROM Win32_VideoController"):
        vendor = _vendor_of(f"{vc.AdapterCompatibility or ''} {vc.Name or ''}")
        ram = int(vc.AdapterRAM or 0)
        gpus.append({
            "name": vc.Name or "",
            "vendor": vendor,
            "driver_version": vc.DriverVersion or "",
            "driver_date": str(vc.DriverDate or "")[:8],
            "pnp_device_id": vc.PNPDeviceID or "",
            # AdapterRAM es un uint32 en WMI: por encima de 4 GB no es fiable.
            "vram_gb": round(ram / 1_073_741_824, 1) if 0 < ram < 4_294_967_295 else None,
        })
        log(f"GPU detectada: {vc.Name} [{vendor}] — controlador {vc.DriverVersion}")
    if not gpus:
        log("No se detectó ningún adaptador de vídeo.")
    return gpus


def winget_available() -> bool:
    return shutil.which("winget") is not None


def winget_package_status(package_id: str, log: LogFn) -> dict[str, Any]:
    """Comprueba si un paquete winget existe, si está instalado y si tiene actualización."""
    if not winget_available():
        log("winget no está disponible. Instala «App Installer» desde Microsoft Store.")
        return {"id": package_id, "exists": False, "installed": False, "upgradable": False}
    show = run_command(["winget", "show", "--id", package_id, "--exact", "--accept-source-agreements"],
                       log, echo=True)
    exists = show.ok
    listed = run_command(["winget", "list", "--id", package_id, "--exact", "--accept-source-agreements"],
                         None, echo=False)
    installed = listed.ok and package_id.lower() in listed.output.lower()
    upgr = run_command(["winget", "upgrade", "--id", package_id, "--exact", "--accept-source-agreements"],
                       None, echo=False)
    upgradable = installed and upgr.ok and package_id.lower() in upgr.output.lower()
    log(f"{package_id}: {'disponible' if exists else 'no encontrado en winget'}, "
        f"{'instalado' if installed else 'no instalado'}"
        f"{', actualización disponible' if upgradable else ''}.")
    return {"id": package_id, "exists": exists, "installed": installed, "upgradable": upgradable}


def winget_search_vendor(vendor: str, log: LogFn) -> list[dict[str, str]]:
    """Busca paquetes del fabricante para que el usuario elija el ID correcto."""
    query = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}.get(vendor, vendor)
    res = run_command(["winget", "search", query, "--source", "winget", "--accept-source-agreements"], log)
    results = []
    for line in res.output.splitlines():
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) >= 3 and "." in parts[1] and not set(line.strip()) <= {"-"}:
            results.append({"name": parts[0], "id": parts[1], "version": parts[2]})
    return results


def install_gpu_package(vendor: str, settings: Any, log: LogFn) -> bool:
    """Instala o actualiza el paquete gráfico oficial del fabricante vía winget."""
    require_admin("Instalar paquete gráfico")
    package_id = settings.get(f"gpu_winget_ids.{vendor}")
    if not package_id:
        log(f"No hay ID de winget configurado para {vendor}. Configúralo en Ajustes.")
        return False
    status = winget_package_status(package_id, log)
    if not status["exists"]:
        log("El ID configurado no existe en winget. Paquetes del fabricante disponibles:")
        for pkg in winget_search_vendor(vendor, log)[:15]:
            log(f"  {pkg['id']}  ({pkg['name']} {pkg['version']})")
        return False
    verb = "upgrade" if status["installed"] else "install"
    args = ["winget", verb, "--id", package_id, "--exact", "--silent", *WINGET_FLAGS]
    res = run_command(args, log, ok_codes=(0,))
    profile = settings.get("gpu_profile", "gaming")
    if res.ok:
        log(f"Paquete {package_id} {'actualizado' if verb == 'upgrade' else 'instalado'}. "
            f"Selecciona el controlador «{'Game Ready' if profile == 'gaming' else 'Studio'}» "
            "dentro de la aplicación del fabricante si te lo ofrece.")
    return res.ok


def open_official_page(vendor: str, profile: str, log: LogFn) -> str:
    url = OFFICIAL_PAGES.get(vendor, OFFICIAL_PAGES["intel"]).get(profile, "")
    if url:
        webbrowser.open(url)
        log(f"Abierta la página oficial: {url}")
    return url


def run_local_installer(installer_path: str, vendor: str, clean: bool, settings: Any, log: LogFn) -> int:
    """Ejecuta un instalador descargado de la web oficial con sus propios parámetros de línea de comandos.

    No modifica ni desempaqueta el ejecutable firmado: solo le pasa argumentos documentados.
    """
    require_admin("Ejecutar instalador gráfico")
    path = Path(installer_path)
    if not path.is_file() or path.suffix.lower() != ".exe":
        raise FileNotFoundError("Selecciona el instalador .exe descargado de la web oficial.")
    sig = powershell_json(
        f"Get-AuthenticodeSignature -LiteralPath {ps_quote(str(path))} | "
        "Select-Object @{n='Status';e={$_.Status.ToString()}},@{n='Signer';e={$_.SignerCertificate.Subject}} | "
        "ConvertTo-Json", log)
    if not sig or sig[0].get("Status") != "Valid":
        log("La firma digital del instalador no es válida. Instalación cancelada.")
        return -1
    log(f"Firma válida: {sig[0].get('Signer')}")
    args = [str(path)]
    if clean:
        extra = (settings.get(f"gpu_clean_install_args.{vendor}") or "").split()
        if extra:
            args += extra
        else:
            log("No hay parámetros de instalación limpia configurados para este fabricante; "
                "se lanza el instalador estándar (elige «Instalación limpia» en su asistente).")
    return run_command(args, log, ok_codes=(0, 1, 3010)).returncode


# ---------------------------------------------------------------------------
# Caché de sombreadores
# ---------------------------------------------------------------------------
def shader_cache_dirs() -> list[Path]:
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return [
        local / "D3DSCache",
        local / "NVIDIA" / "DXCache",
        local / "NVIDIA" / "GLCache",
        local / "AMD" / "DxCache",
        local / "AMD" / "DxcCache",
        local / "AMD" / "GLCache",
        local / "Intel" / "ShaderCache",
    ]


def _dir_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def shader_cache_summary(log: LogFn) -> list[dict[str, Any]]:
    out = []
    for d in shader_cache_dirs():
        if d.is_dir():
            size = _dir_size(d)
            out.append({"path": str(d), "size_mb": round(size / 1_048_576, 1)})
            log(f"{d}: {size / 1_048_576:.1f} MB")
    if not out:
        log("No se encontraron carpetas de caché de sombreadores.")
    return out


def clear_shader_cache(log: LogFn) -> dict[str, Any]:
    """Vacía el contenido de las carpetas de caché (no borra las carpetas). Se omiten archivos en uso."""
    freed, skipped = 0, 0
    for d in shader_cache_dirs():
        if not d.is_dir():
            continue
        for entry in d.iterdir():
            try:
                size = _dir_size(entry) if entry.is_dir() else entry.stat().st_size
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
                freed += size
            except OSError:
                skipped += 1
        log(f"Vaciada: {d}")
    log(f"Caché de sombreadores: {freed / 1_048_576:.1f} MB liberados, {skipped} elementos en uso omitidos.")
    return {"freed_mb": round(freed / 1_048_576, 1), "skipped": skipped}


# ---------------------------------------------------------------------------
# Modo seguro y almacén de controladores
# ---------------------------------------------------------------------------
def open_msconfig(log: LogFn) -> None:
    log("Abriendo Configuración del sistema (msconfig) > pestaña Arranque > «Arranque a prueba de errores».")
    subprocess.Popen(["msconfig.exe", "-4"], creationflags=0)


def reboot_to_advanced_startup(log: LogFn) -> None:
    require_admin("Reiniciar en Opciones avanzadas de inicio")
    log("El equipo se reiniciará en Opciones avanzadas de inicio. Allí: Solucionar problemas > "
        "Opciones avanzadas > Configuración de inicio > Reiniciar > 4 (Modo seguro).")
    run_command(["shutdown", "/r", "/o", "/f", "/t", "0"], log)


def list_driver_store(log: LogFn) -> list[dict[str, Any]]:
    """Paquetes de terceros del almacén de controladores (Get-WindowsDriver, independiente del idioma)."""
    require_admin("Leer el almacén de controladores")
    rows = powershell_json(
        "Get-WindowsDriver -Online | Select-Object Driver,OriginalFileName,ProviderName,ClassName,"
        "@{n='Version';e={$_.Version.ToString()}},@{n='Date';e={$_.Date.ToString('yyyy-MM-dd')}} | "
        "ConvertTo-Json -Depth 2", log, timeout=600)
    for r in rows:
        r["OriginalName"] = Path(str(r.get("OriginalFileName") or "")).name.lower()
    log(f"Almacén de controladores: {len(rows)} paquetes de terceros.")
    return rows


def _version_key(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", v or "0"))


def find_obsolete_drivers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Paquetes con el mismo INF original y proveedor que otro más reciente."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["OriginalName"], str(r.get("ProviderName", "")).lower(),
                           str(r.get("ClassName", "")).lower()), []).append(r)
    obsolete = []
    for items in groups.values():
        if len(items) < 2:
            continue
        items.sort(key=lambda r: (_version_key(str(r.get("Version"))), str(r.get("Date"))), reverse=True)
        obsolete.extend(items[1:])
    return obsolete


def remove_driver_packages(published_names: list[str], log: LogFn) -> dict[str, int]:
    """Elimina paquetes oemNN.inf obsoletos.

    Se omiten deliberadamente /uninstall y /force: así pnputil rechaza cualquier paquete
    que siga en uso por un dispositivo y nunca deja hardware sin controlador.
    """
    require_admin("Limpiar almacén de controladores")
    removed, failed = 0, 0
    for name in published_names:
        if not re.fullmatch(r"oem\d+\.inf", name, flags=re.IGNORECASE):
            log(f"Nombre no válido, omitido: {name}")
            failed += 1
            continue
        res = run_command(["pnputil", "/delete-driver", name], log, ok_codes=(0, 3010))
        if res.returncode in (0, 3010):
            removed += 1
        else:
            failed += 1
    log(f"Almacén: {removed} paquetes eliminados, {failed} conservados (en uso o con error).")
    return {"removed": removed, "failed": failed}
