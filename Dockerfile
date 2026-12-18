FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py basicos.txt frescos.txt github_hosts ./
COPY web ./web
RUN useradd --uid 10001 cesta && mkdir /datos && chown cesta /datos
USER cesta
VOLUME /datos
HEALTHCHECK --interval=60s --timeout=5s --start-period=90s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8765/salud', timeout=4)"]
CMD ["python", "-u", "arranque.py"]
