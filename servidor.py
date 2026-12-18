"""Cesta: la app de la compra de casa y su conector para Claude, en un solo proceso.

Todo cuelga de rutas secretas: /u/<llave>/ es la app (una llave por persona) y
/<secreto>/mcp el conector. Lo demás responde 404.
"""
from __future__ import annotations

import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

import hogar
from catalogo import CAT, DATOS, _bucle, _estado_datos

SECRETO = os.environ.get("CESTA_SECRETO", "")
PUERTO = int(os.environ.get("CESTA_PUERTO", "8765"))
PERSONAS = {}
for _par in os.environ.get("CESTA_PERSONAS", "").split(","):
    if ":" in _par:
        _n, _k = _par.split(":", 1)
        PERSONAS[_k.strip()] = _n.strip()
NOMBRES = [n.strip() for n in os.environ.get("CESTA_NOMBRES", "").split(",") if n.strip()]
WEB = Path(__file__).with_name("web")
CABECERAS = {
    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' https: data:; "
    "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}

# ------------------------------------------------------------------- Claude
mcp = MCPServer("cesta", title="Cesta", instructions=(
    "La compra de casa: lista compartida, equivalencias entre supermercados de Madrid y tres cestas "
    "(una sola tienda, la más barata, la más cómoda). Para añadir algo, busca primero con "
    "buscar_productos y usa la clave; prefiere las que empiezan por 'b:', que ya están comparadas. "
    "Di la fecha de los precios y cualquier producto que falte o no tenga precio. No sumes a mano: "
    "usa ver_cestas."))
LEE = ToolAnnotations(read_only_hint=True, open_world_hint=False)
ESCRIBE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)


def _breve(p: dict) -> dict:
    return {"clave": p["clave"], "nombre": p["nombre"], "cantidad": p["n"],
            **({"motivo": p["motivo"]} if "motivo" in p else {}),
            "precios": {c: {"producto": o["nombre"], "coste": o["coste"], "envases": o["envases"]}
                        for c, o in p["ofertas"].items()}}


@mcp.tool(title="Buscar productos", annotations=LEE)
def buscar_productos(texto: str) -> dict:
    """Busca productos y su precio equivalente en cada supermercado."""
    return {**_estado_datos(), "resultados": [_breve(p) for p in hogar.buscar(texto, 10)]}


@mcp.tool(title="Ver la lista", annotations=LEE)
def ver_lista() -> dict:
    """La lista de la compra compartida de casa."""
    return {**_estado_datos(), "lista": [{**_breve(p), "quien": p["quien"], "en_el_carro": p["hecho"]}
                                         for p in hogar.lista()]}


@mcp.tool(title="Añadir a la lista", annotations=ESCRIBE)
def anadir_a_la_lista(clave: str = Field(description="La clave de buscar_productos"),
                      cantidad: float | None = Field(default=None, gt=0, le=99, description=
                                                     "Unidades, o kilos si es un fresco")) -> str:
    """Añade un producto a la lista compartida. En fruta, verdura, carne y pescado la cantidad son kg."""
    hogar.anadir(clave, cantidad, "Claude")
    return f"Añadido: {hogar.describe(clave)['nombre']}"


@mcp.tool(title="Ver cestas", annotations=LEE)
def ver_cestas(de: str = Field(default="lista", description="'lista' o 'sugerida'")) -> dict:
    """Las tres cestas para la lista actual o para la sugerida."""
    prods = hogar.sugeridas() if de == "sugerida" else hogar.lista()
    nombres = {p["clave"]: p["nombre"] for p in prods}
    return json.loads(re.sub(r'"([bgpt]:[^"]+)"(?=[,\]}])', lambda m: json.dumps(
        nombres.get(json.loads(m[0]), m[1]), ensure_ascii=False),
        json.dumps({**_estado_datos(), **hogar.cestas(prods)}, ensure_ascii=False)))


@mcp.tool(title="Cesta sugerida", annotations=LEE)
def cesta_sugerida() -> dict:
    """Qué toca comprar según el histórico de compras de casa."""
    return {**_estado_datos(), "sugeridos": [_breve(p) for p in hogar.sugeridas()]}


# --------------------------------------------------------------------- app
def _quien(req: Request) -> str | None:
    llave = req.path_params["llave"]
    return next((n for k, n in PERSONAS.items() if hmac.compare_digest(k.encode(), llave.encode())), None)


def _general(quien: str) -> dict:
    return {"yo": quien, "rev": hogar.revision(), "cadenas": hogar.CADENAS, "ajustes": hogar.ajustes(),
            **_estado_datos(), "listo": bool(CAT.productos)}


