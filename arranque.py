"""Arranca Cesta y la mantiene al día desde un repositorio privado.

Cada 5 minutos mira si hay un commit nuevo en `main`. Si lo hay, pasa sus pruebas aparte y solo
entonces cambia; si la versión nueva no responde, vuelve a la anterior y no la reintenta.
Solo lee: la clave de despliegue se crea aquí, no sale del volumen y no puede escribir en GitHub.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

DATOS = Path(os.environ.get("CESTA_DATOS", "/datos"))
REPO = os.environ.get("CESTA_REPO", "")
RAMA = os.environ.get("CESTA_RAMA", "main")
CADA = float(os.environ.get("CESTA_ACTUALIZA_MIN", "5")) * 60
ESPERA = float(os.environ.get("CESTA_ESPERA_S", "120"))
PUERTO = os.environ.get("CESTA_PUERTO", "8765")
BASE = Path(__file__).resolve().parent  # la versión que trae la imagen
CLAVE = DATOS / "clave_repo"
CODIGO = DATOS / "codigo"
ESTADO = DATOS / "version.json"
SHA = re.compile(r"[0-9a-f]{40}")
fin = threading.Event()


def di(txt: str) -> None:
    print("actualizador:", txt, flush=True)


def estado() -> dict:
    try:
        return json.loads(ESTADO.read_text())
    except (OSError, ValueError):
        return {}


def apunta(**cambios) -> None:
    tmp = ESTADO.with_suffix(".tmp")
    tmp.write_text(json.dumps({**estado(), **cambios}))
    tmp.replace(ESTADO)


def clave_publica() -> str:
    if not CLAVE.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "cesta-solo-lectura",
                        "-f", str(CLAVE)], check=True)
    return CLAVE.with_suffix(".pub").read_text().strip()


def git(*args: str) -> str:
    entorno = {"PATH": os.environ["PATH"], "HOME": "/tmp", "GIT_TERMINAL_PROMPT": "0",
               "GIT_SSH_COMMAND": f"ssh -i {CLAVE} -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 "
                                  f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={BASE / 'github_hosts'}"}
    r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], env=entorno, text=True,
                       capture_output=True, timeout=120)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["git falló"])[-1])
    return r.stdout.strip()


def ultimo() -> str:
    sha = git("ls-remote", REPO, f"refs/heads/{RAMA}").split("\t")[0]
    return sha if SHA.fullmatch(sha) else ""


def descarga(sha: str) -> Path:
    destino = CODIGO / sha
    if destino.exists():
        return destino
    CODIGO.mkdir(exist_ok=True)
    tmp = CODIGO / f"{sha}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    git("clone", "-q", "--depth", "1", "--branch", RAMA, REPO, str(tmp))
    if git("-C", str(tmp), "rev-parse", "HEAD") != sha:
        raise RuntimeError("ha cambiado mientras se descargaba; se reintenta luego")
    shutil.rmtree(tmp / ".git")
    tmp.rename(destino)
    return destino


def valida(carpeta: Path) -> str | None:
    """Motivo por el que no se puede instalar, o None."""
    if (carpeta / "requirements.txt").read_text() != (BASE / "requirements.txt").read_text():
        return "cambian las dependencias: hay que reconstruir la imagen"
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "pruebas.py"], cwd=carpeta, text=True, capture_output=True, timeout=300,
                           env={"PATH": os.environ["PATH"], "CESTA_DATOS": d, "TMPDIR": d, "PYTHONDONTWRITEBYTECODE": "1"})
    return None if r.returncode == 0 else "no pasa las pruebas: " + (r.stderr.strip().splitlines() or ["?"])[-1]


class App:
    proceso: subprocess.Popen | None = None

    def arranca(self, carpeta: Path, version: str) -> None:
        self.proceso = subprocess.Popen([sys.executable, "-u", "servidor.py"], cwd=carpeta,
                                        env={**os.environ, "CESTA_VERSION": version[:7], "PYTHONDONTWRITEBYTECODE": "1"})

    def para(self) -> None:
        if self.proceso and self.proceso.poll() is None:
            self.proceso.terminate()
            try:
                self.proceso.wait(8)
            except subprocess.TimeoutExpired:
                self.proceso.kill()
                self.proceso.wait()

    def responde(self) -> bool:
        limite = time.monotonic() + ESPERA
        while time.monotonic() < limite and self.proceso.poll() is None and not fin.is_set():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/salud", timeout=4) as r:
                    if r.status == 200:
                        return True
            except OSError:
                pass
            fin.wait(2)
        return False


def instalada() -> tuple[Path, str]:
    sha = estado().get("sha", "")
    carpeta = CODIGO / sha
    return (carpeta, sha) if SHA.fullmatch(sha) and carpeta.is_dir() else (BASE, "imagen")


def revisa(app: App) -> None:
    sha, (antes, version) = ultimo(), instalada()
    if not sha or sha == version or sha == estado().get("mala"):
        return
    di(f"hay versión nueva, {sha[:7]}")
    carpeta = descarga(sha)
    if motivo := valida(carpeta):
        di(f"{sha[:7]} no se instala: {motivo}")
        apunta(mala=sha, motivo=motivo)
        shutil.rmtree(carpeta, ignore_errors=True)
        return
    app.para()
    app.arranca(carpeta, sha)
    if not app.responde():
        if fin.is_set():
            return
        di(f"{sha[:7]} no responde; vuelvo a {version[:7]}")
        app.para()
        app.arranca(antes, version)
        apunta(mala=sha, motivo="no responde al arrancar")
        return
    apunta(sha=sha, mala=None, motivo=None)
    di(f"instalada {sha[:7]}")
    for vieja in CODIGO.iterdir():
        if vieja not in (carpeta, antes):
            shutil.rmtree(vieja, ignore_errors=True)


def main() -> None:
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: fin.set())
    app = App()
    app.arranca(*instalada())
    if REPO:
        di(f"clave pública para GitHub (solo lectura): {clave_publica()}")
    proxima, aviso = time.monotonic() + min(20, CADA), ""
    while not fin.wait(1):
        if app.proceso.poll() is not None:
            app.para()
            sys.exit(app.proceso.returncode or 1)  # Docker lo vuelve a levantar
        if REPO and time.monotonic() >= proxima:
            try:
                revisa(app)
                aviso = ""
            except Exception as e:  # sin red o sin permiso todavía: la app sigue igual
                if str(e) != aviso:
                    di(f"no puedo leer el repositorio: {e}")
                aviso = str(e)
            proxima = time.monotonic() + CADA
    app.para()


if __name__ == "__main__":
    main()
