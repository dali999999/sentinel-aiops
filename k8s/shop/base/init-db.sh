#!/bin/sh
# Exécuté une seule fois, à la création du volume PostgreSQL.
# Un utilisateur et une base par service. Les mots de passe viennent du Secret.
set -e
psql -v ON_ERROR_STOP=1 --username postgres <<EOSQL
CREATE USER catalog WITH PASSWORD '${CATALOG_DB_PASSWORD}';
CREATE DATABASE catalog OWNER catalog;
CREATE USER orders WITH PASSWORD '${ORDERS_DB_PASSWORD}';
CREATE DATABASE orders OWNER orders;
EOSQL
