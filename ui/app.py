"""Interfaz de WinDriverStudio (CustomTkinter).

Diseño minimal con tema claro y oscuro: barra lateral de navegación, páginas por área,
acción rápida en 1 clic en Inicio y visor de registro de comandos siempre visible abajo.
"""
from __future__ import annotations

import datetime as dt
import os
import queue
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

import customtkinter as ctk

from config.settings_manager import SettingsManager
from core import (advanced_diagnostics as adv, backup_restore as bkp, gpu_assistant as gpu,
                  performance_profile as perf, repair_toolkit as repair, runtimes_dism as rt,
                  scanner_engine as scan)
from core.process import AdminRequiredError, CancelledError, TaskRunner, cancel_all, is_admin, reset_cancel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_MAX_LINES = 4000          # el registro visible se recorta para no degradar la interfaz
EVENTS_PER_TICK = 400         # eventos procesados por ciclo de la interfaz

# ---------------------------------------------------------------------------
# Tokens de diseño (claro, oscuro) — mismos valores que el mockup.
# ---------------------------------------------------------------------------
C = {
    "bg": ("#F5F6F4", "#141615"),
    "surface": ("#FFFFFF", "#1C1F1D"),
    "sunken": ("#ECEEEA", "#101211"),
    "line": ("#DADDD7", "#2E332F"),
    "ink": ("#161917", "#E8EBE7"),
    "muted": ("#5C645E", "#9AA39C"),
    "accent": ("#2F7A5A", "#6FBF98"),
    "accent_hover": ("#25654A", "#86CDA9"),
    "accent_ink": ("#FFFFFF", "#0E1A14"),
    "warn": ("#8F5410", "#E2A955"),
    "error": ("#B03A26", "#F08F79"),
}
FONT = "Segoe UI Variable Text"
FONT_DISPLAY = "Segoe UI Variable Display"
MONO = "Cascadia Mono"


def pick(token: str) -> str:
    light, dark = C[token]
    return dark if ctk.get_appearance_mode().lower() == "dark" else light