def _ver(que: str, quien: str, p: dict) -> dict:
    if que == "rev":
        return {"rev": hogar.revision()}
    if que == "lista":
        prods = hogar.lista()
        return {**_general(quien), "lista": prods, "cestas": hogar.cestas([x for x in prods])}
    if que == "sugerida":
        prods = hogar.sugeridas()
        return {**_general(quien), "lista": prods, "cestas": hogar.cestas(prods),
                "compras": len(hogar.q("SELECT id FROM compras"))}
    if que == "basicos":
        hab = {r["clave"]: r["dias"] for r in hogar.q("SELECT * FROM habituales")}
        prods = hogar.resolver([(f"b:{i}", 1) for i in hogar.REGLAS]
                               + [(k, 1) for k in hab if not k.startswith("b:")])
        return {"productos": [{**x, "habitual": hab.get(x["clave"])} for x in prods
                              if x["ofertas"] or x["clave"] in hab]}
    if que == "buscar":
        prods = hogar.buscar(p.get("q", "")[:80])
        mirando = hogar.pedir_externos([x["clave"] for x in prods[:6]]) if p.get("pedir") else 0
        return {"productos": prods, "consultando": mirando}
    if que == "candidatos":
        return {"productos": hogar.candidatos(p["clave"], p["cadena"], p.get("q", "")[:80])}
    if que == "evolucion":
        return {"puntos": hogar.evolucion(hogar.sugeridas() if p.get("de") == "sugerida"
                                          else hogar.lista())}
    if que == "historial":
        return {"compras": hogar.historial()}
    if que == "tiendas":
        return {"tiendas": hogar.tiendas(), "elegidas": {c: t and t["id"]
                                                         for c, t in hogar.tienda_de().items()}}
    raise KeyError(que)


def _hacer(que: str, quien: str, d: dict) -> dict:
    if que == "anadir":
        for x in d["productos"][:150]:
            hogar.anadir(str(x["clave"]), float(x["n"]) if x.get("n") else None, quien)
    elif que == "editar":
        hogar.editar(d["clave"], d.get("n"), d.get("hecho"))
    elif que == "comprado":
        return {"id": hogar.comprar(dict(d["productos"]), quien)}
    elif que == "deshacer":
        hogar.deshacer(int(d["id"]), quien)
    elif que == "habitual":
        if not hogar.existe(d["clave"]):
            raise ValueError("ese producto no existe")
        if d.get("dias"):
            hogar.q("INSERT OR REPLACE INTO habituales VALUES(?,?,date('now'))", d["clave"],
                    min(max(int(d["dias"]), 1), 365))
        else:
            hogar.q("DELETE FROM habituales WHERE clave=?", d["clave"])
        hogar.cambio()
    elif que == "posponer":
        hogar.q("INSERT OR REPLACE INTO pospuestos VALUES(?,date('now','+'||?||' days'))",
                d["clave"], min(max(int(d.get("dias", 7)), 1), 90))
        hogar.cambio()
    elif que == "fijar":
        hogar.fijar(d["clave"], d["cadena"], d.get("sku"))
    elif que == "apuntar":
        hogar.apuntar(d["clave"], d["cadena"], float(d["precio"]), str(d.get("nombre") or ""),
                      float(d["cantidad"]) if d.get("cantidad") else None)
    elif que == "ajustes":
        antes = hogar.ajustes()
        a = hogar.guardar_ajustes(d)
        if (a["casa"], a["radio"]) != (antes["casa"], antes["radio"]):
            hogar.q("DELETE FROM varios WHERE k IN ('osm','osm_intento')")
        return a
    else:
        raise KeyError(que)
    return {"rev": hogar.revision()}


async def api(req: Request) -> Response:
    quien = _quien(req)
    if quien is None:
        return Response(status_code=404)
    que = req.path_params["que"]
    try:
        if req.method == "POST":
            if not req.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"error": "se espera JSON"}, 415)
            cuerpo = await req.body()
            if len(cuerpo) > 200_000:
                return JSONResponse({"error": "demasiado grande"}, 413)
            datos = await run_in_threadpool(_hacer, que, quien, json.loads(cuerpo))
        else:
            datos = await run_in_threadpool(_ver, que, quien, dict(req.query_params))
    except KeyError as e:
        return JSONResponse({"error": f"falta o no existe {e}"}, 400)
    except (ValueError, TypeError) as e:
        return JSONResponse({"error": str(e)}, 400)
    return JSONResponse(datos, headers={**CABECERAS, "Cache-Control": "no-store"})


async def foto(req: Request) -> Response:
    if _quien(req) is None:
        return Response(status_code=404)
    url = await run_in_threadpool(hogar.foto_ahorramas, req.path_params["sku"])
    return RedirectResponse(url, 302, {**CABECERAS, "Cache-Control": "private, max-age=604800"}) \
        if url else Response(status_code=404)


async def web(req: Request) -> Response:
    quien = _quien(req)
    if quien is None:
        return Response(status_code=404)
    nombre = req.path_params.get("fichero") or "index.html"
    if nombre == "app.webmanifest":
        return JSONResponse({
            "name": "Cesta", "short_name": "Cesta", "start_url": "./", "scope": "./",
            "display": "standalone", "background_color": "#ffffff", "theme_color": "#047857",
            "icons": [{"src": "icono.png", "sizes": "512x512", "type": "image/png"}]},
            media_type="application/manifest+json")
    ruta = WEB / nombre
    if ruta.parent != WEB or not ruta.is_file():
        return Response(status_code=404)
    return FileResponse(ruta, headers={**CABECERAS, "Cache-Control": "no-cache"})


