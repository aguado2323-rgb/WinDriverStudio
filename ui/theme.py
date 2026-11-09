"""Diseño de WinDriverStudio: colores (claro/oscuro), tipografía Figtree, ilustraciones y
componentes básicos reutilizables. Mismos valores que el mockup v4."""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import Callable

import customtkinter as ctk


def asset_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "ui" / "assets"


# (claro, oscuro)
C = {
    "bg": ("#ECEEF1", "#0F1113"),
    "card": ("#FFFFFF", "#17191C"),
    "tile": ("#F3F4F6", "#202328"),
    "sep": ("#E2E5E9", "#2A2E34"),
    "wire": ("#CDD2D8", "#353A41"),
    "ink": ("#15181C", "#ECEEF1"),
    "sub": ("#5B636E", "#98A1AC"),
    "accent": ("#3E6AE1", "#6C8EF5"),
    "accent_hover": ("#3258C2", "#87A2F7"),
    "accent_ink": ("#FFFFFF", "#0B1020"),
    "accent_soft": ("#EAF0FD", "#1D2640"),
    "red": ("#C8281E", "#F2675C"),
    "red_soft": ("#FCEBEA", "#2E1A19"),
    "amber": ("#8A5A00", "#E8B04B"),
    "amber_soft": ("#FDF3DE", "#2C2414"),
    "green": ("#1E7A45", "#5CC48A"),
}

STATUS_COLOR = {"error": "red", "warning": "amber", "info": "sub", "update": "accent", "ok": "green", "ignored": "sub"}
STATUS_SOFT = {"error": "red_soft", "warning": "amber_soft", "update": "accent_soft", "info": "tile", "ok": "tile",
               "ignored": "tile"}

FAMILY = "Segoe UI"
FAMILY_SEMI = "Segoe UI Semibold"
MONO = "Cascadia Mono"


def load_fonts() -> None:
    """Registra Figtree (incluida en la app) solo para este proceso."""
    global FAMILY, FAMILY_SEMI
    folder = asset_dir() / "fonts"
    try:
        ok = all(ctk.FontManager.load_font(str(p)) for p in sorted(folder.glob("Figtree-*.ttf")))
    except Exception:  # noqa: BLE001 - si falla, se usa la fuente del sistema
        ok = False
    if ok:
        FAMILY, FAMILY_SEMI = "Figtree", "Figtree SemiBold"


def is_dark() -> bool:
    return ctk.get_appearance_mode().lower() == "dark"


def pick(token: str) -> str:
    light, dark = C[token]
    return dark if is_dark() else light


def font(size: int, weight: str = "normal") -> ctk.CTkFont:
    """weight: normal | semibold | bold."""
    if weight == "semibold":
        return ctk.CTkFont(FAMILY_SEMI, size)
    return ctk.CTkFont(FAMILY, size, "bold" if weight == "bold" else "normal")


@lru_cache(maxsize=256)
def icon(name: str, size: int) -> ctk.CTkImage:
    from PIL import Image

    folder = asset_dir() / "icons"
    if not (folder / f"{name}_light.png").exists():
        name = "device"
    return ctk.CTkImage(Image.open(folder / f"{name}_light.png"), Image.open(folder / f"{name}_dark.png"),
                        size=(size, size))


@lru_cache(maxsize=256)
def icon_pil(name: str, mode: str, px: int):
    from PIL import Image

    folder = asset_dir() / "icons"
    if not (folder / f"{name}_{mode}.png").exists():
        name = "device"
    return Image.open(folder / f"{name}_{mode}.png").resize((px, px), Image.LANCZOS)


# ---------------------------------------------------------------------------
# Componentes
# ---------------------------------------------------------------------------
def text(master, value: str, size: int = 14, weight: str = "normal", color: str = "ink",
         wrap: int = 0, **kw) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=value, font=font(size, weight), text_color=C[color], anchor="w",
                        justify="left", wraplength=wrap, **kw)


def card(master, color: str = "card", radius: int = 14, border: bool = True, **kw) -> ctk.CTkFrame:
    return ctk.CTkFrame(master, fg_color=C[color], corner_radius=radius, border_width=1 if border else 0,
                        border_color=C["sep"], **kw)


def button(master, label: str, command: Callable, kind: str = "secondary", **kw) -> ctk.CTkButton:
    """kind: primary | secondary | link | danger."""
    base = dict(text=label, command=command, height=40, corner_radius=10, font=font(14, "semibold"))
    if kind == "primary":
        base.update(fg_color=C["accent"], hover_color=C["accent_hover"], text_color=C["accent_ink"])
    elif kind == "link":
        base.update(fg_color="transparent", hover_color=C["tile"], text_color=C["accent"], height=34, width=10)
    elif kind == "danger":
        base.update(fg_color="transparent", hover_color=C["red_soft"], text_color=C["red"], border_width=1,
                    border_color=C["sep"])
    else:
        base.update(fg_color="transparent", hover_color=C["tile"], text_color=C["ink"], border_width=1,
                    border_color=C["sep"])
    base.update(kw)
    return ctk.CTkButton(master, **base)


def checkbox(master, label: str, variable, command: Callable | None = None) -> ctk.CTkCheckBox:
    return ctk.CTkCheckBox(master, text=label, variable=variable, command=command, font=font(14),
                           text_color=C["ink"], fg_color=C["accent"], hover_color=C["accent_hover"],
                           border_color=C["sub"], checkmark_color=C["accent_ink"], corner_radius=6,
                           checkbox_width=22, checkbox_height=22, border_width=2)


def pill(master, label: str, status: str) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=f"  {label}  ", font=font(12, "semibold"), text_color=C[STATUS_COLOR[status]],
                        fg_color=C[STATUS_SOFT[status]], corner_radius=8, height=24)


def section_title(master, title: str, hint: str = "", wrap: int = 560) -> ctk.CTkFrame:
    f = ctk.CTkFrame(master, fg_color="transparent")
    text(f, title, 18, "semibold").pack(anchor="w")
    if hint:
        text(f, hint, 13, color="sub", wrap=wrap).pack(anchor="w", pady=(2, 0))
    return f
