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


def main() -> int:
    if sys.platform != "win32":
        print("WinDriverStudio solo funciona en Windows 10/11.")
        return 1
    if sys.getwindowsversion().build < 19041:
        print("Se necesita Windows 10 2004 (build 19041) o posterior por pnputil /restart-device.")
    from config.settings_manager import SettingsManager
    from core.process import is_admin
    from ui.app import run_app

    print(f"WinDriverStudio — {'Modo Administrador' if is_admin() else 'Modo Lectura'}")
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # nitidez en pantallas HiDPI
    except (AttributeError, OSError):
        pass
    run_app(SettingsManager())
    return 0


if __name__ == "__main__":
    sys.exit(main())
