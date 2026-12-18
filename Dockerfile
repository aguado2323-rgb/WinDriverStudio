FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py basicos.txt frescos.txt ./
COPY web ./web
RUN useradd --uid 10001 cesta && mkdir /datos && chown cesta /datos
USER cesta
VOLUME /datos
HEALTHCHECK --interval=60s --timeout=5s --start-period=90s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8765/salud', timeout=4)"]
CMD ["python", "-u", "servidor.py"]
