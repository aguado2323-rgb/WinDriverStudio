"""Captura la interfaz real en Windows (CI) con datos de demostración.

Imprime cada captura en base64 entre marcadores para poder revisarla desde los registros
de GitHub Actions. No forma parte de los tests unitarios.
"""
from __future__ import annotations

import base64
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import ImageGrab  # noqa: E402

from config.settings_manager import SettingsManager  # noqa: E402
from tests import demo_data  # noqa: E402
from ui import theme  # noqa: E402
from ui.app import WinDriverStudioApp  # noqa: E402


def settle(app, secs=0.6):
    end = time.time() + secs
    while time.time() < end:
        app.update()
        time.sleep(0.03)


def snap(app, name, scroll=None):
    page = app.pages[app.current]
    if scroll is not None:
        page._parent_canvas.yview_moveto(scroll)
    settle(app)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    w, h = app.winfo_width(), app.winfo_height()
    img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80, optimize=True)
    data = base64.b64encode(buf.getvalue()).decode()
    print(f"@@SNAP {name} {len(data)}@@")
    for i in range(0, len(data), 4000):
        print(data[i:i + 4000])
    print("@@END@@", flush=True)


def main():
    theme.load_fonts()
    print("Fuente:", theme.FAMILY, flush=True)
    settings = SettingsManager()
    settings.set("appearance_mode", "light")
    app = WinDriverStudioApp(settings, demo=True)
    app.geometry("1024x720+0+0")
    app.attributes("-topmost", True)
    settle(app, 1.0)
    app.load_snapshot(demo_data.hardware(), demo_data.devices(), demo_data.updates(), demo_data.runtimes())
    settle(app, 1.0)
    snap(app, "equipo_claro", 0.0)
    snap(app, "equipo_claro_abajo", 0.62)
    app.go(f"device:{demo_data.WIFI}")
    snap(app, "controladores_wifi", 0.0)
    snap(app, "controladores_wifi_abajo", 0.5)
    app.show_device(demo_data.GPU)
    snap(app, "controladores_gpu", 0.0)
    for page in ("graficos", "sistema", "reparar"):
        app.show(page)
        snap(app, page, 0.0)
    app.toggle_theme()
    settle(app, 1.0)
    app.show("equipo")
    snap(app, "equipo_oscuro", 0.0)
    app.show("controladores")
    snap(app, "controladores_oscuro", 0.0)
    app.toggle_theme()
    # Pantalla grande (si el runner permite 1920x1080): dos columnas.
    sw = app.winfo_screenwidth()
    print("Pantalla:", sw, "x", app.winfo_screenheight(), flush=True)
    if sw >= 1900:
        app.geometry("1720x1000+0+0")
    else:
        app._force_wide = True
    settle(app, 1.2)
    app._apply_width()
    settle(app, 1.0)
    app.show("equipo")
    snap(app, "ancho_equipo", 0.0)
    snap(app, "ancho_equipo_abajo", 1.0)
    app.show_device(demo_data.WIFI)
    app.show("controladores")
    snap(app, "ancho_controladores", 0.0)
    snap(app, "ancho_controladores_abajo", 0.6)
    for page in ("graficos", "reparar"):
        app.show(page)
        snap(app, f"ancho_{page}", 0.0)
    app.destroy()


if __name__ == "__main__":
    main()
