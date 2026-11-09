"""Interfaz de WinDriverStudio (CustomTkinter), según el mockup v4.

Principios:
- Pensada para personas sin conocimientos técnicos: cada problema dice qué pasa, qué
  puedes hacer y, aparte, los datos técnicos para quien los necesite.
- Pestañas arriba, contenido en tarjetas, un único color de acento, Figtree incluida.
- El trabajo pesado va en segundo plano (TaskRunner); la interfaz nunca se bloquea.
"""
from __future__ import annotations

import datetime as dt
import os
import queue
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

import customtkinter as ctk

from config.settings_manager import LOG_DIR, SettingsManager
from core import (advanced_diagnostics as adv, backup_restore as bkp, explain, gpu_assistant as gpu,
                  performance_profile as perf, repair_toolkit as repair, runtimes_dism as rt,
                  scanner_engine as scan)
from core.process import (AdminRequiredError, CancelledError, TaskRunner, cancel_all, is_admin, open_url,
                          reset_cancel, system_dir)
from ui import model
from ui.theme import (C, STATUS_COLOR, button, card, checkbox, font, icon, icon_pil, is_dark, pick, pill,
                      section_title, text)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_MAX_LINES = 4000
EVENTS_PER_TICK = 400
PAD = 28

TABS = [("equipo", "Equipo"), ("controladores", "Controladores"), ("graficos", "Gráficos"),
        ("sistema", "Sistema"), ("copias", "Copias"), ("reparar", "Reparar"),
        ("rendimiento", "Rendimiento"), ("avanzado", "Avanzado"), ("ajustes", "Ajustes")]


def _fit(value: str, fnt: tkfont.Font, max_px: float) -> str:
    """Recorta con «…» para que el texto quepa en ``max_px`` píxeles."""
    if fnt.measure(value) <= max_px:
        return value
    while value and fnt.measure(value + "…") > max_px:
        value = value[:-1]
    return value.rstrip() + "…"


class Selectable(tk.Text):
    """Texto que se puede seleccionar y copiar (Ctrl+C, Ctrl+A, clic derecho) y que ajusta su
    altura a las líneas que ocupa. Se usa para todos los datos de la ficha."""

    def __init__(self, master, value: str, size: int = 14, semibold: bool = True, on_search=None, on_copy=None):
        from ui.theme import FAMILY, FAMILY_SEMI

        scale = ctk.ScalingTracker.get_widget_scaling(master)
        fnt = tkfont.Font(family=FAMILY_SEMI if semibold else FAMILY, size=-int(size * scale))
        super().__init__(master, height=1, wrap="char", bd=0, highlightthickness=0, padx=0, pady=0, font=fnt,
                         relief="flat", cursor="xterm", fg=pick("ink"), bg=pick("tile"), width=10,
                         selectbackground=pick("accent"), selectforeground=pick("accent_ink"),
                         inactiveselectbackground=pick("accent_soft"), exportselection=True)
        self.insert("1.0", value)
        self.configure(state="disabled")
        self.bind("<Configure>", lambda _e: self.after_idle(self._fit))
        self.bind("<Control-a>", self._select_all)
        self.bind("<Control-A>", self._select_all)
        self.bind("<Control-c>", lambda _e: self.event_generate("<<Copy>>"))
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Copiar", command=lambda: (on_copy or (lambda: None))())
        if on_search:
            menu.add_command(label="Buscar en Google", command=on_search)
        self.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

    def _select_all(self, _e=None):
        self.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _fit(self) -> None:
        try:
            breaks = self.count("1.0", "end-1c", "displaylines")
            n = (breaks[0] if isinstance(breaks, tuple) else breaks) or 0
            self.configure(height=int(n) + 1)
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# Tabla para las vistas avanzadas
# ---------------------------------------------------------------------------
class Table(ctk.CTkFrame):
    def __init__(self, master, columns: list[tuple[str, str, int]], height: int = 8, selectmode: str = "extended"):
        super().__init__(master, fg_color=C["card"], border_color=C["sep"], border_width=1, corner_radius=10)
        self.keys = [c[0] for c in columns]
        self.tree = ttk.Treeview(self, columns=self.keys, show="headings", height=height,
                                 selectmode=selectmode, style="WDS.Treeview")
        for key, label, width in columns:
            self.tree.heading(key, text=label, anchor="w")
            self.tree.column(key, width=width, anchor="w", stretch=True)
        bar = ctk.CTkScrollbar(self, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=2)
        bar.grid(row=0, column=1, sticky="ns", pady=4)
        self.grid_columnconfigure(0, weight=1)
        self.rows: dict[str, dict[str, Any]] = {}

    def load(self, rows: list[dict[str, Any]], key: str) -> None:
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for i, row in enumerate(rows):
            iid = str(row.get(key) or i)
            if iid in self.rows:
                iid = f"{iid}#{i}"
            self.rows[iid] = row
            self.tree.insert("", "end", iid=iid, values=["" if row.get(k) is None else row.get(k) for k in self.keys])

    def selected(self) -> list[dict[str, Any]]:
        return [self.rows[i] for i in self.tree.selection() if i in self.rows]


