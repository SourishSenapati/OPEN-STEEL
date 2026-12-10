FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENSTEEL_HOST=0.0.0.0 \
    OPENSTEEL_PORT=8090 \
    OPENSTEEL_AUDIT_DB=/data/opensteel_l2_audit.db

WORKDIR /app

COPY pyproject.toml requirements.txt README.md LICENSE ./
COPY opensteel_l2 ./opensteel_l2
COPY cockpit ./cockpit
COPY config ./config
COPY samples ./samples

RUN pip install --no-cache-dir . && \
    useradd -m -u 10001 opensteel && \
    mkdir -p /data && chown -R opensteel:opensteel /data /app

USER opensteel
EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/v1/health', timeout=3)" || exit 1

CMD ["opensteel-server"]
