# Booktaste notebooks

Local Jupyter for exploratory analysis against S3-compatible storage (RustFS).
No Compose service for notebooks — run Lab on the host and talk to storage on
`127.0.0.1:9000`.

## Prerequisites

1. Start infra (API on **9000**, console on **9001**, both localhost-only):

   ```bash
   cd ../infra
   # .env must set S3_SECRET_KEY (S3_ACCESS_KEY defaults to booktaste)
   docker compose up -d
   ```

2. Ensure the `clean` job has already written `catalog/books.csv` (and
   `catalog/clean_report.json`) — see `../crawler/README.md`.

3. In this directory, copy env and use the **same** keys as infra/crawler:

   ```bash
   cp .env.example .env
   # set S3_SECRET_KEY (and optionally S3_ACCESS_KEY) to match ../infra/.env
   ```

   `S3_ENDPOINT_URL` defaults in `.env.example` to `http://127.0.0.1:9000`
   for host-side Jupyter (not the Docker hostname `storage`).

## Setup and run

```bash
cd notebooks
uv sync
uv run jupyter lab
```

Open notebooks under `analysis/`. Load `.env` before creating the S3 client
(e.g. `python-dotenv` / `load_dotenv()`), or export the variables in your shell.

## What lives where

| Path | Meaning |
|------|---------|
| `analysis/` | Notebooks (EDA on catalog, rating datasets, …) |
| `.env` | Local S3 credentials (not committed; see `.env.example`) |