def style_tables() -> None:
    from ui.theme import FAMILY, FAMILY_SEMI

    style = ttk.Style()
    style.theme_use("clam")
    style.configure("WDS.Treeview", background=pick("card"), fieldbackground=pick("card"), foreground=pick("ink"),
                    rowheight=32, borderwidth=0, font=(FAMILY, 10))
    style.configure("WDS.Treeview.Heading", background=pick("card"), foreground=pick("sub"), relief="flat",
                    borderwidth=0, font=(FAMILY_SEMI, 10), padding=(8, 6))
    style.map("WDS.Treeview", background=[("selected", pick("accent_soft"))], foreground=[("selected", pick("ink"))])
    style.map("WDS.Treeview.Heading", background=[("active", pick("tile"))])
    style.layout("WDS.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])


# ---------------------------------------------------------------------------
# Aplicación
# ---------------------------------------------------------------------------
class WinDriverStudioApp(ctk.CTk):
    def __init__(self, settings: SettingsManager, demo: bool = False):
        super().__init__()
        self.settings = settings
        self.demo = demo
        self.runner = TaskRunner(max_workers=3)
        self.admin = True if demo else is_admin()
        self.restore_point_done = False
        # datos
        self.hw: dict[str, Any] = {}
        self.devices: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.runtimes: list[dict[str, Any]] | None = None
        self.views: list[model.DeviceView] = []
        self.inventory_done = False
        self.updates_checked = False
        self.last_check: str = ""
        self.selected_device: str | None = None
        self.gpus: list[dict[str, Any]] = []

        ctk.set_appearance_mode(settings.get("appearance_mode", "system"))
        self.title("WinDriverStudio")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = (min(1720, int(sw * .82)), min(1080, int(sh * .85))) if sw >= 1900 else (min(1320, sw - 60), min(880, sh - 90))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.minsize(960, 620)
        self.wide = False
        self._force_wide: bool | None = None
        self.page_cards: dict[str, list[tuple[Any, int]]] = {}
        self._resize_job = None
        self.bind("<Configure>", self._on_resize, add="+")
        self.configure(fg_color=C["bg"])
        style_tables()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_topbar()
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_rowconfigure(0, weight=1)
        self._build_activity()

        self.pages: dict[str, ctk.CTkFrame] = {}
        self.current = ""
        self.show("equipo")

        self.after(100, self._drain_events)
        self.after(1500, self._tick_metrics)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if not demo:
            self.log(f"WinDriverStudio iniciado en {'Modo Administrador' if self.admin else 'Modo Lectura'}.")
            self.after(300, self.start_check)

    # =======================================================================
    # Estructura
    # =======================================================================
    def _build_topbar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color=C["card"], corner_radius=0, height=60)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_columnconfigure(1, weight=1)
        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(PAD, 24), pady=0, sticky="w")
        mark = ctk.CTkFrame(brand, width=22, height=22, corner_radius=6, fg_color=C["ink"])
        mark.pack(side="left")
        mark.pack_propagate(False)
        ctk.CTkFrame(mark, width=8, height=8, corner_radius=2, fg_color=C["card"]).place(relx=.5, rely=.5, anchor="center")
        text(brand, "WinDriverStudio", 15, "bold").pack(side="left", padx=(10, 0))

        nav = ctk.CTkFrame(bar, fg_color="transparent")
        nav.grid(row=0, column=1, sticky="w")
        self.tabs: dict[str, tuple[ctk.CTkButton, ctk.CTkFrame]] = {}
        for i, (key, label) in enumerate(TABS):
            col = ctk.CTkFrame(nav, fg_color="transparent")
            col.grid(row=0, column=i, padx=(0, 4))
            b = ctk.CTkButton(col, text=label, command=lambda k=key: self.show(k), fg_color="transparent",
                              hover_color=C["tile"], text_color=C["sub"], font=font(14, "semibold"), height=56,
                              width=10, corner_radius=0)
            b.pack(padx=2)
            line = ctk.CTkFrame(col, width=1, height=2, corner_radius=0, fg_color="transparent")
            line.pack(fill="x", padx=10)
            self.tabs[key] = (b, line)

        right = ctk.CTkFrame(bar, fg_color="transparent")
        right.grid(row=0, column=2, padx=PAD, sticky="e")
        mode = "Administrador" if self.admin else "Solo lectura"
        self.mode_label = text(right, mode, 13, color="sub" if self.admin else "amber")
        self.mode_label.pack(side="left", padx=(0, 12))
        self.theme_btn = ctk.CTkButton(right, text="", width=38, height=38, corner_radius=10, command=self.toggle_theme,
                                       fg_color="transparent", hover_color=C["tile"], border_width=1,
                                       border_color=C["sep"])
        self.theme_btn.pack(side="left")
        self._sync_theme_button()
        ctk.CTkFrame(self, height=1, corner_radius=0, fg_color=C["sep"]).grid(row=0, column=0, sticky="sew")
        self._brand_text = brand.winfo_children()[-1]
        bar.bind("<Configure>", self._fit_topbar)

    def _fit_topbar(self, event) -> None:
        """En pantallas estrechas se ocultan el nombre y el modo para que quepan todas las pestañas."""
        narrow = event.width < 1180
        if narrow == getattr(self, "_topbar_narrow", None):
            return
        self._topbar_narrow = narrow
        if narrow:
            self.mode_label.pack_forget()
            self._brand_text.pack_forget()
        else:
            self._brand_text.pack(side="left", padx=(10, 0))
            self.mode_label.pack(side="left", padx=(0, 12), before=self.theme_btn)

    def _build_activity(self) -> None:
        wrap = ctk.CTkFrame(self, fg_color=C["card"], corner_radius=0)
        wrap.grid(row=2, column=0, sticky="ew")
        wrap.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(wrap, height=1, corner_radius=0, fg_color=C["sep"]).grid(row=0, column=0, columnspan=6, sticky="ew")
        text(wrap, "Actividad", 13, color="sub").grid(row=1, column=0, padx=(PAD, 12), pady=10, sticky="w")
        self.status_label = text(wrap, "Preparado.", 13)
        self.status_label.grid(row=1, column=1, sticky="w")
        self.progress = ctk.CTkProgressBar(wrap, mode="indeterminate", width=140, height=4,
                                           progress_color=C["accent"], fg_color=C["tile"])
        self.progress.grid(row=1, column=2, padx=12)
        self.progress.grid_remove()
        self.cancel_btn = button(wrap, "Cancelar", self.cancel_tasks, kind="danger", height=30, width=90)
        self.cancel_btn.grid(row=1, column=3, padx=(0, 8))
        self.cancel_btn.grid_remove()
        self.log_toggle = button(wrap, "Ver detalles técnicos", self.toggle_log, kind="link")
        self.log_toggle.grid(row=1, column=4, padx=(0, PAD - 8))
        self.log_box = ctk.CTkTextbox(wrap, height=170, fg_color=C["tile"], text_color=C["ink"], corner_radius=10,
                                      font=ctk.CTkFont("Cascadia Mono", 12), wrap="none", border_width=0)
        self.log_tools = ctk.CTkFrame(wrap, fg_color="transparent")
        button(self.log_tools, "Copiar", self._copy_log, kind="link").pack(side="left")
        button(self.log_tools, "Abrir carpeta de registros", self._open_logs, kind="link").pack(side="left")
        self.log_visible = False

    # ---- distribución responsiva ------------------------------------------
    WIDE_PX = 1400   # a partir de este ancho (en píxeles lógicos) se usan dos columnas

    def _logical_width(self) -> float:
        try:
            scale = ctk.ScalingTracker.get_window_scaling(self)
        except Exception:  # noqa: BLE001
            scale = 1.0
        return self.winfo_width() / (scale or 1.0)

    def _on_resize(self, event) -> None:
        if event.widget is not self:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(120, self._apply_width)

    def _apply_width(self) -> None:
        wide = self._force_wide if self._force_wide is not None else self._logical_width() >= self.WIDE_PX
        if wide == self.wide:
            return
        self.wide = wide
        for key in self.pages:
            self._layout_page(key)
        if "equipo" in self.pages:
            self._refresh_equipo()
        if "controladores" in self.pages and self.selected_device:
            self.show_device(self.selected_device, switch=False)

    def _place(self, page, widget, span: int = 1) -> None:
        """Registra una tarjeta; _layout_page la coloca en una o dos columnas según el ancho."""
        self.page_cards.setdefault(str(page), []).append((widget, span))

    def _layout_page(self, key: str) -> None:
        page = self.pages.get(key)
        if page is None:
            return
        if key == "equipo":
            self._layout_equipo()
            return
        cards = self.page_cards.get(str(page))
        if not cards:
            return
        cols = 2 if self.wide else 1
        page.grid_columnconfigure(0, weight=1, uniform="p" if cols == 2 else "")
        page.grid_columnconfigure(1, weight=1 if cols == 2 else 0, uniform="p" if cols == 2 else "")
        row, col = 1, 0
        for w, span in cards:
            w.grid_forget()
            if cols == 1 or span == 2:
                if col:
                    row, col = row + 1, 0
                w.grid(row=row, column=0, columnspan=2, sticky="new", pady=(0, 14))
                row += 1
            else:
                w.grid(row=row, column=col, sticky="nsew", pady=(0, 14), padx=(0, 7) if col == 0 else (7, 0))
                col += 1
                if col == 2:
                    row, col = row + 1, 0

    def toggle_log(self) -> None:
        self.log_visible = not self.log_visible
        if self.log_visible:
            self.log_box.grid(row=2, column=0, columnspan=6, sticky="ew", padx=PAD, pady=(0, 4))
            self.log_tools.grid(row=3, column=0, columnspan=6, sticky="w", padx=PAD - 8, pady=(0, 8))
            self.log_toggle.configure(text="Ocultar detalles técnicos")
        else:
            self.log_box.grid_remove()
            self.log_tools.grid_remove()
            self.log_toggle.configure(text="Ver detalles técnicos")

    def show(self, key: str) -> None:
        if key not in self.pages:
            page = ctk.CTkScrollableFrame(self.body, fg_color="transparent")
            page.grid_columnconfigure(0, weight=1)
            self.pages[key] = page
            getattr(self, f"_page_{key}")(page)
            self._layout_page(key)
        for k, page in self.pages.items():
            if k == key:
                page.grid(row=0, column=0, sticky="nsew", padx=PAD - 12, pady=(18, 8))
            else:
                page.grid_forget()
        for k, (b, line) in self.tabs.items():
            on = k == key
            b.configure(text_color=C["ink"] if on else C["sub"])
            line.configure(fg_color=C["ink"] if on else "transparent")
        self.current = key
        if key == "controladores":
            self._render_device_list()

    def _page_header(self, page, title: str, hint: str, row: int = 0) -> ctk.CTkFrame:
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(4, 18))
        head.grid_columnconfigure(0, weight=1)
        text(head, title, 30, "bold").grid(row=0, column=0, sticky="w")
        text(head, hint, 15, color="sub", wrap=900).grid(row=1, column=0, sticky="w", pady=(4, 0))
        return head

    # =======================================================================
    # Utilidades
    # =======================================================================
    def status(self, message: str) -> None:
        self.status_label.configure(text=message)

    def log(self, message: str) -> None:
        self._append_log([message])

    def _append_log(self, lines: list[str]) -> None:
        if not lines:
            return
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log_box.insert("end", "".join(f"{stamp}  {line}\n" for line in lines))
        total = int(self.log_box.index("end-1c").split(".")[0])
        if total > LOG_MAX_LINES:
            self.log_box.delete("1.0", f"{total - LOG_MAX_LINES}.0")
        self.log_box.see("end")

    def _copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log_box.get("1.0", "end"))
        self.status("Registro copiado al portapapeles.")

    def _open_logs(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(LOG_DIR))  # noqa: S606 - carpeta propia de la app

    def notify(self, title: str, message: str, kind: str = "info") -> None:
        if self.settings.get("auto_quiet_mode") and perf.should_stay_quiet():
            self.status(f"{title}: {message}")
            return
        {"info": messagebox.showinfo, "warn": messagebox.showwarning, "error": messagebox.showerror}[kind](
            title, message, parent=self)

    def confirm(self, title: str, message: str) -> bool:
        return messagebox.askyesno(title, message, parent=self, icon="warning")

    def needs_admin(self, action: str) -> bool:
        if self.admin:
            return False
        self.notify("Hace falta abrir la app como administrador",
                    f"Para «{action}» Windows exige permisos de administrador, porque cambia el sistema.\n\n"
                    "Cierra WinDriverStudio, haz clic derecho sobre él y elige «Ejecutar como administrador».", "warn")
        return True

    def run(self, fn: Callable, *args, on_done: Callable | None = None, change: bool = False,
            change_label: str = "", key: str | None = None, busy_text: str = "", **kwargs) -> bool:
        """Lanza una tarea en segundo plano. Las que cambian el sistema van de una en una y,
        si está activado, crean antes un punto de restauración."""
        key = key or ("change" if change else getattr(fn, "__qualname__", "tarea"))
        if change and self.needs_admin(change_label or "esta acción"):
            return False
        if self.runner.is_running(key):
            self.status(f"«{change_label or busy_text or 'Esa tarea'}» ya está en marcha.")
            return False
        if change and self.runner.is_running("change"):
            self.notify("Espera a que termine", "Ya hay un cambio en marcha. Puedes ver cómo va abajo, en "
                        "«Actividad», o cancelarlo.", "warn")
            return False
        if change and self.settings.get("create_restore_point") and not self.restore_point_done:
            def chained(log, _fn=fn, _args=args, _kw=kwargs):
                if not bkp.create_restore_point(f"WinDriverStudio: {change_label}"[:60], log):
                    raise RuntimeError("No se pudo crear el punto de restauración, así que no se ha cambiado nada. "
                                       "Si quieres seguir sin él, desactívalo en «Copias».")
                self.restore_point_done = True
                return _fn(*_args, log=log, **_kw)
            target, call_args, call_kwargs = chained, (), {}
        else:
            target, call_args, call_kwargs = fn, args, kwargs
        if not self.runner.busy():
            reset_cancel()
        if self.runner.submit(key, target, *call_args, on_done=on_done, **call_kwargs) is None:
            return False
        self.progress.grid()
        self.progress.start()
        self.cancel_btn.grid()
        if busy_text or change_label:
            self.status(busy_text or f"{change_label}…")
        return True

    def cancel_tasks(self) -> None:
        if not self.runner.busy():
            return
        if self.confirm("Cancelar", "Se detendrá lo que está en marcha. Si era una instalación, puede que haya "
                                    "que repetirla. ¿Cancelar?"):
            n = cancel_all()
            self.status("Cancelando…")
            self.log(f"Cancelación solicitada ({n} proceso(s) detenidos).")

    def _drain_events(self) -> None:
        pending: list[str] = []
        try:
            for _ in range(EVENTS_PER_TICK):
                ev = self.runner.events.get_nowait()
                if ev[0] == "log":
                    pending.append(ev[1])
                    continue
                self._append_log(pending)
                pending = []
                if ev[0] == "done" and ev[1]:
                    try:
                        ev[1](ev[2])
                    except Exception as exc:  # noqa: BLE001
                        self.log(f"Error al mostrar el resultado: {exc}")
                elif ev[0] == "error":
                    exc = ev[2]
                    if isinstance(exc, CancelledError):
                        self.status("Cancelado.")
                    elif isinstance(exc, AdminRequiredError):
                        self.notify("Hace falta abrir la app como administrador", str(exc), "warn")
                    else:
                        self.log(f"Error: {exc}")
                        self.status("No se pudo completar. Mira los detalles técnicos.")
                        self.notify("No se pudo completar", f"{exc}\n\nEn «Ver detalles técnicos» está toda la "
                                                            "información, por si necesitas pedir ayuda.", "error")
                elif ev[0] == "finished":
                    self._task_finished(ev[1])
                    if not self.runner.busy():
                        self.progress.stop()
                        self.progress.grid_remove()
                        self.cancel_btn.grid_remove()
        except queue.Empty:
            pass
        self._append_log(pending)
        self.after(100, self._drain_events)

    def _task_finished(self, key: str) -> None:
        if key == "change" and hasattr(self, "install_btn"):
            self._refresh_updates_panel()
        elif key == "inventory" and not self.inventory_done and hasattr(self, "eq_title"):
            self.eq_title.configure(text="No se pudo revisar el equipo")
            self.eq_sub.configure(text="Pulsa «Comprobar ahora» para intentarlo otra vez. Si se repite, abre «Ver "
                                       "detalles técnicos» abajo.")
        elif key == "updates" and not self.updates_checked and self.inventory_done:
            self.updates_checked = True
            self.recompute()

    def toggle_theme(self) -> None:
        mode = "light" if is_dark() else "dark"
        self.settings.set("appearance_mode", mode)
        ctk.set_appearance_mode(mode)
        self._sync_theme_button()
        self.after(60, self._restyle)

    def _sync_theme_button(self) -> None:
        """Como en el mockup: luna en tema claro (pasar a oscuro) y sol en tema oscuro."""
        self.theme_btn.configure(image=icon("sun" if is_dark() else "moon", 20))
        tip = "Cambiar a tema claro" if is_dark() else "Cambiar a tema oscuro"
        self.theme_btn.unbind("<Enter>")
        self.theme_btn.bind("<Enter>", lambda _e: self.status(tip))

    def _restyle(self) -> None:
        style_tables()
        if hasattr(self, "canvas"):
            self.canvas.configure(bg=pick("card"))
            self._draw_diagram()
        if "controladores" in self.pages and self.selected_device:
            self.show_device(self.selected_device, switch=False)

    def _bool(self, key: str) -> tk.BooleanVar:
        var = tk.BooleanVar(value=bool(self.settings.get(key)))
        var.trace_add("write", lambda *_: self.settings.set(key, var.get()))
        return var

    def _on_close(self) -> None:
        if self.runner.busy() and not messagebox.askyesno(
                "Hay tareas en marcha", "Si cierras ahora se detendrá lo que está en marcha, y una instalación "
                "podría quedar a medias. ¿Cerrar de todos modos?", parent=self, icon="warning"):
            return
        if self.settings.load_services_snapshot().get("services") and not messagebox.askyesno(
                "Modo juego activo", "Hay servicios de Windows en pausa por el modo juego. Si cierras sin "
                "restaurarlos, seguirán en pausa hasta que reinicies. ¿Salir igualmente?", parent=self):
            return
        self.runner.shutdown()
        self.destroy()

    def _tick_metrics(self) -> None:
        try:
            if self.current == "rendimiento" and hasattr(self, "ram_bar"):
                m = perf.memory_stats()
                self.ram_label.configure(text=f"Usando {m['used_gb']:.1f} de {m['total_gb']:.1f} GB ({m['percent']:.0f} %)")
                self.ram_bar.set(m["percent"] / 100)
        except Exception:  # noqa: BLE001
            pass
        self.after(2000, self._tick_metrics)

    # =======================================================================
    # Datos y comprobación
    # =======================================================================
    def start_check(self) -> None:
        """Al abrir: inventario rápido (solo lectura) y, después, búsqueda de actualizaciones."""
        ignore = self.settings.ignore_list()

        def inventory(log):
            hw = scan.hardware_summary(log)
            devices = scan.list_devices(ignore, log)
            return hw, devices

        self.run(inventory, on_done=self._inventory_done, key="inventory", busy_text="Revisando tus piezas…")

    def _inventory_done(self, result) -> None:
        self.hw, self.devices = result
        self.inventory_done = True
        self.recompute()
        self.status("Piezas revisadas. Buscando actualizaciones en Windows Update (puede tardar unos minutos)…")
        if self.settings.get("auto_check_updates", True):
            self.check_updates()

    def check_updates(self) -> None:
        ignore = self.settings.ignore_list()

        def job(log):
            try:
                ups = scan.search_driver_updates(ignore, log)
            except CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log(f"Windows Update no respondió: {exc}")
                ups = None
            return ups, rt.audit_runtimes(log)

        self.run(job, on_done=self._updates_done, key="updates", busy_text="Buscando actualizaciones…")

    def _updates_done(self, result) -> None:
        ups, runtimes = result
        if ups is None:
            self.status("No se pudo consultar Windows Update. Comprueba tu conexión a Internet y vuelve a intentarlo.")
            ups = []
        else:
            self.status("Revisión terminada.")
        self.updates, self.runtimes = ups, runtimes
        self.updates_checked = True
        self.last_check = dt.datetime.now().strftime("%H:%M")
        self.recompute()

    def recheck(self) -> None:
        if self.runner.is_running("inventory") or self.runner.is_running("updates"):
            self.status("Ya se está revisando.")
            return
        self.inventory_done = self.updates_checked = False
        self.recompute()
        self.start_check()

    def recompute(self) -> None:
        self.views = model.classify(self.devices, self.updates)
        if "equipo" in self.pages:
            self._refresh_equipo()
        if "controladores" in self.pages:
            self._render_device_list()
            if self.selected_device:
                self.show_device(self.selected_device, switch=False)

    def view_by_id(self, device_id: str) -> model.DeviceView | None:
        return next((v for v in self.views if v.id.upper() == (device_id or "").upper()), None)

    def go(self, target: str) -> None:
        kind, _, value = target.partition(":")
        if kind == "device" and value:
            self.show("controladores")
            self.show_device(value)
        elif kind == "group":
            self.show("controladores")
            self.filter.set("Todo")
            self.search_var_set("")
            self.open_groups.add(value)
            self._render_device_list()
        elif kind == "page":
            self.show(value)

    # =======================================================================
    # EQUIPO
    # =======================================================================
    def _page_equipo(self, page) -> None:
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(4, 18))
        head.grid_columnconfigure(0, weight=1)
        self.eq_title = text(head, "", 30, "bold", wrap=540)
        self.eq_title.grid(row=0, column=0, sticky="w")
        self.eq_sub = text(head, "", 15, color="sub", wrap=820)
        self.eq_sub.grid(row=1, column=0, sticky="w", pady=(4, 0))
        side = ctk.CTkFrame(head, fg_color="transparent")
        side.grid(row=0, column=1, rowspan=2, sticky="ne", pady=(6, 0))
        self.eq_when = text(side, "", 13, color="sub")
        self.eq_when.pack(side="left", padx=(0, 10))
        button(side, "Comprobar ahora", self.recheck).pack(side="left")

        head.grid_configure(columnspan=2)
        diagram = card(page)
        self.eq_diagram = diagram
        self.canvas = tk.Canvas(diagram, height=480, bg=pick("card"), highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", padx=16, pady=16)
        self.canvas.bind("<Configure>", lambda _e: self._schedule_draw())
        self._draw_job = None
        self._canvas_imgs: list[Any] = []

        page.grid_columnconfigure(0, weight=3, uniform="eq")
        page.grid_columnconfigure(1, weight=2, uniform="eq")
        left = ctk.CTkFrame(page, fg_color="transparent")
        self.eq_findings = left
        left.grid_columnconfigure(0, weight=1)
        section_title(left, "Qué hemos encontrado",
                      "Cada punto explica qué pasa y qué puedes hacer. Pulsa el botón para ver todos los detalles.",
                      wrap=600).grid(row=0, column=0, sticky="w", pady=(0, 10))
        self.findings_box = ctk.CTkFrame(left, fg_color="transparent")
        self.findings_box.grid(row=1, column=0, sticky="ew")
        self.findings_box.grid_columnconfigure(0, weight=1)

        right = ctk.CTkFrame(page, fg_color="transparent")
        self.eq_updates = right
        right.grid_columnconfigure(0, weight=1)
        section_title(right, "Actualizaciones", "Solo se instala lo que dejes marcado.", wrap=420).grid(
            row=0, column=0, sticky="w", pady=(0, 10))
        self.updates_box = card(right)
        self.updates_box.grid(row=1, column=0, sticky="ew")
        self.updates_box.grid_columnconfigure(0, weight=1)
        rp = card(right)
        rp.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.var_rp = self._bool("create_restore_point")
        checkbox(rp, "Crear un punto de restauración antes", self.var_rp).pack(anchor="w", padx=16, pady=(14, 2))
        text(rp, explain.GLOSSARY["punto_restauracion"], 12, color="sub", wrap=300).pack(anchor="w", padx=(48, 16),
                                                                                       pady=(0, 14))
        self.install_btn = button(right, "Instalar", self.install_selected, kind="primary", height=46)
        self.install_btn.grid(row=3, column=0, sticky="ew", pady=(12, 4))
        self.install_hint = text(right, "", 12, color="sub", wrap=330)
        self.install_hint.grid(row=4, column=0, sticky="w")
        self.update_vars: dict[str, tuple[tk.BooleanVar, str, str]] = {}
        self._layout_equipo()
        self._refresh_equipo()

    def _layout_equipo(self) -> None:
        """Ancho: esquema a la izquierda y actualizaciones a la derecha; hallazgos debajo en dos columnas.
        Estrecho: esquema arriba y debajo hallazgos | actualizaciones."""
        for w in (self.eq_diagram, self.eq_findings, self.eq_updates):
            w.grid_forget()
        self.eq_title.configure(wraplength=1150 if self.wide else 720)
        if self.wide:
            self.eq_diagram.grid(row=1, column=0, sticky="new", padx=(0, 10))
            self.eq_updates.grid(row=1, column=1, sticky="new", padx=(10, 0))
            self.eq_findings.grid(row=2, column=0, columnspan=2, sticky="new", pady=(22, 8))
        else:
            self.eq_diagram.grid(row=1, column=0, columnspan=2, sticky="new")
            self.eq_findings.grid(row=2, column=0, sticky="new", padx=(0, 10), pady=(20, 8))
            self.eq_updates.grid(row=2, column=1, sticky="new", padx=(10, 0), pady=(20, 8))

    def _refresh_equipo(self) -> None:
        scanned = self.inventory_done
        unmatched = [u for u in self.updates if not any(u in v.updates for v in self.views)]
        items = model.findings(self.views, self.runtimes, unmatched) if scanned else []
        title, sub = model.headline(self.views, items, scanned)
        if scanned and not self.updates_checked:
            sub = "Ya hemos revisado tus piezas. Ahora buscamos actualizaciones en Windows Update; puede tardar unos minutos."
        self.eq_title.configure(text=title)
        self.eq_sub.configure(text=sub)
        self.eq_when.configure(text=f"Última revisión: hoy a las {self.last_check}" if self.last_check else "")
        self._render_findings(items, scanned)
        self._refresh_updates_panel()
        self._draw_diagram()

    def _render_findings(self, items: list[model.Finding], scanned: bool) -> None:
        for w in self.findings_box.winfo_children():
            w.destroy()
        if not scanned:
            text(self.findings_box, "Un momento, estamos revisando…", 14, color="sub").grid(row=0, column=0, sticky="w")
            return
        if not items:
            c = card(self.findings_box)
            c.grid(row=0, column=0, sticky="ew")
            text(c, "No hay nada que hacer", 15, "semibold").pack(anchor="w", padx=18, pady=(16, 2))
            text(c, "Todas las piezas funcionan y sus controladores están al día.", 13, color="sub").pack(
                anchor="w", padx=18, pady=(0, 16))
            return
        cols = 2 if self.wide else 1
        self.findings_box.grid_columnconfigure(0, weight=1, uniform="f")
        self.findings_box.grid_columnconfigure(1, weight=1 if cols == 2 else 0, uniform="f" if cols == 2 else "")
        for i, f in enumerate(items[:12]):
            c = card(self.findings_box)
            c.grid(row=i // cols, column=i % cols, sticky="nsew", pady=(0, 10),
                   padx=(0, 0) if cols == 1 else ((0, 6) if i % 2 == 0 else (6, 0)))
            c.grid_columnconfigure(1, weight=1)
            tile = ctk.CTkFrame(c, width=48, height=48, corner_radius=10, fg_color=C["tile"])
            tile.grid(row=0, column=0, rowspan=3, padx=(16, 14), pady=16, sticky="n")
            tile.grid_propagate(False)
            ctk.CTkLabel(tile, text="", image=icon(f.icon, 32)).place(relx=.5, rely=.5, anchor="center")
            label = {"error": "No funciona", "warning": "Atención", "update": "Actualización", "info": "Aviso"}[f.severity]
            pill(c, label, f.severity).grid(row=0, column=1, sticky="w", pady=(16, 4))
            text(c, f.title, 15, "semibold", wrap=480).grid(row=1, column=1, sticky="w", padx=(0, 16))
            text(c, f.text, 13, color="sub", wrap=480).grid(row=2, column=1, sticky="w", padx=(0, 16), pady=(2, 4))
            button(c, f.action, lambda t=f.target: self.go(t), kind="link").grid(row=3, column=1, sticky="w",
                                                                                  pady=(0, 10))
        if len(items) > 12:
            text(self.findings_box, f"Y {len(items) - 12} más en «Controladores».", 13, color="sub").grid(
                row=99, column=0, sticky="w")

    def _refresh_updates_panel(self) -> None:
        box = self.updates_box
        for w in box.winfo_children():
            w.destroy()
        previous = {k: v[0].get() for k, v in self.update_vars.items()}
        self.update_vars = {}
        rows: list[tuple[str, str, str, str, str]] = []   # (clave, icono, título, detalle, tipo)
        for v in self.views:
            for u in v.updates:
                cur = v.raw.get("driver_version") or "?"
                rows.append((f"wu:{u['update_id']}", v.icon, v.name,
                             f"Versión {cur} → nueva del {explain.plain_date(u.get('date', ''))}. Aprobada por Microsoft.",
                             "wu"))
        matched = {u["update_id"] for v in self.views for u in v.updates}
        for u in self.updates:
            if u["update_id"] not in matched:
                rows.append((f"wu:{u['update_id']}", "package", u.get("model") or u.get("title", "Controlador"),
                             f"{u.get('provider', '')}, del {explain.plain_date(u.get('date', ''))}. Aprobado por Microsoft.",
                             "wu"))
        for r in self.runtimes or []:
            if r.get("installed") is False or r.get("upgradable"):
                rows.append((f"rt:{r['id']}", "package", r["name"],
                             "Falta: algunos juegos o programas podrían no abrir." if r.get("installed") is False
                             else "Hay una versión más nueva.", "rt"))
        if not self.updates_checked:
            text(box, "Buscando actualizaciones…", 14, color="sub").grid(row=0, column=0, sticky="w", padx=16, pady=16)
        elif not rows:
            text(box, "Todo está al día.", 14, "semibold").grid(row=0, column=0, sticky="w", padx=16, pady=(16, 2))
            text(box, "No hay controladores ni paquetes nuevos.", 13, color="sub").grid(row=1, column=0, sticky="w",
                                                                                          padx=16, pady=(0, 16))
        for i, (key, ic, title, detail, _kind) in enumerate(rows):
            if i:
                ctk.CTkFrame(box, height=1, fg_color=C["sep"]).grid(row=2 * i - 1, column=0, sticky="ew", padx=(74, 0))
            r = ctk.CTkFrame(box, fg_color="transparent")
            r.grid(row=2 * i, column=0, sticky="ew", padx=12, pady=8)
            r.grid_columnconfigure(1, weight=1)
            tile = ctk.CTkFrame(r, width=44, height=44, corner_radius=10, fg_color=C["tile"])
            tile.grid(row=0, column=0, rowspan=2, padx=(4, 12))
            tile.grid_propagate(False)
            ctk.CTkLabel(tile, text="", image=icon(ic, 30)).place(relx=.5, rely=.5, anchor="center")
            var = tk.BooleanVar(value=previous.get(key, True))
            var.trace_add("write", lambda *_: self._update_install_label())
            self.update_vars[key] = (var, title, key)
            text(r, title, 14, "semibold", wrap=420 if self.wide else 220).grid(row=0, column=1, sticky="w")
            text(r, detail, 12, color="sub", wrap=420 if self.wide else 220).grid(row=1, column=1, sticky="w")
            ctk.CTkCheckBox(r, text="", variable=var, width=24, fg_color=C["accent"], hover_color=C["accent_hover"],
                            border_color=C["sub"], checkmark_color=C["accent_ink"], corner_radius=6,
                            checkbox_width=22, checkbox_height=22).grid(row=0, column=2, rowspan=2, padx=(8, 0))
        self._update_install_label()

    def _update_install_label(self) -> None:
        n = sum(1 for v, _t, _k in self.update_vars.values() if v.get())
        busy = self.runner.is_running("change")
        if busy:
            self.install_btn.configure(text="Instalando…", state="disabled")
        elif n == 0:
            self.install_btn.configure(text="Nada marcado para instalar", state="disabled")
        else:
            self.install_btn.configure(text=f"Instalar {n} {'actualización' if n == 1 else 'actualizaciones'}",
                                       state="normal")
        self.install_hint.configure(text="Puede tardar varios minutos y quizá haya que reiniciar. Puedes seguir "
                                         "usando el ordenador mientras tanto." if n else "")

    def install_selected(self) -> None:
        chosen = [k for k, (v, _t, _k) in self.update_vars.items() if v.get()]
        wu = [k[3:] for k in chosen if k.startswith("wu:")]
        rts = [k[3:] for k in chosen if k.startswith("rt:")]
        names = [t for k, (v, t, _k) in self.update_vars.items() if v.get()]
        if not chosen or not self.confirm("Instalar actualizaciones", "Se instalará:\n\n• " + "\n• ".join(names) +
                                          "\n\n¿Continuar?"):
            return

        def job(log):
            out = {}
            if wu:
                out["drivers"] = scan.install_driver_updates(wu, log)
            if rts:
                out["runtimes"] = rt.install_runtimes(rts, log)
            return out

        def done(out):
            reboot = out.get("drivers", {}).get("reboot_required")
            self.notify("Instalación terminada", "Todo instalado." + (
                "\n\nReinicia el ordenador para terminar de aplicar los cambios." if reboot else ""))
            self.recheck()

        if self.run(job, on_done=done, change=True, change_label="Instalando actualizaciones"):
            self._update_install_label()

    # ---- esquema --------------------------------------------------------
    def _schedule_draw(self) -> None:
        if self._draw_job:
            self.after_cancel(self._draw_job)
        self._draw_job = self.after(80, self._draw_diagram)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _draw_diagram(self) -> None:
        if not hasattr(self, "canvas"):
            return
        from PIL import ImageTk
        from ui.theme import FAMILY, FAMILY_SEMI

        cv = self.canvas
        cv.delete("all")
        self._canvas_imgs.clear()
        width = max(cv.winfo_width(), 400)
        if not self.inventory_done:
            cv.configure(height=120)
            cv.create_text(width / 2, 60, text="Dibujando el esquema de tu equipo…", fill=pick("sub"),
                           font=(FAMILY, -15))
            return
        nodes = model.overview(self.hw, self.views)
        left: list[model.Node] = list(nodes["left"])
        right: list[model.Node] = list(nodes["right"])
        # Distribución en unidades de diseño (940 de ancho).
        LH, GAP = 76, 22
        ys_left = [i * (LH + GAP) for i in range(len(left))]
        board_y = (len(left)) * (LH + GAP)
        board_cy = board_y + 45
        right_h = len(right) * LH + (len(right) - 1) * 16
        right_top = max(0, board_cy - right_h / 2)
        ys_right = [right_top + i * (LH + 16) for i in range(len(right))]
        col_h = max(board_y + 90, right_top + right_h)
        cpu_y = max(0, col_h / 2 - 110)
        design_h = max(col_h, cpu_y + 236) + 4
        k = min(1.15, width / 1000)
        ox = max(0, (width - 1000 * k) / 2)
        cv.configure(height=int(design_h * k) + 4)
        mode = "dark" if is_dark() else "light"

        def X(u):
            return ox + u * k

        def Y(u):
            return 2 + u * k

        def line(x1, y1, x2, y2):
            cv.create_line(X(x1), Y(y1), X(x2), Y(y2), fill=pick("wire"), width=max(1, 1.5 * k))

        def tile(n: model.Node, x, y, w, h, icon_px=40, big=False):
            tag = f"n{id(n)}"
            outline = pick("red") if n.status == "error" else (pick("amber") if n.status == "warning" else "")
            self._round_rect(X(x), Y(y), X(x + w), Y(y + h), 14 * k, fill=pick("tile"),
                             outline=outline, width=2 if outline else 0, tags=(tag,))
            img = ImageTk.PhotoImage(icon_pil(n.icon, mode, max(16, int(icon_px * k))))
            self._canvas_imgs.append(img)
            if big:
                cv.create_image(X(x + 18), Y(y + 18), image=img, anchor="nw", tags=(tag,))
                tx, ty = x + 18, y + h - 52
            else:
                cv.create_image(X(x + 14), Y(y + h / 2), image=img, anchor="w", tags=(tag,))
                tx, ty = x + 14 + icon_px + 12, y + h / 2 - 19
            room = (x + w - 12 - tx) * k
            f1 = tkfont.Font(family=FAMILY_SEMI, size=-max(10, int((17 if big else 14) * k)))
            f2 = tkfont.Font(family=FAMILY_SEMI if n.status != "ok" else FAMILY, size=-max(9, int(13 * k)))
            cv.create_text(X(tx), Y(ty), text=_fit(n.title, f1, room), anchor="nw", fill=pick("ink"), font=f1,
                           tags=(tag,))
            color = pick(STATUS_COLOR.get(n.status, "sub")) if n.status != "ok" else pick("sub")
            cv.create_text(X(tx), Y(ty + (24 if big else 21)), text=_fit(n.subtitle, f2, room), anchor="nw",
                           fill=color, font=f2, tags=(tag,))
            if n.target:
                cv.tag_bind(tag, "<Button-1>", lambda _e, t=n.target: self.go(t))
                cv.tag_bind(tag, "<Enter>", lambda _e: cv.configure(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda _e: cv.configure(cursor=""))

        # CPU y memoria
        tile(nodes["cpu"], 0, cpu_y, 210, 140, 52, big=True)
        line(105, cpu_y + 140, 105, cpu_y + 160)
        tile(nodes["ram"], 0, cpu_y + 160, 210, 76, 40)
        # tronco izquierdo
        trunk_x = 260
        all_left_cy = [y + LH / 2 for y in ys_left] + [board_cy]
        line(210, cpu_y + 70, trunk_x, cpu_y + 70)
        line(trunk_x, min(all_left_cy + [cpu_y + 70]), trunk_x, max(all_left_cy + [cpu_y + 70]))
        for n, y in zip(left, ys_left):
            line(trunk_x, y + LH / 2, 310, y + LH / 2)
            tile(n, 310, y, 300, LH, 42)
        line(trunk_x, board_cy, 310, board_cy)
        tile(nodes["board"], 310, board_y, 300, 90, 46)
        # tronco derecho
        if right:
            t2 = 660
            line(610, board_cy, t2, board_cy)
            cys = [y + LH / 2 for y in ys_right]
            line(t2, min(cys + [board_cy]), t2, max(cys + [board_cy]))
            for n, y in zip(right, ys_right):
                line(t2, y + LH / 2, 710, y + LH / 2)
                tile(n, 710, y, 290, LH, 40)

    # =======================================================================
    # CONTROLADORES
    # =======================================================================
    def _page_controladores(self, page) -> None:
        self._page_header(page, "Controladores", explain.GLOSSARY["controlador"])
        bar = ctk.CTkFrame(page, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self.filter = ctk.CTkSegmentedButton(
            bar, values=["Todo", "Con problemas", "Con actualización", "Excluidos"], command=lambda _v: self._render_device_list(),
            font=font(13, "semibold"), selected_color=C["accent_soft"], selected_hover_color=C["accent_soft"],
            unselected_color=C["card"], unselected_hover_color=C["tile"], text_color=C["ink"],
            text_color_disabled=C["sub"], fg_color=C["card"], height=36)
        self.filter.set("Todo")
        self.filter.pack(side="left")
        self.search = ctk.CTkEntry(bar, placeholder_text="Buscar por nombre", width=260, height=38, corner_radius=10,
                                   border_color=C["sep"], fg_color=C["card"], font=font(14))
        self.search.pack(side="left", padx=12)
        self.search.bind("<KeyRelease>", lambda _e: self._schedule_list())
        button(bar, "Exportar informe", self.export_inventory).pack(side="right")
        button(bar, "Volver a revisar", self.recheck).pack(side="right", padx=8)

        split = ctk.CTkFrame(page, fg_color="transparent")
        split.grid(row=2, column=0, sticky="nsew")
        split.grid_columnconfigure(0, weight=5, uniform="s")
        split.grid_columnconfigure(1, weight=6, uniform="s")
        self.list_box = ctk.CTkFrame(split, fg_color="transparent")
        self.list_box.grid(row=0, column=0, sticky="new", padx=(0, 10))
        self.list_box.grid_columnconfigure(0, weight=1)
        self.detail = card(split)
        self.detail.grid(row=0, column=1, sticky="new", padx=(10, 0))
        self.detail.grid_columnconfigure(0, weight=1)
        self.open_groups: set[str] = set()
        self._list_job = None
        self._detail_empty()

    def search_var_set(self, value: str) -> None:
        if hasattr(self, "search"):
            self.search.delete(0, "end")
            if value:
                self.search.insert(0, value)

    def _schedule_list(self) -> None:
        if self._list_job:
            self.after_cancel(self._list_job)
        self._list_job = self.after(200, self._render_device_list)

    def _render_device_list(self) -> None:
        if "controladores" not in self.pages:
            return
        for w in self.list_box.winfo_children():
            w.destroy()
        if not self.inventory_done:
            text(self.list_box, "Revisando tus piezas…", 14, color="sub").grid(row=0, column=0, sticky="w")
            return
        mode = self.filter.get()
        q = self.search.get().strip().lower()
        wanted = {"Con problemas": {"error", "warning", "info"}, "Con actualización": {"update"},
                  "Excluidos": {"ignored"}}.get(mode)
        views = [v for v in self.views if (not wanted or v.status in wanted)
                 and (not q or q in v.name.lower() or q in v.category.lower())]
        if not views:
            text(self.list_box, "No hay nada que mostrar con este filtro.", 14, color="sub").grid(row=0, column=0, sticky="w")
            return
        row = 0
        for name, ic, items in model.groups(views):
            worst = items[0].status
            expanded = name in self.open_groups or bool(q) or bool(wanted) or worst not in ("ok", "ignored")
            box = card(self.list_box)
            box.grid(row=row, column=0, sticky="ew", pady=(0, 10))
            box.grid_columnconfigure(0, weight=1)
            row += 1
            head = ctk.CTkButton(box, text=f"{name}   ·   {len(items)}", image=icon(ic, 26), compound="left",
                                 anchor="w", fg_color="transparent", hover_color=C["tile"], text_color=C["ink"],
                                 font=font(15, "semibold"), height=44, corner_radius=12,
                                 command=lambda n=name: self._toggle_group(n))
            head.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
            problems = sum(1 for v in items if v.status in ("error", "warning"))
            ups = sum(1 for v in items if v.status == "update")
            summary = ("No funciona bien" if problems else "Actualización" if ups else
                       "Funciona bien" if worst == "ok" else "")
            if summary:
                pill(box, summary, "error" if problems else "update" if ups else "ok").grid(row=0, column=1, padx=14)
            if not expanded:
                continue
            for j, v in enumerate(items[:150]):
                selected = v.id == self.selected_device
                r = ctk.CTkFrame(box, fg_color=C["accent_soft"] if selected else "transparent", corner_radius=10)
                r.grid(row=j + 1, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 4 if j == len(items) - 1 else 0))
                r.grid_columnconfigure(0, weight=1)
                b = ctk.CTkButton(r, text=v.name if len(v.name) <= 38 else v.name[:37] + "…", anchor="w",
                                  fg_color="transparent", hover_color=C["tile"],
                                  text_color=C["sub"] if v.status == "ignored" else C["ink"], font=font(14),
                                  height=34, corner_radius=8, command=lambda i=v.id: self.show_device(i))
                b.grid(row=0, column=0, sticky="ew")
                ctk.CTkLabel(r, text=model.SHORT_STATUS[v.status], font=font(12, "semibold"),
                             text_color=C[STATUS_COLOR[v.status]] if v.status != "ok" else C["sub"]).grid(
                    row=0, column=1, padx=(8, 12))
            if len(items) > 150:
                text(box, f"Y {len(items) - 150} más. Usa la búsqueda.", 12, color="sub").grid(
                    row=200, column=0, sticky="w", padx=16, pady=(0, 10))

    def _toggle_group(self, name: str) -> None:
        if name in self.open_groups:
            self.open_groups.discard(name)
        else:
            self.open_groups.add(name)
        self._render_device_list()

    def _detail_empty(self) -> None:
        for w in self.detail.winfo_children():
            w.destroy()
        text(self.detail, "Elige una pieza de la lista", 18, "semibold").grid(row=0, column=0, sticky="w", padx=24,
                                                                              pady=(24, 4))
        text(self.detail, "Verás si funciona bien, qué le pasa si tiene un problema, cómo arreglarlo y todos "
                          "sus datos técnicos.", 14, color="sub", wrap=430).grid(row=1, column=0, sticky="w", padx=24,
                                                                                 pady=(0, 24))

    def show_device(self, device_id: str, switch: bool = True) -> None:
        v = self.view_by_id(device_id)
        if not v:
            return
        prev = self.selected_device
        self.selected_device = v.id
        if switch:
            self.open_groups.add(v.category)
            if prev != v.id:
                self._render_device_list()
        d = self.detail
        for w in d.winfo_children():
            w.destroy()
        top = ctk.CTkFrame(d, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=24, pady=(24, 12))
        top.grid_columnconfigure(1, weight=1)
        tile = ctk.CTkFrame(top, width=92, height=92, corner_radius=20, fg_color=C["tile"])
        tile.grid(row=0, column=0, rowspan=3, padx=(0, 18))
        tile.grid_propagate(False)
        ctk.CTkLabel(tile, text="", image=icon(v.icon, 64)).place(relx=.5, rely=.5, anchor="center")
        text(top, v.category, 13, color="sub").grid(row=0, column=1, sticky="w")
        text(top, v.name, 22, "bold", wrap=360).grid(row=1, column=1, sticky="w")
        pill(top, v.status_text, v.status).grid(row=2, column=1, sticky="w", pady=(6, 0))
        ctk.CTkButton(top, text="Buscar este dispositivo en Google", image=icon("google-accent", 16), compound="left",
                      anchor="w", fg_color="transparent", hover_color=C["tile"], text_color=C["accent"],
                      font=font(13, "semibold"), height=30, width=10,
                      command=lambda: self.search_google(model.search_query(v))).grid(row=3, column=1, sticky="w",
                                                                                        pady=(6, 0))
        r = 1
        # Qué pasa y qué hacer
        if v.problem and v.status != "ignored":
            box = card(d, "red_soft" if v.status == "error" else "amber_soft" if v.status == "warning" else "tile",
                       border=False)
            box.grid(row=r, column=0, sticky="ew", padx=24, pady=(4, 12))
            r += 1
            text(box, "Qué pasa", 13, "semibold", color=STATUS_COLOR[v.status]).pack(anchor="w", padx=18, pady=(16, 2))
            text(box, v.problem.meaning, 14, wrap=430).pack(anchor="w", padx=18)
            text(box, "Qué puedes hacer", 13, "semibold", color=STATUS_COLOR[v.status]).pack(anchor="w", padx=18,
                                                                                              pady=(14, 4))
            for i, step in enumerate(v.problem.steps, 1):
                text(box, f"{i}.  {step}", 14, wrap=420).pack(anchor="w", padx=18, pady=1)
            acts = ctk.CTkFrame(box, fg_color="transparent")
            acts.pack(anchor="w", padx=14, pady=(12, 16))
            labels = {"restart": ("Reiniciar dispositivo", lambda: self.device_restart(v)),
                      "update": ("Buscar controlador nuevo", self.check_updates),
                      "remove": ("Quitar dispositivo", lambda: self.device_remove(v)),
                      "scan": ("Buscar cambios de hardware", self.hardware_rescan)}
            for j, a in enumerate(v.problem.actions):
                lab, cmd = labels[a]
                button(acts, lab, cmd, kind="primary" if j == 0 else "secondary").pack(side="left", padx=4)
        if v.updates:
            box = card(d, "accent_soft", border=False)
            box.grid(row=r, column=0, sticky="ew", padx=24, pady=(4, 12))
            r += 1
            text(box, "Hay una versión nueva", 13, "semibold", color="accent").pack(anchor="w", padx=18, pady=(16, 2))
            text(box, explain.STATUS["update"][1], 14, wrap=430).pack(anchor="w", padx=18)
            for u in v.updates:
                text(box, u.get("title", ""), 14, "semibold", wrap=430).pack(anchor="w", padx=18, pady=(10, 0))
                text(box, f"Publicada el {explain.plain_date(u.get('date', ''))} por {u.get('provider') or 'el fabricante'}. "
                          f"Descarga de {u.get('size_mb', '?')} MB. Aprobada por Microsoft.", 13, color="sub",
                     wrap=430).pack(anchor="w", padx=18)
            button(box, "Instalar esta actualización", lambda: self.device_install_update(v), kind="primary").pack(
                anchor="w", padx=18, pady=(12, 16))
        if v.status == "ok":
            box = card(d, "tile", border=False)
            box.grid(row=r, column=0, sticky="ew", padx=24, pady=(4, 12))
            r += 1
            text(box, "Funciona bien", 13, "semibold", color="green").pack(anchor="w", padx=18, pady=(16, 2))
            text(box, explain.STATUS["ok"][1] + " No hace falta tocar nada.", 14, wrap=430).pack(anchor="w", padx=18,
                                                                                              pady=(0, 16))
        if v.status == "ignored":
            box = card(d, "tile", border=False)
            box.grid(row=r, column=0, sticky="ew", padx=24, pady=(4, 12))
            r += 1
            text(box, explain.STATUS["ignored"][1], 14, wrap=430).pack(anchor="w", padx=18, pady=16)
        # Datos técnicos
        text(d, "Datos de la pieza", 16, "semibold").grid(row=r, column=0, sticky="w", padx=24, pady=(8, 6))
        r += 1
        facts = card(d, "tile", border=False)
        facts.grid(row=r, column=0, sticky="ew", padx=24)
        r += 1
        rows = model.device_facts(v)
        cols = 2 if self.wide else 1
        facts.grid_columnconfigure(0, weight=1, uniform="fa")
        facts.grid_columnconfigure(1, weight=1 if cols == 2 else 0, uniform="fa" if cols == 2 else "")
        for i, (k, val, hint) in enumerate(rows):
            cell = ctk.CTkFrame(facts, fg_color="transparent")
            cell.grid(row=i // cols, column=i % cols, sticky="new", padx=16, pady=(12, 8))
            cell.grid_columnconfigure(0, weight=1)
            head = ctk.CTkFrame(cell, fg_color="transparent")
            head.grid(row=0, column=0, sticky="ew")
            text(head, k, 12, color="sub").pack(side="left")
            searchable = k in model.SEARCHABLE and val not in ("—", "Desconocido", "Sin controlador")
            on_search = (lambda q=model.search_query(v, k, val): self.search_google(q)) if searchable else None
            on_copy = lambda value=val, label=k: self._copy(value, f"{label} copiado.")
            if searchable:
                ctk.CTkButton(head, text="", image=icon("google-accent", 18), width=30, height=28, corner_radius=6,
                              fg_color="transparent", hover_color=C["sep"], command=on_search).pack(side="right")
            ctk.CTkButton(head, text="", image=icon("copy-accent", 18), width=30, height=28, corner_radius=6,
                          fg_color="transparent", hover_color=C["sep"], command=on_copy).pack(side="right")
            Selectable(cell, val, 14, True, on_search=on_search, on_copy=on_copy).grid(row=1, column=0, sticky="ew",
                                                                                     pady=(2, 0))
            if hint:
                text(cell, hint, 12, color="sub", wrap=380).grid(row=2, column=0, sticky="w", pady=(3, 0))
        text(facts, "Puedes seleccionar cualquier dato y copiarlo, o pulsar la lupa para buscarlo en Google.",
             12, color="sub", wrap=520).grid(row=99, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 14))
        acts = ctk.CTkFrame(d, fg_color="transparent")
        acts.grid(row=r, column=0, sticky="w", padx=20, pady=(12, 4))
        button(acts, "Copiar datos para pedir ayuda", lambda: self._copy(model.technical_text(v))).pack(side="left", padx=4)
        button(acts, "Buscar en Google", lambda: self.search_google(model.search_query(v)),
               image=icon("google", 16), compound="left").pack(side="left", padx=4)
        button(acts, "Volver a revisarla" if v.status == "ignored" else "No revisar esta pieza",
               lambda: self.toggle_ignore(v)).pack(side="left", padx=4)
        button(d, "Abrir en el Administrador de dispositivos de Windows", self._open_devmgmt, kind="link").grid(
            row=r + 1, column=0, sticky="w", padx=20, pady=(0, 18))

    def _copy(self, value: str, message: str = "Copiado. Puedes pegarlo en un correo o en un foro para pedir ayuda.") -> None:
        self.clipboard_clear()
        self.clipboard_append(value)
        self.status(message)

    def search_google(self, query: str) -> None:
        try:
            open_url(model.google_url(query))
            self.status(f"Buscando en Google: {query}")
        except (OSError, ValueError) as exc:
            self.status(f"No se pudo abrir el navegador: {exc}")

    def _open_devmgmt(self) -> None:
        os.startfile(str(system_dir() / "devmgmt.msc"))  # noqa: S606 - herramienta de Windows por ruta absoluta

    def toggle_ignore(self, v: model.DeviceView) -> None:
        ignored = self.settings.toggle_ignore(v.id)
        for d in self.devices:
            if d["device_id"] == v.id:
                d["ignored"] = ignored
        self.status(f"«{v.name}» {'ya no se revisará' if ignored else 'se vuelve a revisar'}.")
        self.recompute()

    def device_restart(self, v: model.DeviceView) -> None:
        if self.confirm("Reiniciar dispositivo", f"Se apagará y encenderá «{v.name}». Si es la pantalla o la red, "
                                                 "puede cortarse unos segundos. ¿Continuar?"):
            self.run(repair.restart_device, v.id, change=True, change_label=f"Reiniciando {v.name}",
                     on_done=lambda _r: self.recheck())

    def device_remove(self, v: model.DeviceView) -> None:
        if self.confirm("Quitar dispositivo", f"Windows olvidará «{v.name}». Si lo vuelves a conectar, lo "
                                              "reconocerá de nuevo. ¿Continuar?"):
            self.run(repair.remove_devices, [v.id], change=True, change_label=f"Quitando {v.name}",
                     on_done=lambda _r: self.recheck())

    def hardware_rescan(self) -> None:
        self.run(repair.scan_hardware_changes, change=True, change_label="Buscando cambios de hardware",
                 on_done=lambda _r: self.recheck())

    def device_install_update(self, v: model.DeviceView) -> None:
        ids = [u["update_id"] for u in v.updates]
        if not self.confirm("Instalar actualización", f"Se instalará el controlador nuevo de «{v.name}». Puede que "
                                                      "la pantalla parpadee o haya que reiniciar. ¿Continuar?"):
            return

        def done(res):
            self.notify("Actualización instalada", "Listo." + (" Reinicia el ordenador para terminar."
                                                                if res.get("reboot_required") else ""))
            self.recheck()

        self.run(scan.install_driver_updates, ids, change=True, change_label=f"Actualizando {v.name}", on_done=done)

    def export_inventory(self) -> None:
        if not self.devices:
            return
        initial = Path(self.settings.get("export_dir"))
        initial.mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialdir=str(initial),
                                            filetypes=[("Informe", "*.json")], title="Guardar informe del equipo")
        if path:
            self.run(scan.export_inventory, self.devices, path, on_done=lambda p: self.status(f"Informe guardado en {p}"))

    # =======================================================================
    # GRÁFICOS
    # =======================================================================
    def _page_graficos(self, page) -> None:
        self._page_header(page, "Gráficos", "La tarjeta gráfica es la pieza que dibuja la imagen. Su controlador "
                                            "influye mucho en juegos y vídeo, por eso tiene su propia sección.")
        c = card(page)
        self._place(page, c)
        c.grid_columnconfigure(0, weight=1)
        self.gpu_box = ctk.CTkFrame(c, fg_color="transparent")
        self.gpu_box.grid(row=0, column=0, sticky="ew", padx=20, pady=16)
        text(self.gpu_box, "Buscando tu tarjeta gráfica…", 14, color="sub").pack(anchor="w")
        if self.demo:
            self._gpus_done([{"name": g["name"], "vendor": "nvidia" if "nvidia" in g["maker"].lower() else "amd"
                              if "amd" in g["maker"].lower() or "advanced" in g["maker"].lower() else "intel",
                              "driver_version": "32.0.15.7652"} for g in self.hw.get("gpus", [])])
        else:
            self.run(gpu.detect_gpus, on_done=self._gpus_done, key="gpus")

        c2 = card(page)
        self._place(page, c2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Actualizar el controlador gráfico",
                      "Se instala la aplicación oficial del fabricante (NVIDIA, AMD o Intel), que mantiene el "
                      "controlador al día.").pack(anchor="w")
        prof = ctk.CTkFrame(inner, fg_color="transparent")
        prof.pack(anchor="w", pady=(14, 6))
        text(prof, "Uso principal", 13, color="sub").pack(side="left", padx=(0, 10))
        self.gpu_profile = ctk.CTkSegmentedButton(
            prof, values=["Jugar", "Crear contenido"], font=font(13, "semibold"), height=34,
            command=lambda v: self.settings.set("gpu_profile", "gaming" if v == "Jugar" else "studio"),
            selected_color=C["accent_soft"], selected_hover_color=C["accent_soft"], unselected_color=C["tile"],
            fg_color=C["tile"], unselected_hover_color=C["sep"], text_color=C["ink"])
        self.gpu_profile.set("Crear contenido" if self.settings.get("gpu_profile") == "studio" else "Jugar")
        self.gpu_profile.pack(side="left")
        text(inner, "«Jugar» elige los controladores Game Ready, pensados para juegos nuevos. «Crear contenido» elige "
                    "los Studio, más estables para edición de vídeo y diseño.", 12, color="sub", wrap=560).pack(anchor="w")
        self.var_clean = self._bool("gpu_clean_install")
        checkbox(inner, "Instalación limpia", self.var_clean).pack(anchor="w", pady=(14, 0))
        text(inner, "Borra los ajustes del controlador anterior. Útil si tienes fallos raros; perderás ajustes como "
                    "perfiles de color.", 12, color="sub", wrap=540).pack(anchor="w", padx=(32, 0))
        self.var_shader = self._bool("gpu_clear_shader_cache")
        checkbox(inner, "Vaciar la caché de sombreadores al terminar", self.var_shader).pack(anchor="w", pady=(10, 0))
        text(inner, "Los juegos guardan ahí datos ya preparados. Tras cambiar de controlador conviene borrarlos; "
                    "los juegos los vuelven a crear solos.", 12, color="sub", wrap=540).pack(anchor="w", padx=(32, 0))
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(16, 0))
        button(acts, "Actualizar automáticamente", self.gpu_winget, kind="primary").pack(side="left")
        button(acts, "Abrir la web oficial", self.gpu_open_page).pack(side="left", padx=8)
        button(acts, "Ya lo descargué: elegir instalador…", self.gpu_local_installer).pack(side="left")

        c3 = card(page)
        self._place(page, c3)
        inner = ctk.CTkFrame(c3, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Caché de sombreadores",
                      "Si un juego va a tirones o se ven fallos gráficos después de actualizar, vaciarla suele "
                      "ayudar. Cierra los juegos antes.").pack(anchor="w")
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Ver cuánto ocupa", lambda: self.run(gpu.shader_cache_summary, on_done=self._shader_summary)).pack(side="left")
        button(acts, "Vaciar ahora", self.clear_shaders).pack(side="left", padx=8)

        c4 = card(page)
        self._place(page, c4)
        inner = ctk.CTkFrame(c4, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Si la gráfica da problemas graves",
                      "Para quitar del todo un controlador que da pantallazos, lo más seguro es hacerlo desde el "
                      "Modo seguro de Windows. Estas opciones te llevan allí.").pack(anchor="w")
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Reiniciar en opciones de inicio", self.advanced_startup).pack(side="left")
        button(acts, "Abrir configuración de arranque", lambda: self.run(gpu.open_msconfig)).pack(side="left", padx=8)
        section_title(inner, "Controladores antiguos guardados",
                      "Windows guarda copias de versiones viejas. Solo se borran las que tienen otra más nueva y "
                      "no se están usando.").pack(anchor="w", pady=(18, 0))
        button(inner, "Buscar versiones antiguas", self.scan_store).pack(anchor="w", pady=(10, 8))
        self.store_table = Table(inner, [("Driver", "Archivo", 90), ("OriginalName", "Controlador", 180),
                                         ("ProviderName", "Fabricante", 160), ("ClassName", "Tipo", 100),
                                         ("Version", "Versión", 120), ("Date", "Fecha", 90)], height=4)
        self.store_table.pack(fill="x")
        button(inner, "Borrar las seleccionadas", self.remove_store, kind="danger").pack(anchor="w", pady=(8, 0))
        self._reorder_graficos(page)

    def _reorder_graficos(self, page) -> None:
        cards = self.page_cards[str(page)]
        self.page_cards[str(page)] = [cards[0], cards[2], cards[1], cards[3]]

    def _gpus_done(self, gpus) -> None:
        self.gpus = gpus
        for w in self.gpu_box.winfo_children():
            w.destroy()
        if not gpus:
            text(self.gpu_box, "No se ha encontrado ninguna tarjeta gráfica.", 14, color="sub").pack(anchor="w")
            return
        for g in gpus:
            row = ctk.CTkFrame(self.gpu_box, fg_color="transparent")
            row.pack(anchor="w", fill="x", pady=4)
            ctk.CTkLabel(row, text="", image=icon("gpu", 48)).pack(side="left", padx=(0, 14))
            t = ctk.CTkFrame(row, fg_color="transparent")
            t.pack(side="left")
            text(t, explain.clean_name(g["name"]), 16, "semibold").pack(anchor="w")
            maker = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}.get(g["vendor"], "Otro fabricante")
            text(t, f"{maker}. Controlador instalado: versión {g['driver_version']}.", 13, color="sub").pack(anchor="w")

    def _gpu_vendor(self) -> str | None:
        dedicated = [g for g in self.gpus if g["vendor"] in ("nvidia", "amd")] or \
                    [g for g in self.gpus if g["vendor"] != "other"]
        if not dedicated:
            self.notify("Gráficos", "No se ha detectado una tarjeta NVIDIA, AMD o Intel.")
            return None
        return dedicated[0]["vendor"]

    def gpu_winget(self) -> None:
        vendor = self._gpu_vendor()
        if not vendor:
            return
        clear = self.var_shader.get()

        def job(log):
            ok = gpu.install_gpu_package(vendor, self.settings, log)
            if ok and clear:
                gpu.clear_shader_cache(log)
            return ok
        self.run(job, change=True, change_label="Actualizando el controlador gráfico",
                 on_done=lambda ok: self.notify("Gráficos", "Listo. Abre la aplicación del fabricante para elegir "
                                                "la versión." if ok else "No se pudo instalar. Mira los detalles técnicos."))

    def gpu_open_page(self) -> None:
        vendor = self._gpu_vendor()
        if vendor:
            self.run(gpu.open_official_page, vendor, self.settings.get("gpu_profile", "gaming"))

    def gpu_local_installer(self) -> None:
        vendor = self._gpu_vendor()
        if not vendor:
            return
        path = filedialog.askopenfilename(parent=self, title="Elige el instalador descargado de la web oficial",
                                          filetypes=[("Instalador", "*.exe")])
        if not path:
            return
        clean, clear = self.var_clean.get(), self.var_shader.get()

        def job(log):
            code = gpu.run_local_installer(path, vendor, clean, self.settings, log)
            if code in (0, 3010) and clear:
                gpu.clear_shader_cache(log)
            return code
        self.run(job, change=True, change_label="Instalando el controlador gráfico")

    def _shader_summary(self, rows) -> None:
        total = sum(r["size_mb"] for r in rows)
        self.notify("Caché de sombreadores", f"Ocupa {total:.0f} MB en total." if rows else "Está vacía.")

    def clear_shaders(self) -> None:
        if self.confirm("Vaciar caché", "Cierra antes los juegos. Lo que esté en uso se saltará. ¿Vaciar?"):
            self.run(gpu.clear_shader_cache, on_done=lambda r: self.notify(
                "Caché vaciada", f"Se han liberado {r['freed_mb']:.0f} MB."))

    def advanced_startup(self) -> None:
        if self.needs_admin("reiniciar en las opciones de inicio"):
            return
        if self.confirm("Reiniciar ahora", "Guarda todo antes. El ordenador se reiniciará ahora mismo y verás un "
                                           "menú azul. Para el Modo seguro: Solucionar problemas > Opciones avanzadas "
                                           "> Configuración de inicio > Reiniciar > tecla 4."):
            self.run(gpu.reboot_to_advanced_startup)

    def scan_store(self) -> None:
        if self.needs_admin("revisar los controladores guardados"):
            return

        def job(log):
            return gpu.find_obsolete_drivers(gpu.list_driver_store(log))
        self.run(job, on_done=lambda rows: (self.store_table.load(rows, "Driver"),
                                            self.status(f"{len(rows)} versiones antiguas encontradas.")))

    def remove_store(self) -> None:
        sel = self.store_table.selected()
        if sel and self.confirm("Borrar versiones antiguas", f"Se borrarán {len(sel)}. Las que estén en uso se "
                                                             "conservarán solas. ¿Continuar?"):
            self.run(gpu.remove_driver_packages, [r["Driver"] for r in sel], change=True,
                     change_label="Borrando versiones antiguas", on_done=lambda _r: self.scan_store())

    # =======================================================================
    # SISTEMA
    # =======================================================================
    def _page_sistema(self, page) -> None:
        self._page_header(page, "Sistema", "Paquetes que necesitan los programas y reparación de Windows.")
        c = card(page)
        self._place(page, c)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Paquetes para juegos y programas", explain.GLOSSARY["runtime"]).pack(anchor="w")
        self.rt_box = ctk.CTkFrame(inner, fg_color="transparent")
        self.rt_box.pack(fill="x", pady=(12, 0))
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Comprobar", lambda: self.run(rt.audit_runtimes, on_done=self._runtimes_done)).pack(side="left")
        button(acts, "Instalar los que faltan", self.install_runtimes, kind="primary").pack(side="left", padx=8)
        self._runtimes_done(self.runtimes)

        c2 = card(page)
        self._place(page, c2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Reparar archivos de Windows",
                      explain.GLOSSARY["dism_sfc"] + " Úsalo si Windows va raro, se cierran programas sin motivo o "
                      "una actualización falló. Tarda entre 15 y 40 minutos; puedes seguir usando el ordenador.").pack(anchor="w")
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Revisar y reparar Windows", lambda: self.run(
            rt.run_full_repair, change=True, change_label="Revisando y reparando Windows",
            on_done=lambda r: self.notify("Revisión terminada", "Terminado. Si ha reparado algo, reinicia el "
                                          "ordenador. Los detalles están en «Ver detalles técnicos».")),
               kind="primary").pack(side="left")
        text(inner, "Primero repara la «imagen» de Windows (DISM) y después comprueba cada archivo del sistema (SFC).",
             12, color="sub", wrap=560).pack(anchor="w", pady=(8, 0))

    def _runtimes_done(self, rows) -> None:
        self.runtimes = rows
        for w in self.rt_box.winfo_children():
            w.destroy()
        if rows is None:
            text(self.rt_box, "Todavía no se han comprobado.", 13, color="sub").pack(anchor="w")
            return
        for r in rows:
            line = ctk.CTkFrame(self.rt_box, fg_color="transparent")
            line.pack(fill="x", pady=3)
            ctk.CTkLabel(line, text="", image=icon("package", 30)).pack(side="left", padx=(0, 12))
            text(line, r["name"], 14, "semibold").pack(side="left")
            st = ("ok", "Instalado") if r.get("installed") and not r.get("upgradable") else \
                 ("update", "Hay versión nueva") if r.get("upgradable") else \
                 ("warning", "Falta") if r.get("installed") is False else ("info", "No se pudo comprobar")
            pill(line, st[1], st[0]).pack(side="right")
        if hasattr(self, "updates_box"):
            self._refresh_updates_panel()

    def install_runtimes(self) -> None:
        ids = [r["id"] for r in (self.runtimes or []) if r.get("installed") is False or r.get("upgradable")]
        if not ids:
            self.notify("Paquetes", "No falta ninguno. Pulsa «Comprobar» si quieres volver a mirarlo.")
            return
        self.run(rt.install_runtimes, ids, change=True, change_label="Instalando paquetes",
                 on_done=lambda _r: self.run(rt.audit_runtimes, on_done=self._runtimes_done))

    # =======================================================================
    # COPIAS
    # =======================================================================
    def _page_copias(self, page) -> None:
        self._page_header(page, "Copias de seguridad", "Para poder volver atrás si algo sale mal.")
        c = card(page)
        self._place(page, c)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Punto de restauración", explain.GLOSSARY["punto_restauracion"]).pack(anchor="w")
        checkbox(inner, "Crear uno automáticamente antes de cualquier cambio (recomendado)",
                 self._bool("create_restore_point")).pack(anchor="w", pady=(12, 0))
        button(inner, "Crear uno ahora", self.restore_point_now).pack(anchor="w", pady=(12, 0))
        text(inner, "Para volver a uno: busca «Crear un punto de restauración» en el menú Inicio > Restaurar sistema.",
             12, color="sub", wrap=560).pack(anchor="w", pady=(8, 0))

        c2 = card(page)
        self._place(page, c2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Copia de tus controladores",
                      "Guarda en un archivo .zip todos los controladores que no vienen con Windows (gráfica, red, "
                      "sonido…). Muy útil si vas a reinstalar Windows.").pack(anchor="w")
        self.backup_dir_label = text(inner, f"Se guarda en: {self.settings.get('backup_dir')}", 12, color="sub", wrap=560)
        self.backup_dir_label.pack(anchor="w", pady=(10, 0))
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Hacer copia", self.export_drivers, kind="primary").pack(side="left")
        button(acts, "Cambiar carpeta", self.change_backup_dir).pack(side="left", padx=8)
        button(acts, "Restaurar desde una copia…", self.restore_drivers).pack(side="left")

    def restore_point_now(self) -> None:
        if self.needs_admin("crear un punto de restauración"):
            return

        def done(ok):
            self.restore_point_done = self.restore_point_done or ok
            self.notify("Punto de restauración", "Creado." if ok else "No se pudo crear. Windows solo permite uno "
                        "cada 24 horas; si ya había uno reciente, no hace falta otro.", "info" if ok else "warn")
        self.run(bkp.create_restore_point, "WinDriverStudio: manual", on_done=done,
                 busy_text="Creando punto de restauración…")

    def change_backup_dir(self) -> None:
        path = filedialog.askdirectory(parent=self, title="Carpeta para las copias")
        if path:
            self.settings.set("backup_dir", path)
            self.backup_dir_label.configure(text=f"Se guarda en: {path}")

    def export_drivers(self) -> None:
        if not self.needs_admin("copiar los controladores"):
            self.run(bkp.export_drivers, self.settings.get("backup_dir"), busy_text="Copiando controladores…",
                     on_done=lambda p: self.notify("Copia hecha", f"Guardada en:\n{p}"))

    def restore_drivers(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Elige la copia (.zip)", filetypes=[("Copia", "*.zip")],
                                          initialdir=self.settings.get("backup_dir"))
        if path and self.confirm("Restaurar controladores", "Se instalarán los controladores de la copia. ¿Continuar?"):
            self.run(bkp.restore_drivers, path, change=True, change_label="Restaurando controladores")

    # =======================================================================
    # REPARAR
    # =======================================================================
    def _page_reparar(self, page) -> None:
        self._page_header(page, "Reparar", "Soluciones rápidas para los problemas más habituales. Son seguras: "
                                           "como mucho, la pieza deja de funcionar unos segundos.")
        quick = [
            ("audio", "No se oye nada", "Reinicia el sonido de Windows. Útil si los altavoces o cascos dejan de sonar.",
             "Reiniciar el sonido", lambda: self.run(repair.restart_audio, change=True, change_label="Reiniciando el sonido")),
            ("wifi", "No hay Internet", "Borra la memoria de direcciones, restablece la conexión de Windows y reinicia "
                                       "las tarjetas de red. Después conviene reiniciar el ordenador.",
             "Restablecer la red", self.reset_network),
            ("display", "La pantalla se ve rara", "Reinicia la tarjeta gráfica para que vuelva a leer el monitor "
                                                  "(resolución, colores). La pantalla se quedará en negro unos segundos.",
             "Refrescar la pantalla", self.refresh_display),
            ("usb", "Un aparato nuevo no aparece", "Pide a Windows que vuelva a buscar piezas y aparatos conectados.",
             "Buscar aparatos", self.hardware_rescan),
        ]
        for i, (ic, title, desc, label, cmd) in enumerate(quick):
            c = card(page)
            self._place(page, c)
            c.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(c, text="", image=icon(ic, 40)).grid(row=0, column=0, rowspan=2, padx=(20, 16), pady=16)
            text(c, title, 16, "semibold").grid(row=0, column=1, sticky="sw", pady=(16, 0))
            text(c, desc, 13, color="sub", wrap=500).grid(row=1, column=1, sticky="nw", pady=(0, 16))
            button(c, label, cmd).grid(row=0, column=2, rowspan=2, padx=20)

        c = card(page)
        self._place(page, c, span=2)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Aparatos que ya no están conectados",
                      "Windows recuerda cada pendrive, mando o auricular que conectaste alguna vez. Quitarlos de la "
                      "lista es seguro: si los vuelves a conectar, se reconocen solos.").pack(anchor="w")
        button(inner, "Buscar", lambda: self.run(repair.list_disconnected_devices,
                                                 on_done=lambda r: self.ghost_table.load(r, "device_id")),
               kind="primary").pack(anchor="w", pady=(12, 8))
        self.ghost_table = Table(inner, [("name", "Aparato", 320), ("class", "Tipo", 140), ("error_text", "Estado", 380)],
                                 height=6)
        self.ghost_table.pack(fill="x")
        button(inner, "Quitar los seleccionados", self.remove_ghosts, kind="danger").pack(anchor="w", pady=(8, 0))

    def reset_network(self) -> None:
        if self.confirm("Restablecer la red", "Te quedarás sin Internet unos segundos. Después, reinicia el "
                                              "ordenador. ¿Continuar?"):
            self.run(repair.reset_network, change=True, change_label="Restableciendo la red")

    def refresh_display(self) -> None:
        if self.confirm("Refrescar la pantalla", "La pantalla se quedará en negro unos segundos. ¿Continuar?"):
            self.run(repair.refresh_displays, change=True, change_label="Refrescando la pantalla")

    def remove_ghosts(self) -> None:
        sel = self.ghost_table.selected()
        if not sel:
            self.notify("Aparatos desconectados", "Primero pulsa «Buscar» y selecciona los que quieras quitar.")
            return
        if self.confirm("Quitar aparatos", f"Windows olvidará {len(sel)} {'aparato' if len(sel) == 1 else 'aparatos'}. ¿Continuar?"):
            self.run(repair.remove_devices, [d["device_id"] for d in sel], change=True,
                     change_label="Quitando aparatos desconectados",
                     on_done=lambda _r: self.run(repair.list_disconnected_devices,
                                                 on_done=lambda r: self.ghost_table.load(r, "device_id")))

    # =======================================================================
    # RENDIMIENTO
    # =======================================================================
    def _page_rendimiento(self, page) -> None:
        self._page_header(page, "Rendimiento", "Libera un poco de potencia mientras juegas. Todo se puede deshacer.")
        c = card(page)
        self._place(page, c)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Modo juego",
                      "Pone en pausa tareas de Windows que no necesitas mientras juegas. Al terminar, pulsa "
                      "«Terminar» y todo vuelve a como estaba. Si reinicias, también se restauran solas.").pack(anchor="w")
        chosen = set(self.settings.get("performance_services", []))
        plain = {"SysMain": "Precarga de programas (SysMain)", "WSearch": "Indexado de archivos para la búsqueda",
                 "Spooler": "Impresión", "DiagTrack": "Envío de datos de uso a Microsoft",
                 "WerSvc": "Informes de errores", "MapsBroker": "Mapas sin conexión", "Fax": "Fax"}
        self.service_vars: dict[str, tk.BooleanVar] = {}
        grid = ctk.CTkFrame(inner, fg_color="transparent")
        grid.pack(anchor="w", pady=(12, 0))
        for i, name in enumerate(perf.OPTIONAL_SERVICES):
            var = tk.BooleanVar(value=name in chosen)
            var.trace_add("write", lambda *_: self.settings.set(
                "performance_services", [n for n, v in self.service_vars.items() if v.get()]))
            self.service_vars[name] = var
            checkbox(grid, plain.get(name, name), var).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 30), pady=5)
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(14, 0))
        button(acts, "Empezar modo juego", self.pause_services, kind="primary").pack(side="left")
        button(acts, "Terminar y restaurar", self.restore_services).pack(side="left", padx=8)

        c2 = card(page)
        self._place(page, c2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Memoria").pack(anchor="w")
        self.ram_label = text(inner, "—", 14)
        self.ram_label.pack(anchor="w", pady=(8, 4))
        self.ram_bar = ctk.CTkProgressBar(inner, height=10, progress_color=C["accent"], fg_color=C["tile"])
        self.ram_bar.pack(fill="x")
        self.ram_bar.set(0)
        button(inner, "Liberar memoria de mis programas", lambda: self.run(
            perf.trim_user_working_sets, on_done=lambda r: self.status(
                f"Memoria liberada en {r['trimmed']} programas."))).pack(anchor="w", pady=(12, 0))
        text(inner, "Pide a tus programas abiertos que devuelvan memoria que no usan. El efecto es temporal y "
                    "pueden ir algo más lentos al principio.", 12, color="sub", wrap=560).pack(anchor="w", pady=(6, 0))

        c3 = card(page)
        self._place(page, c3)
        inner = ctk.CTkFrame(c3, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        checkbox(inner, "No mostrar avisos de la app mientras juegas o presentas en pantalla completa",
                 self._bool("auto_quiet_mode")).pack(anchor="w")

    def restore_services(self) -> None:
        if not self.needs_admin("restaurar los servicios"):
            self.run(perf.restore_services, self.settings, on_done=lambda _r: self.status("Todo vuelve a estar como antes."))

    def pause_services(self) -> None:
        names = [n for n, v in self.service_vars.items() if v.get()]
        if not names:
            self.notify("Modo juego", "Marca al menos una opción.")
            return
        if not self.needs_admin("activar el modo juego"):
            self.run(perf.pause_services, names, self.settings, on_done=lambda _r: self.status(
                "Modo juego activado. Pulsa «Terminar y restaurar» al acabar."))

    # =======================================================================
    # AVANZADO
    # =======================================================================
    def _page_avanzado(self, page) -> None:
        self._page_header(page, "Avanzado", "Opciones para usuarios con experiencia. Si no sabes qué hacen, no las "
                                            "necesitas.")
        warn = card(page, "amber_soft", border=False)
        self._place(page, warn, span=2)
        text(warn, "Cambiar estos ajustes puede hacer que una pieza deje de funcionar. Antes de cada cambio se guarda "
                   "una copia para poder deshacerlo.", 14, wrap=900).pack(anchor="w", padx=18, pady=14)
        c = card(page)
        self._place(page, c, span=2)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Interrupciones MSI", explain.GLOSSARY["msi"]).pack(anchor="w")
        button(inner, "Ver piezas", lambda: self.run(adv.list_msi_devices, on_done=lambda r: self.msi_table.load(
            [dict(d, msi_text={True: "Activado", False: "Desactivado", None: "Por defecto"}[d["msi_supported"]])
             for d in r], "reg_path"))).pack(anchor="w", pady=(12, 8))
        self.msi_table = Table(inner, [("name", "Pieza", 360), ("msi_text", "MSI", 110), ("priority", "Prioridad", 100),
                                       ("device_id", "ID", 320)], height=7, selectmode="browse")
        self.msi_table.pack(fill="x")
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(10, 0))
        self.var_msi = tk.BooleanVar(value=True)
        checkbox(acts, "MSI activado", self.var_msi).pack(side="left")
        text(acts, "Prioridad", 13, color="sub").pack(side="left", padx=(18, 8))
        self.msi_priority = ctk.CTkOptionMenu(acts, values=list(adv.PRIORITIES.values()), width=140, height=34,
                                              fg_color=C["tile"], button_color=C["sep"], button_hover_color=C["sep"],
                                              text_color=C["ink"], font=font(13))
        self.msi_priority.set("Sin definir")
        self.msi_priority.pack(side="left")
        button(acts, "Aplicar", self.apply_msi).pack(side="left", padx=(12, 8))
        button(acts, "Guardar copia", self.export_msi, kind="link").pack(side="left")

        c2 = card(page)
        self._place(page, c2, span=2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Firmas de los controladores",
                      "Comprueba quién ha creado cada controlador: aprobado por Microsoft, firmado por el fabricante "
                      "o sin firma (no se puede saber de dónde viene).").pack(anchor="w")
        button(inner, "Comprobar firmas", self.audit_signatures).pack(anchor="w", pady=(12, 8))
        self.sig_table = Table(inner, [("Name", "Controlador", 280), ("Category", "Firma", 190),
                                       ("Signer", "Firmante", 330)], height=8)
        self.sig_table.pack(fill="x")

    def _selected_msi(self) -> dict | None:
        sel = self.msi_table.selected()
        if not sel:
            self.notify("MSI", "Elige una pieza de la tabla.")
            return None
        return sel[0]

    def apply_msi(self) -> None:
        dev = self._selected_msi()
        if dev and self.confirm("Cambiar MSI", f"{dev['name']}\n\nMSI: {'activado' if self.var_msi.get() else 'desactivado'}"
                                               f"\nPrioridad: {self.msi_priority.get()}\n\nSe guardará una copia y "
                                               "hará falta reiniciar. ¿Continuar?"):
            self.run(adv.set_msi, dev["reg_path"], self.var_msi.get(), self.msi_priority.get(),
                     self.settings.get("backup_dir"), change=True, change_label="Cambiando MSI")

    def export_msi(self) -> None:
        dev = self._selected_msi()
        if dev:
            self.run(adv.backup_interrupt_settings, dev["reg_path"], self.settings.get("backup_dir"),
                     on_done=lambda p: self.notify("Copia guardada", p))

    def audit_signatures(self) -> None:
        self.run(adv.audit_signatures, on_done=lambda rows: self.sig_table.load(rows, "Path"),
                 busy_text="Comprobando firmas…")

    # =======================================================================
    # AJUSTES
    # =======================================================================
    def _page_ajustes(self, page) -> None:
        self._page_header(page, "Ajustes", "Se guardan junto a la aplicación.")
        c = card(page)
        self._place(page, c)
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        checkbox(inner, "Revisar el equipo y buscar actualizaciones al abrir la app", self._bool("auto_check_updates")
                 ).pack(anchor="w")
        checkbox(inner, "Crear un punto de restauración antes de cualquier cambio", self._bool("create_restore_point")
                 ).pack(anchor="w", pady=(10, 0))
        text(inner, f"Registros de actividad: {LOG_DIR}", 12, color="sub", wrap=800).pack(anchor="w", pady=(14, 0))
        button(inner, "Abrir carpeta de registros", self._open_logs, kind="link").pack(anchor="w")

        c2 = card(page)
        self._place(page, c2)
        inner = ctk.CTkFrame(c2, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=18)
        section_title(inner, "Aplicaciones oficiales de gráficos",
                      "Qué paquete se instala con «Actualizar automáticamente». Solo se aceptan paquetes del propio "
                      "fabricante.").pack(anchor="w")
        grid = ctk.CTkFrame(inner, fg_color="transparent")
        grid.pack(anchor="w", pady=(12, 0))
        self.winget_entries: dict[str, tuple[ctk.CTkEntry, ctk.CTkEntry]] = {}
        text(grid, "Paquete", 12, color="sub").grid(row=0, column=1, sticky="w")
        text(grid, "Opciones de instalación limpia", 12, color="sub").grid(row=0, column=2, sticky="w", padx=(10, 0))
        for i, vendor in enumerate(("nvidia", "amd", "intel"), 1):
            text(grid, {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}[vendor], 14, "semibold").grid(
                row=i, column=0, sticky="w", padx=(0, 16), pady=4)
            e1 = ctk.CTkEntry(grid, width=300, height=36, corner_radius=8, border_color=C["sep"], fg_color=C["tile"])
            e1.insert(0, self.settings.get(f"gpu_winget_ids.{vendor}") or "")
            e1.grid(row=i, column=1, pady=4)
            e2 = ctk.CTkEntry(grid, width=240, height=36, corner_radius=8, border_color=C["sep"], fg_color=C["tile"])
            e2.insert(0, self.settings.get(f"gpu_clean_install_args.{vendor}") or "")
            e2.grid(row=i, column=2, pady=4, padx=(10, 0))
            self.winget_entries[vendor] = (e1, e2)
        acts = ctk.CTkFrame(inner, fg_color="transparent")
        acts.pack(anchor="w", pady=(12, 0))
        button(acts, "Guardar", self.save_winget, kind="primary").pack(side="left")
        button(acts, "Ver paquetes disponibles", self.lookup_winget).pack(side="left", padx=8)

        if not getattr(__import__("sys"), "frozen", False):
            c3 = card(page)
            self._place(page, c3)
            inner = ctk.CTkFrame(c3, fg_color="transparent")
            inner.pack(fill="x", padx=22, pady=18)
            section_title(inner, "Generar el ejecutable (desarrollo)", "Empaqueta la app con PyInstaller en dist/.").pack(anchor="w")
            v1, v2, v3 = self._bool("pyinstaller.onefile"), self._bool("pyinstaller.windowed"), self._bool("pyinstaller.uac_admin")
            for label, var in (("Un solo archivo", v1), ("Sin consola", v2), ("Pedir administrador al abrir", v3)):
                checkbox(inner, label, var).pack(anchor="w", pady=3)
            button(inner, "Generar .exe", lambda: self.run(adv.build_executable, {
                "onefile": v1.get(), "windowed": v2.get(), "uac_admin": v3.get()}, str(PROJECT_ROOT))).pack(anchor="w", pady=(10, 0))

    def save_winget(self) -> None:
        values = {}
        try:
            for vendor, (e1, e2) in self.winget_entries.items():
                package_id = e1.get().strip()
                values[vendor] = (gpu.validate_winget_id(vendor, package_id) if package_id else "",
                                  " ".join(gpu.validate_installer_args(e2.get())))
        except ValueError as exc:
            self.notify("Ese valor no se puede usar", str(exc), "warn")
            return
        for vendor, (package_id, args) in values.items():
            self.settings.set(f"gpu_winget_ids.{vendor}", package_id)
            self.settings.set(f"gpu_clean_install_args.{vendor}", args)
        self.status("Ajustes guardados.")

    def lookup_winget(self) -> None:
        def job(log):
            for vendor in ("nvidia", "amd", "intel"):
                log(f"— {vendor.upper()} —")
                for pkg in gpu.winget_search_vendor(vendor, lambda _m: None)[:12]:
                    log(f"  {pkg['id']}   {pkg['name']} {pkg['version']}")
            return True
        if self.run(job, busy_text="Buscando paquetes…"):
            if not self.log_visible:
                self.toggle_log()

    # =======================================================================
    # Datos de demostración (capturas automáticas y pruebas de interfaz)
    # =======================================================================
    def load_snapshot(self, hw, devices, updates, runtimes) -> None:
        self.hw, self.devices, self.updates, self.runtimes = hw, devices, updates, runtimes
        self.inventory_done = self.updates_checked = True
        self.last_check = "9:15"
        self.recompute()


def run_app(settings: SettingsManager) -> None:
    from ui.theme import load_fonts

    load_fonts()
    app = WinDriverStudioApp(settings)
    app.mainloop()
