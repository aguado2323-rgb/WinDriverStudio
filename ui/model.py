"""Modelo de vista: decide qué se muestra y cómo se explica, sin depender de Tk ni de Windows.

Todo lo que ve el usuario sale de aquí en lenguaje sencillo; la interfaz solo lo pinta.
"""
from __future__ import annotations

import datetime as dt
import re
from urllib.parse import quote_plus
from dataclasses import dataclass, field
from typing import Any

from core import explain

SHORT_STATUS = {"error": "No funciona", "warning": "Atención", "info": "Desconectado", "update": "Actualización",
                "ok": "Funciona bien", "ignored": "Excluido"}
SEVERITY_RANK = {"error": 0, "warning": 1, "update": 2, "info": 3, "ok": 4, "ignored": 5}


@dataclass
class DeviceView:
    raw: dict[str, Any]
    status: str                       # error | warning | info | update | ok | ignored
    status_text: str
    category: str
    icon: str
    problem: explain.Problem | None = None
    updates: list[dict[str, Any]] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.raw.get("device_id", "")

    @property
    def name(self) -> str:
        return explain.clean_name(self.raw.get("name") or "") or "Dispositivo sin nombre"


@dataclass
class Finding:
    severity: str          # error | warning | update | info
    title: str
    text: str
    action: str            # texto del botón
    target: str            # "device:<id>" | "page:<clave>"
    icon: str = "device"


@dataclass
class Node:
    key: str
    icon: str
    title: str
    subtitle: str
    status: str
    target: str = ""


