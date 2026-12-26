# Image unique pour les 4 services. Le service est choisi au build :
#   docker build --build-arg SERVICE=catalog --build-arg EXTRAS="[db]" .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 1. Dépendances (la bibliothèque commune). Couche réutilisée tant que
#    apps/common ne change pas : les rebuilds sont rapides.
COPY common/ /opt/common/
ARG EXTRAS=""
RUN pip install "/opt/common${EXTRAS}"

# 2. Code du service
ARG SERVICE
WORKDIR /app
COPY ${SERVICE}/ /app/

# 3. Jamais root dans un conteneur
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

# Relie l'image au dépôt GitHub (affichée dans l'onglet « Packages » du dépôt)
LABEL org.opencontainers.image.source="https://github.com/dali999999/sentinel-aiops" \
      org.opencontainers.image.licenses="MIT"
