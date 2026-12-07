"""Clean raw rating metadata into a normalized catalog.

Reads ``ratings/<dataset_id>/raw/...``, normalizes title/author/ISBN/year,
drops rows without minimal metadata, deduplicates (ISBN → title+author),
and writes:

- ``catalog/books.csv``
- ``catalog/clean_report.json``
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import UTC, datetime

import pandas as pd

from crawler.datasets.registry import (
    CATALOG_BUCKET,
    RATINGS_BUCKET,
    RatingDataset,
    catalog_books_key,
    catalog_report_key,
    list_datasets,
    raw_object_key,
)
from crawler.integrations import get_s3_client
from crawler.storage_utils import ensure_bucket_exists, object_exists

CATALOG_OUTPUT_COLUMNS = [
    "book_key",
    "title",
    "authors",
    "publication_year",
    "isbn10",
    "isbn13",
    "rating",
    "ratings_count",
    "source_dataset",
    "source_row_id",
    "goodreads_book_id",
    "language",
]

_EMPTY = frozenset({"", "nan", "none", "null", "n/a", "na"})


def _blank_to_none(value: object) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    if not text or text.lower() in _EMPTY:
        return None
    return text


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _normalize_title(value: object) -> str | None:
    text = _blank_to_none(value)
    return _collapse_ws(text) if text else None


def _normalize_authors(value: object) -> str | None:
    text = _blank_to_none(value)
    return _collapse_ws(text) if text else None


def _digits_only(text: str) -> str:
    return re.sub(r"\D", "", text)


def _normalize_isbn10(value: object) -> str | None:
    text = _blank_to_none(value)
    if text is None:
        return None
    # Goodbooks often stores ISBN-10 without a leading zero.
    cleaned = text.replace("-", "").replace(" ", "")
    if re.fullmatch(r"\d{9}[\dXx]", cleaned):
        return cleaned.upper()
    digits = _digits_only(cleaned)
    if len(digits) == 9:
        return f"0{digits}"
    if len(digits) == 10:
        return digits
    return None


def _normalize_isbn13(value: object) -> str | None:
    text = _blank_to_none(value)
    if text is None:
        return None
    # Source CSV stores isbn13 in scientific notation (e.g. 9.780439e+12).
    if re.search(r"[eE][+-]?\d+", text) or ("." in text and text.replace(".", "", 1).isdigit()):
        try:
            text = f"{int(float(text))}"
        except ValueError:
            return None
    digits = _digits_only(text)
    if len(digits) == 13:
        return digits
    if len(digits) == 12:
        return f"0{digits}"
    return None


def _normalize_year(value: object) -> int | None:
    text = _blank_to_none(value)
    if text is None:
        return None
    try:
        year = int(float(text))
    except ValueError:
        return None
    if 1000 <= year <= 2100:
        return year
    return None


def _normalize_float(value: object) -> float | None:
    text = _blank_to_none(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _normalize_int(value: object) -> int | None:
    text = _blank_to_none(value)
    if text is None:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _normalize_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "title": df["title"].map(_normalize_title),
            "authors": df["authors"].map(_normalize_authors),
            "publication_year": df["publication_year"].map(_normalize_year),
            "isbn10": df["isbn10"].map(_normalize_isbn10),
            "isbn13": df["isbn13"].map(_normalize_isbn13),
            "rating": df["rating"].map(_normalize_float),
            "ratings_count": df["ratings_count"].map(_normalize_int),
            "source_dataset": df["source_dataset"].map(_blank_to_none),
            "source_row_id": df["source_row_id"].map(_blank_to_none),
            "goodreads_book_id": df["goodreads_book_id"].map(_blank_to_none),
            "language": df["language"].map(_blank_to_none),
        }
    )
    out["publication_year"] = out["publication_year"].astype("Int64")
    out["ratings_count"] = out["ratings_count"].astype("Int64")
    return out


def _drop_incomplete(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Require non-empty title and authors."""
    missing_title = df["title"].isna()
    missing_authors = df["authors"].isna()
    drop_reasons = {
        "missing_title": int(missing_title.sum()),
        "missing_authors": int((~missing_title & missing_authors).sum()),
    }
    keep = ~(missing_title | missing_authors)
    return df.loc[keep].reset_index(drop=True), drop_reasons


def _dedup_key_isbn(row: pd.Series) -> str | None:
    if pd.notna(row["isbn13"]) and row["isbn13"]:
        return f"isbn13:{row['isbn13']}"
    if pd.notna(row["isbn10"]) and row["isbn10"]:
        return f"isbn10:{row['isbn10']}"
    return None


def _dedup_key_title_author(row: pd.Series) -> str:
    title = str(row["title"]).casefold()
    authors = str(row["authors"]).casefold()
    return f"ta:{title}|{authors}"


