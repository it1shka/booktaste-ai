"""Crawl public-domain book content from the cleaned catalog.

Load ``catalog/books.csv``, keep rows with ``publication_year <= max_year``
(default 1928 — a PD *heuristic*, not a legal determination), prefer ISBN
rows, cap with ``--limit``, match via Gutendex (ISBN then title+author),
download plain text into ``books/content/``, and write ``books/manifest.jsonl``.
Idempotent: skips rows whose content object already exists.
"""

from __future__ import annotations

import io
import json

import pandas as pd

from crawler.datasets.registry import (
    BOOKS_BUCKET,
    CATALOG_BUCKET,
    books_content_key,
    books_manifest_key,
    catalog_books_key,
)
from crawler.integrations import get_s3_client
from crawler.matching import match_catalog_row
from crawler.sources.gutendex import GutendexClient
from crawler.storage_utils import ensure_bucket_exists, object_exists

# Heuristic cutoff for public-domain candidacy (US life+70 / 1929 rule of thumb).
# Not a legal determination — only a filter for the crawl pool.
DEFAULT_MAX_YEAR = 1928
DEFAULT_LIMIT = 50


def _has_isbn(row: pd.Series) -> bool:
    isbn13 = row.get("isbn13")
    isbn10 = row.get("isbn10")
    if pd.notna(isbn13) and str(isbn13).strip():
        return True
    return bool(pd.notna(isbn10) and str(isbn10).strip())


def _load_catalog(s3) -> pd.DataFrame:
    key = catalog_books_key()
    if not object_exists(s3, CATALOG_BUCKET, key):
        raise FileNotFoundError(
            f"Missing catalog s3://{CATALOG_BUCKET}/{key}; run clean first"
        )
    response = s3.get_object(Bucket=CATALOG_BUCKET, Key=key)
    body = response["Body"].read()
    return pd.read_csv(io.BytesIO(body))


def select_candidates(
    catalog: pd.DataFrame,
    *,
    max_year: int = DEFAULT_MAX_YEAR,
    limit: int = DEFAULT_LIMIT,
) -> pd.DataFrame:
    """Filter by year, prioritize ISBN rows, then apply ``limit``."""
    if catalog.empty:
        return catalog.copy()

    work = catalog.copy()
    if "publication_year" not in work.columns:
        raise ValueError("catalog is missing publication_year column")

    years = pd.to_numeric(work["publication_year"], errors="coerce")
    # Year ≤ max_year is a PD pool heuristic, not a copyright decision.
    eligible = work.loc[years.notna() & (years <= max_year)].copy()
    if eligible.empty:
        return eligible

    eligible["_has_isbn"] = eligible.apply(_has_isbn, axis=1)
    # ISBN first (preferred Gutendex match), then title+author-only.
    eligible = eligible.sort_values(
        by=["_has_isbn"],
        ascending=False,
        kind="stable",
    ).reset_index(drop=True)

    if limit is not None and limit >= 0:
        eligible = eligible.head(limit)

    return eligible.drop(columns=["_has_isbn"]).reset_index(drop=True)


def _manifest_entry(
    *,
    book_key: str,
    status: str,
    gutenberg_id: int | None = None,
    match_method: str | None = None,
    source_url: str | None = None,
    message: str | None = None,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "book_key": book_key,
        "status": status,
        "gutenberg_id": gutenberg_id,
        "match_method": match_method,
        "source_url": source_url,
        "message": message,
    }
    return entry


def _crawl_one(
    s3,
    client: GutendexClient,
    row: pd.Series,
) -> dict[str, object]:
    book_key = str(row["book_key"])
    content_key = books_content_key(book_key)

    # Idempotent: skip network work when plain text is already stored.
    if object_exists(s3, BOOKS_BUCKET, content_key):
        return _manifest_entry(
            book_key=book_key,
            status="skipped",
            message=f"already at s3://{BOOKS_BUCKET}/{content_key}",
        )

    try:
        hit = match_catalog_row(client, row)
    except Exception as exc:  # noqa: BLE001 — per-row; keep job running
        return _manifest_entry(
            book_key=book_key,
            status="error",
            message=f"match failed: {exc}",
        )

    if hit is None:
        return _manifest_entry(book_key=book_key, status="not_found")

    try:
        text = client.download_text(hit.source_url)
    except Exception as exc:  # noqa: BLE001 — per-row; keep job running
        return _manifest_entry(
            book_key=book_key,
            status="error",
            gutenberg_id=hit.gutenberg_id,
            match_method=hit.match_method,
            source_url=hit.source_url,
            message=f"download failed: {exc}",
        )

    s3.put_object(
        Bucket=BOOKS_BUCKET,
        Key=content_key,
        Body=text.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
    )
    return _manifest_entry(
        book_key=book_key,
        status="found",
        gutenberg_id=hit.gutenberg_id,
        match_method=hit.match_method,
        source_url=hit.source_url,
    )


def run(*, limit: int = DEFAULT_LIMIT, max_year: int = DEFAULT_MAX_YEAR) -> None:
    """Match catalog candidates on Gutendex and store plain text + manifest."""
    if limit < 0:
        raise SystemExit("crawl: --limit must be >= 0")

    s3 = get_s3_client()
    try:
        catalog = _load_catalog(s3)
    except FileNotFoundError as exc:
        raise SystemExit(f"crawl: {exc}") from exc

    years = pd.to_numeric(catalog["publication_year"], errors="coerce")
    pool = catalog.loc[years.notna() & (years <= max_year)]
    pool_with_isbn = int(pool.apply(_has_isbn, axis=1).sum()) if not pool.empty else 0
    pool_without_isbn = len(pool) - pool_with_isbn

    candidates = select_candidates(catalog, max_year=max_year, limit=limit)
    selected_isbn = (
        int(candidates.apply(_has_isbn, axis=1).sum()) if not candidates.empty else 0
    )

    ensure_bucket_exists(s3, BOOKS_BUCKET)

    print(
        f"crawl: catalog={len(catalog)} "
        f"year<={max_year} pool={len(pool)} "
        f"(isbn={pool_with_isbn}, title_author={pool_without_isbn}) "
        f"selected={len(candidates)} (isbn={selected_isbn}) limit={limit}"
    )

    summary = {
        "found": 0,
        "not_found": 0,
        "skipped": 0,
        "error": 0,
    }
    manifest_lines: list[str] = []

    with GutendexClient() as client:
        for _, row in candidates.iterrows():
            entry = _crawl_one(s3, client, row)
            status = str(entry["status"])
            if status in summary:
                summary[status] += 1
            else:
                summary["error"] += 1
            manifest_lines.append(json.dumps(entry, ensure_ascii=False))
            print(
                f"crawl: {entry['book_key']} -> {status}"
                + (
                    f" gutenberg_id={entry['gutenberg_id']}"
                    if entry.get("gutenberg_id") is not None
                    else ""
                )
            )

    manifest_body = (
        ("\n".join(manifest_lines) + "\n").encode("utf-8") if manifest_lines else b""
    )
    manifest_key = books_manifest_key()
    s3.put_object(
        Bucket=BOOKS_BUCKET,
        Key=manifest_key,
        Body=manifest_body,
        ContentType="application/x-ndjson",
    )

    print(f"crawl: wrote s3://{BOOKS_BUCKET}/{manifest_key}")
    print(
        "crawl: summary "
        f"found={summary['found']} "
        f"not_found={summary['not_found']} "
        f"skipped={summary['skipped']} "
        f"error={summary['error']}"
    )
