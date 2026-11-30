# OrgaSSI — image de production
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    TZ=Europe/Paris

# Certificat racine du proxy d'entreprise (inspection TLS) : déposer le .crt dans certs/ca/ avant le build
COPY certs/ca/ /usr/local/share/ca-certificates/orgassi/
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && update-ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY orgassi/ orgassi/
COPY config.example.yaml .

# Utilisateur dédié sans privilèges ; seules les données (/data) sont inscriptibles
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin orgassi \
 && mkdir /data && chown orgassi:orgassi /data
USER orgassi

ENV ORGASSI_DIR=/data \
    ORGASSI_COOKIE_SECURE=1 \
    ORGASSI_DERRIERE_PROXY=1

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status != 200)"

# 1 processus (stockage fichier + import en mémoire), plusieurs threads ; écritures sérialisées par l'application
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--no-control-socket", \
     "--access-logfile", "-", "--forwarded-allow-ips", "*", "orgassi.web:creer_app()"]
