-- Runs once, on first start of the Postgres container.

CREATE DATABASE langfuse;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