def _completeness_score(row: pd.Series) -> tuple:
    """Prefer richer rows when collapsing duplicates."""
    return (
        int(pd.notna(row["isbn13"]) and bool(row["isbn13"])),
        int(pd.notna(row["isbn10"]) and bool(row["isbn10"])),
        int(pd.notna(row["publication_year"])),
        int(row["ratings_count"]) if pd.notna(row["ratings_count"]) else -1,
        int(pd.notna(row["rating"])),
        int(pd.notna(row["language"]) and bool(row["language"])),
    )


def _deduplicate(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    if df.empty:
        return df, {"duplicate_isbn": 0, "duplicate_title_author": 0}

    work = df.copy()
    work["_score"] = work.apply(_completeness_score, axis=1)
    work["_isbn_key"] = work.apply(_dedup_key_isbn, axis=1)
    work["_ta_key"] = work.apply(_dedup_key_title_author, axis=1)

    before = len(work)
    with_isbn = work[work["_isbn_key"].notna()].sort_values("_score", ascending=False)
    without_isbn = work[work["_isbn_key"].isna()]

    kept_isbn = with_isbn.drop_duplicates(subset=["_isbn_key"], keep="first")
    duplicate_isbn = before - len(without_isbn) - len(kept_isbn)

    merged = pd.concat([kept_isbn, without_isbn], ignore_index=True)
    before_ta = len(merged)
    merged = merged.sort_values("_score", ascending=False)
    kept = merged.drop_duplicates(subset=["_ta_key"], keep="first")
    duplicate_title_author = before_ta - len(kept)

    kept = kept.drop(columns=["_score", "_isbn_key", "_ta_key"]).reset_index(drop=True)
    return kept, {
        "duplicate_isbn": int(duplicate_isbn),
        "duplicate_title_author": int(duplicate_title_author),
    }


def _make_book_key(row: pd.Series) -> str:
    if pd.notna(row["isbn13"]) and row["isbn13"]:
        return f"isbn13:{row['isbn13']}"
    if pd.notna(row["isbn10"]) and row["isbn10"]:
        return f"isbn10:{row['isbn10']}"
    payload = f"{str(row['title']).casefold()}|{str(row['authors']).casefold()}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"ta:{digest}"


def _load_raw(s3, dataset: RatingDataset) -> bytes:
    key = raw_object_key(dataset)
    if not object_exists(s3, RATINGS_BUCKET, key):
        raise FileNotFoundError(
            f"Missing raw object s3://{RATINGS_BUCKET}/{key}; run ingest first"
        )
    response = s3.get_object(Bucket=RATINGS_BUCKET, Key=key)
    return response["Body"].read()


def run() -> None:
    """Normalize ingested rating metadata into ``catalog/``."""
    datasets = list_datasets()
    if not datasets:
        print("clean: no datasets registered")
        return

    s3 = get_s3_client()
    ensure_bucket_exists(s3, CATALOG_BUCKET)

    frames: list[pd.DataFrame] = []
    source_ids: list[str] = []
    for dataset in datasets:
        print(f"clean: loading s3://{RATINGS_BUCKET}/{raw_object_key(dataset)}")
        try:
            raw = _load_raw(s3, dataset)
        except FileNotFoundError as exc:
            raise SystemExit(f"clean: {exc}") from exc
        frame = dataset.parse_raw(raw)
        frames.append(frame)
        source_ids.append(dataset.id)
        print(f"clean: parsed {len(frame)} rows from {dataset.id}")

    combined = pd.concat(frames, ignore_index=True)
    rows_in = len(combined)

    normalized = _normalize_frame(combined)
    after_drop, drop_reasons = _drop_incomplete(normalized)
    after_dedup, dedup_reasons = _deduplicate(after_drop)

    catalog = after_dedup.copy()
    catalog["book_key"] = catalog.apply(_make_book_key, axis=1)
    # If two different ISBN forms somehow share a key collision, keep first.
    catalog = catalog.drop_duplicates(subset=["book_key"], keep="first")
    catalog = catalog[CATALOG_OUTPUT_COLUMNS]

    rows_out = len(catalog)
    report = {
        "cleaned_at": datetime.now(UTC).isoformat(),
        "sources": source_ids,
        "rows_in": rows_in,
        "rows_out": rows_out,
        "dropped": {**drop_reasons, **dedup_reasons},
    }

    books_buf = io.StringIO()
    catalog.to_csv(books_buf, index=False)
    books_body = books_buf.getvalue().encode("utf-8")
    books_key = catalog_books_key()
    report_key = catalog_report_key()

    s3.put_object(
        Bucket=CATALOG_BUCKET,
        Key=books_key,
        Body=books_body,
        ContentType="text/csv",
    )
    s3.put_object(
        Bucket=CATALOG_BUCKET,
        Key=report_key,
        Body=json.dumps(report, indent=2).encode("utf-8"),
        ContentType="application/json",
    )

    print(
        f"clean: wrote s3://{CATALOG_BUCKET}/{books_key} "
        f"({rows_in} in → {rows_out} out)"
    )
    print(f"clean: wrote s3://{CATALOG_BUCKET}/{report_key}")
    print(f"clean: drop summary {report['dropped']}")