def _match_updates(device: dict[str, Any], updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {h.upper() for h in device.get("hardware_ids") or []}
    dev_id = (device.get("device_id") or "").upper()
    out = []
    for u in updates:
        hw = (u.get("hardware_id") or "").upper()
        if hw and (hw in ids or dev_id.startswith(hw + "\\") or dev_id.startswith(hw + "&")):
            out.append(u)
    return out


def classify(devices: list[dict[str, Any]], updates: list[dict[str, Any]]) -> list[DeviceView]:
    views = []
    for d in devices:
        cat, icon = explain.category(d.get("class", ""), d.get("name", ""))
        matched = _match_updates(d, updates)
        problem = explain.problem_for(d.get("error_code"))
        if d.get("ignored"):
            status = "ignored"
        elif problem:
            status = problem.severity
        elif matched:
            status = "update"
        else:
            status = "ok"
        text = problem.title if problem and status != "ignored" else explain.STATUS[status][0]
        views.append(DeviceView(d, status, text, cat, icon, problem, matched))
    views.sort(key=lambda v: (SEVERITY_RANK[v.status], v.name.lower()))
    return views


def groups(views: list[DeviceView]) -> list[tuple[str, str, list[DeviceView]]]:
    """[(categoría, icono, dispositivos)] en un orden pensado para personas."""
    by: dict[str, list[DeviceView]] = {}
    for v in views:
        by.setdefault(v.category, []).append(v)
    order = {name: i for i, name in enumerate(explain.CATEGORY_ORDER)}
    out = []
    for name in sorted(by, key=lambda n: (min(SEVERITY_RANK[v.status] for v in by[n]), order.get(n, 99))):
        icon = next((v.icon for v in by[name] if v.icon != "device"), "device")
        out.append((name, icon, by[name]))
    return out


def findings(views: list[DeviceView], runtimes: list[dict[str, Any]] | None,
             unmatched_updates: list[dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for v in views:
        if v.status in ("error", "warning") and v.problem:
            out.append(Finding(v.status, f"{v.name}: {v.problem.title.lower()}", v.problem.meaning,
                               "Ver qué hacer", f"device:{v.id}", v.icon))
    for v in views:
        if v.status == "update":
            out.append(Finding("update", f"{v.name}: hay un controlador nuevo",
                               "Funciona, pero Microsoft ha aprobado una versión más reciente. Suele corregir fallos "
                               "y mejorar el rendimiento.", "Ver la actualización", f"device:{v.id}", v.icon))
    for u in unmatched_updates:
        out.append(Finding("update", f"Controlador nuevo: {u.get('model') or u.get('title')}",
                           "Windows Update ofrece una versión más reciente aprobada por Microsoft.",
                           "Ver actualizaciones", "page:equipo", "package"))
    pending = [r for r in (runtimes or []) if r.get("installed") is False or r.get("upgradable")]
    if pending:
        names = ", ".join(r["name"] for r in pending)
        out.append(Finding("update", "Un paquete que usan los juegos y programas" if len(pending) == 1 else
                           f"{len(pending)} paquetes que usan los juegos y programas",
                           f"{names}. {explain.GLOSSARY['runtime']}", "Ver en Sistema", "page:sistema", "package"))
    gone = [v for v in views if v.status == "info" and not v.raw.get("ignored")]
    if gone:
        out.append(Finding("info", "Un aparato que ya no está conectado" if len(gone) == 1 else
                           f"{len(gone)} aparatos que ya no están conectados",
                           "Windows recuerda aparatos que conectaste alguna vez (pendrives, mandos, auriculares). "
                           "No es un problema; si quieres, puedes limpiarlos.", "Ver en Reparar", "page:reparar", "usb"))
    return out


def headline(views: list[DeviceView], items: list[Finding], scanned: bool) -> tuple[str, str]:
    if not scanned:
        return "Revisando tu equipo…", "Esto solo mira; no cambia nada."
    errors = sum(1 for f in items if f.severity in ("error", "warning"))
    updates = sum(1 for f in items if f.severity == "update")
    if not errors and not updates:
        return "Todo funciona bien", f"Hemos revisado {len(views)} piezas y aparatos. No hace falta hacer nada."
    parts = []
    if errors:
        parts.append(f"{errors} {'pieza no funciona bien' if errors == 1 else 'piezas no funcionan bien'}")
    if updates:
        parts.append(f"{updates} {'actualización disponible' if updates == 1 else 'actualizaciones disponibles'}")
    title = " y ".join(parts).capitalize()
    return title, f"Hemos revisado {len(views)} piezas y aparatos. Abajo te explicamos cada cosa y qué hacer."


def _worst(views: list[DeviceView]) -> str:
    return min((v.status for v in views), key=lambda s: SEVERITY_RANK[s], default="ok")


def _short_status(views: list[DeviceView], fallback: str) -> tuple[str, str]:
    s = _worst(views)
    return s, {"error": "No funciona bien", "warning": "Necesita atención", "update": "Hay una versión nueva"}.get(s, fallback)


def overview(hw: dict[str, Any], views: list[DeviceView]) -> dict[str, list[Node] | Node]:
    """Nodos del esquema: CPU y memoria, piezas conectadas al procesador y a la placa."""
    by_id = {v.id.upper(): v for v in views}

    def pick(device_id: str) -> list[DeviceView]:
        v = by_id.get((device_id or "").upper())
        return [v] if v else []

    cpu = hw.get("cpu") or {}
    ram = hw.get("ram") or {}
    board = hw.get("board") or {}
    sub = []
    if cpu.get("cores"):
        sub.append(f"{cpu['cores']} núcleos")
    nodes: dict[str, Any] = {
        "cpu": Node("cpu", "cpu", explain.clean_name(cpu.get("name", "Procesador")), ", ".join(sub) or "Procesador", "ok"),
        "ram": Node("ram", "ram", f"{ram.get('total_gb', '?')} GB de memoria",
                    f"{ram['speed']} MHz" if ram.get("speed") else "Memoria RAM", "ok"),
        "board": Node("board", "board", "Placa base",
                      " ".join(x for x in (explain.clean_maker(board.get("manufacturer", "")), board.get("product", "")) if x)
                      or "Placa base",
                      _worst([v for v in views if v.category == "Placa base"]), "group:Placa base"),
        "left": [], "right": [],
    }
    for g in hw.get("gpus") or []:
        vs = pick(g.get("device_id", ""))
        st, txt = _short_status(vs, "Funciona bien")
        nodes["left"].append(Node(g.get("device_id", "gpu"), "gpu", explain.clean_name(g.get("name", "Tarjeta gráfica")), txt, st,
                                  f"device:{g.get('device_id', '')}"))
    disks = hw.get("disks") or []
    if disks:
        vs = [v for d in disks for v in pick(d.get("device_id", ""))]
        st, _ = _short_status(vs, "")
        total = sum(d.get("size_gb", 0) for d in disks)
        title = disks[0]["name"] if len(disks) == 1 else f"{len(disks)} discos"
        nodes["left"].append(Node("disks", "ssd", title, f"{total} GB en total" if st == "ok" else _short_status(vs, "")[1],
                                  st, "group:Discos"))
    for n in (hw.get("net") or [])[:2]:
        vs = pick(n.get("device_id", ""))
        st, txt = _short_status(vs, "Conectado" if n.get("connected") else "Sin conexión")
        label = "Wi-Fi" if n.get("kind") == "wifi" else "Ethernet (cable)"
        nodes["right"].append(Node(n.get("device_id", label), "wifi" if n.get("kind") == "wifi" else "ethernet",
                                   label, txt, st, f"device:{n.get('device_id', '')}"))
    audio = hw.get("audio") or []
    if audio:
        vs = [v for a in audio for v in pick(a.get("device_id", ""))]
        st, txt = _short_status(vs, "Funciona bien")
        nodes["right"].append(Node("audio", "audio", "Sonido", txt, st,
                                   f"device:{audio[0]['device_id']}" if len(audio) == 1 else "group:Sonido"))
    usb = [v for v in views if v.category in ("USB", "Teclado, ratón y mandos") and v.status != "info"]
    st, txt = _short_status(usb, "Funcionan bien")
    nodes["right"].append(Node("usb", "usb", f"{len(usb)} aparatos USB", txt, st, "group:USB"))
    return nodes


def device_facts(v: DeviceView, today: dt.date | None = None) -> list[tuple[str, str, str]]:
    """(dato, valor, explicación corta) para la ficha. La explicación puede ir vacía."""
    from core.scanner_engine import CM_ERROR_CODES

    today = today or dt.date.today()
    r = v.raw
    code = r.get("error_code")
    official = CM_ERROR_CODES.get(int(code), "") if code is not None else ""
    rows = [
        ("Tipo", v.category, ""),
        ("Fabricante", r.get("manufacturer") or r.get("driver_provider") or "Desconocido", ""),
        ("Versión del controlador", r.get("driver_version") or "Sin controlador",
         "El número sirve para comparar con la versión que ofrece el fabricante."),
        ("Fecha del controlador", explain.plain_date(r.get("driver_date", "")),
         explain.age_hint(r.get("driver_date", ""), today.year)),
        ("Firma digital", explain.signer_text(r.get("signed"), r.get("signer", "")), explain.GLOSSARY["whql"]
         if "WHQL" in explain.signer_text(r.get("signed"), r.get("signer", "")) else ""),
        ("Código de Windows", f"{code}: {official}" if code not in (None, 0) else "0: funciona correctamente",
         "Es el número que da el Administrador de dispositivos. Útil si buscas ayuda en Internet."),
        ("ID de hardware", r.get("hardware_id") or "—", explain.GLOSSARY["id_hardware"]),
        ("ID de instancia", r.get("device_id") or "—", "Identifica esta pieza concreta dentro de tu equipo."),
        ("Archivo del controlador", r.get("inf_name") or "—", ""),
    ]
    return rows


def technical_text(v: DeviceView) -> str:
    """Bloque para copiar y pegar al pedir ayuda."""
    lines = [v.name, f"Estado: {v.status_text}"]
    lines += [f"{k}: {val}" for k, val, _ in device_facts(v)]
    for u in v.updates:
        lines.append(f"Actualización disponible: {u.get('title')} ({u.get('date')})")
    return "\n".join(lines)


_HW = re.compile(r"(?:VEN|VID)_[0-9A-F]{4}&(?:DEV|PID)_[0-9A-F]{4}", re.I)
SEARCHABLE = {"Fabricante", "Versión del controlador", "Código de Windows", "ID de hardware", "ID de instancia"}


def search_query(v: DeviceView, label: str | None = None, value: str = "") -> str:
    """Búsqueda útil en Google para un dato. Sin dato: el dispositivo y su controlador."""
    if label in ("ID de hardware", "ID de instancia"):
        m = _HW.search(value)
        return f"{m.group(0)} driver" if m else value
    if label == "Código de Windows":
        code = value.split(":")[0].strip()
        return f"{v.name} error código {code} Windows"
    if label == "Versión del controlador":
        return f"{v.name} driver {value}"
    if label == "Fabricante":
        return f"{value} {v.name} driver"
    return f"{v.name} driver"


def google_url(query: str) -> str:
    return "https://www.google.com/search?q=" + quote_plus(query)
