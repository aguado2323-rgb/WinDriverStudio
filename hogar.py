"""La casa: lista compartida, compras hechas, cesta sugerida y reparto por tiendas."""
from __future__ import annotations

import datetime as dt
import itertools
import json
import math
import os
import re
import sqlite3
import statistics
import threading
from collections import Counter

import httpx
import polars as pl

from catalogo import CAT, DATOS, ZONAS, _fichero, dias_locales, log, normaliza, tamano
from equivalencias import _CLAVE, compra, elegir, encaja, leer, leer_frescos, parecido, plano

CADENAS = {"mercadona": "Mercadona", "dia": "Dia", "ahorramas": "Ahorramas", "lidl": "Lidl",
           "carrefour": "Carrefour", "alcampo": "Alcampo", "hipercor": "Hipercor"}
REGLAS = {r["id"]: r for r in leer() + leer_frescos()}


def _casa_inicial() -> dict:
    """CESTA_CASA="lat,lon,nombre"; sin ella, el centro de Madrid. Se cambia en Ajustes."""
    lat, lon, nombre = (os.environ.get("CESTA_CASA") or "40.4168,-3.7038,Madrid").split(",", 2)
    return {"lat": float(lat), "lon": float(lon), "nombre": nombre}


CON_CATALOGO = (*ZONAS, "lidl")  # las demás se consultan producto a producto
AJUSTES = {
    "cadenas": list(CADENAS), "parada": 3.0, "km": 0.3, "radio": 7.0,
    "casa": _casa_inicial(),
    "tiendas": {},      # cadena -> id de la tienda elegida (si no, la más cercana)
    "km_manual": {},    # cadena -> km si el mapa no la tiene
}
DIAS_EXTERNO = 14  # un precio externo o apuntado a mano caduca

_bd = None
_cerrojo = threading.RLock()


