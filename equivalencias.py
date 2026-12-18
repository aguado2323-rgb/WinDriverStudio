"""Equivalencias: qué producto de cada cadena responde a lo mismo.

Las de los básicos salen de reglas revisadas a mano (basicos.txt). Son reglas y
no códigos para que, si una cadena retira un producto, se encuentre su sustituto.
Para el resto hay emparejado automático, que exige mismo tipo, formato y marca.
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path


def plano(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def _partir(linea: str, sep: str) -> list[str]:
    """Corta por sep solo fuera de paréntesis (las regex llevan '|' dentro)."""
    partes, nivel, act = [], 0, ""
    for ch in linea:
        nivel += (ch == "(") - (ch == ")")
        if ch == sep and nivel == 0:
            partes.append(act)
            act = ""
        else:
            act += ch
    return [*partes, act]


def leer(ruta: Path = Path(__file__).with_name("basicos.txt")) -> list[dict]:
    salida = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip() or linea.startswith("#"):
            continue
        p = _partir(linea, "|")
        no = [x.strip() for x in p[4].split(",") if x.strip()]
        salida.append({
            "id": p[0], "nombre": p[1], "categoria": p[2],
            "si": [re.compile(x if "\\" in x else plano(x)) for x in _partir(p[3], "&") if x],
            "no": [re.compile(x if "\\" in x else r"(?<![a-z0-9])" + re.escape(plano(x)))
                   for x in no],
            "cantidad": float(p[5]), "unidad": p[6],
            "blanca": "b" in p[7], "granel": "g" in p[7], "dias": int(p[8])})
    return salida


# Elaborados y envasados que comparten nombre con el fresco.
_ELABORADO = """yogur,zumo,nectar,batido,smoothie,pure,mermelada,confitura,almibar,lata,conserva,frasco,
tarro,bote,crema,sopa,salsa,congelad,ultracong,deshidrat,seco,seca,pasas,polvo,molid,granulad,frit,chips,
snack,recubiert,chocolate,helado,sorbete,refresco,infusion,gel,champu,jabon,colonia,ambientador,vela,
galleta,barrita,caramelo,golosina,chicle,gominola,licor,vino,vinagre,aceite,encurtid,bebe,infantil,
potito,potitos,perro,gato,comida,untar,pate,pizza,relleno,rellena,ensalada,gazpacho,asado,asada,asados,
marinad,adobad,empanad,rebozad,finas hierbas,barbacoa,ajillo,ecolog,bio,micro,preparad,cortado y,
tortita,postre,gelatina,bebida,sabor,tarta,bizcocho,pan,queso,pack 3,cocktail,alino,mix,pouch,bolsita,
tinte,mascarilla,esponja,natillas,flan,kefir,bifidus,petit,agua,te,tonica,ginebra,vodka,cerveza,sidra,
desodorante,crema,locion,balsamo,suavizante,detergente,cuchillo,pincho,brocheta,croqueta,nuggets,listo,
tempura,gabardina,alimento,girasol,oliva,tinta,picant,light"""
_COMUN = {
    "Fruta y verdura": _ELABORADO + ",cocid,rallad,guisad",
    "Carne": _ELABORADO + ",cocid,embuchad,curad,loncha,fiambre,guisad,caldo,sopa,iman,ahumad",
    "Pescado": _ELABORADO + ",ahumad,escabeche,tomate,surimi,salpicon,anchoa,natural,mari marinera,al punto de sal",
}


def leer_frescos(ruta: Path = Path(__file__).with_name("frescos.txt")) -> list[dict]:
    salida, grupo = [], ""
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if linea.startswith("@"):
            grupo = linea[1:].strip()
        elif linea.strip() and not linea.startswith("#"):
            p = _partir(linea, "|")
            si = [re.compile(x if "\\" in x else plano(x)) for x in _partir(p[1], "&") if x]
            propias = [x.strip() for x in p[2].split(",") if x.strip()]
            no = [re.compile(r"(?<![a-z0-9])" + re.escape(plano(x))) for x in propias]
            for x in _COMUN[grupo].replace("\n", "").split(","):
                c = re.compile(r"(?<![a-z0-9])" + re.escape(x) + (r"\b" if len(x) < 5 else ""))
                # «remolacha cocida» es el producto: no se excluye por lo que él mismo pide
                if not c.search(plano(p[0])) and not any(x in y.pattern for y in si):
                    no.append(c)
            salida.append({"id": "f-" + re.sub(r"[^a-z0-9]+", "-", plano(p[0])), "nombre": p[0],
                           "categoria": grupo, "si": si, "no": no, "cantidad": float(p[3]),
                           "unidad": "kg", "blanca": False, "granel": True, "dias": int(p[4])})
    return salida


def encaja(regla: dict, f: dict) -> bool:
    """Si una ficha responde a la regla, sin mirar cuánto cuesta."""
    n = f["_p"]
    if regla["granel"] and f.get("fresco") is False:
        return False
    if any(not r.search(n) for r in regla["si"]) or any(r.search(n) for r in regla["no"]):
        return False
    if f["tam"]:
        return f["tam"][1] == regla["unidad"]
    # A granel en Ahorramas: sin formato en el nombre, el precio es por kg.
    return regla["granel"] and f["cadena"] == "ahorramas" and not _PIEZA.search(n)


def compra(necesito: float, ficha: dict, granel: bool) -> tuple[float, float, float | None]:
    """(envases, coste, cantidad que te llevas) para cubrir lo que necesitas."""
    tam = ficha.get("tam")
    if not tam:
        if granel:  # precio por kg
            return necesito, round(ficha["precio"] * necesito, 2), necesito
        return 1, ficha["precio"], None
    q = tam[0]
    if granel and q <= necesito * 1.25:  # piezas o bandejas a peso: se paga lo que pesa
        return round(necesito / q, 2), round(ficha["precio"] / q * necesito, 2), necesito
    n = max(1, round(necesito / q))
    if n * q < necesito * .8:
        n += 1
    return n, round(n * ficha["precio"], 2), round(n * q, 3)


_PIEZA = re.compile(r"bandeja|bolsa|malla|unidad|pieza|\bud|manojo|pack")


def elegir(regla: dict, fichas: list[dict]) -> dict | None:
    """Mejor producto de una cadena para una regla; None antes que algo distinto."""
    mejor = None
    for f in fichas:
        if not encaja(regla, f):
            continue
        n, tam = f["_p"], f["tam"]
        q = tam[0] if tam else regla["cantidad"]
        desv = abs(math.log(q / regla["cantidad"]))
        if regla["granel"]:
            if desv > 2.2:
                continue
            nota = math.log(max(compra(regla["cantidad"], f, True)[1], .01)) + .15 * desv
        else:
            veces = regla["cantidad"] / q
            if 1.4 < veces <= 12 and abs(veces - round(veces)) < .03 * veces:
                desv = min(desv, .12 * math.log(veces) + .05)  # 6 briks valen por un pack
            if desv > .75:
                continue
            nota = math.log(f["precio_unitario"] or f["precio"]) + .8 * desv
        clave = (regla["blanca"] and not f.get("marca_blanca"), nota, len(n))
        if mejor is None or clave < mejor[0]:
            mejor = (clave, f)
    return mejor[1] if mejor else None


_PROPIAS = set("""hacendado bosque verde deliplus compy dia lactea vegecampo alipende lanta bodyplus
super paco imaqe nuestra alacena seleccion mari marinera al punto planeta bebe junior gran saborfera
almazara olivar arrozona diante molino cafeteria galleteca fidias salseo llama temptation arom arte
naturmundo alina tu mielove fruticampo marca blanca pack bandeja aprox aproximadamente unidad ud u g
gr kg ml cl l litro lavado rollo botella brik lata bote tarro bolsa sin gluten""".split())


def _nucleo(f: dict) -> frozenset[str]:
    return frozenset(t for t in f["_t"] if t not in _PROPIAS and not re.match(r"\d", t))


# Palabras que cambian el producto: si están en uno y no en el otro, no son lo mismo.
_CLAVE = set("""integral light ligero ligera zero cero desnatado desnatada semidesnatado
semidesnatada entero entera descafeinado bio ecologico ecologica lactosa azucar sal picante ahumado
congelado congelada ultracongelado ultracongelada vegano vegana bebe nino infantil perro gato virgen
extra iberico iberica chocolate fresa limon naranja vainilla coco griego liquido polvo capsula
proteina alcohol cafeina cherry diet digestive gas tostada mortadela jamon mascarpone
pasteurizada fresca instantaneo soluble molido grano""".split())


def parecido(origen: dict, fichas: list[dict]) -> dict | None:
    """Equivalente automático de un producto cualquiera en otra cadena, o None."""
    a = _nucleo(origen)
    if not a or not origen["tam"]:
        return None
    blanca, mejor = bool(origen.get("marca_blanca")), None
    for f in fichas:
        if bool(f.get("marca_blanca")) != blanca or not f["tam"] or f["tam"][1] != origen["tam"][1]:
            continue
        if not blanca and not (f["_marca"] <= set(origen["_t"])
                               and origen["_marca"] <= set(f["_t"])):
            continue  # en primeras marcas tiene que ser la misma
        b = _nucleo(f)
        comun = len(a & b)
        if not comun or (a ^ b) & _CLAVE:
            continue
        j = comun / len(a | b)
        desv = abs(math.log(f["tam"][0] / origen["tam"][0]))
        if origen.get("fresco") and f.get("fresco") is not False and origen["tam"][1] == "kg":
            desv = 0  # en los frescos el peso de la pieza da igual: se comparan por kilo
        if j < .6 or desv > .3:
            continue
        clave = (-round(j, 2), desv, f["precio"])
        if mejor is None or clave < mejor[0]:
            mejor = (clave, f)
    return mejor[1] if mejor else None