def _cargar_llaves() -> None:
    """Sin llaves en el entorno, el servidor crea las suyas y las guarda con los datos."""
    global SECRETO
    if SECRETO and PERSONAS:
        return
    fichero = DATOS / "llaves.json"
    DATOS.mkdir(parents=True, exist_ok=True)
    g = json.loads(fichero.read_text()) if fichero.exists() else {"conector": secrets.token_hex(24),
                                                                  "personas": {}}
    for n in NOMBRES or ["Casa"]:
        g["personas"].setdefault(n, secrets.token_hex(24))
    fichero.touch(mode=0o600)
    fichero.write_text(json.dumps(g, ensure_ascii=False, indent=1))
    SECRETO = SECRETO or g["conector"]
    PERSONAS.update({k: n for n, k in g["personas"].items() if n in (NOMBRES or ["Casa"])})


def _es_de_casa(req: Request) -> bool:
    """Red local o Tailscale directo; nunca a través de un túnel o proxy ni con un dominio ajeno."""
    if any(h in req.headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded",
                                      "tailscale-funnel-request")):
        return False
    nombre = (req.url.hostname or "").lower()
    try:
        ip = ipaddress.ip_address(nombre)
        return ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return "." not in nombre or nombre.endswith(".local")


async def portada(req: Request) -> Response:
    if not _es_de_casa(req):
        return Response(status_code=404)
    if len(PERSONAS) == 1:
        return RedirectResponse(f"/u/{next(iter(PERSONAS))}/")
    botones = "".join(f'<a href="/u/{k}/">{html.escape(n)}</a>' for k, n in PERSONAS.items())
    return HTMLResponse(f"""<!DOCTYPE html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Cesta</title><style>
:root{{color-scheme:light dark}}body{{font:18px/1.4 system-ui,sans-serif;max-width:420px;margin:18vh auto;
padding:0 20px;background:light-dark(#fff,#000);color:light-dark(#0f172a,#eef4f1)}}h1{{font-size:32px;margin:0}}
a{{display:block;margin-top:12px;padding:18px;border-radius:16px;text-align:center;font-weight:700;
text-decoration:none;background:light-dark(#047857,#34d399);color:light-dark(#fff,#00251a)}}</style>
<h1>Cesta</h1><p>¿Quién entra? Ábrelo en tu móvil y añádelo a la pantalla de inicio.</p>{botones}</html>""",
                        headers={**CABECERAS, "Cache-Control": "no-store"})


async def salud(_req: Request) -> Response:
    n = {r["cadena"]: r["n"] for r in hogar.q("SELECT cadena, count(*) n FROM tiendas GROUP BY cadena")}
    e = hogar.q("SELECT v FROM varios WHERE k='osm_error'")
    return JSONResponse({"ok": bool(CAT.productos), "version": os.environ.get("CESTA_VERSION", "imagen"),
                         **_estado_datos(), "error": CAT.error,
                         "productos": {c: len(f) for c, f in CAT.por_cadena.items()}, "tiendas": n,
                         "mapa_error": e[0]["v"] if e and not n else None},
                        200 if CAT.productos else 503)


def _fondo() -> None:
    ultima = 0.0
    while True:
        hogar.despertar.clear()
        espera = hogar.tareas() if CAT.productos else 5
        ultima = time.monotonic()
        if espera == 60:  # sin nada pendiente: despertar en cuanto alguien busque algo
            hogar.despertar.wait(espera)
            espera = max(0.0, 21 - (time.monotonic() - ultima))
        time.sleep(espera)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for ruidoso in ("httpx", "mcp"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    _cargar_llaves()
    for llave in (SECRETO, *PERSONAS):
        if not re.fullmatch(r"[A-Za-z0-9]{32,}", llave):
            raise SystemExit("CESTA_SECRETO y cada llave necesitan al menos 32 letras o números")
    hogar.bd()
    threading.Thread(target=_bucle, daemon=True).start()
    threading.Thread(target=_fondo, daemon=True).start()
    # La protección por Host no aplica: se entra por el túnel con su propio nombre y
    # lo que cierra el paso es la ruta secreta.
    app = mcp.streamable_http_app(
        streamable_http_path=f"/{SECRETO}/mcp", stateless_http=True, json_response=True, host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    app.router.routes += [
        Route("/", portada),
        Route("/salud", salud),
        Route("/u/{llave}", lambda r: RedirectResponse(f"/u/{r.path_params['llave']}/")),
        Route("/u/{llave}/api/{que}", api, methods=["GET", "POST"]),
        Route("/u/{llave}/foto/{sku}", foto),
        Route("/u/{llave}/", web),
        Route("/u/{llave}/{fichero}", web),
    ]
    uvicorn.run(app, host="0.0.0.0", port=PUERTO, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