def bd() -> sqlite3.Connection:
    global _bd
    if _bd is None:
        DATOS.mkdir(parents=True, exist_ok=True)
        _bd = sqlite3.connect(DATOS / "hogar.db", check_same_thread=False, isolation_level=None)
        _bd.row_factory = sqlite3.Row
        _bd.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS lista(clave TEXT PRIMARY KEY, cantidad REAL, quien TEXT,
            hecho INTEGER DEFAULT 0, cuando TEXT);
        CREATE TABLE IF NOT EXISTS compras(id INTEGER PRIMARY KEY, fecha TEXT, quien TEXT, total REAL);
        CREATE TABLE IF NOT EXISTS lineas(compra INTEGER, clave TEXT, cantidad REAL, cadena TEXT,
            coste REAL);
        CREATE TABLE IF NOT EXISTS habituales(clave TEXT PRIMARY KEY, dias INTEGER, desde TEXT);
        CREATE TABLE IF NOT EXISTS pospuestos(clave TEXT PRIMARY KEY, hasta TEXT);
        CREATE TABLE IF NOT EXISTS fijadas(clave TEXT, cadena TEXT, sku TEXT, PRIMARY KEY(clave, cadena));
        CREATE TABLE IF NOT EXISTS externos(clave TEXT, cadena TEXT, nombre TEXT, precio REAL, q REAL,
            unidad TEXT, foto TEXT, url TEXT, fecha TEXT, manual INTEGER, PRIMARY KEY(clave, cadena));
        CREATE TABLE IF NOT EXISTS consultas(clave TEXT PRIMARY KEY, fecha TEXT);
        CREATE TABLE IF NOT EXISTS tiendas(id TEXT PRIMARY KEY, cadena TEXT, nombre TEXT, calle TEXT,
            lat REAL, lon REAL);
        CREATE TABLE IF NOT EXISTS fotos(sku TEXT PRIMARY KEY, url TEXT, fecha TEXT);
        CREATE TABLE IF NOT EXISTS varios(k TEXT PRIMARY KEY, v TEXT);
        """)
        if _bd.execute("PRAGMA user_version").fetchone()[0] < 6:  # cambió cómo se pregunta y se mide
            _bd.executescript("DELETE FROM externos WHERE manual=0; DELETE FROM consultas;"
                              "DELETE FROM varios WHERE k='osm_intento';PRAGMA user_version=6;")
    return _bd


def q(sql: str, *args) -> list[sqlite3.Row]:
    with _cerrojo:
        return bd().execute(sql, args).fetchall()


def cambio() -> None:
    """Marca que algo cambió, para que el otro móvil se refresque."""
    q("INSERT INTO varios VALUES('rev','1') ON CONFLICT(k) DO UPDATE SET v=v+1")


def revision() -> int:
    r = q("SELECT v FROM varios WHERE k='rev'")
    return int(r[0]["v"]) if r else 0


def ajustes() -> dict:
    r = q("SELECT v FROM varios WHERE k='ajustes'")
    a = {**AJUSTES, **(json.loads(r[0]["v"]) if r else {})}
    vistas = a.pop("vistas", ["mercadona", "dia", "ahorramas", "carrefour", "alcampo", "hipercor"])
    a["cadenas"] = [c for c in CADENAS if c in a["cadenas"] or c not in vistas]
    return a


def guardar_ajustes(nuevos: dict) -> dict:
    a = ajustes()
    for k, v in nuevos.items():
        if k not in AJUSTES:
            raise ValueError(f"ajuste desconocido: {k}")
        a[k] = v
    a["cadenas"] = [c for c in CADENAS if c in a["cadenas"]]
    if not a["cadenas"]:
        raise ValueError("elige al menos un supermercado")
    for k, tope in (("parada", 50), ("km", 5), ("radio", 25)):
        a[k] = min(max(float(a[k]), 0), tope)
    a["casa"] = {"lat": float(a["casa"]["lat"]), "lon": float(a["casa"]["lon"]),
                 "nombre": str(a["casa"].get("nombre", "Casa"))[:60]}
    a["km_manual"] = {c: float(v) for c, v in a["km_manual"].items() if c in CADENAS and v}
    q("INSERT OR REPLACE INTO varios VALUES('ajustes',?)", json.dumps({**a, "vistas": list(CADENAS)}))
    cambio()
    return a


# ---------------------------------------------------------- equivalencias
_memoria: dict[tuple[str, str], dict | None] = {}


def _al_cambiar_catalogo() -> None:
    _poner_lidl()
    nuevo = {(f"b:{i}", c): elegir(r, CAT.por_cadena.get(c, [])) for i, r in REGLAS.items()
             for c in CON_CATALOGO}
    _memoria.clear()
    _memoria.update(nuevo)


CAT.al_cambiar.append(_al_cambiar_catalogo)


# «g:eritritol:0.2:kg» es «cualquier eritritol de unos 200 g, sea de la marca que sea».
_GENERICA = re.compile(r"g:([^:]{2,60}):(\d+(?:\.\d+)?):(kg|L|ud|lavado|m)")


_LLEVA = r"\b(?:con|sabor|sabores|al|y|sin|en|para)\s+(?:\w+\s+)?"


def _es_lo_que_dice(f: dict, token: str) -> bool:
    """«Tortitas con canela» no es canela; «edulcorante eritritol» sí es eritritol."""
    if token not in f["_t"][:2]:
        return False
    return f["_t"][0] == token or not re.search(_LLEVA + re.escape(token), f["_p"])


def _generico(palabras: list[str], q_: float, unidad: str, cadena: str) -> dict | None:
    """El más barato por kilo, litro o unidad de una cadena, entre los que son eso de verdad."""
    mejor = None
    for f in CAT.por_cadena.get(cadena, []):
        t = f["tam"]
        if not t or t[1] != unidad or not q_ / 2.5 <= t[0] <= q_ * 2.5 or not set(palabras) <= set(f["_t"]):
            continue
        if not _es_lo_que_dice(f, palabras[0]):
            continue
        pos = f["_t"].index(palabras[0])
        # «quinoa con verduras» solo si no hay quinoa a secas
        extra = len((set(f["_t"]) - set(palabras)) & _CLAVE) + bool(
            re.search(r" sabor | con (?!hueso|piel|cascara)", f["_p"]))
        clave = (pos, extra > 0, f["precio_unitario"] * (1 + .15 * abs(math.log(t[0] / q_))))
        if mejor is None or clave < mejor[0]:
            mejor = (clave, f)
    return mejor[1] if mejor else None


def proponer_generico(texto: str) -> str | None:
    """Clave genérica para lo que se busca, si al menos dos cadenas lo tienen."""
    ps = normaliza(texto)
    if not ps or any(len(p) < 3 for p in ps):
        return None
    activas, valen, formas = ajustes()["cadenas"], [], Counter()
    for c in activas:
        for f in CAT.por_cadena.get(c, []):
            hallo = [next((t for t in f["_t"][:6] if t.startswith(p)), None) for p in ps]
            if None in hallo or not f["tam"] or not _es_lo_que_dice(f, hallo[0]):
                continue
            valen.append((tuple(hallo), f))
            formas[tuple(hallo)] += 2 if f["_t"][0] == hallo[0] else 1
    if not valen:
        return None
    exacta = tuple(ps)
    palabras = exacta if exacta in formas else formas.most_common(1)[0][0]
    valen = [f for p, f in valen if p == palabras]
    unidad = Counter(f["tam"][1] for f in valen).most_common(1)[0][0]
    valen = [f for f in valen if f["tam"][1] == unidad]
    if len({f["cadena"] for f in valen}) < 2 or all(f["_t"][0] != palabras[0] for f in valen):
        return None
    q_ = statistics.median(f["tam"][0] for f in valen)
    q_ = float(f"{q_:.2g}")
    nombre = " ".join(_como_se_escribe(p, valen) for p in palabras)
    clave = f"g:{nombre}:{q_:g}:{unidad}"
    return clave if _GENERICA.fullmatch(clave) and sum(
        _generico(list(palabras), q_, unidad, c) is not None for c in CON_CATALOGO) >= 2 else None


def _como_se_escribe(token: str, fichas: list[dict]) -> str:
    """La palabra con sus tildes, tal como la ponen los supermercados."""
    v = Counter(w for f in fichas for w in re.findall(r"[^\W\d_]+", f["nombre"].lower())
                if normaliza(w) == [token])
    return min(v, key=lambda w: (-v[w], len(w))) if v else token


def _origen(clave: str) -> dict | None:
    """Ficha de un producto concreto: 'p:cadena:sku'."""
    _, cadena, sku = clave.split(":", 2)
    return CAT.productos.get((cadena, sku))


def existe(clave: str) -> bool:
    if clave.startswith("b:"):
        return clave[2:] in REGLAS
    if clave.startswith("p:") and clave.count(":") >= 2:
        return _origen(clave) is not None
    if clave.startswith("g:"):
        return _GENERICA.fullmatch(clave) is not None
    return clave.startswith("t:") and 2 < len(clave) <= 80


def describe(clave: str) -> dict:
    if clave.startswith("b:") and (r := REGLAS.get(clave[2:])):
        # Los frescos se piden y comparan por kilos: la cantidad de la lista son kg.
        return {"nombre": r["nombre"], "categoria": r["categoria"],
                "cantidad": 1 if r["granel"] else r["cantidad"], "unidad": r["unidad"],
                "granel": r["granel"], "dias": r["dias"], "defecto": r["cantidad"] if r["granel"] else 1}
    if clave.startswith("p:") and (f := _origen(clave)):
        t = f["tam"] or (None, None)
        if f.get("fresco") and t[1] == "kg":  # carne, pescado, fruta y verdura sueltas: por kilos
            return {"nombre": re.sub(r" \([\d.]+ kg\)$", "", f["nombre"]), "categoria": "Frescos", "cantidad": 1,
                    "unidad": "kg", "granel": True, "dias": 14, "defecto": round(max(t[0], .25) * 4) / 4}
        return {"nombre": f["nombre"], "categoria": "Otros", "cantidad": t[0], "unidad": t[1],
                "granel": False, "dias": 21}
    if m := _GENERICA.fullmatch(clave):
        return {"nombre": m[1].capitalize() + ", cualquier marca", "categoria": "Otros",
                "cantidad": float(m[2]), "unidad": m[3], "granel": False, "dias": 30}
    nombre = clave[2:] if clave.startswith("t:") else "Producto retirado"
    return {"nombre": nombre, "categoria": "Otros", "cantidad": None, "unidad": None,
            "granel": False, "dias": 21}


def _automatico(clave: str, cadena: str) -> dict | None:
    k = (clave, cadena)
    if k not in _memoria:
        f = None
        if clave.startswith("p:") and (o := _origen(clave)):
            f = o if o["cadena"] == cadena else parecido(o, CAT.por_cadena.get(cadena, []))
        elif m := _GENERICA.fullmatch(clave):
            f = _generico(normaliza(m[1]), float(m[2]), m[3], cadena)
        _memoria[k] = f
    return _memoria[k]


def _caducado(fecha: str) -> bool:
    return (dt.date.today() - dt.date.fromisoformat(fecha[:10])).days > DIAS_EXTERNO


def ofertas(claves: list[str]) -> dict[str, dict[str, dict]]:
    """Para cada producto, su equivalente en cada cadena con el precio de hoy."""
    fijas = {(r["clave"], r["cadena"]): r["sku"] for r in q("SELECT * FROM fijadas")}
    ext = {(r["clave"], r["cadena"]): r for r in q("SELECT * FROM externos")}
    salida: dict[str, dict[str, dict]] = {}
    for clave in claves:
        salida[clave] = {}
        for cadena in CADENAS:
            origen, f = "revisada" if clave.startswith("b:") else "automática", None
            if (clave, cadena) in fijas:
                origen = "elegida"
                if fijas[clave, cadena] == "":
                    continue  # «aquí no hay equivalente»
                f = CAT.productos.get((cadena, fijas[clave, cadena]))
            e = ext.get((clave, cadena))
            if e and _caducado(e["fecha"]):
                e = None
            if f is None and e and (e["manual"] or cadena not in CON_CATALOGO):
                origen = "apuntada" if e["manual"] else "externa"
                f = {"cadena": cadena, "sku": "", "nombre": e["nombre"], "precio": e["precio"],
                     "precio_unitario": round(e["precio"] / e["q"], 4) if e["q"] else None,
                     "unidad": f"€/{e['unidad']}" if e["q"] else None,
                     "tam": (e["q"], e["unidad"]) if e["q"] else None, "foto": e["foto"],
                     "url": e["url"], "fecha": e["fecha"][:10]}
            if f is None and cadena in CON_CATALOGO:
                f = _automatico(clave, cadena)
                origen = "revisada" if clave.startswith("b:") else "automática"
            if f:
                o = {k: v for k, v in f.items() if not k.startswith("_")}
                if clave.startswith("p:") and clave == f"p:{cadena}:{f['sku']}":
                    o["origen"] = "original"
                else:
                    o["origen"] = origen
                salida[clave][cadena] = o
    return salida


def costear(clave: str, cantidad: float, of: dict[str, dict]) -> dict[str, dict]:
    """Añade envases, coste y cantidad real a cada oferta."""
    d = describe(clave)
    salida = {}
    for cadena, f in of.items():
        tam = f["tam"]
        if d["cantidad"] and (tam is None or tam[1] == d["unidad"]):
            n, coste, lleva = compra(d["cantidad"] * cantidad, f, d["granel"])
        else:
            n, coste, lleva = cantidad, round(f["precio"] * cantidad, 2), None
        salida[cadena] = {**f, "envases": n, "coste": coste, "lleva": lleva}
        if d["granel"] and not tam:
            salida[cadena].update(precio_unitario=f["precio"], unidad="€/kg")
    return salida


def foto_de(of: dict[str, dict]) -> str | None:
    for c in ("mercadona", "dia", "ahorramas", "lidl", *CADENAS):
        if c in of and of[c].get("foto"):
            return of[c]["foto"]
    return None


def resolver(pares: list[tuple[str, float]]) -> list[dict]:
    todas = ofertas([c for c, _ in pares])
    activas = set(ajustes()["cadenas"])
    salida = []
    for clave, n in pares:
        of = {c: f for c, f in costear(clave, n, todas[clave]).items() if c in activas}
        foto = foto_de(of) or foto_de(todas[clave])
        salida.append({"clave": clave, "n": n, **describe(clave), "foto": foto, "ofertas": of})
    return salida


# ------------------------------------------------------------------ lista
def lista() -> list[dict]:
    filas = q("SELECT * FROM lista ORDER BY cuando")
    res = resolver([(f["clave"], f["cantidad"]) for f in filas])
    for f, r in zip(filas, res):
        r.update(quien=f["quien"], hecho=bool(f["hecho"]))
    return res


def anadir(clave: str, cantidad: float | None, quien: str) -> None:
    if not existe(clave):
        raise ValueError("ese producto no existe")
    if cantidad is None:
        cantidad = describe(clave).get("defecto", 1)
    if not 0 < cantidad <= 99:
        raise ValueError("cantidad no válida")
    q("""INSERT INTO lista VALUES(?,?,?,0,?) ON CONFLICT(clave) DO UPDATE SET
         cantidad=CASE WHEN hecho THEN excluded.cantidad ELSE min(99, cantidad+excluded.cantidad) END,
         hecho=0, quien=excluded.quien""", clave, cantidad, quien, dt.datetime.now().isoformat())
    cambio()


def editar(clave: str, cantidad: float | None = None, hecho: bool | None = None) -> None:
    if cantidad is not None and cantidad <= 0:
        q("DELETE FROM lista WHERE clave=?", clave)
    elif cantidad is not None:
        q("UPDATE lista SET cantidad=? WHERE clave=?", min(cantidad, 99), clave)
    if hecho is not None:
        q("UPDATE lista SET hecho=? WHERE clave=?", int(hecho), clave)
    cambio()


def agrupar_frescos() -> None:
    """Pasa a su grupo por kilos los frescos sueltos que ya estuvieran apuntados."""
    if not CAT.productos:
        return
    for tabla in ("lista", "habituales"):
        for r in q(f"SELECT * FROM {tabla} WHERE clave LIKE 'p:%'"):
            f = _origen(r["clave"])
            regla = f and next((x for x in REGLAS.values() if x["granel"] and _del_grupo(x, f)), None)
            if not regla:
                continue
            nueva = f"b:{regla['id']}"
            if tabla == "lista" and not q("SELECT 1 FROM lista WHERE clave=?", nueva):
                kilos = max(regla["cantidad"], round(r["cantidad"] * (f["tam"][0] if f["tam"] else 0) * 2) / 2)
                q("INSERT INTO lista VALUES(?,?,?,?,?)", nueva, kilos, r["quien"], r["hecho"], r["cuando"])
            elif tabla == "habituales":
                q("INSERT OR IGNORE INTO habituales VALUES(?,?,?)", nueva, r["dias"], r["desde"])
            q(f"DELETE FROM {tabla} WHERE clave=?", r["clave"])
            cambio()


# ------------------------------------------------------------------ mapa
def distancia(a: dict, b: dict) -> float:
    """Km por calle, aproximados: línea recta más un 30 %."""
    x = math.radians(b["lon"] - a["lon"]) * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    y = math.radians(b["lat"] - a["lat"])
    return 6371 * math.hypot(x, y) * 1.3


def tiendas() -> dict[str, list[dict]]:
    a = ajustes()
    salida: dict[str, list[dict]] = {c: [] for c in CADENAS}
    for r in q("SELECT * FROM tiendas"):
        t = dict(r)
        t["km"] = round(distancia(a["casa"], t), 2)
        if t["km"] <= a["radio"] * 1.3:
            salida[t["cadena"]].append(t)
    for v in salida.values():
        v.sort(key=lambda t: t["km"])
    return salida


def tienda_de() -> dict[str, dict | None]:
    """La tienda a la que iríais de cada cadena."""
    a, todas = ajustes(), tiendas()
    salida: dict[str, dict | None] = {}
    for c in CADENAS:
        elegida = next((t for t in todas[c] if t["id"] == a["tiendas"].get(c)), None)
        salida[c] = elegida or (todas[c][0] if todas[c] else None)
    return salida


def ruta(usadas: tuple[str, ...], sitios: dict, a: dict) -> tuple[float | None, list[str]]:
    """Vuelta más corta casa-tiendas-casa y orden de visita. None si falta algún dato."""
    sin_mapa = [c for c in usadas if sitios[c] is None]
    if any(c not in a["km_manual"] for c in sin_mapa):
        return None, list(usadas)
    con_mapa = [c for c in usadas if sitios[c]]
    mejor = (0.0, ())
    if con_mapa:
        def largo(orden):
            p = [a["casa"], *(sitios[c] for c in orden), a["casa"]]
            return sum(distancia(x, y) for x, y in zip(p, p[1:]))
        mejor = min((largo(o), o) for o in itertools.permutations(con_mapa))
    return round(mejor[0] + sum(2 * a["km_manual"][c] for c in sin_mapa), 1), [*mejor[1], *sin_mapa]


# ----------------------------------------------------------------- cestas
def _reparto(prods: list[dict], usadas: tuple[str, ...]) -> tuple[dict[str, list], list, float]:
    compras: dict[str, list] = {c: [] for c in usadas}
    faltan, total = [], 0.0
    for p in prods:
        op = [c for c in usadas if c in p["ofertas"]]
        if not op:
            faltan.append(p)
            continue
        c = min(op, key=lambda c: p["ofertas"][c]["coste"])
        compras[c].append(p)
        total += p["ofertas"][c]["coste"]
    return compras, faltan, round(total, 2)


def cestas(prods: list[dict]) -> dict:
    """Las tres cestas: una sola tienda, la más barata y la más cómoda."""
    a, sitios = ajustes(), tienda_de()
    con_precio = [p for p in prods if p["ofertas"]]
    sin_precio = [p["clave"] for p in prods if not p["ofertas"]]
    planes = []
    for n in range(1, len(a["cadenas"]) + 1):
        for usadas in itertools.combinations(a["cadenas"], n):
            compras, faltan, total = _reparto(con_precio, usadas)
            if any(not v for v in compras.values()):
                continue
            km, orden = ruta(usadas, sitios, a)
            # Lo que falte habrá que comprarlo fuera: a su mejor precio y con 1 € de incordio.
            fuera = sum(min(o["coste"] for o in p["ofertas"].values()) + 1 for p in faltan)
            planes.append({
                "tiendas": orden, "total": total, "km": km, "faltan": [p["clave"] for p in faltan],
                "reparto": {c: [p["clave"] for p in compras[c]] for c in orden},
                "subtotales": {c: round(sum(p["ofertas"][c]["coste"] for p in compras[c]), 2)
                               for c in orden},
                "comparable": round(total + fuera, 2),
                # sin mapa se supone un trayecto de 4 km por tienda
                "comodidad": round(total + fuera + a["parada"] * n
                                   + a["km"] * (km if km is not None else 4 * n), 2)})
    if not planes:
        return {"una": [], "barata": None, "comoda": None, "sin_precio": sin_precio}
    una = sorted((p for p in planes if len(p["tiendas"]) == 1), key=lambda p: p["comparable"])
    barata = min(planes, key=lambda p: (len(p["faltan"]), p["total"], len(p["tiendas"]),
                                        p["comodidad"]))
    comoda = min(planes, key=lambda p: (p["comodidad"], len(p["tiendas"])))
    return {"una": una, "barata": barata, "comoda": comoda, "sin_precio": sin_precio,
            "lugares": {c: t and {"nombre": t["nombre"], "calle": t["calle"], "km": t["km"],
                                  "lat": t["lat"], "lon": t["lon"]} for c, t in sitios.items()}}


def evolucion(prods: list[dict]) -> list[dict]:
    """Lo que habría costado esta misma cesta cada día, por cadena.

    Solo cuenta lo que las tres cadenas con histórico tienen, para que las líneas
    sean comparables; un hueco de un día se rellena con el último precio conocido.
    """
    cads = [c for c in ajustes()["cadenas"] if c in ZONAS]
    comunes = [p for p in prods if cads and all(p["ofertas"].get(c, {}).get("sku") for c in cads)]
    if not comunes:
        return []
    claves = {(c, p["ofertas"][c]["sku"]) for p in comunes for c in cads}
    ultimo: dict[tuple[str, str], float] = {}
    puntos = []
    for d in dias_locales()[-60:]:
        t = pl.read_parquet(_fichero(d), columns=["chain", "sku", "unit_price"]).filter(
            pl.col("sku").is_in([s for _, s in claves]))
        ultimo.update({(c, s): v for c, s, v in t.iter_rows() if (c, s) in claves})
        punto = {}
        for c in cads:
            if all((c, p["ofertas"][c]["sku"]) in ultimo for p in comunes):
                punto[c] = round(sum(ultimo[c, p["ofertas"][c]["sku"]] * p["ofertas"][c]["envases"]
                                     for p in comunes), 2)
        if punto:
            puntos.append({"fecha": d.isoformat(), "productos": len(comunes), **punto})
    return puntos


# --------------------------------------------------- histórico y sugeridas
def comprar(claves_cadena: dict[str, str], quien: str) -> int:
    """Pasa productos de la lista al histórico con lo que costaron donde se compraron."""
    en_lista = {p["clave"]: p for p in lista()}
    lineas = []
    for clave, cadena in claves_cadena.items():
        if (p := en_lista.get(clave)) and (cadena in CADENAS or cadena == ""):
            o = p["ofertas"].get(cadena)
            lineas.append((clave, p["n"], cadena, o["coste"] if o else None))
    if not lineas:
        raise ValueError("no hay nada que guardar")
    with _cerrojo:
        c = bd()
        c.execute("BEGIN")
        try:
            i = c.execute("INSERT INTO compras(fecha,quien,total) VALUES(?,?,?)", (
                dt.datetime.now().isoformat(), quien,
                round(sum(x[3] or 0 for x in lineas), 2))).lastrowid
            c.executemany("INSERT INTO lineas VALUES(?,?,?,?,?)", [(i, *x) for x in lineas])
            c.executemany("DELETE FROM lista WHERE clave=?", [(x[0],) for x in lineas])
            c.executemany("DELETE FROM pospuestos WHERE clave=?", [(x[0],) for x in lineas])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    cambio()
    return i


def deshacer(compra_id: int, quien: str) -> None:
    for r in q("SELECT * FROM lineas WHERE compra=?", compra_id):
        q("INSERT OR IGNORE INTO lista VALUES(?,?,?,0,?)", r["clave"], r["cantidad"], quien,
          dt.datetime.now().isoformat())
    q("DELETE FROM lineas WHERE compra=?", compra_id)
    q("DELETE FROM compras WHERE id=?", compra_id)
    cambio()


def historial() -> list[dict]:
    salida = []
    for c in q("SELECT * FROM compras ORDER BY fecha DESC LIMIT 60"):
        ls = q("SELECT * FROM lineas WHERE compra=?", c["id"])
        salida.append({**dict(c), "lineas": [{**dict(x), "nombre": describe(x["clave"])["nombre"],
                                              "granel": describe(x["clave"])["granel"]}
                                             for x in ls],
                       "cadenas": list(Counter(x["cadena"] for x in ls if x["cadena"]))})
    return salida


def sugeridas() -> list[dict]:
    """Qué toca comprar, por lo que tardáis en volver a comprar cada cosa."""
    hoy = dt.date.today()
    hab = {r["clave"]: r["dias"] for r in q("SELECT * FROM habituales")}
    en_lista = {r["clave"] for r in q("SELECT clave FROM lista")}
    posp = {r["clave"] for r in q("SELECT * FROM pospuestos WHERE hasta>?", hoy.isoformat())}
    veces: dict[str, dict[dt.date, float]] = {}
    for r in q("SELECT clave, cantidad, fecha FROM lineas JOIN compras ON compra=id ORDER BY fecha"):
        dia = dt.date.fromisoformat(r["fecha"][:10])
        v = veces.setdefault(r["clave"], {})
        v[dia] = v.get(dia, 0) + r["cantidad"]
    salida = []
    for clave in {*hab, *(k for k, v in veces.items() if len(v) >= 3)}:
        if clave in en_lista or clave in posp or not existe(clave):
            continue
        fechas = list(veces.get(clave, {}))[-8:]
        huecos = [(b - a).days for a, b in zip(fechas, fechas[1:])]
        cada = round(statistics.median(huecos)) if len(huecos) >= 2 else \
            hab.get(clave) or describe(clave)["dias"]
        cada = max(cada, 1)
        n = statistics.median(list(veces[clave].values())[-5:]) if fechas \
            else describe(clave).get("defecto", 1)
        hace = (hoy - fechas[-1]).days if fechas else None
        if hace is not None and hace < cada * .85:
            continue
        if hace is None:
            motivo = f"Habitual, cada {cada} días"
        elif len(huecos) >= 2:
            motivo = f"La compráis cada {cada} días; hace {hace} de la última"
        else:
            motivo = f"Hace {hace} días de la última"
        salida.append((clave, n, motivo, (hace or cada) / cada))
    res = resolver([(c, n) for c, n, _, _ in salida])
    for r, (_, _, motivo, urgencia) in zip(res, salida):
        r.update(motivo=motivo, urgencia=round(urgencia, 2))
    return sorted(res, key=lambda r: (-r["urgencia"], r["categoria"], r["nombre"]))


# --------------------------------------------------------------- búsqueda
def _del_grupo(regla: dict, f: dict) -> bool:
    if encaja(regla, f):
        return True
    return f["cadena"] in ("ahorramas", "lidl") and not f["tam"] and encaja(
        regla, {**f, "tam": (1, regla["unidad"])})  # bandejas sin peso


def buscar(texto: str, maximo: int = 24) -> list[dict]:
    """Primero los básicos (ya comparados) y luego productos sueltos de las cadenas."""
    ps = normaliza(texto)
    if not ps:
        return []
    basicos = [f"b:{i}" for i, r in REGLAS.items()
               if all(any(t.startswith(p) for t in normaliza(r["nombre"])) for p in ps)]
    sueltos = []
    activas = set(ajustes()["cadenas"])
    # Un fresco ya agrupado no se repite suelto; el producto exacto se cambia desde su ficha.
    grupos = [REGLAS[b[2:]] for b in basicos if REGLAS[b[2:]]["granel"]]
    for f in CAT.productos.values():
        if f["cadena"] not in activas or any(_del_grupo(g, f) for g in grupos):
            continue
        pos = [next((i for i, t in enumerate(f["_t"]) if t.startswith(p)), None) for p in ps]
        if None not in pos:
            sueltos.append((pos[0], len(f["_t"]), f["precio_unitario"] or 1e9, f))
    sueltos.sort(key=lambda x: x[:3])
    claves, vistos = [], set()
    for *_, f in sueltos:
        clave = f"p:{f['cadena']}:{f['sku']}"
        if clave in vistos or len(claves) >= maximo:
            continue
        claves.append(clave)
        for c in CON_CATALOGO:  # no repetir el mismo producto visto desde otra cadena
            if e := _automatico(clave, c):
                vistos.add(f"p:{c}:{e['sku']}")
    # Salvo que un básico ya sea justo lo que se busca, se ofrece «cualquier marca».
    general = []
    if not any(normaliza(REGLAS[b[2:]]["nombre"])[0].startswith(ps[0]) for b in basicos):
        general = [g] if (g := proponer_generico(texto)) else []
    orden = general + basicos[:16] if not basicos else basicos[:16] + general
    return [p for p in resolver([(c, 1) for c in orden + claves])
            if p["ofertas"]]  # fuera de temporada no se enseña


def candidatos(clave: str, cadena: str, texto: str) -> list[dict]:
    """Productos de una cadena para cambiar a mano una equivalencia."""
    ps = normaliza(texto or re.sub(r"\(.*\)|\d+\S*|, cualquier marca", " ", describe(clave)["nombre"]))
    if not ps or cadena not in CON_CATALOGO:
        return []
    r = []
    for f in CAT.por_cadena.get(cadena, []):
        n = sum(any(t.startswith(p) for t in f["_t"]) for p in ps)
        if n >= max(1, len(ps) * .5):
            r.append((-n, f["_t"][:1] != ps[:1], not f.get("marca_blanca"), len(f["_t"]), f))
    r.sort(key=lambda x: x[:4])
    return [{k: v for k, v in x[4].items() if not k.startswith("_")} for x in r[:30]]


def fijar(clave: str, cadena: str, sku: str | None) -> None:
    """sku=None vuelve a la automática; sku='' dice que no hay equivalente."""
    if cadena not in CADENAS or not existe(clave):
        raise ValueError("producto o cadena no válidos")
    if sku is None:
        q("DELETE FROM fijadas WHERE clave=? AND cadena=?", clave, cadena)
        q("DELETE FROM externos WHERE clave=? AND cadena=? AND manual=1", clave, cadena)
    else:
        if sku and (cadena, sku) not in CAT.productos:
            raise ValueError("ese producto no está en el catálogo")
        q("INSERT OR REPLACE INTO fijadas VALUES(?,?,?)", clave, cadena, sku)
    cambio()


def apuntar(clave: str, cadena: str, precio: float, nombre: str, cantidad: float | None) -> None:
    """Precio visto en la tienda; vale hasta que caduque."""
    if cadena not in CADENAS or not existe(clave) or not 0 < precio < 1000:
        raise ValueError("precio no válido")
    d = describe(clave)
    cant = cantidad or d["cantidad"]
    q("DELETE FROM fijadas WHERE clave=? AND cadena=?", clave, cadena)
    q("INSERT OR REPLACE INTO externos VALUES(?,?,?,?,?,?,?,?,?,1)", clave, cadena,
      (nombre or d["nombre"])[:120], precio, cant, d["unidad"], None, None,
      dt.datetime.now().isoformat())
    cambio()


# ------------------------------------------------------------------- Lidl
LIDL = "https://raw.githubusercontent.com/elopositor/EasyCompra/master/backend/data/"
_NACIONALES = re.compile(r"ferrero|dove|snickers|mars|loreal|l'or|raffaello|mon cheri|lindt|nestl|coca|"
                         r"mahou|garnier|nivea|axe|rexona", re.I)


def leer_lidl(filas: list[dict], fecha: str) -> list[dict]:
    """Lo que Lidl publica en su web (proyecto EasyCompra, MIT): poco y cambiante."""
    salida = []
    for p in filas:
        nombre, precio = " ".join(str(p.get("name") or "").split()), p.get("unit_price")
        if not nombre or not isinstance(precio, (int, float)) or precio <= 0:
            continue
        ref, fmt = p.get("reference_price"), str(p.get("reference_format") or "").lower()
        uni = {"kg": "kg", "l": "L", "litro": "L", "ud": "ud", "lavado": "lavado"}.get(fmt)
        if ref and uni:
            pu = (round(float(ref), 4), uni)
        else:
            t = tamano(nombre)
            pu = (round(precio / t[0], 4), t[1]) if t and t[0] else None
        if nombre.endswith("(kg)"):  # anuncia el precio por kilo
            pu = (float(precio), "kg")
            if (t := tamano(nombre.removesuffix("(kg)"))) and t[1] == "kg":  # pero se vende en malla
                precio = round(precio * t[0], 2)
        marca = str(p.get("brand") or "").strip("- ")
        if "lidl" in marca.lower() or marca == "Qualité Suisse":
            marca = ""
        f = {"cadena": "lidl", "sku": str(p.get("external_id")),
             "nombre": re.sub(r"( \(|$)", lambda m: f" {marca}{m[1]}", nombre, count=1).strip() if marca else nombre, "precio": float(precio),
             "precio_unitario": pu[0] if pu else None, "unidad": f"€/{pu[1]}" if pu else None,
             "url": p.get("share_url"), "foto": p.get("photo_url"), "fecha": fecha,
             "tam": (round(precio / pu[0], 4), pu[1]) if pu else None,
             "_p": plano(re.sub(r"\s*\(.*?\)+", "", nombre)), "_t": normaliza(re.sub(r"\(.*?\)", "", nombre)),
             "_marca": frozenset(normaliza(marca))}
        if not _NACIONALES.search(f"{marca} {nombre}"):
            f["marca_blanca"] = True
        if not pu:
            f["aviso"] = "formato no indicado"
        salida.append(f)
    return salida


def _poner_lidl() -> None:
    fichero = DATOS / "lidl.json"
    fichas = []
    if fichero.exists():
        d = json.loads(fichero.read_text())
        if not _caducado(d["fecha"]):
            fichas = leer_lidl(d["productos"], d["fecha"])
    for k in [k for k in CAT.productos if k[0] == "lidl"]:
        del CAT.productos[k]
    CAT.productos.update({("lidl", f["sku"]): f for f in fichas})
    CAT.por_cadena["lidl"] = fichas


def actualizar_lidl() -> None:
    with httpx.Client(timeout=30, headers={"User-Agent": "cesta-casa/2.0 (uso domestico)"}) as c:
        fecha = c.get(LIDL + "index.json").raise_for_status().json()["updated_at"][:10]
        productos = c.get(LIDL + "lidl.json").raise_for_status().json()
    tmp = DATOS / "lidl.tmp"
    tmp.write_text(json.dumps({"fecha": fecha, "productos": productos}, ensure_ascii=False))
    tmp.replace(DATOS / "lidl.json")
    _al_cambiar_catalogo()
    cambio()
    log.info("Lidl: %d productos del %s", len(CAT.por_cadena["lidl"]), fecha)


# ------------------------------------------------ Carrefour, Alcampo, Hipercor
SUPERFUDIS = "https://supercomparador-i9tw.onrender.com/api/v1/compare-basket"
EXTERNAS = {"carrefour": "Carrefour", "alcampo": "Alcampo", "hipercor": "El Corte Inglés"}


def _cadena_en(v) -> str | None:
    """La cadena que nombra un texto, si es solo el nombre de la cadena."""
    if not isinstance(v, str) or len(v) > 40:
        return None
    ps = set(normaliza(v)) - {"espana", "supermercado", "super", "online", "es"}
    return {frozenset({"carrefour"}): "carrefour", frozenset({"alcampo"}): "alcampo",
            frozenset({"corte", "ingle"}): "hipercor", frozenset({"corte", "ingl"}): "hipercor",
            frozenset({"hipercor"}): "hipercor"}.get(frozenset(ps))


_COMPARA = {"kg": "kg", "l": "L", "litro": "L", "ud": "ud", "uds": "ud", "unidad": "ud", "u": "ud",
            "unit": "ud", "lavado": "lavado", "lavados": "lavado"}


def leer_superfudis(datos: dict, consultas: list[str]) -> list[dict]:
    """Ofertas utilizables de la respuesta. Sin tamaño conocido no hay oferta: no se supone."""
    salida = []
    for item in datos.get("items") or []:
        if item.get("query") not in consultas:
            continue
        for o in item.get("offers") or []:
            cadena = _cadena_en(o.get("retailer"))
            precio = o.get("price_eur")
            if not (cadena and o.get("name") and precio):
                continue
            nombre = " ".join(str(o["name"]).split())
            # Primero lo que dice el nombre; muchas ofertas llegan sin precio por kilo.
            pu, unidad = o.get("eur_per_unit"), _COMPARA.get(str(o.get("comparison_unit") or "").lower())
            if t := tamano(nombre):
                cantidad, unidad = t
            elif pu and unidad:
                cantidad = float(precio) / float(pu)
            elif re.search(r"\b(?:a granel|al peso)\b", nombre, re.I):
                cantidad, unidad = 1.0, "kg"
            else:
                continue
            if cantidad <= 0:
                continue
            url = str(o.get("source_url") or "")
            salida.append({"i": consultas.index(item["query"]), "cadena": cadena,
                           "nombre": nombre, "marca": o.get("brand") or "",
                           "precio": float(precio), "q": round(cantidad, 4),
                           "unidad": unidad, "url": url if url.startswith("https://") else None})
    return salida


def _fiable(clave: str, o: dict, propias: dict) -> bool:
    """Mejor no mostrar un precio que mostrar el de otro producto."""
    d = describe(clave)
    if d["unidad"] and o["unidad"] != d["unidad"]:
        return False
    n = plano(o["nombre"])
    if clave.startswith("b:"):  # las mismas reglas que en las demás cadenas, sin la marca delante
        r, marca = REGLAS[clave[2:]], plano(o["marca"])
        n = n.removeprefix(marca).strip() if marca else n
        if any(not x.search(n) for x in r["si"]) or any(x.search(n) for x in r["no"]):
            return False
    else:
        pedidas = set(normaliza(re.sub(r"\(.*?\)|\d+\S*|, cualquier marca", " ", d["nombre"])))
        if (f := clave.startswith("p:") and _origen(clave)) and f.get("marca_blanca"):
            pedidas -= f["_marca"]  # a un Hacendado le corresponde la marca propia de la otra
        elif f and not f["_marca"] <= set(normaliza(f"{o['nombre']} {o['marca']}")):
            return False  # una Asturiana solo se compara con Asturiana
        if f and not set(normaliza(f["nombre"])[:1]) <= set(normaliza(o["nombre"])):
            return False  # una «banana con chocolate» no es una galleta con chocolate
        suyo = set(f["_t"]) if f else pedidas
        if (set(normaliza(o["nombre"])) - suyo) & (_CLAVE - {"extra"}):
            return False  # ni integral, ni bio, ni fresca si no se ha pedido así
        if len(pedidas & set(normaliza(f"{o['nombre']} {o['marca']}"))) < max(1, len(pedidas) * .6):
            return False
    if d["cantidad"] and not d["cantidad"] / 13 < o["q"] < d["cantidad"] * 3:
        return False
    ref = [f["precio_unitario"] for f in propias.values() if f["precio_unitario"]]
    return not ref or min(ref) / 2.5 < o["precio"] / o["q"] < max(ref) * 2.5


# «» pregunta con la medida y «*» sin ella: responden cosas distintas y a veces solo acierta una.
VARIANTES = {"": None, "Carrefour": "carrefour", "Alcampo": "alcampo", "Auchan": "alcampo", "*": None}


def _consulta(clave: str, marca: str = "") -> str:
    """Lo que se pregunta; con la marca propia de una cadena responden con la suya, no con la cara."""
    d = describe(clave)
    nombre, medida = d["nombre"].replace(", cualquier marca", ""), ""
    if clave.startswith("b:") and d["cantidad"] and not marca:
        n = 1 if d["cantidad"] == 6 and d["unidad"] == "L" else d["cantidad"]  # briks sueltos
        medida = cant_texto(n, d["unidad"])
    elif (f := clave.startswith("p:") and _origen(clave)) and f.get("marca_blanca"):
        nombre = " ".join(w for w in nombre.split() if not set(normaliza(w)) & f["_marca"])
    return " ".join(x for x in (nombre, marca.strip("*"), medida) if x)


def _preguntas(clave: str) -> list[tuple[str, str]]:
    """Un producto de marca se pregunta una vez; lo genérico, también por la marca de cada cadena."""
    f = _origen(clave) if clave.startswith("p:") else None
    if clave.startswith("t:") or (f and not f.get("marca_blanca")):
        return [(clave, "")]
    activas = ajustes()["cadenas"]
    return [(clave, m) for m, c in VARIANTES.items() if (c is None or c in activas)
            and (m != "*" or _consulta(clave, m) != _consulta(clave))]


def cant_texto(n: float, u: str) -> str:
    if n < 1 and u in ("kg", "L"):
        return f"{n * 1000:g} {'g' if u == 'kg' else 'ml'}"
    return f"{n:g} {u}"


_cola: list[tuple[str, str]] = []  # (clave, marca propia) por preguntar
despertar = threading.Event()


def pedir_externos(claves: list[str]) -> int:
    """Pone delante lo que se está mirando ahora; devuelve cuánto queda por consultar."""
    if not any(c in ajustes()["cadenas"] for c in EXTERNAS):
        return 0
    hace = (dt.datetime.now() - dt.timedelta(hours=48)).isoformat()
    ya = {r["clave"] for r in q("SELECT clave FROM consultas WHERE fecha>?", hace)}
    nuevas = [c for c in dict.fromkeys(claves) if c not in ya]
    with _cerrojo:
        en_cola = {c for c, _ in _cola}
        delante = [p for c in nuevas for p in (
            [x for x in _cola if x[0] == c] if c in en_cola else _preguntas(c))]
        _cola[:] = (delante + [p for p in _cola if p[0] not in nuevas])[:400]
    if nuevas:
        despertar.set()
    return len(nuevas)


def _rellenar() -> None:
    """Sin nada que mirar: la lista y habituales a diario, y todos los básicos cada 5 días."""
    ahora = dt.datetime.now()
    ayer = (ahora - dt.timedelta(hours=24)).isoformat()
    claves = [r["clave"] for r in q("""SELECT clave FROM (SELECT clave FROM lista UNION
        SELECT clave FROM habituales) WHERE clave NOT IN (SELECT clave FROM consultas WHERE fecha>?)""", ayer)]
    if not claves and not _cola and _toca("basicos", horas=0, reintento=1 / 6):  # cada 10 minutos
        viejo = (ahora - dt.timedelta(days=5)).isoformat()
        ya = {r["clave"] for r in q("SELECT clave FROM consultas WHERE fecha>?", viejo)}
        claves = [f"b:{i}" for i in REGLAS if f"b:{i}" not in ya][:5]
    nuevas = [p for c in claves for p in _preguntas(c)]
    with _cerrojo:
        en_cola = {c for c, _ in _cola}
        _cola.extend(p for p in nuevas if p[0] not in en_cola)


def actualizar_externos(maximo: int = 10) -> int:
    """Una petición con hasta 10 preguntas (su API admite 3 por minuto y no da catálogos)."""
    activas = [c for c in EXTERNAS if c in ajustes()["cadenas"]]
    if not activas:
        return 0
    _rellenar()
    with _cerrojo:
        tanda = _cola[:maximo]
    if not tanda:
        return 0
    consultas = [_consulta(*p) for p in tanda]
    try:
        r = httpx.post(SUPERFUDIS, timeout=90, json={
            "items": [{"query": c, "quantity": 1} for c in dict.fromkeys(consultas)],
            "retailers": [EXTERNAS[c] for c in activas], "include_delivery": False},
            headers={"User-Agent": "cesta-casa/2.0 (uso domestico)"})
        r.raise_for_status()
        datos = r.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (400, 422):  # una pregunta que no admite no atasca la cola
            _quitar(tanda)
        raise
    (DATOS / "superfudis-ultima.json").write_text(json.dumps(datos, ensure_ascii=False, indent=1))
    claves = list(dict.fromkeys(c for c, _ in tanda))
    guardados = guardar_externos([c for c, _ in tanda], leer_superfudis(datos, consultas), activas)
    _quitar(tanda)
    ahora = dt.datetime.now()
    with _cerrojo:
        faltan = {c for c, _ in _cola}
    for c in claves:
        if c not in faltan:  # ronda completa: lo que ya no se ofrece, fuera
            q("DELETE FROM externos WHERE clave=? AND manual=0 AND fecha<?", c,
              (ahora - RONDA).isoformat())
            q("INSERT OR REPLACE INTO consultas VALUES(?,?)", c, ahora.isoformat())
    if guardados:
        cambio()
    vacias = sum(not i.get("offers") for i in datos.get("items") or [])
    log.info("Superfudis: %d preguntas (%d sin respuesta), %d precios aceptados, %d en cola",
             len(tanda), vacias, guardados, len(_cola))
    return len(tanda)


RONDA = dt.timedelta(hours=6)


def _quitar(tanda: list[tuple[str, str]]) -> None:
    with _cerrojo:
        _cola[:] = [p for p in _cola if p not in tanda]


def _con_marca(o: dict) -> str:
    nombre = o["nombre"][:1].upper() + o["nombre"][1:]
    return nombre if not o["marca"] or plano(o["marca"]) in plano(nombre) else f"{nombre}, {o['marca'].title()}"


def guardar_externos(claves: list[str], leidas: list[dict], activas: list[str]) -> int:
    """Se queda, por cadena, con la oferta fiable más barata por kilo de toda la ronda."""
    ahora, propias, guardados = dt.datetime.now(), ofertas(list(dict.fromkeys(claves))), 0
    for o in leidas:
        clave, cadena = claves[o["i"]], o["cadena"]
        suyas = {c: f for c, f in propias[clave].items() if c in CON_CATALOGO}
        if cadena not in activas or not _fiable(clave, o, suyas):
            continue
        v = q("SELECT * FROM externos WHERE clave=? AND cadena=?", clave, cadena)
        if v and (v[0]["manual"] and not _caducado(v[0]["fecha"])
                  or v[0]["fecha"] > (ahora - RONDA).isoformat() and v[0]["q"]
                  and v[0]["precio"] / v[0]["q"] <= o["precio"] / o["q"]):
            continue
        q("INSERT OR REPLACE INTO externos VALUES(?,?,?,?,?,?,?,?,?,0)", clave, cadena,
          _con_marca(o)[:120], o["precio"], o["q"], o["unidad"], None, o["url"], ahora.isoformat())
        guardados += 1
    return guardados


# ------------------------------------------------------------- OpenStreetMap
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter")


def actualizar_tiendas() -> int:
    """Supermercados cercanos según OpenStreetMap (© colaboradores, ODbL)."""
    a = ajustes()
    consulta = (f'[out:json][timeout:40];nwr["shop"~"^(supermarket|department_store)$"]["name"]'
                f'(around:{int(a["radio"] * 1000)},{a["casa"]["lat"]:.4f},{a["casa"]["lon"]:.4f});'
                'out center tags;')
    fallos = []
    for servidor in OVERPASS:
        try:
            r = httpx.post(servidor, data={"data": consulta}, timeout=50,
                           headers={"User-Agent": "cesta-casa/2.0 (uso domestico)"})
            r.raise_for_status()
            datos = r.json()
            if datos.get("elements"):
                break
            fallos.append("sin resultados")
        except (httpx.HTTPError, ValueError) as e:
            fallos.append(str(e))
    else:
        raise RuntimeError("; ".join(fallos))
    filas = leer_osm(datos)
    if filas:
        with _cerrojo:
            c = bd()
            c.execute("BEGIN")
            c.execute("DELETE FROM tiendas")
            c.executemany("INSERT OR REPLACE INTO tiendas VALUES(?,?,?,?,?,?)", filas)
            c.execute("COMMIT")
        q("INSERT OR REPLACE INTO varios VALUES('osm',?)", dt.date.today().isoformat())
        cambio()
    return len(filas)


def leer_osm(datos: dict) -> list[tuple]:
    filas = []
    for e in datos.get("elements", []):
        t = e.get("tags", {})
        nombre = t.get("name", "")
        n = " ".join(normaliza(nombre))
        sitio = e.get("center", e)
        # Los Express y las gasolineras tienen otros precios: no valen para comparar.
        if "lat" not in sitio or "expres" in n or "gasolinera" in n:
            continue
        cadena = next((c for c, p in (("mercadona", "mercadona"), ("ahorramas", "ahorrama"),
                                      ("carrefour", "carrefour"), ("alcampo", "alcampo"),
                                      ("hipercor", "hipercor"), ("hipercor", "corte ingl"),
                                      ("lidl", "lidl"))
                       if p in n), "dia" if re.match(r"dia\b", n) else None)
        if cadena:
            calle = " ".join(x for x in (t.get("addr:street"), t.get("addr:housenumber")) if x)
            filas.append((f"{e['type']}/{e['id']}", cadena, nombre, calle, sitio["lat"], sitio["lon"]))
    return filas


def _toca(que: str, horas: float, reintento: float) -> bool:
    ahora = dt.datetime.now()
    v = {r["k"]: r["v"] for r in q("SELECT * FROM varios WHERE k IN (?,?)", f"{que}_ok", f"{que}_intento")}
    if v.get(f"{que}_ok", "") > (ahora - dt.timedelta(hours=horas)).isoformat() or \
            v.get(f"{que}_intento", "") > (ahora - dt.timedelta(hours=reintento)).isoformat():
        return False
    q("INSERT OR REPLACE INTO varios VALUES(?,?)", f"{que}_intento", ahora.isoformat())
    return True


def _hecho(que: str) -> None:
    q("INSERT OR REPLACE INTO varios VALUES(?,?)", f"{que}_ok", dt.datetime.now().isoformat())


def tareas() -> float:
    """Trabajo de fondo; devuelve cuántos segundos esperar."""
    agrupar_frescos()
    r = q("SELECT v FROM varios WHERE k='osm'")
    if not r or (dt.date.today() - dt.date.fromisoformat(r[0]["v"])).days > 30:
        intento = q("SELECT v FROM varios WHERE k='osm_intento'")
        if not intento or intento[0]["v"] < (dt.datetime.now() - dt.timedelta(minutes=10)).isoformat():
            q("INSERT OR REPLACE INTO varios VALUES('osm_intento',?)", dt.datetime.now().isoformat())
            try:
                log.info("OpenStreetMap: %d tiendas", actualizar_tiendas())
            except Exception as e:
                log.warning("OpenStreetMap no responde: %s", e)
                q("INSERT OR REPLACE INTO varios VALUES('osm_error',?)", str(e)[:300])
    if _toca("lidl", horas=12, reintento=1):
        try:
            actualizar_lidl()
            _hecho("lidl")
        except Exception as e:
            log.warning("Lidl no responde: %s", e)
    try:
        return 25 if actualizar_externos() else 60
    except Exception as e:
        log.warning("Superfudis no responde: %s", e)
        return 900


# ------------------------------------------------------------------- fotos
_OG = re.compile(r"""<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']""", re.I)
_turno = threading.Lock()


