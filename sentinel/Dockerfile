# Image de Sentinel. Construite par la chaîne de release (tag vX.Y.Z), comme les services.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /opt/sentinel
COPY pyproject.toml ./
COPY sentinel/ ./sentinel/
RUN pip install .

# Jamais root dans un conteneur
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sentinel
USER 10001

EXPOSE 8000
CMD ["python", "-m", "sentinel", "surveiller", "--config", "/etc/sentinel/sentinel.yaml"]

LABEL org.opencontainers.image.source="https://github.com/dali999999/sentinel-aiops" \
      org.opencontainers.image.licenses="MIT"
