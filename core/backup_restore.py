"""Puntos de restauración (Checkpoint-Computer) y copia de seguridad de controladores (pnputil)."""
from __future__ import annotations

import datetime as dt
import shutil
import socket
import tempfile
import zipfile
from pathlib import Path

from core.process import LogFn, ps_quote, require_admin, run_command, run_powershell


def create_restore_point(description: str, log: LogFn) -> bool:
    require_admin("Crear punto de restauración")
    log("Creando punto de restauración del sistema…")
    script = (
        "try { Enable-ComputerRestore -Drive ($env:SystemDrive + '\\') -ErrorAction SilentlyContinue; "
        f"Checkpoint-Computer -Description {ps_quote(description[:255])} -RestorePointType MODIFY_SETTINGS "
        "-ErrorAction Stop; 'OK' } catch { 'ERROR: ' + $_.Exception.Message; exit 1 }"
    )
    res = run_powershell(script, log)
    if res.ok:
        log("Punto de restauración creado. (Windows solo permite uno cada 24 h por defecto; "
            "si ya existía uno reciente, se reutiliza).")
    return res.ok


def export_drivers(destination_dir: str, log: LogFn) -> str:
    """Exporta todos los controladores de terceros y los comprime en un .zip."""
    require_admin("Exportar controladores")
    dest = Path(destination_dir)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = f"{socket.gethostname()}_{dt.datetime.now():%Y%m%d_%H%M}"
    with tempfile.TemporaryDirectory(prefix="wds_export_") as tmp:
        res = run_command(["pnputil", "/export-driver", "*", tmp], log, timeout=1800)
        if not res.ok:
            raise RuntimeError("pnputil no pudo exportar los controladores.")
        count = len(list(Path(tmp).rglob("*.inf")))
        log(f"Exportados {count} paquetes. Comprimiendo…")
        archive = shutil.make_archive(str(dest / f"drivers_{stamp}"), "zip", tmp)
    log(f"Copia de seguridad guardada en {archive}")
    return archive


MAX_ZIP_FILES = 20_000
MAX_ZIP_BYTES = 8 * 1024**3


def safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extrae comprobando cada ruta (zip-slip), enlaces y el tamaño total (bomba zip)."""
    root = dest.resolve()
    members = zf.infolist()
    if len(members) > MAX_ZIP_FILES:
        raise ValueError("El zip tiene demasiados archivos para ser una copia de controladores.")
    if sum(m.file_size for m in members) > MAX_ZIP_BYTES:
        raise ValueError("El zip descomprimido ocupa demasiado para ser una copia de controladores.")
    for m in members:
        name = m.filename.replace("\\", "/")
        target = (root / name).resolve()
        if name.startswith("/") or ":" in name or not target.is_relative_to(root):
            raise ValueError(f"Ruta no permitida dentro del zip: {m.filename}")
        if (m.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f"El zip contiene un enlace simbólico: {m.filename}")
    zf.extractall(root)


def restore_drivers(archive_path: str, log: LogFn) -> bool:
    """Descomprime una copia y reinstala los .inf con pnputil."""
    require_admin("Restaurar controladores")
    path = Path(archive_path)
    if not zipfile.is_zipfile(path):
        raise ValueError("El archivo seleccionado no es un .zip válido.")
    with tempfile.TemporaryDirectory(prefix="wds_restore_") as tmp:
        with zipfile.ZipFile(path) as zf:
            safe_extract(zf, Path(tmp))
        log(f"Restaurando desde {path.name}…")
        res = run_command(["pnputil", "/add-driver", str(Path(tmp) / "*.inf"), "/subdirs", "/install"], log,
                          ok_codes=(0, 259, 3010), timeout=3600)
    return res.returncode in (0, 259, 3010)