def foto_ahorramas(sku: str) -> str | None:
    """La foto que Ahorramas declara en la ficha; se pide una vez y se recuerda."""
    f = CAT.productos.get(("ahorramas", sku))
    if not f:
        return None
    r = q("SELECT * FROM fotos WHERE sku=?", sku)
    if r and (r[0]["url"] or r[0]["fecha"] > (dt.date.today() - dt.timedelta(days=7)).isoformat()):
        return r[0]["url"]
    if not f["url"].startswith("https://www.ahorramas.com/"):
        return None
    with _turno:  # de una en una, y sin prisa
        import time
        time.sleep(.6)
        try:
            h = httpx.get(f["url"], timeout=15, follow_redirects=True,
                          headers={"User-Agent": "cesta-casa/2.0 (uso domestico)",
                                   "Accept-Encoding": "gzip"})
            h.raise_for_status()
        except httpx.HTTPError:
            return None
    m = _OG.search(h.text)
    url = m[1] if m and m[1].startswith("https://www.ahorramas.com/") else None
    if url:
        url = url.replace("/on/demandware.static/", "/dw/image/v2/BFNH_PRD/on/demandware.static/", 1) \
            + "?sw=300&sh=300&sm=fit" if "/dw/image/" not in url else url
    q("INSERT OR REPLACE INTO fotos VALUES(?,?,?)", sku, url, dt.date.today().isoformat())
    return url
