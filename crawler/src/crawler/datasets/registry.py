"""Registry of rating datasets available for ingest / clean."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from crawler.datasets import goodbooks_10k
from crawler.datasets.goodbooks_10k import DATASET_ID, RAW_FILENAME, URL

RATINGS_BUCKET = "ratings"
CATALOG_BUCKET = "catalog"
BOOKS_BUCKET = "books"

ParseRaw = Callable[[bytes], pd.DataFrame]


@dataclass(frozen=True)
class RatingDataset:
    """Descriptor for a rating dataset source."""

    id: str
    url: str
    raw_filename: str
    parse_raw: ParseRaw


DATASETS: dict[str, RatingDataset] = {
    DATASET_ID: RatingDataset(
        id=DATASET_ID,
        url=URL,
        raw_filename=RAW_FILENAME,
        parse_raw=goodbooks_10k.parse_raw,
    ),
}


def list_datasets() -> list[RatingDataset]:
    """Return all registered datasets in registration order."""
    return list(DATASETS.values())


def get_dataset(dataset_id: str) -> RatingDataset:
    """Look up a dataset by id; raise KeyError with a helpful message if missing."""
    try:
        return DATASETS[dataset_id]
    except KeyError as exc:
        known = ", ".join(DATASETS) or "(none)"
        raise KeyError(
            f"Unknown dataset id {dataset_id!r}. Registered: {known}"
        ) from exc


def raw_object_key(dataset: RatingDataset) -> str:
    """S3 key for the raw file: ``<dataset_id>/raw/<filename>``."""
    return f"{dataset.id}/raw/{dataset.raw_filename}"


def meta_object_key(dataset: RatingDataset) -> str:
    """S3 key for ingest metadata: ``<dataset_id>/meta.json``."""
    return f"{dataset.id}/meta.json"


def catalog_books_key() -> str:
    """S3 key for the cleaned book catalog."""
    return "books.csv"


def catalog_report_key() -> str:
    """S3 key for the clean job report."""
    return "clean_report.json"


def books_content_key(book_key: str) -> str:
    """S3 key for crawled plain text: ``content/<book_key>.txt``."""
    return f"content/{book_key}.txt"


def books_manifest_key() -> str:
    """S3 key for the crawl attempt log (JSON Lines)."""
    return "manifest.jsonl"