# ---------------------------------------------------------------------------
# Componentes
# ---------------------------------------------------------------------------
class Table(ctk.CTkFrame):
    """ttk.Treeview con estilo acorde al tema, scroll y selección múltiple."""

    def __init__(self, master, columns: list[tuple[str, str, int]], height: int = 10, selectmode: str = "extended"):
        super().__init__(master, fg_color=C["surface"], border_color=C["line"], border_width=1, corner_radius=8)
        self.keys = [c[0] for c in columns]
        self.tree = ttk.Treeview(self, columns=self.keys, show="headings", height=height,
                                 selectmode=selectmode, style="WDS.Treeview")
        for key, label, width in columns:
            self.tree.heading(key, text=label, anchor="w")
            self.tree.column(key, width=width, anchor="w", stretch=True)
        bar = ctk.CTkScrollbar(self, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        bar.grid(row=0, column=1, sticky="ns", pady=4)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.rows: dict[str, dict[str, Any]] = {}

    def load(self, rows: list[dict[str, Any]], key: str, tag_fn: Callable[[dict], str] | None = None) -> None:
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for i, row in enumerate(rows):
            iid = str(row.get(key) or i)
            if iid in self.rows:
                iid = f"{iid}#{i}"
            self.rows[iid] = row
            values = ["" if row.get(k) is None else row.get(k) for k in self.keys]
            self.tree.insert("", "end", iid=iid, values=values, tags=(tag_fn(row),) if tag_fn else ())

    def selected(self) -> list[dict[str, Any]]:
        return [self.rows[i] for i in self.tree.selection() if i in self.rows]

    def all_rows(self) -> list[dict[str, Any]]:
        return list(self.rows.values())


def style_tables() -> None:
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("WDS.Treeview", background=pick("surface"), fieldbackground=pick("surface"),
                    foreground=pick("ink"), rowheight=30, borderwidth=0, font=(FONT, 10))
    style.configure("WDS.Treeview.Heading", background=pick("surface"), foreground=pick("muted"),
                    relief="flat", borderwidth=0, font=(FONT, 10, "bold"), padding=(8, 6))
    style.map("WDS.Treeview", background=[("selected", pick("sunken"))], foreground=[("selected", pick("ink"))])
    style.map("WDS.Treeview.Heading", background=[("active", pick("sunken"))])
    style.layout("WDS.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])


def label(master, text: str, kind: str = "body", **kw) -> ctk.CTkLabel:
    sizes = {"title": (FONT_DISPLAY, 24, "bold"), "h2": (FONT, 15, "bold"),
             "body": (FONT, 13, "normal"), "small": (FONT, 12, "normal"), "mono": (MONO, 11, "normal")}
    family, size, weight = sizes[kind]
    color = C["muted"] if kind in ("small", "mono") else C["ink"]
    return ctk.CTkLabel(master, text=text, font=ctk.CTkFont(family, size, weight), text_color=kw.pop("text_color", color),
                        anchor="w", justify="left", **kw)


def button(master, text: str, command: Callable, primary: bool = False, **kw) -> ctk.CTkButton:
    if primary:
        return ctk.CTkButton(master, text=text, command=command, height=34, corner_radius=8,
                             fg_color=C["accent"], hover_color=C["accent_hover"], text_color=C["accent_ink"],
                             font=ctk.CTkFont(FONT, 13, "bold"), **kw)
    return ctk.CTkButton(master, text=text, command=command, height=34, corner_radius=8,
                         fg_color="transparent", border_width=1, border_color=C["line"], hover_color=C["sunken"],
                         text_color=C["ink"], font=ctk.CTkFont(FONT, 13), **kw)


def switch(master, text: str, variable: tk.BooleanVar, command: Callable | None = None) -> ctk.CTkSwitch:
    return ctk.CTkSwitch(master, text=text, variable=variable, command=command, progress_color=C["accent"],
                         font=ctk.CTkFont(FONT, 13), text_color=C["ink"], button_color=("#FFFFFF", "#E8EBE7"),
                         button_hover_color=("#FFFFFF", "#FFFFFF"), fg_color=C["line"])


class Section(ctk.CTkFrame):
    """Bloque con título, descripción opcional y cuerpo."""

    def __init__(self, master, title: str, hint: str = ""):
        super().__init__(master, fg_color=C["surface"], corner_radius=10, border_width=1, border_color=C["line"])
        self.grid_columnconfigure(0, weight=1)
        label(self, title, "h2").grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        if hint:
            label(self, hint, "small", wraplength=760).grid(row=1, column=0, sticky="w", padx=18, pady=(2, 0))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=2, column=0, sticky="nsew", padx=18, pady=(10, 16))
        self.body.grid_columnconfigure(0, weight=1)


def row(master) -> ctk.CTkFrame:
    f = ctk.CTkFrame(master, fg_color="transparent")
    return f


# ---------------------------------------------------------------------------
# Aplicación
# ---------------------------------------------------------------------------
class WinDriverStudioApp(ctk.CTk):
    PAGES = [
        ("home", "Inicio"), ("devices", "Dispositivos"), ("gpu", "Gráficos"), ("runtimes", "Runtimes y sistema"),
        ("backup", "Copias de seguridad"), ("repair", "Reparación"), ("performance", "Rendimiento"),
        ("advanced", "Avanzado"), ("settings", "Ajustes"),
    ]

    def __init__(self, settings: SettingsManager):
        super().__init__()
        self.settings = settings
        self.runner = TaskRunner(max_workers=3)
        self.admin = is_admin()
        self.devices: list[dict[str, Any]] = []
        self.gpus: list[dict[str, Any]] = []
        self.restore_point_done = False

        ctk.set_appearance_mode(settings.get("appearance_mode", "system"))
        self.title("WinDriverStudio")
        self.geometry("1240x820")
        self.minsize(1040, 680)
        self.configure(fg_color=C["bg"])
        style_tables()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self._build_log()

        self.pages: dict[str, ctk.CTkScrollableFrame] = {}
        for key, title in self.PAGES:
            page = ctk.CTkScrollableFrame(self.content, fg_color="transparent")
            page.grid_columnconfigure(0, weight=1)
            self.pages[key] = page
            getattr(self, f"_page_{key}")(page, title)
        self.show("home")

        self.after(100, self._drain_events)
        self.after(1000, self._tick_metrics)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log(f"WinDriverStudio iniciado en {'Modo Administrador' if self.admin else 'Modo Lectura'}.")
        if not self.admin:
            self.log("Las acciones que modifican el sistema necesitan abrir la app como Administrador.")

    # ---- estructura --------------------------------------------------------
    def _build_sidebar(self) -> None:
        bar = ctk.CTkFrame(self, width=228, corner_radius=0, fg_color=C["surface"], border_width=0)
        bar.grid(row=0, column=0, rowspan=2, sticky="nsw")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(0, weight=1)
        label(bar, "WinDriverStudio", "h2").grid(row=0, column=0, sticky="w", padx=20, pady=(22, 0))
        label(bar, "Mantenimiento del equipo", "small").grid(row=1, column=0, sticky="w", padx=20, pady=(0, 18))
        self.nav: dict[str, ctk.CTkButton] = {}
        for i, (key, title) in enumerate(self.PAGES):
            b = ctk.CTkButton(bar, text=title, anchor="w", height=36, corner_radius=8, fg_color="transparent",
                              hover_color=C["sunken"], text_color=C["muted"], font=ctk.CTkFont(FONT, 13),
                              command=lambda k=key: self.show(k))
            b.grid(row=2 + i, column=0, sticky="ew", padx=12, pady=1)
            self.nav[key] = b
        bar.grid_rowconfigure(20, weight=1)
        mode = "Modo Administrador" if self.admin else "Modo Lectura"
        self.mode_badge = ctk.CTkLabel(bar, text=f"●  {mode}", font=ctk.CTkFont(FONT, 12),
                                       text_color=C["accent"] if self.admin else C["warn"], anchor="w")
        self.mode_badge.grid(row=21, column=0, sticky="ew", padx=20, pady=(0, 4))
        self.theme_seg = ctk.CTkSegmentedButton(
            bar, values=["Claro", "Oscuro", "Sistema"], command=self._set_theme, font=ctk.CTkFont(FONT, 12),
            selected_color=C["accent"], selected_hover_color=C["accent_hover"], unselected_color=C["sunken"],
            text_color=C["ink"], fg_color=C["sunken"])
        self.theme_seg.set({"light": "Claro", "dark": "Oscuro"}.get(self.settings.get("appearance_mode"), "Sistema"))
        self.theme_seg.grid(row=22, column=0, sticky="ew", padx=16, pady=(4, 18))

    def _build_log(self) -> None:
        wrap = ctk.CTkFrame(self, fg_color=C["sunken"], corner_radius=0, height=190)
        wrap.grid(row=1, column=1, sticky="nsew")
        wrap.grid_propagate(False)
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(wrap, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(8, 0))
        head.grid_columnconfigure(1, weight=1)
        label(head, "Registro de comandos", "small").grid(row=0, column=0, sticky="w")
        self.progress = ctk.CTkProgressBar(head, mode="indeterminate", width=140, height=4,
                                           progress_color=C["accent"], fg_color=C["line"])
        self.progress.grid(row=0, column=1, sticky="e", padx=12)
        self.progress.grid_remove()
        self.cancel_btn = ctk.CTkButton(head, text="Cancelar", width=72, height=24, fg_color="transparent",
                                        text_color=C["error"], hover_color=C["line"], font=ctk.CTkFont(FONT, 12, "bold"),
                                        command=self.cancel_tasks)
        self.cancel_btn.grid(row=0, column=4, padx=(6, 0))
        self.cancel_btn.grid_remove()
        ctk.CTkButton(head, text="Copiar", width=64, height=24, fg_color="transparent", text_color=C["muted"],
                      hover_color=C["line"], font=ctk.CTkFont(FONT, 12), command=self._copy_log).grid(row=0, column=2)
        ctk.CTkButton(head, text="Limpiar", width=64, height=24, fg_color="transparent", text_color=C["muted"],
                      hover_color=C["line"], font=ctk.CTkFont(FONT, 12),
                      command=lambda: self.log_box.delete("1.0", "end")).grid(row=0, column=3)
        self.log_box = ctk.CTkTextbox(wrap, fg_color="transparent", text_color=C["ink"], font=ctk.CTkFont(MONO, 11),
                                      wrap="word", border_width=0)
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))

    def show(self, key: str) -> None:
        for k, page in self.pages.items():
            if k == key:
                page.grid(row=0, column=0, sticky="nsew", padx=28, pady=(22, 10))
            else:
                page.grid_forget()
        for k, b in self.nav.items():
            active = k == key
            b.configure(fg_color=C["sunken"] if active else "transparent",
                        text_color=C["ink"] if active else C["muted"],
                        font=ctk.CTkFont(FONT, 13, "bold" if active else "normal"))

    def _header(self, page, title: str, hint: str) -> None:
        label(page, title, "title").grid(row=0, column=0, sticky="w")
        label(page, hint, "small", wraplength=820).grid(row=1, column=0, sticky="w", pady=(2, 16))

    # ---- utilidades --------------------------------------------------------
    def log(self, text: str) -> None:
        self._append_log([text])

    def _append_log(self, lines: list[str]) -> None:
        """Una sola inserción por lote y recorte a LOG_MAX_LINES para que el Text de Tk no crezca sin límite."""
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

    def notify(self, title: str, message: str, kind: str = "info") -> None:
        """Mensaje emergente, salvo que el modo silencioso detecte pantalla completa."""
        if self.settings.get("auto_quiet_mode") and perf.should_stay_quiet():
            self.log(f"[pospuesto por modo silencioso] {title}: {message}")
            return
        {"info": messagebox.showinfo, "warn": messagebox.showwarning, "error": messagebox.showerror}[kind](
            title, message, parent=self)

    def confirm(self, title: str, message: str) -> bool:
        return messagebox.askyesno(title, message, parent=self, icon="warning")

    def needs_admin(self, action: str) -> bool:
        if self.admin:
            return False
        self.notify("Se necesita Modo Administrador",
                    f"«{action}» modifica el sistema. Cierra WinDriverStudio y ábrelo con clic derecho > "
                    "Ejecutar como administrador.", "warn")
        return True

    def run(self, fn: Callable, *args, on_done: Callable | None = None, change: bool = False,
            change_label: str = "", key: str | None = None, **kwargs) -> None:
        """Lanza una tarea en segundo plano.

        - Una misma tarea (``key``) no se lanza dos veces a la vez (doble clic).
        - Las acciones que modifican el sistema (``change``) son exclusivas entre sí: dos
          instalaciones o reparaciones simultáneas pueden dejar el sistema a medias.
        - Si el switch está activo, antes de la primera modificación se crea un punto de restauración.
        """
        key = key or ("change" if change else getattr(fn, "__qualname__", "tarea"))
        if change and self.needs_admin(change_label or "Esta acción"):
            return
        if self.runner.is_running(key):
            self.log(f"«{change_label or getattr(fn, '__name__', key)}» ya está en marcha.")
            return
        if change and self.runner.is_running("change"):
            self.notify("Espera a que termine", "Ya hay una acción que modifica el sistema en curso. "
                        "Puedes seguir el progreso en el registro o cancelarla.", "warn")
            return
        if change and self.settings.get("create_restore_point") and not self.restore_point_done:
            def chained(log, _fn=fn, _args=args, _kw=kwargs):
                if not bkp.create_restore_point(f"WinDriverStudio: {change_label}"[:60], log):
                    raise RuntimeError("No se pudo crear el punto de restauración y la acción se ha cancelado. "
                                       "Desactiva el switch en Copias de seguridad si quieres continuar sin él.")
                self.restore_point_done = True
                return _fn(*_args, log=log, **_kw)
            self._submit(key, chained, on_done=on_done)
        else:
            self._submit(key, fn, *args, on_done=on_done, **kwargs)

    def _submit(self, key: str, fn, *args, on_done=None, **kwargs) -> None:
        if not self.runner.busy():
            reset_cancel()
        if self.runner.submit(key, fn, *args, on_done=on_done, **kwargs) is not None:
            self.progress.grid()
            self.progress.start()
            self.cancel_btn.grid()

    def _task_finished(self, key: str) -> None:
        """Deja la interfaz coherente aunque la tarea haya fallado o se haya cancelado."""
        if key == "change":
            self.apply_btn.configure(state="normal" if (self.pending_updates or self.pending_runtimes) else "disabled")
        elif key == "quick_scan" and self.home_headline.cget("text") == "Analizando…":
            self.home_headline.configure(text="El análisis no terminó")
            self.home_sub.configure(text="Revisa el registro y vuelve a intentarlo.")

    def cancel_tasks(self) -> None:
        if not self.runner.busy():
            return
        if not self.confirm("Cancelar", "Se detendrán los comandos en curso. Cancelar una instalación a medias "
                                        "puede requerir repetirla. ¿Cancelar?"):
            return
        n = cancel_all()
        self.log(f"Cancelación solicitada ({n} proceso(s) detenidos). Las búsquedas de Windows Update "
                 "terminan por sí solas y su resultado se descarta.")

    def _drain_events(self) -> None:
        pending_logs: list[str] = []
        try:
            for _ in range(EVENTS_PER_TICK):
                ev = self.runner.events.get_nowait()
                kind = ev[0]
                if kind == "log":
                    pending_logs.append(ev[1])
                    continue
                self._append_log(pending_logs)
                pending_logs = []
                if kind == "done":
                    if ev[1]:
                        try:
                            ev[1](ev[2])
                        except Exception as exc:  # noqa: BLE001
                            self.log(f"Error al mostrar el resultado: {exc}")
                elif kind == "error":
                    exc = ev[2]
                    if isinstance(exc, CancelledError):
                        self.log("Operación cancelada.")
                    elif isinstance(exc, AdminRequiredError):
                        self.log(f"Error: {exc}")
                        self.notify("Se necesita Modo Administrador", str(exc), "warn")
                    else:
                        self.log(f"Error: {exc}")
                        self.notify("La acción no se completó", f"{exc}\n\nEl detalle está en el registro.", "error")
                elif kind == "finished":
                    self._task_finished(ev[1])
                    if not self.runner.busy():
                        self.progress.stop()
                        self.progress.grid_remove()
                        self.cancel_btn.grid_remove()
        except queue.Empty:
            pass
        self._append_log(pending_logs)
        self.after(100, self._drain_events)

    def _set_theme(self, value: str) -> None:
        mode = {"Claro": "light", "Oscuro": "dark"}.get(value, "system")
        self.settings.set("appearance_mode", mode)
        ctk.set_appearance_mode(mode)
        self.after(50, self._restyle)

    def _restyle(self) -> None:
        style_tables()
        self._render_devices()
        for table in (self.error_table, self.sig_table):
            table.tree.tag_configure("error", foreground=pick("error"))

    def _bool(self, key: str) -> tk.BooleanVar:
        var = tk.BooleanVar(value=bool(self.settings.get(key)))
        var.trace_add("write", lambda *_: self.settings.set(key, var.get()))
        return var

    def _ask_dir(self, key: str, title: str) -> str | None:
        initial = self.settings.get(key) or str(Path.home())
        path = filedialog.askdirectory(parent=self, title=title, initialdir=initial if os.path.isdir(initial) else None)
        if path:
            self.settings.set(key, path)
        return path or None

    def _on_close(self) -> None:
        if self.runner.busy() and not messagebox.askyesno(
                "Hay tareas en curso", "Si cierras ahora se detendrán los comandos en marcha, y una instalación "
                "o reparación podría quedar a medias. ¿Cerrar de todos modos?", parent=self, icon="warning"):
            return
        if self.settings.load_services_snapshot().get("services") and not messagebox.askyesno(
                "Servicios en pausa", "Hay servicios pausados por el perfil de juego. ¿Salir sin restaurarlos?",
                parent=self):
            return
        self.runner.shutdown()
        self.destroy()

    def _tick_metrics(self) -> None:
        try:
            m = perf.memory_stats()
            self.ram_label.configure(text=f"{m['used_gb']:.1f} de {m['total_gb']:.1f} GB en uso ({m['percent']:.0f} %)")
            self.ram_bar.set(m["percent"] / 100)
            self.ram_bar.configure(progress_color=C["warn"] if m["percent"] > 85 else C["accent"])
            self.home_ram.configure(text=f"{m['percent']:.0f} %")
        except Exception:  # noqa: BLE001 - psutil no disponible
            pass
        self.after(2000, self._tick_metrics)

    # =======================================================================
    # Páginas
    # =======================================================================
    def _page_home(self, page, title) -> None:
        self._header(page, "Estado del equipo",
                     "Analiza dispositivos, controladores y runtimes en un clic. El análisis solo lee; "
                     "nada se instala sin que lo confirmes.")
        hero = ctk.CTkFrame(page, fg_color=C["surface"], corner_radius=12, border_width=1, border_color=C["line"])
        hero.grid(row=2, column=0, sticky="ew")
        hero.grid_columnconfigure(0, weight=1)
        self.home_headline = label(hero, "Sin analizar todavía", "title")
        self.home_headline.grid(row=0, column=0, sticky="w", padx=22, pady=(20, 0))
        self.home_sub = label(hero, "Pulsa «Analizar equipo» para revisar el hardware y las actualizaciones.", "small")
        self.home_sub.grid(row=1, column=0, sticky="w", padx=22)
        actions = row(hero)
        actions.grid(row=2, column=0, sticky="w", padx=22, pady=(16, 20))
        button(actions, "Analizar equipo", self.quick_scan, primary=True, width=170).pack(side="left")
        self.apply_btn = button(actions, "Aplicar recomendaciones", self.quick_apply, width=200, state="disabled")
        self.apply_btn.pack(side="left", padx=10)

        stats = ctk.CTkFrame(page, fg_color="transparent")
        stats.grid(row=3, column=0, sticky="ew", pady=14)
        self.home_stats: dict[str, ctk.CTkLabel] = {}
        for i, (key, text) in enumerate([("devices", "Dispositivos"), ("errors", "Con error"),
                                         ("updates", "Controladores nuevos"), ("runtimes", "Runtimes pendientes")]):
            stats.grid_columnconfigure(i, weight=1)
            cell = ctk.CTkFrame(stats, fg_color=C["surface"], corner_radius=10, border_width=1, border_color=C["line"])
            cell.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            v = label(cell, "—", "title")
            v.grid(row=0, column=0, sticky="w", padx=16, pady=(12, 0))
            label(cell, text, "small").grid(row=1, column=0, sticky="w", padx=16, pady=(0, 12))
            self.home_stats[key] = v
        sec = Section(page, "Memoria")
        sec.grid(row=4, column=0, sticky="ew")
        self.home_ram = label(sec.body, "—", "h2")
        self.home_ram.grid(row=0, column=0, sticky="w")
        self.pending_updates: list[dict] = []
        self.pending_runtimes: list[str] = []

    def quick_scan(self) -> None:
        ignore = self.settings.ignore_list()
        audit = bool(self.settings.get("authenticode_audit"))

        def job(log):
            devices = scan.list_devices(ignore, log)
            try:
                updates = scan.search_driver_updates(ignore, log)
            except Exception as exc:  # noqa: BLE001
                log(f"Windows Update no respondió: {exc}")
                updates = []
            runtimes = rt.audit_runtimes(log)
            signatures = adv.audit_signatures(log) if audit else None
            return devices, updates, runtimes, signatures

        if self.runner.is_running("quick_scan"):
            return
        self.home_headline.configure(text="Analizando…")
        self.home_sub.configure(text="Windows Update puede tardar varios minutos. Puedes seguir usando la app.")
        self.run(job, on_done=self._quick_scan_done, key="quick_scan")

    def _quick_scan_done(self, result) -> None:
        devices, updates, runtimes, signatures = result
        if signatures is not None:
            self.sig_table.load(signatures, "Path",
                                lambda r: "error" if r.get("Category", "").startswith("Sin firma") else "")
            self.sig_table.tree.tag_configure("error", foreground=pick("error"))
        self._set_devices(devices)
        self.updates_table.load(updates, "update_id")
        errors = repair.error_devices(devices)
        self.pending_updates = updates
        self.pending_runtimes = [r["id"] for r in runtimes if r.get("installed") is False or r.get("upgradable")]
        self.runtime_table.load([self._runtime_row(r) for r in runtimes], "id")
        self.home_stats["devices"].configure(text=str(len(devices)))
        self.home_stats["errors"].configure(text=str(len(errors)), text_color=C["error"] if errors else C["ink"])
        self.home_stats["updates"].configure(text=str(len(updates)))
        self.home_stats["runtimes"].configure(text=str(len(self.pending_runtimes)))
        todo = len(errors) + len(updates) + len(self.pending_runtimes)
        if todo == 0:
            self.home_headline.configure(text="Todo al día")
            self.home_sub.configure(text="No hay controladores nuevos, errores de dispositivo ni runtimes pendientes.")
        else:
            self.home_headline.configure(text=f"{todo} {'cosa' if todo == 1 else 'cosas'} por revisar")
            parts = []
            if updates:
                parts.append(f"{len(updates)} controladores en Windows Update")
            if self.pending_runtimes:
                parts.append(f"{len(self.pending_runtimes)} runtimes")
            if errors:
                parts.append(f"{len(errors)} dispositivos con error (ver Reparación)")
            self.home_sub.configure(text=", ".join(parts) + ".")
        self.apply_btn.configure(state="normal" if (updates or self.pending_runtimes) else "disabled")
        self.notify("Análisis terminado", self.home_headline.cget("text"))

    def quick_apply(self) -> None:
        n_upd, n_rt = len(self.pending_updates), len(self.pending_runtimes)
        if not self.confirm("Aplicar recomendaciones",
                            f"Se instalarán {n_upd} controladores de Windows Update y {n_rt} runtimes oficiales."
                            f"{' Antes se creará un punto de restauración.' if self.settings.get('create_restore_point') else ''}"
                            "\n\n¿Continuar?"):
            return
        ids = [u["update_id"] for u in self.pending_updates]
        runtimes = list(self.pending_runtimes)

        def job(log):
            out = {}
            if ids:
                out["drivers"] = scan.install_driver_updates(ids, log)
            if runtimes:
                out["runtimes"] = rt.install_runtimes(runtimes, log)
            return out

        def done(out):
            self.apply_btn.configure(state="normal")
            reboot = out.get("drivers", {}).get("reboot_required")
            self.notify("Recomendaciones aplicadas",
                        "Instalación terminada." + (" Reinicia el equipo para completar." if reboot else ""))
            self.quick_scan()

        self.apply_btn.configure(state="disabled")
        self.run(job, on_done=done, change=True, change_label="Aplicar recomendaciones")
        if not self.runner.is_running("change"):
            self.apply_btn.configure(state="normal")

    # ---- Dispositivos ------------------------------------------------------
    def _page_devices(self, page, title) -> None:
        self._header(page, "Dispositivos", "Inventario de hardware vía WMI. Marca dispositivos para excluirlos "
                                           "de las comprobaciones.")
        sec = Section(page, "Inventario")
        sec.grid(row=2, column=0, sticky="ew")
        bar = row(sec.body)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        button(bar, "Escanear", self.scan_devices, primary=True, width=110).pack(side="left")
        button(bar, "Ignorar / incluir", self.toggle_ignore, width=140).pack(side="left", padx=8)
        button(bar, "Exportar JSON", self.export_inventory, width=120).pack(side="left")
        button(bar, "Abrir inventario", self.import_inventory, width=130).pack(side="left", padx=8)
        self.device_filter = tk.StringVar()
        ctk.CTkEntry(bar, textvariable=self.device_filter, placeholder_text="Filtrar", width=200, height=34,
                     corner_radius=8, border_color=C["line"], fg_color=C["bg"]).pack(side="right")
        self.device_filter.trace_add("write", lambda *_: self._render_devices())
        self.device_table = Table(sec.body, [
            ("name", "Dispositivo", 260), ("class", "Clase", 110), ("manufacturer", "Fabricante", 150),
            ("driver_version", "Versión", 120), ("driver_date", "Fecha", 90), ("error_code", "Estado", 60),
            ("hardware_id", "Hardware ID", 260), ("ignored_text", "Excluido", 70)], height=14)
        self.device_table.grid(row=1, column=0, sticky="ew")

        sec2 = Section(page, "Controladores en Windows Update",
                       "Actualizaciones WHQL publicadas por Microsoft para tu hardware.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        bar2 = row(sec2.body)
        bar2.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        button(bar2, "Buscar", self.search_updates, primary=True, width=100).pack(side="left")
        button(bar2, "Instalar seleccionadas", self.install_updates, width=170).pack(side="left", padx=8)
        self.updates_table = Table(sec2.body, [
            ("title", "Actualización", 380), ("provider", "Proveedor", 140), ("class", "Clase", 100),
            ("date", "Fecha", 90), ("size_mb", "MB", 60)], height=6)
        self.updates_table.grid(row=1, column=0, sticky="ew")

        sec3 = Section(page, "Instalar desde carpeta",
                       "Instala todos los .inf de una carpeta y sus subcarpetas con pnputil /add-driver.")
        sec3.grid(row=4, column=0, sticky="ew")
        button(sec3.body, "Elegir carpeta e instalar", self.install_folder, width=200).grid(row=0, column=0, sticky="w")

    def _set_devices(self, devices) -> None:
        self.devices = devices
        self._render_devices()
        self.error_table.load(repair.error_devices(devices), "device_id", lambda r: "error")

    def _render_devices(self) -> None:
        q = self.device_filter.get().lower().strip() if hasattr(self, "device_filter") else ""
        rows = []
        for d in self.devices:
            if q and q not in f"{d['name']} {d['class']} {d['manufacturer']} {d['hardware_id']}".lower():
                continue
            rows.append(dict(d, ignored_text="Sí" if d.get("ignored") else ""))

        def tag(r):
            if r.get("ignored"):
                return "ignored"
            return "error" if r.get("error_code") not in (0, None) else ""
        self.device_table.load(rows, "device_id", tag)
        self.device_table.tree.tag_configure("error", foreground=pick("error"))
        self.device_table.tree.tag_configure("ignored", foreground=pick("muted"))

    def scan_devices(self) -> None:
        self.run(scan.list_devices, self.settings.ignore_list(), on_done=self._set_devices)

    def toggle_ignore(self) -> None:
        sel = self.device_table.selected()
        if not sel:
            self.notify("Ignorar dispositivo", "Selecciona uno o más dispositivos en la tabla.")
            return
        for d in sel:
            ignored = self.settings.toggle_ignore(d["device_id"])
            for dev in self.devices:
                if dev["device_id"] == d["device_id"]:
                    dev["ignored"] = ignored
            self.log(f"{d['name']}: {'excluido' if ignored else 'incluido de nuevo'}.")
        self._set_devices(self.devices)

    def export_inventory(self) -> None:
        if not self.devices:
            self.notify("Exportar inventario", "Primero escanea los dispositivos.")
            return
        initial = self.settings.get("export_dir")
        Path(initial).mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialdir=initial,
                                            filetypes=[("JSON", "*.json")], title="Guardar inventario")
        if path:
            self.run(scan.export_inventory, self.devices, path,
                     on_done=lambda p: self.notify("Inventario exportado", p))

    def import_inventory(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=[("JSON", "*.json")], title="Abrir inventario")
        if path:
            def done(data):
                self.devices = data["devices"]
                self._render_devices()
                self.log("Mostrando inventario importado (solo lectura). Pulsa «Escanear» para volver al equipo actual.")
            self.run(scan.import_inventory, path, on_done=done)

    def search_updates(self) -> None:
        self.run(scan.search_driver_updates, self.settings.ignore_list(),
                 on_done=lambda ups: self.updates_table.load(ups, "update_id"))

    def install_updates(self) -> None:
        sel = self.updates_table.selected()
        if not sel:
            self.notify("Instalar controladores", "Selecciona las actualizaciones que quieres instalar.")
            return
        if not self.confirm("Instalar controladores", f"Se instalarán {len(sel)} controladores desde Windows Update."):
            return
        self.run(scan.install_driver_updates, [u["update_id"] for u in sel], change=True,
                 change_label="Instalar controladores",
                 on_done=lambda r: self.notify("Instalación terminada", f"{r['installed']} instalados."
                                               + (" Reinicia para completar." if r["reboot_required"] else "")))

    def install_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Carpeta con controladores .inf")
        if folder and self.confirm("Instalar controladores", f"Se instalarán los .inf de:\n{folder}"):
            self.run(scan.install_local_drivers, folder, change=True, change_label="Instalar .inf locales")

    # ---- GPU ---------------------------------------------------------------
    def _page_gpu(self, page, title) -> None:
        self._header(page, "Gráficos", "Controladores oficiales de NVIDIA, AMD o Intel y limpieza de la caché de sombreadores.")
        sec = Section(page, "Tarjeta gráfica")
        sec.grid(row=2, column=0, sticky="ew")
        self.gpu_table = Table(sec.body, [("name", "Adaptador", 320), ("vendor", "Fabricante", 90),
                                          ("driver_version", "Controlador", 140), ("vram_gb", "VRAM GB", 80)],
                               height=3, selectmode="browse")
        self.gpu_table.grid(row=0, column=0, sticky="ew")
        bar = row(sec.body)
        bar.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        button(bar, "Detectar", self.detect_gpu, width=100).pack(side="left")
        label(bar, "Perfil", "small").pack(side="left", padx=(18, 8))
        self.gpu_profile = ctk.CTkSegmentedButton(
            bar, values=["Gaming", "Studio"], command=lambda v: self.settings.set("gpu_profile", v.lower()),
            selected_color=C["accent"], selected_hover_color=C["accent_hover"], unselected_color=C["sunken"],
            fg_color=C["sunken"], text_color=C["ink"], font=ctk.CTkFont(FONT, 12))
        self.gpu_profile.set("Studio" if self.settings.get("gpu_profile") == "studio" else "Gaming")
        self.gpu_profile.pack(side="left")

        sec2 = Section(page, "Instalar o actualizar", "Vía winget con el paquete oficial del fabricante, o con el "
                                                       "instalador descargado de su web.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        self.var_clean = self._bool("gpu_clean_install")
        switch(sec2.body, "Instalación limpia (parámetros oficiales del instalador)", self.var_clean).grid(
            row=0, column=0, sticky="w")
        self.var_shader = self._bool("gpu_clear_shader_cache")
        switch(sec2.body, "Vaciar caché de sombreadores al terminar", self.var_shader).grid(
            row=1, column=0, sticky="w", pady=6)
        bar2 = row(sec2.body)
        bar2.grid(row=2, column=0, sticky="w", pady=(8, 0))
        button(bar2, "Instalar con winget", self.gpu_winget, primary=True, width=160).pack(side="left")
        button(bar2, "Abrir web oficial", self.gpu_open_page, width=140).pack(side="left", padx=8)
        button(bar2, "Ejecutar instalador…", self.gpu_local_installer, width=160).pack(side="left")

        sec3 = Section(page, "Caché de sombreadores", "DirectX, NVIDIA, AMD e Intel la regeneran al abrir cada juego; "
                                                      "vaciarla resuelve tirones y artefactos tras cambiar de controlador.")
        sec3.grid(row=4, column=0, sticky="ew")
        bar3 = row(sec3.body)
        bar3.grid(row=0, column=0, sticky="w")
        button(bar3, "Ver tamaño", lambda: self.run(gpu.shader_cache_summary), width=110).pack(side="left")
        button(bar3, "Vaciar caché", self.clear_shaders, width=120).pack(side="left", padx=8)

        sec4 = Section(page, "Modo seguro y almacén de controladores",
                       "Para desinstalar un controlador gráfico problemático, reinicia en Modo seguro desde las "
                       "opciones oficiales de Windows. El almacén conserva versiones antiguas que puedes retirar.")
        sec4.grid(row=5, column=0, sticky="ew", pady=14)
        bar4 = row(sec4.body)
        bar4.grid(row=0, column=0, sticky="w")
        button(bar4, "Abrir msconfig", lambda: self.run(gpu.open_msconfig), width=130).pack(side="left")
        button(bar4, "Reiniciar en opciones avanzadas", self.advanced_startup, width=230).pack(side="left", padx=8)
        button(bar4, "Buscar paquetes antiguos", self.scan_store, width=190).pack(side="left")
        self.store_table = Table(sec4.body, [("Driver", "Publicado", 90), ("OriginalName", "INF original", 180),
                                             ("ProviderName", "Proveedor", 160), ("ClassName", "Clase", 100),
                                             ("Version", "Versión", 120), ("Date", "Fecha", 90)], height=5)
        self.store_table.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        button(sec4.body, "Eliminar seleccionados", self.remove_store, width=180).grid(row=2, column=0, sticky="w", pady=(8, 0))

    def _gpu_vendor(self) -> str | None:
        sel = self.gpu_table.selected() or self.gpu_table.all_rows()
        dedicated = [g for g in sel if g["vendor"] in ("nvidia", "amd")] or [g for g in sel if g["vendor"] != "other"]
        if not dedicated:
            self.notify("Gráficos", "Pulsa «Detectar» para identificar la tarjeta gráfica.")
            return None
        return dedicated[0]["vendor"]

    def detect_gpu(self) -> None:
        def done(gpus):
            self.gpus = gpus
            self.gpu_table.load(gpus, "pnp_device_id")
        self.run(gpu.detect_gpus, on_done=done)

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
        self.run(job, change=True, change_label="Actualizar controlador gráfico")

    def gpu_open_page(self) -> None:
        vendor = self._gpu_vendor()
        if vendor:
            self.run(gpu.open_official_page, vendor, self.settings.get("gpu_profile", "gaming"))

    def gpu_local_installer(self) -> None:
        vendor = self._gpu_vendor()
        if not vendor:
            return
        path = filedialog.askopenfilename(parent=self, title="Instalador oficial (.exe)", filetypes=[("Instalador", "*.exe")])
        if not path:
            return
        clean, clear = self.var_clean.get(), self.var_shader.get()

        def job(log):
            code = gpu.run_local_installer(path, vendor, clean, self.settings, log)
            if code in (0, 3010) and clear:
                gpu.clear_shader_cache(log)
            return code
        self.run(job, change=True, change_label="Instalar controlador gráfico")

    def clear_shaders(self) -> None:
        if self.confirm("Vaciar caché de sombreadores",
                        "Cierra los juegos abiertos. Los archivos en uso se omiten. ¿Continuar?"):
            self.run(gpu.clear_shader_cache, on_done=lambda r: self.notify(
                "Caché vaciada", f"{r['freed_mb']} MB liberados."))

    def advanced_startup(self) -> None:
        if self.needs_admin("Reiniciar en opciones avanzadas"):
            return
        if self.confirm("Reiniciar ahora", "Guarda tu trabajo. El equipo se reiniciará inmediatamente en las "
                                           "Opciones avanzadas de inicio de Windows."):
            self.run(gpu.reboot_to_advanced_startup)

    def scan_store(self) -> None:
        if self.needs_admin("Leer el almacén de controladores"):
            return

        def job(log):
            obsolete = gpu.find_obsolete_drivers(gpu.list_driver_store(log))
            log(f"{len(obsolete)} paquetes antiguos con una versión más reciente instalada.")
            return obsolete
        self.run(job, on_done=lambda rows: self.store_table.load(rows, "Driver"))

    def remove_store(self) -> None:
        sel = self.store_table.selected()
        if not sel:
            self.notify("Almacén de controladores", "Selecciona los paquetes que quieres eliminar.")
            return
        if self.confirm("Eliminar paquetes", f"Se eliminarán {len(sel)} paquetes antiguos del almacén. "
                                             "Los que estén en uso se conservarán automáticamente."):
            self.run(gpu.remove_driver_packages, [r["Driver"] for r in sel], change=True,
                     change_label="Limpiar almacén", on_done=lambda _: self.scan_store())

    # ---- Runtimes ----------------------------------------------------------
    def _page_runtimes(self, page, title) -> None:
        self._header(page, "Runtimes y sistema", "Redistribuibles oficiales de Microsoft y reparación de archivos de Windows.")
        sec = Section(page, "Runtimes de aplicaciones")
        sec.grid(row=2, column=0, sticky="ew")
        bar = row(sec.body)
        bar.grid(row=0, column=0, sticky="w", pady=(0, 10))
        button(bar, "Comprobar", self.audit_runtimes, primary=True, width=110).pack(side="left")
        button(bar, "Instalar pendientes", self.install_runtimes, width=160).pack(side="left", padx=8)
        self.runtime_table = Table(sec.body, [("name", "Paquete", 280), ("id", "ID de winget", 280),
                                              ("state", "Estado", 180)], height=5)
        self.runtime_table.grid(row=1, column=0, sticky="ew")

        sec2 = Section(page, "Reparar Windows", "DISM repara la imagen del sistema y SFC sustituye archivos dañados. "
                                                "Ejecútalos en este orden. Pueden tardar más de 20 minutos.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        bar2 = row(sec2.body)
        bar2.grid(row=0, column=0, sticky="w")
        button(bar2, "DISM y SFC", lambda: self.run(rt.run_full_repair, change=True, change_label="DISM y SFC"),
               primary=True, width=120).pack(side="left")
        button(bar2, "Solo DISM", lambda: self.run(rt.run_dism_restorehealth, change=True, change_label="DISM"),
               width=100).pack(side="left", padx=8)
        button(bar2, "Solo SFC", lambda: self.run(rt.run_sfc, change=True, change_label="SFC"), width=100).pack(side="left")

    @staticmethod
    def _runtime_row(r) -> dict:
        state = ("Actualización disponible" if r.get("upgradable") else "Instalado" if r.get("installed")
                 else "Desconocido" if r.get("installed") is None else "No instalado")
        return dict(r, state=state)

    def audit_runtimes(self) -> None:
        def done(rows):
            self.pending_runtimes = [r["id"] for r in rows if r.get("installed") is False or r.get("upgradable")]
            self.runtime_table.load([self._runtime_row(r) for r in rows], "id")
        self.run(rt.audit_runtimes, on_done=done)

    def install_runtimes(self) -> None:
        ids = [r["id"] for r in self.runtime_table.selected()] or list(self.pending_runtimes)
        if not ids:
            self.notify("Runtimes", "Pulsa «Comprobar» o selecciona los paquetes que quieres instalar.")
            return
        if self.confirm("Instalar runtimes", "Se instalarán con winget:\n" + "\n".join(ids)):
            self.run(rt.install_runtimes, ids, change=True, change_label="Instalar runtimes",
                     on_done=lambda _: self.audit_runtimes())

    # ---- Copias ------------------------------------------------------------
    def _page_backup(self, page, title) -> None:
        self._header(page, "Copias de seguridad", "Puntos de restauración y copia completa de tus controladores.")
        sec = Section(page, "Punto de restauración")
        sec.grid(row=2, column=0, sticky="ew")
        self.var_rp = self._bool("create_restore_point")
        switch(sec.body, "Crear un punto de restauración antes de aplicar cambios", self.var_rp).grid(
            row=0, column=0, sticky="w")
        button(sec.body, "Crear ahora", self.restore_point_now, width=120).grid(row=1, column=0, sticky="w", pady=(10, 0))

        sec2 = Section(page, "Controladores", "Exporta todos los controladores de terceros a un .zip para "
                                              "reinstalarlos tras formatear o si algo falla.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        self.backup_dir_label = label(sec2.body, f"Destino: {self.settings.get('backup_dir')}", "small")
        self.backup_dir_label.grid(row=0, column=0, sticky="w")
        bar = row(sec2.body)
        bar.grid(row=1, column=0, sticky="w", pady=(10, 0))
        button(bar, "Exportar controladores", self.export_drivers, primary=True, width=180).pack(side="left")
        button(bar, "Cambiar destino", self.change_backup_dir, width=130).pack(side="left", padx=8)
        button(bar, "Restaurar desde .zip", self.restore_drivers, width=160).pack(side="left")

    def restore_point_now(self) -> None:
        if not self.needs_admin("Crear punto de restauración"):
            def done(ok):
                self.restore_point_done = self.restore_point_done or ok
                self.notify("Punto de restauración", "Creado." if ok else "No se pudo crear (revisa el registro).",
                            "info" if ok else "warn")
            self.run(bkp.create_restore_point, "WinDriverStudio: manual", on_done=done)

    def change_backup_dir(self) -> None:
        if self._ask_dir("backup_dir", "Carpeta para las copias"):
            self.backup_dir_label.configure(text=f"Destino: {self.settings.get('backup_dir')}")

    def export_drivers(self) -> None:
        if not self.needs_admin("Exportar controladores"):
            self.run(bkp.export_drivers, self.settings.get("backup_dir"),
                     on_done=lambda p: self.notify("Copia creada", p))

    def restore_drivers(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Copia de controladores", filetypes=[("Zip", "*.zip")],
                                          initialdir=self.settings.get("backup_dir"))
        if path and self.confirm("Restaurar controladores", f"Se reinstalarán los controladores de:\n{path}"):
            self.run(bkp.restore_drivers, path, change=True, change_label="Restaurar controladores")

    # ---- Reparación --------------------------------------------------------
    def _page_repair(self, page, title) -> None:
        self._header(page, "Reparación", "Soluciones rápidas para los fallos más comunes de hardware.")
        sec = Section(page, "Dispositivos con error")
        sec.grid(row=2, column=0, sticky="ew")
        self.error_table = Table(sec.body, [("name", "Dispositivo", 260), ("error_code", "Código", 60),
                                            ("error_text", "Qué significa", 420)], height=5)
        self.error_table.grid(row=0, column=0, sticky="ew")
        bar = row(sec.body)
        bar.grid(row=1, column=0, sticky="w", pady=(10, 0))
        button(bar, "Reiniciar seleccionado", self.restart_selected, primary=True, width=180).pack(side="left")
        button(bar, "Buscar cambios de hardware", lambda: self.run(repair.scan_hardware_changes, change=True,
                                                                   change_label="Buscar cambios de hardware"),
               width=210).pack(side="left", padx=8)
        button(bar, "Actualizar lista", self.scan_devices, width=130).pack(side="left")

        sec2 = Section(page, "Arreglos rápidos")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        quick = [
            ("Sin sonido", "Reinicia los servicios de audio de Windows.", "Reiniciar audio",
             lambda: self.run(repair.restart_audio, change=True, change_label="Reiniciar audio")),
            ("Sin conexión", "Vacía la caché DNS, restablece Winsock y reinicia los adaptadores.", "Restablecer red",
             self.reset_network),
            ("Pantalla o monitor raro", "Reinicia la tarjeta gráfica para releer la configuración del monitor. "
                                        "La pantalla parpadeará.", "Refrescar pantalla", self.refresh_display),
        ]
        for i, (t, hint, btn, cmd) in enumerate(quick):
            r = ctk.CTkFrame(sec2.body, fg_color="transparent")
            r.grid(row=i, column=0, sticky="ew", pady=4)
            r.grid_columnconfigure(0, weight=1)
            label(r, t, "body").grid(row=0, column=0, sticky="w")
            label(r, hint, "small").grid(row=1, column=0, sticky="w")
            button(r, btn, cmd, width=160).grid(row=0, column=1, rowspan=2, sticky="e")

        sec3 = Section(page, "Dispositivos desconectados", "Restos de USB, monitores o adaptadores que ya no "
                                                           "están conectados. Quitarlos es seguro: Windows los "
                                                           "vuelve a detectar si los conectas.")
        sec3.grid(row=4, column=0, sticky="ew")
        bar3 = row(sec3.body)
        bar3.grid(row=0, column=0, sticky="w", pady=(0, 10))
        button(bar3, "Buscar", lambda: self.run(repair.list_disconnected_devices,
                                                on_done=lambda r: self.ghost_table.load(r, "device_id")),
               primary=True, width=100).pack(side="left")
        button(bar3, "Quitar seleccionados", self.remove_ghosts, width=170).pack(side="left", padx=8)
        self.ghost_table = Table(sec3.body, [("name", "Dispositivo", 300), ("class", "Clase", 120),
                                             ("device_id", "Instance ID", 360)], height=6)
        self.ghost_table.grid(row=1, column=0, sticky="ew")

    def restart_selected(self) -> None:
        sel = self.error_table.selected()
        if not sel:
            self.notify("Reiniciar dispositivo", "Selecciona un dispositivo con error.")
            return

        def job(log):
            return [repair.restart_device(d["device_id"], log) for d in sel]
        self.run(job, change=True, change_label="Reiniciar dispositivo", on_done=lambda _: self.scan_devices())

    def reset_network(self) -> None:
        if self.confirm("Restablecer red", "Perderás la conexión unos segundos. Después conviene reiniciar el equipo."):
            self.run(repair.reset_network, change=True, change_label="Restablecer red")

    def refresh_display(self) -> None:
        if self.confirm("Refrescar pantalla", "La pantalla se quedará en negro unos segundos. ¿Continuar?"):
            self.run(repair.refresh_displays, change=True, change_label="Refrescar pantalla")

    def remove_ghosts(self) -> None:
        sel = self.ghost_table.selected()
        if not sel:
            self.notify("Dispositivos desconectados", "Selecciona los dispositivos que quieres quitar.")
            return
        if self.confirm("Quitar dispositivos", f"Se quitarán {len(sel)} dispositivos no presentes."):
            self.run(repair.remove_devices, [d["device_id"] for d in sel], change=True,
                     change_label="Quitar dispositivos desconectados",
                     on_done=lambda _: self.run(repair.list_disconnected_devices,
                                                on_done=lambda r: self.ghost_table.load(r, "device_id")))

    # ---- Rendimiento -------------------------------------------------------
    def _page_performance(self, page, title) -> None:
        self._header(page, "Rendimiento", "Pausa servicios opcionales mientras juegas y restáuralos con un clic.")
        sec = Section(page, "Servicios en pausa durante la partida",
                      "Solo se detienen; su tipo de inicio no cambia. El estado original se guarda para restaurarlo.")
        sec.grid(row=2, column=0, sticky="ew")
        chosen = set(self.settings.get("performance_services", []))
        self.service_vars: dict[str, tk.BooleanVar] = {}
        for i, (name, desc) in enumerate(perf.OPTIONAL_SERVICES.items()):
            var = tk.BooleanVar(value=name in chosen)
            var.trace_add("write", lambda *_: self.settings.set(
                "performance_services", [n for n, v in self.service_vars.items() if v.get()]))
            self.service_vars[name] = var
            ctk.CTkCheckBox(sec.body, text=desc, variable=var, font=ctk.CTkFont(FONT, 13), text_color=C["ink"],
                            fg_color=C["accent"], hover_color=C["accent_hover"], border_color=C["line"],
                            corner_radius=4).grid(row=i // 2, column=i % 2, sticky="w", pady=4, padx=(0, 24))
        bar = row(sec.body)
        bar.grid(row=10, column=0, columnspan=2, sticky="w", pady=(12, 0))
        button(bar, "Empezar sesión de juego", self.pause_services, primary=True, width=190).pack(side="left")
        button(bar, "Restaurar servicios", self.restore_services, width=160).pack(side="left", padx=8)

        sec2 = Section(page, "Memoria")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        self.ram_label = label(sec2.body, "—", "body")
        self.ram_label.grid(row=0, column=0, sticky="w")
        self.ram_bar = ctk.CTkProgressBar(sec2.body, height=8, progress_color=C["accent"], fg_color=C["sunken"])
        self.ram_bar.grid(row=1, column=0, sticky="ew", pady=8)
        self.ram_bar.set(0)
        button(sec2.body, "Recortar memoria de mis apps", lambda: self.run(perf.trim_user_working_sets),
               width=220).grid(row=2, column=0, sticky="w")
        label(sec2.body, "Libera memoria de trabajo de tus procesos. Windows recupera lo que necesite; "
                         "el efecto es temporal.", "small").grid(row=3, column=0, sticky="w", pady=(4, 0))

        sec3 = Section(page, "Modo silencioso")
        sec3.grid(row=4, column=0, sticky="ew")
        self.var_quiet = self._bool("auto_quiet_mode")
        switch(sec3.body, "Posponer avisos de la app cuando haya un juego o presentación a pantalla completa",
               self.var_quiet).grid(row=0, column=0, sticky="w")

    def restore_services(self) -> None:
        if not self.needs_admin("Restaurar servicios"):
            self.run(perf.restore_services, self.settings)

    def pause_services(self) -> None:
        names = [n for n, v in self.service_vars.items() if v.get()]
        if not names:
            self.notify("Sesión de juego", "Marca al menos un servicio.")
            return
        if not self.needs_admin("Pausar servicios"):
            self.run(perf.pause_services, names, self.settings)

    # ---- Avanzado ----------------------------------------------------------
    def _page_advanced(self, page, title) -> None:
        self._header(page, "Avanzado", "Interrupciones MSI de dispositivos PCIe y verificación de firmas de controladores.")
        sec = Section(page, "Interrupciones MSI", "Message Signaled Interrupts. Cambiar estos valores puede impedir que "
                                                  "un dispositivo funcione: se guarda una copia .reg antes de cada cambio "
                                                  "y hay que reiniciar para aplicarlo.")
        sec.grid(row=2, column=0, sticky="ew")
        button(sec.body, "Leer dispositivos PCIe", lambda: self.run(
            adv.list_msi_devices, on_done=lambda r: self.msi_table.load(
                [dict(d, msi_text={True: "Activo", False: "Inactivo", None: "Predeterminado"}[d["msi_supported"]])
                 for d in r], "reg_path")), primary=True, width=180).grid(row=0, column=0, sticky="w", pady=(0, 10))
        self.msi_table = Table(sec.body, [("name", "Dispositivo", 320), ("msi_text", "MSI", 110),
                                          ("message_limit", "Límite msg.", 90), ("priority", "Prioridad", 100),
                                          ("device_id", "ID", 300)], height=8, selectmode="browse")
        self.msi_table.grid(row=1, column=0, sticky="ew")
        bar = row(sec.body)
        bar.grid(row=2, column=0, sticky="w", pady=(10, 0))
        self.var_msi = tk.BooleanVar(value=True)
        switch(bar, "MSI activado", self.var_msi).pack(side="left")
        label(bar, "Prioridad", "small").pack(side="left", padx=(18, 8))
        self.msi_priority = ctk.CTkOptionMenu(bar, values=list(adv.PRIORITIES.values()), width=130, height=32,
                                              fg_color=C["sunken"], button_color=C["line"], text_color=C["ink"],
                                              button_hover_color=C["line"], font=ctk.CTkFont(FONT, 12))
        self.msi_priority.set("Sin definir")
        self.msi_priority.pack(side="left")
        button(bar, "Aplicar", self.apply_msi, width=90).pack(side="left", padx=(12, 8))
        button(bar, "Exportar .reg", self.export_msi, width=110).pack(side="left")

        sec2 = Section(page, "Firmas de controladores", "Comprueba con Get-AuthenticodeSignature si cada controlador "
                                                        "está certificado por Microsoft (WHQL), firmado por el "
                                                        "fabricante o sin firma.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        self.var_auth = self._bool("authenticode_audit")
        switch(sec2.body, "Incluir la auditoría de firmas en «Analizar equipo»", self.var_auth).grid(row=0, column=0, sticky="w")
        button(sec2.body, "Auditar ahora", self.audit_signatures, primary=True, width=130).grid(
            row=1, column=0, sticky="w", pady=10)
        self.sig_table = Table(sec2.body, [("Name", "Controlador", 260), ("Category", "Firma", 170),
                                           ("Signer", "Firmante", 330), ("Path", "Archivo", 260)], height=8)
        self.sig_table.grid(row=2, column=0, sticky="ew")

    def _selected_msi(self) -> dict | None:
        sel = self.msi_table.selected()
        if not sel:
            self.notify("MSI", "Selecciona un dispositivo PCIe.")
            return None
        return sel[0]

    def apply_msi(self) -> None:
        dev = self._selected_msi()
        if not dev:
            return
        if self.confirm("Configurar MSI", f"{dev['name']}\n\nMSI: {'activado' if self.var_msi.get() else 'desactivado'}"
                                          f"\nPrioridad: {self.msi_priority.get()}\n\nSe guardará una copia .reg. "
                                          "Reinicia para aplicar."):
            self.run(adv.set_msi, dev["reg_path"], self.var_msi.get(), self.msi_priority.get(),
                     self.settings.get("backup_dir"), change=True, change_label="Configurar MSI")

    def export_msi(self) -> None:
        dev = self._selected_msi()
        if dev:
            self.run(adv.backup_interrupt_settings, dev["reg_path"], self.settings.get("backup_dir"),
                     on_done=lambda p: self.notify("Copia .reg", p))

    def audit_signatures(self) -> None:
        def tag(r):
            return "error" if r.get("Category", "").startswith("Sin firma") else ""

        def done(rows):
            self.sig_table.load(rows, "Path", tag)
            self.sig_table.tree.tag_configure("error", foreground=pick("error"))
        self.run(adv.audit_signatures, on_done=done)

    # ---- Ajustes -----------------------------------------------------------
    def _page_settings(self, page, title) -> None:
        self._header(page, "Ajustes", "Preferencias guardadas en config/user_settings.json.")
        sec = Section(page, "Paquetes gráficos en winget",
                      "ID del paquete oficial de cada fabricante y parámetros de instalación limpia de su instalador.")
        sec.grid(row=2, column=0, sticky="ew")
        self.winget_entries: dict[str, tuple[ctk.CTkEntry, ctk.CTkEntry]] = {}
        for i, vendor in enumerate(("nvidia", "amd", "intel")):
            label(sec.body, vendor.upper() if vendor != "intel" else "Intel", "body").grid(row=i, column=0, sticky="w", pady=4)
            e1 = ctk.CTkEntry(sec.body, width=300, height=32, corner_radius=8, border_color=C["line"], fg_color=C["bg"])
            e1.insert(0, self.settings.get(f"gpu_winget_ids.{vendor}") or "")
            e1.grid(row=i, column=1, padx=8, pady=4)
            e2 = ctk.CTkEntry(sec.body, width=220, height=32, corner_radius=8, border_color=C["line"], fg_color=C["bg"],
                              placeholder_text="Parámetros limpios")
            e2.insert(0, self.settings.get(f"gpu_clean_install_args.{vendor}") or "")
            e2.grid(row=i, column=2, pady=4)
            self.winget_entries[vendor] = (e1, e2)
        bar = row(sec.body)
        bar.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 0))
        button(bar, "Guardar", self.save_winget, primary=True, width=100).pack(side="left")
        button(bar, "Buscar IDs del fabricante", self.lookup_winget, width=190).pack(side="left", padx=8)

        sec2 = Section(page, "Generar ejecutable", "Empaqueta la app con PyInstaller en la carpeta dist/.")
        sec2.grid(row=3, column=0, sticky="ew", pady=14)
        self.var_onefile = self._bool("pyinstaller.onefile")
        self.var_windowed = self._bool("pyinstaller.windowed")
        self.var_uac = self._bool("pyinstaller.uac_admin")
        switch(sec2.body, "Un solo archivo (--onefile)", self.var_onefile).grid(row=0, column=0, sticky="w", pady=3)
        switch(sec2.body, "Sin ventana de consola (--windowed)", self.var_windowed).grid(row=1, column=0, sticky="w", pady=3)
        switch(sec2.body, "Pedir permisos de administrador al abrir (--uac-admin)", self.var_uac).grid(
            row=2, column=0, sticky="w", pady=3)
        button(sec2.body, "Generar .exe", lambda: self.run(adv.build_executable, {
            "onefile": self.var_onefile.get(), "windowed": self.var_windowed.get(), "uac_admin": self.var_uac.get()},
            str(PROJECT_ROOT)), primary=True, width=130).grid(row=3, column=0, sticky="w", pady=(10, 0))

        sec3 = Section(page, "Carpetas")
        sec3.grid(row=4, column=0, sticky="ew")
        self.dir_labels: dict[str, ctk.CTkLabel] = {}
        for i, (key, text) in enumerate([("backup_dir", "Copias de seguridad"), ("export_dir", "Informes")]):
            label(sec3.body, text, "body").grid(row=i, column=0, sticky="w", pady=4)
            lbl = label(sec3.body, self.settings.get(key), "small")
            lbl.grid(row=i, column=1, sticky="w", padx=12)
            self.dir_labels[key] = lbl
            button(sec3.body, "Cambiar", lambda k=key: self._change_dir(k), width=90).grid(row=i, column=2, pady=4)

    def _change_dir(self, key: str) -> None:
        if self._ask_dir(key, "Elegir carpeta"):
            self.dir_labels[key].configure(text=self.settings.get(key))
            if key == "backup_dir":
                self.backup_dir_label.configure(text=f"Destino: {self.settings.get(key)}")

    def save_winget(self) -> None:
        values = {}
        try:
            for vendor, (e1, e2) in self.winget_entries.items():
                package_id = e1.get().strip()
                values[vendor] = (gpu.validate_winget_id(vendor, package_id) if package_id else "",
                                  " ".join(gpu.validate_installer_args(e2.get())))
        except ValueError as exc:
            self.notify("Ajuste no válido", str(exc), "warn")
            return
        for vendor, (package_id, args) in values.items():
            self.settings.set(f"gpu_winget_ids.{vendor}", package_id)
            self.settings.set(f"gpu_clean_install_args.{vendor}", args)
        self.log("Ajustes de paquetes gráficos guardados.")

    def lookup_winget(self) -> None:
        def job(log):
            for vendor in ("nvidia", "amd", "intel"):
                log(f"— {vendor.upper()} —")
                for pkg in gpu.winget_search_vendor(vendor, lambda _m: None)[:12]:
                    log(f"  {pkg['id']}   {pkg['name']} {pkg['version']}")
            return True
        self.run(job)


def run_app(settings: SettingsManager) -> None:
    ctk.set_default_color_theme("blue")
    app = WinDriverStudioApp(settings)
    app.mainloop()
