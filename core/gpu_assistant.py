"""Asistente de controladores gráficos: detección de GPU, paquetes oficiales vía winget,
instalador local con parámetros oficiales, caché de sombreadores y limpieza del almacén
de controladores."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import webbrowser
from pathlib import Path
from typing import Any

from core.process import (LogFn, check_cancelled, powershell_json, ps_quote, require_admin, resolve_tool,
                          run_command, tool_available)

# Siempre contra el repositorio oficial «winget»: una fuente añadida por terceros podría
# publicar un paquete con el mismo ID y se instalaría con permisos de administrador.
WINGET_SOURCE = ["--source", "winget"]
WINGET_FLAGS = [*WINGET_SOURCE, "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]

# Los ID de winget llevan el espacio de nombres del editor. Solo se aceptan los del fabricante.
VENDOR_ID_PREFIX = {"nvidia": ("Nvidia.", "NVIDIA."), "amd": ("AMD.",), "intel": ("Intel.",)}
# Firmante Authenticode esperado en los instaladores descargados de la web oficial.
VENDOR_SIGNER = {"nvidia": "NVIDIA Corporation", "amd": "Advanced Micro Devices", "intel": "Intel Corporation"}
_WINGET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_\-]{1,127}$")
_INSTALLER_ARG = re.compile(r"^[-/][A-Za-z0-9][A-Za-z0-9_\-]{0,40}(=[A-Za-z0-9_.\-]{1,60})?$")


def validate_winget_id(vendor: str, package_id: str) -> str:
    package_id = (package_id or "").strip()
    if not _WINGET_ID.match(package_id):
        raise ValueError(f"ID de winget no válido: {package_id!r}")
    prefixes = VENDOR_ID_PREFIX.get(vendor)
    if prefixes and not package_id.startswith(prefixes):
        raise ValueError(f"El ID «{package_id}» no pertenece a {vendor.upper()} (debe empezar por "
                         f"{' o '.join(prefixes)}).")
    return package_id


def validate_installer_args(text: str) -> list[str]:
    """Solo opciones simples tipo -s, -clean o /quiet=1: nada de rutas, comillas ni encadenados."""
    args = (text or "").split()
    bad = [a for a in args if not _INSTALLER_ARG.match(a)]
    if bad or len(args) > 8:
        raise ValueError(f"Parámetros de instalación no permitidos: {' '.join(bad) or text}")
    return args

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
    return tool_available("winget")


def winget_package_status(package_id: str, log: LogFn) -> dict[str, Any]:
    """Comprueba si un paquete winget existe, si está instalado y si tiene actualización."""
    if not winget_available():
        log("winget no está disponible. Instala «App Installer» desde Microsoft Store.")
        return {"id": package_id, "exists": False, "installed": False, "upgradable": False}
    base = ["--id", package_id, "--exact", *WINGET_SOURCE, "--accept-source-agreements", "--disable-interactivity"]
    show = run_command(["winget", "show", *base], log, echo=True, timeout=180)
    exists = show.ok
    listed = run_command(["winget", "list", *base], None, echo=False, timeout=180)
    installed = listed.ok and package_id.lower() in listed.output.lower()
    upgr = run_command(["winget", "upgrade", *base], None, echo=False, timeout=180)
    upgradable = installed and upgr.ok and package_id.lower() in upgr.output.lower()
    log(f"{package_id}: {'disponible' if exists else 'no encontrado en winget'}, "
        f"{'instalado' if installed else 'no instalado'}"
        f"{', actualización disponible' if upgradable else ''}.")
    return {"id": package_id, "exists": exists, "installed": installed, "upgradable": upgradable}


def winget_search_vendor(vendor: str, log: LogFn) -> list[dict[str, str]]:
    """Busca paquetes del fabricante para que el usuario elija el ID correcto."""
    query = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}.get(vendor, vendor)
    res = run_command(["winget", "search", query, *WINGET_SOURCE, "--accept-source-agreements",
                       "--disable-interactivity"], log, timeout=180)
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
    package_id = validate_winget_id(vendor, package_id)
    status = winget_package_status(package_id, log)
    if not status["exists"]:
        log("El ID configurado no existe en winget. Paquetes del fabricante disponibles:")
        for pkg in winget_search_vendor(vendor, log)[:15]:
            log(f"  {pkg['id']}  ({pkg['name']} {pkg['version']})")
        return False
    verb = "upgrade" if status["installed"] else "install"
    args = ["winget", verb, "--id", package_id, "--exact", "--silent", *WINGET_FLAGS]
    res = run_command(args, log, ok_codes=(0,), timeout=3600)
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


def _verify_signature(path: Path, vendor: str, log: LogFn) -> bool:
    sig = powershell_json(
        f"Get-AuthenticodeSignature -LiteralPath {ps_quote(str(path))} | "
        "Select-Object @{n='Status';e={$_.Status.ToString()}},@{n='Signer';e={$_.SignerCertificate.Subject}} | "
        "ConvertTo-Json", log)
    if not sig or sig[0].get("Status") != "Valid":
        log("La firma digital del instalador no es válida. Instalación cancelada.")
        return False
    signer = str(sig[0].get("Signer") or "")
    expected = VENDOR_SIGNER.get(vendor)
    if expected and f"O={expected}" not in signer and f"CN={expected}" not in signer:
        log(f"El instalador está firmado por «{signer}», no por {expected}. Instalación cancelada.")
        return False
    log(f"Firma válida: {signer}")
    return True


def run_local_installer(installer_path: str, vendor: str, clean: bool, settings: Any, log: LogFn) -> int:
    """Ejecuta un instalador descargado de la web oficial con sus propios parámetros.

    Seguridad: se copia a una carpeta temporal privada y se verifica la firma (válida y del
    fabricante) sobre ESA copia, que es la que se ejecuta. Así nadie puede sustituir el archivo
    entre la comprobación y la ejecución. No se modifica ni desempaqueta el ejecutable.
    """
    require_admin("Ejecutar instalador gráfico")
    path = Path(installer_path)
    if not path.is_file() or path.suffix.lower() != ".exe":
        raise FileNotFoundError("Selecciona el instalador .exe descargado de la web oficial.")
    extra: list[str] = []
    if clean:
        extra = validate_installer_args(settings.get(f"gpu_clean_install_args.{vendor}") or "")
        if not extra:
            log("No hay parámetros de instalación limpia configurados para este fabricante; "
                "se lanza el instalador estándar (elige «Instalación limpia» en su asistente).")
    with tempfile.TemporaryDirectory(prefix="wds_inst_") as tmp:
        copy = Path(tmp) / path.name
        log(f"Copiando {path.name} a una carpeta privada para verificarlo…")
        shutil.copyfile(path, copy)
        check_cancelled()
        if not _verify_signature(copy, vendor, log):
            return -1
        return run_command([str(copy), *extra], log, ok_codes=(0, 1, 3010), timeout=7200).returncode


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


_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_link(path: Path) -> bool:
    """Enlace simbólico o unión (junction) de NTFS. Nunca se recorren ni se borra su destino."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def _walk_files(path: Path):
    """Recorre archivos sin cruzar enlaces ni uniones."""
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for e in entries:
            p = Path(e.path)
            if _is_link(p):
                continue
            if e.is_dir(follow_symlinks=False):
                stack.append(p)
            else:
                yield p


def _dir_size(path: Path) -> int:
    total = 0
    for f in _walk_files(path):
        try:
            total += os.lstat(f).st_size
        except OSError:
            pass
    return total


def _safe_remove(entry: Path) -> int:
    """Borra un archivo o carpeta sin seguir enlaces. Un enlace se elimina como enlace,
    sin tocar su destino. Devuelve los bytes liberados."""
    if _is_link(entry):
        try:
            os.rmdir(entry) if entry.is_dir() else os.unlink(entry)
        except OSError:
            os.unlink(entry)
        return 0
    if entry.is_dir():
        freed = 0
        for child in list(entry.iterdir()):
            freed += _safe_remove(child)
        os.rmdir(entry)
        return freed
    size = os.lstat(entry).st_size
    os.unlink(entry)
    return size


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
        if not d.is_dir() or _is_link(d):
            continue
        for entry in d.iterdir():
            try:
                freed += _safe_remove(entry)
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
    subprocess.Popen([resolve_tool("msconfig"), "-4"])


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
