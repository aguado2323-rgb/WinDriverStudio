"""Utilidades comunes: ejecución segura de comandos y pool de hilos con COM.

Todas las operaciones del backend reciben un callback ``log(str)`` y escriben en él
cada línea de salida de los comandos que ejecutan, de modo que la interfaz las muestra
en el panel de registro en tiempo real.

Seguridad:
- Las herramientas del sistema se ejecutan SIEMPRE por ruta absoluta (System32), nunca por
  nombre. Windows busca un ejecutable por nombre primero en la carpeta de la app y en el
  directorio actual, así que un ``pnputil.exe`` plantado junto al .exe portable se ejecutaría
  con permisos de administrador.
- Nunca se usa ``shell=True``: los argumentos viajan como lista.
"""
from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

LogFn = Callable[[str], None]
IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
CONSOLE_ENCODING = "oem" if IS_WINDOWS else "utf-8"

file_logger = logging.getLogger("windriverstudio")
file_logger.setLevel(logging.INFO)
file_logger.propagate = False


def configure_file_log(log_dir: Path) -> Path | None:
    """Registro persistente con rotación (5 x 1 MB) para diagnosticar incidencias."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "windriverstudio.log"
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        file_logger.handlers.clear()
        file_logger.addHandler(handler)
        return path
    except OSError:
        return None


class AdminRequiredError(PermissionError):
    """La acción necesita que la app se haya abierto como Administrador."""


class CancelledError(RuntimeError):
    """El usuario canceló la operación."""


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


# ---------------------------------------------------------------------------
# Resolución de ejecutables por ruta absoluta
# ---------------------------------------------------------------------------
def system_dir() -> Path:
    """System32 real (Sysnative si un proceso de 32 bits corre en Windows de 64 bits)."""
    if not IS_WINDOWS:
        return Path("/usr/bin")
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, 260)
    windows = Path(buf.value or os.environ.get("SystemRoot", r"C:\Windows"))
    if sys.maxsize <= 2**32 and (windows / "Sysnative").is_dir():
        return windows / "Sysnative"
    return windows / "System32"


_SYSTEM_TOOLS = {
    "pnputil": "pnputil.exe", "dism": "Dism.exe", "sfc": "sfc.exe", "reg": "reg.exe",
    "netsh": "netsh.exe", "ipconfig": "ipconfig.exe", "shutdown": "shutdown.exe",
    "msconfig": "msconfig.exe", "powershell": r"WindowsPowerShell\v1.0\powershell.exe",
}


def resolve_tool(name: str) -> str:
    """Devuelve la ruta absoluta de una herramienta permitida. Nunca busca en PATH ni en el
    directorio actual. Una ruta absoluta existente se devuelve tal cual."""
    key = name.lower().removesuffix(".exe")
    if key in _SYSTEM_TOOLS:
        return str(system_dir() / _SYSTEM_TOOLS[key])
    if key == "winget":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidate = Path(local) / "Microsoft" / "WindowsApps" / "winget.exe"
            if candidate.exists():
                return str(candidate)
        raise FileNotFoundError("winget no está instalado. Instala «App Installer» desde Microsoft Store.")
    path = Path(name)
    if path.is_absolute():
        return str(path)
    raise ValueError(f"Ejecutable no permitido por nombre relativo: {name}")


def tool_available(name: str) -> bool:
    try:
        return Path(resolve_tool(name)).exists()
    except (FileNotFoundError, ValueError):
        return False


def _decode(raw: bytes, encoding: str | None = None) -> str:
    # sfc.exe y algunas herramientas escriben UTF-16LE cuando la salida está redirigida.
    if raw.count(b"\x00") > len(raw) // 4:
        raw = raw.replace(b"\x00", b"")
    try:
        return raw.decode(encoding or CONSOLE_ENCODING, errors="replace")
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


# Procesos en curso, para poder cancelarlos desde la interfaz.
_running: set[subprocess.Popen] = set()
_running_lock = threading.Lock()
_cancel_event = threading.Event()


def cancel_all() -> int:
    """Termina los procesos externos en curso. Devuelve cuántos se han detenido."""
    _cancel_event.set()
    with _running_lock:
        procs = list(_running)
    for p in procs:
        try:
            p.kill()
        except OSError:
            pass
    return len(procs)


def reset_cancel() -> None:
    _cancel_event.clear()


def check_cancelled() -> None:
    if _cancel_event.is_set():
        raise CancelledError("Operación cancelada.")


_PROGRESS = re.compile(r"(\d{1,3})(?:[.,]\d+)?\s?%")


class _LineEmitter:
    """Filtra la salida: quita repeticiones y reduce las barras de progreso (DISM/SFC
    escriben cientos de líneas «[=== 12.3% ]») a una cada 10 %."""

    def __init__(self, log: LogFn | None):
        self.log = log
        self.last = ""
        self.last_bucket = -1
        self.lines: list[str] = []

    def emit(self, line: str) -> None:
        """La salida completa se conserva en ``lines`` (los llamadores la analizan);
        solo se filtra lo que se muestra en el registro."""
        if not line:
            return
        self.lines.append(line)
        if not self.log or line == self.last:
            return
        m = _PROGRESS.search(line)
        if m and len(line) < 120:
            bucket = min(int(m.group(1)), 100) // 10
            if bucket == self.last_bucket:
                return
            self.last_bucket = bucket
        self.last = line
        self.log(line)


def run_command(args: Sequence[str], log: LogFn | None = None, timeout: float | None = None,
                ok_codes: Sequence[int] = (0,), echo: bool = True, encoding: str | None = None) -> CommandResult:
    """Ejecuta un comando por ruta absoluta y vuelca su salida línea a línea en ``log``.

    ``timeout`` se aplica de verdad aunque el proceso siga escribiendo (temporizador que lo
    mata), y ``cancel_all()`` lo detiene desde la interfaz.
    """
    check_cancelled()
    args = list(args)
    try:
        args[0] = resolve_tool(args[0])
    except (FileNotFoundError, ValueError) as exc:
        if log:
            log(str(exc))
        return CommandResult(args, 127, str(exc))
    if echo and log:
        log("> " + subprocess.list2cmdline([Path(args[0]).name, *args[1:]]))
    file_logger.info("exec %s", subprocess.list2cmdline(args))
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                                cwd=str(system_dir()) if IS_WINDOWS else None)
    except OSError as exc:
        msg = f"No se pudo ejecutar {Path(args[0]).name}: {exc}"
        if log:
            log(msg)
        return CommandResult(args, 127, msg)

    with _running_lock:
        _running.add(proc)
    timed_out = threading.Event()

    def _expire() -> None:
        timed_out.set()
        try:
            proc.kill()
        except OSError:
            pass

    timer = threading.Timer(timeout, _expire) if timeout else None
    if timer:
        timer.daemon = True
        timer.start()
    out = _LineEmitter(log)
    try:
        assert proc.stdout is not None
        buffer = b""
        while True:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
            if not chunk:
                break
            buffer += chunk
            parts = re.split(rb"\r\n|\r|\n", buffer)
            buffer = parts.pop()
            for raw in parts:
                out.emit(_decode(raw, encoding).strip())
        if buffer.strip():
            out.emit(_decode(buffer, encoding).strip())
        code = proc.wait()
    finally:
        if timer:
            timer.cancel()
        with _running_lock:
            _running.discard(proc)
        if proc.stdout:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if timed_out.is_set():
        code = -1
        if log:
            log("Tiempo de espera agotado; proceso detenido.")
    elif _cancel_event.is_set():
        raise CancelledError("Operación cancelada.")
    if log and code not in ok_codes:
        log(f"El comando terminó con código {code}.")
    file_logger.info("exit %s -> %s", Path(args[0]).name, code)
    return CommandResult(args, code, "\n".join(out.lines))


_PS_PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "


def run_powershell(script: str, log: LogFn | None = None, timeout: float | None = 600,
                   echo: bool = True) -> CommandResult:
    """PowerShell (ruta absoluta, sin perfil) con salida UTF-8."""
    if echo and log:
        log("PS> " + script.strip().replace("\n", " ; ")[:400])
    res = run_command(["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _PS_PREFIX + script],
                      None, timeout=timeout, echo=False, encoding="utf-8")
    text = res.output
    if log:
        for line in text.splitlines():
            if line.strip():
                log(line.rstrip())
        if res.returncode != 0:
            log(f"PowerShell terminó con código {res.returncode}.")
    return CommandResult(res.args, res.returncode, text)


def powershell_json(script: str, log: LogFn | None = None, timeout: float | None = 600) -> list[dict[str, Any]]:
    """Ejecuta un script que termina en ``ConvertTo-Json`` y devuelve siempre una lista."""
    if log:
        log("PS> " + script.strip().replace("\n", " ; ")[:300])
    res = run_powershell(script, None, timeout=timeout, echo=False)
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
    try:
        data = json.loads(text[start:])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"PowerShell devolvió datos que no se pudieron leer ({exc.msg}).") from exc
    return data if isinstance(data, list) else [data]


def ps_quote(value: str) -> str:
    """Cita una cadena para PowerShell con comillas simples (también las tipográficas)."""
    return "'" + re.sub(r"(['‘’‚‛])", r"\1\1", value) + "'"


def open_url(url: str) -> None:
    """Abre una web en el navegador del usuario SIN permisos de administrador.

    La app corre elevada; abrir el navegador directamente lo heredaría (un navegador elevado
    es un riesgo). explorer.exe delega en la sesión normal del usuario.
    """
    if not url.startswith("https://") or any(c in url for c in '"\r\n'):
        raise ValueError("Solo se abren direcciones https.")
    if IS_WINDOWS:
        subprocess.Popen([str(system_dir().parent / "explorer.exe"), url], creationflags=CREATE_NO_WINDOW)
    else:
        import webbrowser
        webbrowser.open(url)


_INSTANCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_&.#{}\-\\ ]{2,400}$")


def validate_instance_id(instance_id: str) -> str:
    """Un InstanceId válido no puede empezar por «/» ni «-» (pnputil lo leería como opción)."""
    if not _INSTANCE_ID.match(instance_id or ""):
        raise ValueError(f"Identificador de dispositivo no válido: {instance_id!r}")
    return instance_id


# ---------------------------------------------------------------------------
# Pool de hilos con COM inicializado y cola de mensajes para la interfaz.
# ---------------------------------------------------------------------------
class TaskRunner:
    """Ejecuta funciones del backend fuera del hilo de la interfaz.

    Los mensajes se depositan en ``self.events`` (queue.Queue) como tuplas:
      ("log", texto) | ("done", callback, resultado) | ("error", callback, excepción, traza)
      | ("finished", clave)
    La interfaz vacía la cola periódicamente con ``after()``.
    """

    def __init__(self, max_workers: int = 3) -> None:
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="wds-worker")
        self._lock = threading.Lock()
        self.running: dict[str, float] = {}

    def log(self, text: str) -> None:
        file_logger.info("%s", text)
        self.events.put(("log", text))

    def is_running(self, key: str) -> bool:
        with self._lock:
            return key in self.running

    def busy(self) -> bool:
        with self._lock:
            return bool(self.running)

    def submit(self, key: str, fn: Callable[..., Any], *args: Any,
               on_done: Callable[[Any], None] | None = None, **kwargs: Any) -> Future | None:
        """Lanza ``fn`` salvo que ya haya una tarea con la misma ``key`` en curso."""
        with self._lock:
            if key in self.running:
                return None
            self.running[key] = time.monotonic()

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
            except Exception as exc:  # noqa: BLE001 - se informa a la interfaz
                file_logger.exception("Tarea %s falló", key)
                self.events.put(("error", None, exc, traceback.format_exc()))
                return None
            finally:
                if com is not None:
                    com.CoUninitialize()
                with self._lock:
                    self.running.pop(key, None)
                self.events.put(("finished", key))

        return self._pool.submit(wrapper)

    def shutdown(self) -> None:
        cancel_all()
        self._pool.shutdown(wait=False, cancel_futures=True)
