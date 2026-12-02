# Native AMD64 and ARM64: Debian supplies matched Chromium/ChromeDriver packages.
ARG PYTHON_IMAGE=python:3.13-slim-bookworm
FROM ${PYTHON_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data PORT=8080
RUN apt-get update && apt-get install -y --no-install-recommends tzdata chromium chromium-driver ca-certificates fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 classcheck \
    && useradd --uid 10001 --gid classcheck --no-create-home classcheck \
    && mkdir -p /data && chown classcheck:classcheck /data
WORKDIR /opt/classcheck
ENV HOME=/data CHROMIUM_NO_SANDBOX=1
COPY --chown=classcheck:classcheck app/ ./app/
USER classcheck
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8080')+'/healthz', timeout=3)"
CMD ["python", "-m", "app.server"]
