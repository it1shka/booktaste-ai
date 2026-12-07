# Booktaste crawler

One-shot jobs that ingest rating datasets into S3 (RustFS), clean them into a
normalized catalog, and crawl public-domain book text from Project Gutenberg.

Same Docker image, three Compose services / CLI subcommands: `ingest`, `clean`,
`crawl`.

## Prerequisites

1. Start storage from `../infra` (creates the external Docker network `storage`):

   ```bash
   cd ../infra
   # .env must set S3_SECRET_KEY (S3_ACCESS_KEY defaults to booktaste)
   docker compose up -d
   ```

2. From this directory, set the same S3 credentials in `.env` (Compose reads
   `S3_SECRET_KEY` / optional `S3_ACCESS_KEY`).

## Run jobs

One-shot services (no restart). Typical order:

```bash
docker compose run --rm ingest
docker compose run --rm clean
docker compose run --rm crawl
# or with flags:
docker compose run --rm crawl uv run crawler crawl --limit 50 --max-year 1928
```

Optional: ingest a single registered dataset:

```bash
docker compose run --rm ingest uv run crawler ingest --dataset goodbooks-10k
```

Locally (with uv and S3 env pointing at the storage endpoint):

```bash
uv run crawler ingest [--dataset goodbooks-10k]
uv run crawler clean
uv run crawler crawl [--limit 50] [--max-year 1928]
```

Oracle / remote: use the same Compose file and job commands; only the host and
secrets change.

## Storage layout (RustFS)

| Path | Meaning |
|------|---------|
| `ratings/<dataset_id>/raw/...` | Raw file as downloaded |
| `ratings/<dataset_id>/meta.json` | Source URL, timestamp, checksum |
| `catalog/books.csv` | Normalized book metadata after clean |
| `catalog/clean_report.json` | Rows in/out and drop reasons |
| `books/content/<book_key>.txt` | Plain text downloaded from Project Gutenberg |
| `books/manifest.jsonl` | Crawl attempt log (JSON Lines per try) |

Manifest statuses: `found`, `not_found`, `skipped`, `error`. Each line includes
`book_key`, `status`, optional `gutenberg_id` / `match_method` (`isbn` |
`title_author`) / `source_url` / `message`.

## Jobs

- **ingest** — downloads registered rating datasets into `ratings/…/raw/`.
  Idempotent: skips if the raw object already exists.
- **clean** — reads raw objects, normalizes title/author/ISBN/year, drops
  incomplete rows, deduplicates (ISBN, then title+author), writes `catalog/`.
- **crawl** — Project Gutenberg only (via public [Gutendex](https://gutendex.com/),
  no API key). Filters catalog to `publication_year <= --max-year` (default 1928;
  PD *heuristic*, not legal), prioritizes ISBN rows, applies `--limit` (default
  50), matches each row (ISBN query, then title+author), downloads plain text
  into `books/content/`, and writes `books/manifest.jsonl`. Idempotent: skips
  when `books/content/<book_key>.txt` already exists. Rate-limits Gutendex
  requests (~0.5 s between calls, polite User-Agent). Prints a short
  found / not_found / skipped / error summary at the end.

Verification (infra up, catalog already cleaned):

```bash
docker compose run --rm crawl uv run crawler crawl --limit 20
```

A second run of the same `book_key`s should report `skipped` for existing
content objects.

## Adding a rating dataset

No Compose changes. Add an adapter and register it:

1. Create `src/crawler/datasets/<name>.py` with at least:
   - `DATASET_ID`, `URL`, `RAW_FILENAME`
   - `parse_raw(raw_bytes: bytes) -> pd.DataFrame` returning the intermediate
     columns expected by clean (see `goodbooks_10k.CATALOG_COLUMNS`: `title`,
     `authors`, `publication_year`, `isbn10`, `isbn13`, `rating`,
     `ratings_count`, `source_dataset`, `source_row_id`, plus optional
     `goodreads_book_id`, `language`).

2. Register in `src/crawler/datasets/registry.py`: import the module and add a
   `RatingDataset(...)` entry to `DATASETS`.

3. Re-run ingest (optionally `--dataset <id>`) then clean.
