"""Textos en lenguaje sencillo para personas sin conocimientos técnicos.

Regla de estilo: frases cortas, sin siglas sin explicar, y siempre «qué pasa» + «qué puedes
hacer». El dato técnico (código, texto oficial de Microsoft) se muestra aparte, para quien
lo necesite o para buscar ayuda.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

GLOSSARY = {
    "controlador": "Un controlador (o «driver») es el pequeño programa que le explica a Windows cómo usar "
                   "una pieza del ordenador: la tarjeta gráfica, el Wi-Fi, el sonido… Si falta o está "
                   "estropeado, esa pieza no funciona bien.",
    "whql": "Significa que Microsoft lo ha probado y aprobado. Es la opción más segura.",
    "punto_restauracion": "Una «foto» de la configuración de Windows. Si algo sale mal después de un cambio, "
                          "puedes volver a como estaba desde «Restaurar sistema».",
    "runtime": "Paquetes gratuitos de Microsoft que muchos juegos y programas necesitan para abrirse. "
               "Si faltan, suelen salir errores como «falta VCRUNTIME140.dll».",
    "dism_sfc": "Dos herramientas de Windows que revisan sus propios archivos y reparan los dañados. "
                "No tocan tus documentos.",
    "id_hardware": "El «DNI» de la pieza: un código que identifica el modelo exacto. Sirve para buscar "
                   "el controlador correcto en la web del fabricante.",
    "msi": "Una forma más moderna de que una pieza avise al procesador. Cambiarlo solo tiene sentido si "
           "sabes lo que haces: un valor incorrecto puede hacer que la pieza deje de funcionar.",
}


@dataclass(frozen=True)
class Problem:
    title: str                      # qué pasa, en una frase
    meaning: str                    # explicación sencilla
    steps: tuple[str, ...]          # qué puedes hacer, en orden
    severity: str = "error"         # "error" | "warning" | "info"
    actions: tuple[str, ...] = field(default=())  # acciones que la app ofrece: restart, update, scan, reinstall, remove


_REINSTALL = ("Pulsa «Buscar controlador nuevo» para ver si Windows Update tiene uno.",
              "Si no aparece, descarga el controlador desde la web del fabricante del equipo o de la pieza.",
              "Reinicia el ordenador después de instalarlo.")

# Códigos del Administrador de dispositivos (ConfigManagerErrorCode). Texto oficial en
# scanner_engine.CM_ERROR_CODES; aquí, la versión para todo el mundo.
PROBLEMS: dict[int, Problem] = {
    1: Problem("La pieza no está bien configurada",
               "Windows no tiene la información que necesita para usarla, normalmente porque falta su controlador.",
               _REINSTALL, actions=("update", "restart")),
    3: Problem("El controlador puede estar dañado",
               "El programa que maneja esta pieza no funciona bien, o el ordenador se quedó sin memoria al cargarlo.",
               ("Cierra programas y reinicia el ordenador.", *_REINSTALL), actions=("restart", "update")),
    9: Problem("Windows no reconoce esta pieza",
               "La pieza informa de un identificador que Windows no entiende. Suele ser un fallo de la propia pieza o de la BIOS.",
               ("Reinicia el ordenador.", "Actualiza la BIOS desde la web del fabricante de la placa base.",
                "Si es un dispositivo USB, prueba en otro puerto."), actions=("scan",)),
    10: Problem("La pieza no puede arrancar",
                "Windows intentó ponerla en marcha y no lo consiguió. Casi siempre es un controlador antiguo o incorrecto.",
                ("Pulsa «Reiniciar dispositivo».", *_REINSTALL), actions=("restart", "update")),
    12: Problem("Le faltan recursos para funcionar",
                "Dos piezas están intentando usar los mismos recursos del ordenador y chocan entre sí.",
                ("Reinicia el ordenador.", "Si añadiste una pieza hace poco, retírala para ver si el error desaparece.",
                 "Actualiza la BIOS de la placa base."), actions=("scan",)),
    14: Problem("Hay que reiniciar el ordenador",
                "La pieza está lista, pero Windows necesita reiniciar para empezar a usarla.",
                ("Guarda tu trabajo y reinicia el ordenador.",), severity="warning"),
    16: Problem("Windows no sabe qué recursos usa la pieza", "Falta información para configurarla del todo.",
                ("Reinicia el ordenador.", *_REINSTALL), actions=("update",)),
    18: Problem("Hay que volver a instalar el controlador",
                "El controlador de esta pieza está incompleto o se instaló mal.", _REINSTALL, actions=("update", "restart")),
    19: Problem("La configuración guardada de esta pieza está dañada",
                "La información que Windows guarda sobre esta pieza tiene errores.",
                ("Pulsa «Quitar dispositivo» y luego «Buscar cambios de hardware» para que Windows la vuelva a detectar.",
                 "Si no se arregla, usa un punto de restauración anterior."), actions=("remove", "scan")),
    21: Problem("Windows está quitando esta pieza", "Se está desinstalando en este momento.",
                ("Espera unos segundos y reinicia el ordenador.",), severity="warning"),
    22: Problem("La pieza está desactivada",
                "Alguien (o algún programa) la apagó desde Windows. No está rota: solo está desactivada.",
                ("Si quieres usarla, actívala desde el Administrador de dispositivos (clic derecho > Habilitar dispositivo).",),
                severity="warning"),
    24: Problem("La pieza no está conectada o no se encuentra",
                "Windows recuerda esta pieza, pero ahora no la encuentra: puede estar desenchufada o estropeada.",
                ("Si es un aparato USB, comprueba que esté conectado.",
                 "Si ya no lo usas, puedes quitarlo con «Quitar dispositivo»: no pasa nada."),
                severity="info", actions=("remove", "scan")),
    28: Problem("Falta el controlador",
                "Windows detecta la pieza pero no tiene el programa necesario para usarla, así que no funciona.",
                _REINSTALL, actions=("update",)),
    29: Problem("La pieza está desactivada en la BIOS",
                "La propia placa base la tiene apagada, por debajo de Windows.",
                ("Entra en la BIOS al encender el ordenador (suele ser con la tecla Supr o F2) y actívala.",
                 "Si no sabes hacerlo, pide ayuda: un cambio equivocado en la BIOS puede impedir que arranque."),
                severity="warning"),
    31: Problem("Windows no puede cargar el controlador",
                "El controlador existe, pero no funciona con esta versión de Windows o está dañado.",
                ("Pulsa «Reiniciar dispositivo».", *_REINSTALL), actions=("restart", "update")),
    32: Problem("El controlador está desactivado", "El servicio que hace funcionar esta pieza está apagado.",
                _REINSTALL, actions=("update",)),
    33: Problem("Windows no sabe qué necesita esta pieza", "Puede ser un fallo de la pieza.",
                ("Reinicia el ordenador.", "Si sigue igual, la pieza podría estar averiada."), actions=("scan",)),
    34: Problem("La pieza necesita configurarse a mano",
                "Es un aparato antiguo que no se configura solo.",
                ("Consulta el manual del aparato.",), severity="warning"),
    35: Problem("La BIOS no da la información necesaria",
                "La placa base no le dice a Windows cómo usar esta pieza.",
                ("Actualiza la BIOS desde la web del fabricante de la placa base.",)),
    36: Problem("Conflicto de configuración de la pieza", "Hay un ajuste de la BIOS que no encaja.",
                ("Revisa los ajustes de la BIOS o restáuralos a los valores de fábrica.",)),
    37: Problem("El controlador no se pudo iniciar", "El controlador falló al arrancar.",
                ("Pulsa «Reiniciar dispositivo».", *_REINSTALL), actions=("restart", "update")),
    38: Problem("Hay que reiniciar para cargar el controlador",
                "Una versión anterior del controlador sigue cargada en memoria.",
                ("Reinicia el ordenador.",), severity="warning"),
    39: Problem("El controlador falta o está dañado", "Windows no encuentra el archivo del controlador.",
                _REINSTALL, actions=("update",)),
    40: Problem("Falta información del controlador", "Su configuración está incompleta.",
                _REINSTALL, actions=("update",)),
    41: Problem("Windows no encuentra la pieza",
                "El controlador se cargó, pero la pieza no responde. Puede estar desconectada.",
                ("Comprueba que esté bien conectada.", "Pulsa «Buscar cambios de hardware»."), actions=("scan", "update")),
    42: Problem("Pieza duplicada", "Windows ve la misma pieza dos veces.",
                ("Reinicia el ordenador.",), actions=("scan",)),
    43: Problem("Windows ha detenido la pieza porque dio un error",
                "La pieza o su controlador avisaron de un fallo y Windows la apagó para protegerse. "
                "Es muy común en tarjetas gráficas y Wi-Fi tras una actualización.",
                ("Pulsa «Reiniciar dispositivo»: muchas veces basta.",
                 "Si vuelve a pasar, instala el controlador más reciente.",
                 "Si nada funciona, la pieza podría estar averiada."), actions=("restart", "update")),
    44: Problem("Un programa ha apagado esta pieza", "Alguna aplicación o servicio la desactivó.",
                ("Reinicia el ordenador.",), severity="warning", actions=("restart",)),
    45: Problem("La pieza no está conectada ahora mismo",
                "Es un aparato que usaste antes y ahora está desconectado. Es normal.",
                ("Si ya no lo usas, puedes quitarlo con «Quitar dispositivo».",), severity="info", actions=("remove",)),
    46: Problem("Windows se está apagando", "No se puede usar la pieza mientras el sistema se apaga.",
                ("Espera a que termine.",), severity="info"),
    47: Problem("Lista para quitar", "Usaste «Quitar hardware de forma segura».",
                ("Desconéctala y vuelve a conectarla para usarla.",), severity="info"),
    48: Problem("Windows ha bloqueado este controlador",
                "Se sabe que este controlador da problemas, así que Windows no lo deja funcionar.",
                ("Instala una versión más nueva del controlador.",), actions=("update",)),
    49: Problem("Windows tiene demasiada información guardada",
                "El registro del sistema se ha llenado demasiado.",
                ("Quita los dispositivos desconectados desde «Reparar».", "Reinicia el ordenador."), actions=("remove",)),
    50: Problem("No se pudieron aplicar todos los ajustes", "La pieza funciona, pero no del todo.",
                _REINSTALL, severity="warning", actions=("update",)),
    51: Problem("La pieza espera a otra", "Necesita que otra pieza arranque antes.",
                ("Reinicia el ordenador.",), severity="warning"),
    52: Problem("Windows no puede comprobar que el controlador sea de confianza",
                "El controlador no tiene una firma digital válida. Puede ser antiguo o no oficial.",
                ("Instala el controlador oficial del fabricante o el de Windows Update.",
                 "Evita controladores descargados de webs no oficiales."), actions=("update",)),
    53: Problem("Reservada para depuración", "Esta pieza la está usando una herramienta para desarrolladores.",
                ("Si no sabes qué es, reinicia el ordenador.",), severity="info"),
    54: Problem("La pieza está reiniciándose", "Falló y Windows la está reiniciando.",
                ("Espera un momento.",), severity="warning"),
    56: Problem("Windows sigue configurándola", "Aún está terminando de prepararla.",
                ("Espera un momento o reinicia.",), severity="info"),
}


def problem_for(code: int | None) -> Problem | None:
    """Explicación sencilla de un código; None si el dispositivo funciona (código 0)."""
    if code in (0, None):
        return None
    return PROBLEMS.get(int(code), Problem(
        "La pieza tiene un problema",
        f"Windows informa del código {code}, que no es habitual.",
        ("Reinicia el ordenador.", *_REINSTALL), actions=("restart", "update")))


# Categorías de dispositivo con nombre comprensible e ilustración.
CLASSES: dict[str, tuple[str, str]] = {
    "display": ("Tarjeta gráfica", "gpu"), "monitor": ("Pantallas", "display"),
    "net": ("Red e Internet", "ethernet"), "bluetooth": ("Bluetooth", "bluetooth"),
    "media": ("Sonido", "audio"), "audioendpoint": ("Altavoces y micrófonos", "audio"),
    "diskdrive": ("Discos", "ssd"), "scsiadapter": ("Controladoras de disco", "ssd"),
    "hdc": ("Controladoras de disco", "ssd"), "volume": ("Unidades", "ssd"),
    "usb": ("USB", "usb"), "hidclass": ("Teclado, ratón y mandos", "mouse"),
    "keyboard": ("Teclado, ratón y mandos", "mouse"), "mouse": ("Teclado, ratón y mandos", "mouse"),
    "xboxcomposite": ("Teclado, ratón y mandos", "mouse"), "camera": ("Cámaras", "camera"),
    "image": ("Cámaras", "camera"), "printer": ("Impresoras", "printer"), "printqueue": ("Impresoras", "printer"),
    "processor": ("Procesador", "cpu"), "system": ("Componentes de la placa base", "board"),
    "firmware": ("Componentes de la placa base", "board"), "computer": ("Componentes de la placa base", "board"),
    "softwaredevice": ("Dispositivos virtuales", "device"), "softwarecomponent": ("Dispositivos virtuales", "device"),
}

CATEGORY_ORDER = ["Tarjeta gráfica", "Red e Internet", "Sonido", "Altavoces y micrófonos", "Discos", "USB",
                  "Teclado, ratón y mandos", "Bluetooth", "Cámaras", "Pantallas", "Impresoras", "Procesador",
                  "Controladoras de disco", "Componentes de la placa base", "Unidades", "Dispositivos virtuales", "Otros"]


def category(pnp_class: str, name: str = "") -> tuple[str, str]:
    """(nombre de categoría, icono) para una clase PnP de Windows."""
    key = (pnp_class or "").lower()
    if key == "net" and any(w in (name or "").lower() for w in ("wi-fi", "wifi", "wireless", "wlan", "802.11")):
        return "Red e Internet", "wifi"
    return CLASSES.get(key, ("Otros", "device"))


STATUS = {
    "ok": ("Funciona bien", "Esta pieza funciona y no necesita nada."),
    "update": ("Hay una versión nueva", "Funciona, pero hay un controlador más reciente aprobado por Microsoft. "
                                         "Instalarlo puede corregir fallos y mejorar el rendimiento."),
    "error": ("No funciona bien", ""),
    "warning": ("Necesita atención", ""),
    "info": ("Aviso", ""),
    "ignored": ("No se revisa", "La has excluido de las revisiones. Puedes volver a incluirla cuando quieras."),
}


def signer_text(signed: bool | None, signer: str) -> str:
    s = (signer or "").lower()
    if signed is False:
        return "Sin firma digital: no se puede comprobar quién lo hizo"
    if "hardware compatibility publisher" in s:
        return "Aprobado por Microsoft (WHQL)"
    if "microsoft windows" in s:
        return "Incluido en Windows"
    if signer:
        return f"Firmado por {signer}"
    return "Desconocida"


def plain_date(iso: str) -> str:
    months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
              "octubre", "noviembre", "diciembre"]
    try:
        y, m, d = (int(x) for x in iso[:10].split("-"))
        return f"{d} de {months[m - 1]} de {y}"
    except (ValueError, IndexError):
        return iso or "Desconocida"


def age_hint(iso: str, today_year: int) -> str:
    """Una fecha antigua no significa que esté mal: muchos controladores de Windows llevan
    fecha de 2006 a propósito."""
    try:
        year = int(iso[:4])
    except (ValueError, TypeError):
        return ""
    if year <= 2006:
        return "La fecha de 2006 es normal en los controladores que vienen con Windows."
    if today_year - year >= 4:
        return "Es un controlador antiguo. Si la pieza funciona bien, no hace falta cambiarlo."
    return ""


_BOARD_MAKERS = {"asustek": "ASUS", "micro-star": "MSI", "gigabyte": "Gigabyte", "asrock": "ASRock",
                 "hewlett": "HP", "dell": "Dell", "lenovo": "Lenovo"}


def clean_name(name: str) -> str:
    """Quita adornos como (TM), (R) o «6-Core Processor» para que el nombre se lea mejor."""
    import re

    out = re.sub(r"\((?:TM|R|tm|r)\)|[®™]", "", name or "")
    out = re.sub(r"\s+\d+-Core Processor$|\s+Processor$|\s+CPU$", "", out.strip())
    return re.sub(r"\s{2,}", " ", out).strip() or (name or "")


def clean_maker(maker: str) -> str:
    low = (maker or "").lower()
    for key, short in _BOARD_MAKERS.items():
        if key in low:
            return short
    return re.sub(r"\s+(INC\.?|CO\.?,? LTD\.?|CORPORATION|CORP\.?)$", "", (maker or "").strip(), flags=re.I) if maker else ""
