"""Persistencia de preferencias del usuario en archivos JSON dentro de config/.

Gestiona tres archivos:
- user_settings.json     -> preferencias de la interfaz y switches.
- ignore_list.json       -> dispositivos excluidos de las comprobaciones.
- services_snapshot.json -> estado original de servicios pausados por el perfil de juego.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _base_dir() -> Path:
    """Config junto al ejecutable (modo portable) o junto al código fuente.

    Si esa carpeta no admite escritura (p. ej. el .exe está en Program Files o en un USB de
    solo lectura) se usa %LOCALAPPDATA%\\WinDriverStudio para no fallar al arrancar.
    """
    if getattr(sys, "frozen", False):
        portable = Path(sys.executable).resolve().parent / "config"
    else:
        portable = Path(__file__).resolve().parent
    if _writable(portable):
        return portable
    fallback = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "WinDriverStudio" / "config"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


CONFIG_DIR = _base_dir()
LOG_DIR = CONFIG_DIR / "logs"
SETTINGS_FILE = CONFIG_DIR / "user_settings.json"
IGNORE_FILE = CONFIG_DIR / "ignore_list.json"
SNAPSHOT_FILE = CONFIG_DIR / "services_snapshot.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "appearance_mode": "system",          # "light" | "dark" | "system"
    "create_restore_point": True,
    "auto_check_updates": True,
    "gpu_profile": "gaming",               # "gaming" | "studio"
    "gpu_clean_install": False,
    "gpu_clear_shader_cache": False,
    "auto_quiet_mode": True,
    "authenticode_audit": False,
    "pyinstaller": {"onefile": True, "windowed": True, "uac_admin": True},
    "backup_dir": str(Path.home() / "Documents" / "WinDriverStudio" / "Backups"),
    "export_dir": str(Path.home() / "Documents" / "WinDriverStudio" / "Reports"),
    "gpu_winget_ids": {
        "nvidia": "Nvidia.NvidiaApp",
        "amd": "AMD.AdrenalinEdition",
        "intel": "Intel.IntelDriverAndSupportAssistant",
    },
    "gpu_clean_install_args": {
        "nvidia": "-s -clean -noreboot",
        # AMD e Intel no publican un flag de "instalación limpia" estable entre versiones:
        # el usuario puede rellenarlo aquí con el que indique la documentación de su instalador.
        "amd": "",
        "intel": "",
    },
    "performance_services": ["SysMain", "WSearch"],
}


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


MAX_JSON_BYTES = 2_000_000


def _read_json(path: Path, default: Any) -> Any:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            raise ValueError("archivo demasiado grande")
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return copy.deepcopy(default)
    except (json.JSONDecodeError, OSError, ValueError, UnicodeDecodeError):
        # Archivo corrupto: se conserva una copia y se vuelve a los valores por defecto.
        try:
            path.replace(path.with_suffix(path.suffix + ".corrupt"))
        except OSError:
            pass
        return copy.deepcopy(default)


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.stem, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


class SettingsManager:
    """Acceso thread-safe a los tres archivos JSON de configuración."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        stored = _read_json(SETTINGS_FILE, {})
        self._settings: dict[str, Any] = _deep_merge(DEFAULT_SETTINGS, stored if isinstance(stored, dict) else {})
        ignore = _read_json(IGNORE_FILE, [])
        self._ignore: list[str] = [str(x) for x in ignore] if isinstance(ignore, list) else []
        self.save()

    # ---- user_settings.json -------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            node: Any = self._settings
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            parts = key.split(".")
            node = self._settings
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
            self.save()

    def save(self) -> None:
        with self._lock:
            _write_json_atomic(SETTINGS_FILE, self._settings)

    # ---- ignore_list.json ---------------------------------------------------
    def ignore_list(self) -> list[str]:
        with self._lock:
            return list(self._ignore)

    def is_ignored(self, device_id: str) -> bool:
        with self._lock:
            return device_id.upper() in {d.upper() for d in self._ignore}

    def toggle_ignore(self, device_id: str) -> bool:
        """Añade o quita un dispositivo. Devuelve True si queda ignorado."""
        with self._lock:
            upper = {d.upper(): d for d in self._ignore}
            if device_id.upper() in upper:
                self._ignore.remove(upper[device_id.upper()])
                ignored = False
            else:
                self._ignore.append(device_id)
                ignored = True
            _write_json_atomic(IGNORE_FILE, self._ignore)
            return ignored

    # ---- services_snapshot.json --------------------------------------------
    @staticmethod
    def load_services_snapshot() -> dict[str, Any]:
        data = _read_json(SNAPSHOT_FILE, {})
        return data if isinstance(data, dict) else {}

    @staticmethod
    def save_services_snapshot(snapshot: dict[str, Any]) -> None:
        _write_json_atomic(SNAPSHOT_FILE, snapshot)

    @staticmethod
    def clear_services_snapshot() -> None:
        try:
            SNAPSHOT_FILE.unlink()
        except FileNotFoundError:
            pass
