"""Punto de entrada de WinDriverStudio.

Comprueba de forma no intrusiva si el proceso tiene permisos de administrador (solo para
mostrarlo en la interfaz) y arranca la aplicación. Nunca intenta elevar privilegios.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_MUTEX_NAME = "Local\\WinDriverStudio.SingleInstance"


def harden_dll_search() -> None:
    """Quita el directorio actual de la búsqueda de DLL para que una DLL plantada en la
    carpeta desde la que se lanza la app no se cargue en un proceso elevado.

    En el .exe de PyInstaller el propio bootloader ya llama a SetDllDirectory con su carpeta
    interna (lo que también excluye el directorio actual), y sobrescribirla rompería la carga
    de Tk y pywin32, así que solo se aplica al ejecutar desde el código fuente.
    """
    if getattr(sys, "frozen", False):
        return
    import ctypes

    ctypes.windll.kernel32.SetDllDirectoryW("")


def acquire_single_instance():
    """Mutex con nombre: dos instancias podrían lanzar instalaciones a la vez."""
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return handle


def main() -> int:
    if sys.platform != "win32":
        print("WinDriverStudio solo funciona en Windows 10/11.")
        return 1
    harden_dll_search()
    mutex = acquire_single_instance()
    if mutex is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "WinDriverStudio ya está abierto.", "WinDriverStudio", 0x40)
        return 0
    if sys.getwindowsversion().build < 19041:
        print("Se necesita Windows 10 2004 (build 19041) o posterior por pnputil /restart-device.")

    from config.settings_manager import LOG_DIR, SettingsManager
    from core.process import configure_file_log, file_logger, is_admin
    from ui.app import run_app

    configure_file_log(LOG_DIR)
    file_logger.info("Inicio (%s)", "admin" if is_admin() else "lectura")
    try:
        run_app(SettingsManager())
    except Exception:
        file_logger.exception("Error no controlado")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
