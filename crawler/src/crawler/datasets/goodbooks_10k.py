"""Goodbooks-10k rating dataset adapter.

Source: https://github.com/zygmuntz/goodbooks-10k
Ingest writes ``ratings/goodbooks-10k/raw/books.csv`` (+ meta.json).
"""

from __future__ import annotations

import io

import pandas as pd

DATASET_ID = "goodbooks-10k"
URL = (
    "https://raw.githubusercontent.com/zygmuntz/goodbooks-10k/"
    "refs/heads/master/books.csv"
)
RAW_FILENAME = "books.csv"

# Intermediate columns expected by the clean job (before book_key / dedup).
CATALOG_COLUMNS = [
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


def parse_raw(raw_bytes: bytes) -> pd.DataFrame:
    """Map Goodbooks ``books.csv`` bytes to intermediate catalog columns."""
    df = pd.read_csv(io.BytesIO(raw_bytes), dtype=str, keep_default_na=False)

    title = df["title"].where(df["title"].str.strip() != "", df["original_title"])

    return pd.DataFrame(
        {
            "title": title,
            "authors": df["authors"],
            "publication_year": df["original_publication_year"],
            "isbn10": df["isbn"],
            "isbn13": df["isbn13"],
            "rating": df["average_rating"],
            "ratings_count": df["ratings_count"],
            "source_dataset": DATASET_ID,
            "source_row_id": df["book_id"],
            "goodreads_book_id": df["goodreads_book_id"],
            "language": df["language_code"],
        }
    )[CATALOG_COLUMNS]
