"""Utilidades comunes: ejecución transparente de comandos y pool de hilos con COM.

Todas las operaciones del backend reciben un callback ``log(str)`` y escriben en él
cada línea de salida de los comandos que ejecutan, de modo que la interfaz las muestra
en el panel de registro en tiempo real.
"""
from __future__ import annotations

import ctypes
import json
import queue
import subprocess
import sys
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Sequence

LogFn = Callable[[str], None]
IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
CONSOLE_ENCODING = "oem" if IS_WINDOWS else "utf-8"


class AdminRequiredError(PermissionError):
    """La acción necesita que la app se haya abierto como Administrador."""


def is_admin() -> bool:
    """Comprobación no intrusiva del token actual. No intenta elevar privilegios."""
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def require_admin(action: str) -> None:
    if not is_admin():
        raise AdminRequiredError(
            f"«{action}» necesita permisos de administrador. Cierra la app y ábrela con "
            "clic derecho > Ejecutar como administrador."
        )


def _decode(raw: bytes) -> str:
    # sfc.exe y algunas herramientas escriben UTF-16LE cuando la salida está redirigida.
    if raw.count(b"\x00") > len(raw) // 4:
        raw = raw.replace(b"\x00", b"")
    try:
        return raw.decode(CONSOLE_ENCODING, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


@dataclass
class CommandResult:
    args: Sequence[str]
    returncode: int
    output: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_command(args: Sequence[str], log: LogFn | None = None, timeout: float | None = None,
                ok_codes: Sequence[int] = (0,), echo: bool = True) -> CommandResult:
    """Ejecuta un comando y vuelca su salida línea a línea en ``log``.

    Nunca usa ``shell=True``: los argumentos se pasan como lista.
    """
    if echo and log:
        log("> " + subprocess.list2cmdline(list(args)))
    lines: list[str] = []
    try:
        proc = subprocess.Popen(
            list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        msg = f"No se encontró el ejecutable: {args[0]}"
        if log:
            log(msg)
        return CommandResult(args, 127, msg)

    assert proc.stdout is not None
    buffer = b""
    while True:
        chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
        if not chunk:
            break
        buffer += chunk
        # Soporta tanto \n como \r (DISM y SFC actualizan el progreso con \r).
        while True:
            idx_n, idx_r = buffer.find(b"\n"), buffer.find(b"\r")
            candidates = [i for i in (idx_n, idx_r) if i != -1]
            if not candidates:
                break
            idx = min(candidates)
            line = _decode(buffer[:idx]).strip()
            buffer = buffer[idx + 1:]
            if line:
                lines.append(line)
                if log:
                    log(line)
    if buffer.strip():
        line = _decode(buffer).strip()
        lines.append(line)
        if log:
            log(line)
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -1
        if log:
            log("Tiempo de espera agotado; proceso detenido.")
    if log and code not in ok_codes:
        log(f"El comando terminó con código {code}.")
    return CommandResult(args, code, "\n".join(lines))


def run_powershell(script: str, log: LogFn | None = None, timeout: float | None = None,
                   echo: bool = True) -> CommandResult:
    if echo and log:
        log("PS> " + script.strip().replace("\n", " ; ")[:400])
    return _run_ps_utf8(script, log, timeout)


def _run_ps_utf8(script: str, log: LogFn | None, timeout: float | None) -> CommandResult:
    """PowerShell con salida forzada a UTF-8 para que los acentos lleguen bien."""
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script]
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              creationflags=CREATE_NO_WINDOW, timeout=timeout)
    except subprocess.TimeoutExpired:
        if log:
            log("PowerShell: tiempo de espera agotado.")
        return CommandResult(args, -1, "")
    except FileNotFoundError:
        if log:
            log("No se encontró powershell.exe.")
        return CommandResult(args, 127, "")
    text = proc.stdout.decode("utf-8", errors="replace").strip()
    if log:
        for line in text.splitlines():
            if line.strip():
                log(line.rstrip())
        if proc.returncode != 0:
            log(f"PowerShell terminó con código {proc.returncode}.")
    return CommandResult(args, proc.returncode, text)


def powershell_json(script: str, log: LogFn | None = None, timeout: float | None = 300) -> list[dict[str, Any]]:
    """Ejecuta un script que termina en ``ConvertTo-Json`` y devuelve siempre una lista."""
    if log:
        log("PS> " + script.strip().replace("\n", " ; ")[:300])
    res = _run_ps_utf8(script, None, timeout)
    if res.returncode != 0:
        if log:
            log(res.output or f"PowerShell terminó con código {res.returncode}.")
        return []
    text = res.output.strip()
    if not text:
        return []
    start = min([i for i in (text.find("["), text.find("{")) if i != -1], default=-1)
    if start < 0:
        if log:
            log(text)
        return []
    data = json.loads(text[start:])
    return data if isinstance(data, list) else [data]


def ps_quote(value: str) -> str:
    """Cita una cadena para PowerShell con comillas simples."""
    return "'" + value.replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# Pool de hilos con COM inicializado y cola de mensajes para la interfaz.
# ---------------------------------------------------------------------------
class TaskRunner:
    """Ejecuta funciones del backend fuera del hilo de la interfaz.

    Los mensajes se depositan en ``self.events`` (queue.Queue) como tuplas:
      ("log", texto) | ("done", callback, resultado) | ("error", callback_error, excepción, traza)
    La interfaz vacía la cola periódicamente con ``after()``.
    """

    def __init__(self, max_workers: int = 4) -> None:
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="wds-worker")
        self.active = 0

    def log(self, text: str) -> None:
        self.events.put(("log", text))

    def submit(self, fn: Callable[..., Any], *args: Any,
               on_done: Callable[[Any], None] | None = None,
               on_error: Callable[[BaseException], None] | None = None,
               **kwargs: Any) -> Future:
        self.active += 1

        def wrapper() -> Any:
            com = None
            try:
                try:
                    import pythoncom  # type: ignore
                    pythoncom.CoInitialize()
                    com = pythoncom
                except ImportError:
                    com = None
                result = fn(*args, log=self.log, **kwargs)
                self.events.put(("done", on_done, result))
                return result
            except BaseException as exc:  # noqa: BLE001 - se informa a la interfaz
                self.events.put(("error", on_error, exc, traceback.format_exc()))
                return None
            finally:
                if com is not None:
                    com.CoUninitialize()
                self.events.put(("finished",))

        return self._pool.submit(wrapper)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
