-- Exécuté une seule fois, à la création du volume PostgreSQL.
-- Un utilisateur et une base par service : chacun ne voit que ses données.
-- Mots de passe de développement local uniquement (Kubernetes : Secrets).
CREATE USER catalog WITH PASSWORD 'catalog-dev';
CREATE DATABASE catalog OWNER catalog;

CREATE USER orders WITH PASSWORD 'orders-dev';
CREATE DATABASE orders OWNER orders;
