"""Precios: descarga diaria, unidades comparables y catálogo en memoria.

Datos: OpenCesta (github.com/ruvelro/opencesta), licencia ODbL 1.0.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
import re
import tarfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Literal

import httpx
import polars as pl

from equivalencias import plano

log = logging.getLogger("cesta")
DATOS = Path(os.environ.get("CESTA_DATOS", "/datos"))
HISTORICO = int(os.environ.get("CESTA_DIAS_HISTORICO", "35"))
CADA_HORAS = float(os.environ.get("CESTA_REFRESCO_HORAS", "2"))
RELEASES = "https://github.com/ruvelro/opencesta/releases/download/prices-{dia}/prices.tar.gz"
ZONAS = {"mercadona": "mad1", "dia": "es-default", "ahorramas": "madrid"}
Cadena = Literal["mercadona", "dia", "ahorramas"]

# ---------------------------------------------------------------- unidades
_NUM = r"(\d+(?:[.,]\d+)?)"
_MULTI = re.compile(rf"(\d+)\s*(?:uds?\.?\s*)?x\s*{_NUM}\s*(kg|grs?|g|ml|cl|l)\b", re.I)
_PACK = re.compile(r"\bpack[\s-]*(?:de\s*)?(\d+)\b(?!\s*(?:kg|grs?|g|ml|cl|l)\b)", re.I)
_PACK_DE = re.compile(rf"\bpack[\s-]*(?:de\s*)?(\d+)\s+[a-zñáéíóú]+\s+de\s+{_NUM}\s*(kg|grs?|g|ml|cl|l)\b", re.I)
_SIMPLE = re.compile(rf"(?<![\w.,]){_NUM}\s*(kg|kilos?|grs?|g|ml|cl|litros?|l)\b(?!['’])", re.I)
_LAVADOS = re.compile(r"(\d+)\s*(?:lavados?|lav)\b", re.I)
_UDS = re.compile(r"(\d+)\s*(?:unidades|uds?\.?|u|rollos|pañales)(?![\w])", re.I)
_A_BASE = {"kg": (1, "kg"), "kilo": (1, "kg"), "kilos": (1, "kg"), "g": (.001, "kg"),
           "gr": (.001, "kg"), "grs": (.001, "kg"), "l": (1, "L"), "litro": (1, "L"),
           "litros": (1, "L"), "cl": (.01, "L"), "ml": (.001, "L")}


def _f(txt: str) -> float:
    return float(txt.replace(",", "."))


def tamano(nombre: str) -> tuple[float, str] | None:
    """Cantidad total que declara el nombre, en kg, L, lavado o ud."""
    if re.match(r"lechuga iceberg", nombre, re.I):  # se vende por pieza
        return 1.0, "ud"
    if m := _LAVADOS.search(nombre):
        return float(m[1]), "lavado"
    if re.search(r"pañal", nombre, re.I):  # los kg son del bebé, no del paquete
        m = _UDS.search(nombre)
        return (float(m[1]), "ud") if m else None
    if re.match(r"bolsas? (de )?basura", nombre, re.I):  # los litros son la capacidad
        m = _UDS.search(nombre)
        return (float(m[1]), "ud") if m else None
    if m := _MULTI.search(nombre) or _PACK_DE.search(nombre):
        factor, base = _A_BASE[m[3].lower()]
        return int(m[1]) * _f(m[2]) * factor, base
    if m := _SIMPLE.search(nombre):
        factor, base = _A_BASE[m[2].lower()]
        # "pack 6 ... 1 L" sin la x es ambiguo (¿total o por unidad?): no se adivina.
        return None if _PACK.search(nombre) else (_f(m[1]) * factor, base)
    if m := _UDS.search(nombre):
        return float(m[1]), "ud"
    if m := re.match(r"(?:papel|film)\b.*?(\d+)\s*m\b", nombre, re.I):
        return float(m[1]), "m"
    if m := _PACK.search(nombre):
        return float(m[1]), "ud"
    return None


def precio_unitario(cadena, nombre, precio, ref, formato) -> tuple[float, str] | None:
    """Precio comparable en €/kg, €/L, €/lavado o €/ud; None si no se puede saber."""
    # El de Ahorramas no es suyo: lo deriva el dataset del nombre, y peor que tamano().
    if ref and formato and cadena != "ahorramas":
        escala = {"kg": (1, "kg"), "L": (1, "L"), "ud": (1, "ud"), "100 ml": (10, "L"),
                  "100 g": (10, "kg"), "dc": (1 / 12, "ud"), "dz": (1 / 12, "ud"),
                  "lv": (1, "lavado"), "lavado": (1, "lavado"), "m": (1, "m")}.get(formato)
        if escala:
            return round(ref * escala[0], 4), escala[1]
    if (t := tamano(nombre)) and t[0] > 0:
        return round(precio / t[0], 4), t[1]
    return None


# ------------------------------------------------------------------- datos
COLUMNAS = ["chain", "sku", "display_name", "category", "unit_price", "reference_price",
            "reference_format", "unit_size", "size_format", "is_discounted", "url", "thumbnail", "brand"]


def _fichero(dia: dt.date) -> Path:
    return DATOS / f"precios-{dia.isoformat()}.parquet"


def descargar(cliente: httpx.Client, dia: dt.date) -> bool:
    """Baja un día y guarda solo las zonas de Madrid. False si ese día no existe."""
    r = cliente.get(RELEASES.format(dia=dia.isoformat()))
    if r.status_code == 404:
        return False
    r.raise_for_status()
    partes = []
    with tarfile.open(fileobj=io.BytesIO(r.content)) as tar:
        for miembro in tar:
            if any(f"chain={c}/zone={z}/" in miembro.name for c, z in ZONAS.items()) \
                    and miembro.name.endswith(".parquet"):
                partes.append(pl.read_parquet(io.BytesIO(tar.extractfile(miembro).read()))
                              .select(COLUMNAS))
    if not partes:
        return False
    tmp = _fichero(dia).with_suffix(".tmp")
    pl.concat(partes, how="vertical_relaxed").write_parquet(tmp)
    tmp.replace(_fichero(dia))
    return True


def dias_locales() -> list[dt.date]:
    return sorted(dt.date.fromisoformat(p.stem[8:]) for p in DATOS.glob("precios-*.parquet"))


def normaliza(txt: str) -> list[str]:
    plano = unicodedata.normalize("NFD", txt.lower())
    plano = "".join(c for c in plano if not unicodedata.combining(c))
    plano = re.sub(r"\btalla\s+(\w+)", r"talla\1", plano)
    salida = []
    for p in re.findall(r"[a-z0-9]+", plano):
        if p in {"de", "del", "la", "el", "los", "las", "con", "y", "en", "para", "a", "al"}:
            continue
        if len(p) > 4 and p.endswith("es") and p[-3] in "rlndjz":
            p = p[:-2]
        elif len(p) > 3 and p.endswith("s"):
            p = p[:-1]
        salida.append(p)
    return salida


MARCA_BLANCA = {"dia": re.compile(r"\bDia\b"),
                "ahorramas": re.compile(r"\b(Alipende|Lanta|Bodyplus)\b", re.I),
                "mercadona": re.compile(r"\b(Hacendado|Bosque Verde|Deliplus)\b", re.I)}


FRESCO = {"Fruta y verdura", "Carne", "Marisco y pescado", "frutas", "verduras", "carnes",
          "pescados-y-mariscos"}


def foto(cadena: str, sku: str) -> str | None:
    if cadena == "dia":  # los packs (504P6) comparten foto con la unidad
        base = re.sub(r"P\d+$", "", sku)
        return f"https://www.dia.es/product_images/{base}/{base}_ISO_0_ES.jpg?imwidth=392"
    return f"foto/{sku}" if cadena == "ahorramas" else None  # la resuelve el servidor


class Catalogo:
    """Última foto de cada cadena, en memoria. Se sustituye entera al refrescar."""

    def __init__(self) -> None:
        self.productos: dict[tuple[str, str], dict] = {}
        self.fechas: dict[str, str] = {}
        self.error: str | None = None
        self.huella: tuple = ()
        self.por_cadena: dict[str, list[dict]] = {}
        self.al_cambiar: list = []

    def cargar(self) -> None:
        dias = dias_locales()
        if tuple(dias) == self.huella:
            return
        productos, fechas = {}, {}
        # Si a una cadena le falta el último día, vale su foto más reciente.
        for dia in reversed(dias[-10:]):
            if len(fechas) == len(ZONAS):
                break
            tabla = pl.read_parquet(_fichero(dia))
            for cadena in set(tabla["chain"]) - set(fechas):
                fechas[cadena] = dia.isoformat()
                for r in tabla.filter(pl.col("chain") == cadena).iter_rows(named=True):
                    productos[(cadena, r["sku"])] = self._ficha(r)
        self.por_cadena = {c: [f for (k, _), f in productos.items() if k == c] for c in ZONAS}
        self.productos, self.fechas, self.huella = productos, fechas, tuple(dias)
        for aviso in self.al_cambiar:
            aviso()

    @staticmethod
    def _ficha(r: dict) -> dict:
        nombre = r["display_name"]
        if r["chain"] == "mercadona" and r["unit_size"]:
            nombre += f" ({r['unit_size']:g} {r['size_format']})"
        pu = precio_unitario(r["chain"], r["display_name"], r["unit_price"],
                             r["reference_price"], r["reference_format"])
        ficha = {"cadena": r["chain"], "sku": r["sku"], "nombre": nombre,
                 "precio": r["unit_price"],
                 "precio_unitario": pu[0] if pu else None,
                 "unidad": f"€/{pu[1]}" if pu else None, "url": r["url"]}
        if r["is_discounted"]:
            ficha["oferta"] = True
        if pu is None:
            ficha["aviso"] = ("formato no indicado; en frescos a granel el precio suele ser por kg"
                              if r["chain"] == "ahorramas" else "formato no indicado")
        if MARCA_BLANCA[r["chain"]].search(r["display_name"]):
            ficha["marca_blanca"] = True
        tam = (round(r["unit_price"] / pu[0], 4), pu[1]) if pu and pu[0] else None
        # El precio por kilo viene redondeado: si el nombre dice el tamaño, manda el nombre.
        for t in (tamano(r["display_name"]),
                  (r["unit_size"], {"l": "L"}.get(r["size_format"], r["size_format"])) if r["unit_size"] else None):
            if tam and t and t[1] == tam[1] and abs(t[0] / tam[0] - 1) < .05:
                tam = (round(t[0], 4), t[1])
                break
        if r.get("category"):  # Ahorramas no publica categorías
            ficha["fresco"] = r["category"] in FRESCO
        ficha["tam"] = tam
        ficha["foto"] = r["thumbnail"] or foto(r["chain"], r["sku"])
        ficha["_marca"] = frozenset(normaliza(r["brand"] or ""))
        ficha["_p"] = plano(r["display_name"])
        ficha["_t"] = normaliza(r["display_name"])
        return ficha


CAT = Catalogo()


def refrescar() -> None:
    DATOS.mkdir(parents=True, exist_ok=True)
    hoy = dt.date.today()
    CAT.cargar()
    try:
        with httpx.Client(timeout=60, follow_redirects=True,
                          headers={"User-Agent": "cesta-casa/1.0"}) as cliente:
            for atras in range(HISTORICO):
                dia = hoy - dt.timedelta(days=atras)
                ausente = DATOS / f"ausente-{dia.isoformat()}"
                if _fichero(dia).exists() or ausente.exists():
                    continue
                if not descargar(cliente, dia) and atras > 3:
                    ausente.touch()  # un hueco antiguo ya no se va a rellenar
                if not CAT.productos:
                    CAT.cargar()  # servir cuanto antes; el histórico puede esperar
        CAT.error = None
    except Exception as e:  # sin red se sigue sirviendo lo último descargado
        CAT.error = f"{type(e).__name__}: {e}"
        log.warning("no se pudo actualizar: %s", CAT.error)
    CAT.cargar()
    limite = hoy - dt.timedelta(days=400)
    for dia in dias_locales():
        if dia < limite:
            _fichero(dia).unlink()


def _bucle() -> None:
    while True:
        refrescar()
        time.sleep(600 if CAT.error else CADA_HORAS * 3600)


def _estado_datos() -> dict:
    salida = {"fecha_precios": CAT.fechas}
    hoy = dt.date.today()
    viejas = [c for c, f in CAT.fechas.items() if (hoy - dt.date.fromisoformat(f)).days > 2]
    if viejas:
        salida["aviso_datos"] = f"precios con más de 2 días en: {', '.join(sorted(viejas))}"
    if faltan := set(ZONAS) - set(CAT.fechas):
        salida["aviso_datos"] = f"sin datos de: {', '.join(sorted(faltan))}"
    return salida


