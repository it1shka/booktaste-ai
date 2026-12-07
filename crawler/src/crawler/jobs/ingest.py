"""Ingest rating datasets into S3 raw layout.

Layout (bucket ``ratings``):
- ``<dataset_id>/raw/<filename>`` — bytes as downloaded from the source
- ``<dataset_id>/meta.json`` — url, ingested_at, sha256, size_bytes

Idempotent: skips download when the raw object already exists.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from datetime import UTC, datetime

from crawler.datasets.registry import (
    RATINGS_BUCKET,
    RatingDataset,
    get_dataset,
    list_datasets,
    meta_object_key,
    raw_object_key,
)
from crawler.integrations import get_s3_client
from crawler.storage_utils import ensure_bucket_exists, object_exists


def _resolve_targets(dataset: str | None) -> list[RatingDataset]:
    if dataset is None:
        return list_datasets()
    return [get_dataset(dataset)]


def _ingest_one(s3, dataset: RatingDataset) -> None:
    raw_key = raw_object_key(dataset)
    meta_key = meta_object_key(dataset)

    if object_exists(s3, RATINGS_BUCKET, raw_key):
        print(f"ingest: skip {dataset.id} (already at s3://{RATINGS_BUCKET}/{raw_key})")
        return

    print(f"ingest: downloading {dataset.id} from {dataset.url}")
    with urllib.request.urlopen(dataset.url) as response:
        body = response.read()

    checksum = hashlib.sha256(body).hexdigest()
    ingested_at = datetime.now(UTC).isoformat()

    s3.put_object(Bucket=RATINGS_BUCKET, Key=raw_key, Body=body)
    meta = {
        "dataset_id": dataset.id,
        "url": dataset.url,
        "raw_key": raw_key,
        "raw_filename": dataset.raw_filename,
        "ingested_at": ingested_at,
        "sha256": checksum,
        "size_bytes": len(body),
    }
    s3.put_object(
        Bucket=RATINGS_BUCKET,
        Key=meta_key,
        Body=json.dumps(meta, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    print(
        f"ingest: wrote s3://{RATINGS_BUCKET}/{raw_key} "
        f"({len(body)} bytes, sha256={checksum[:12]}…)"
    )


def run(*, dataset: str | None = None) -> None:
    """Download registered rating dataset(s) into ``ratings/<id>/raw/...``."""
    try:
        targets = _resolve_targets(dataset)
    except KeyError as exc:
        raise SystemExit(exc.args[0]) from exc

    if not targets:
        print("ingest: no datasets registered")
        return

    s3 = get_s3_client()
    ensure_bucket_exists(s3, RATINGS_BUCKET)
    for entry in targets:
        _ingest_one(s3, entry)
