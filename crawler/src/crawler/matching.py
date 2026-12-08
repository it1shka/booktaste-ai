"""Match catalog rows to Project Gutenberg via Gutendex.

Gutendex has no ISBN endpoint — ISBN rows are queried with the ISBN string
first; on a miss we fall back to title+author ``search``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd

from crawler.sources.gutendex import GutendexClient, resolve_plain_text_url

MatchMethod = Literal["isbn", "title_author"]


@dataclass(frozen=True)
class MatchHit:
    """A resolved Gutenberg plain-text hit for a catalog row."""

    gutenberg_id: int
    match_method: MatchMethod
    source_url: str
    title: str | None = None


def _cell_str(value: object) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _isbn_query(row: pd.Series) -> str | None:
    for column in ("isbn13", "isbn10"):
        text = _cell_str(row.get(column))
        if text:
            return text
    return None


def _title_author_query(row: pd.Series) -> str | None:
    title = _cell_str(row.get("title"))
    authors = _cell_str(row.get("authors"))
    if not title:
        return None
    if authors:
        return f"{title} {authors}"
    return title


def _hit_from_book(book: dict[str, Any], method: MatchMethod) -> MatchHit | None:
    gutenberg_id = book.get("id")
    if gutenberg_id is None:
        return None
    formats = book.get("formats") or {}
    if not isinstance(formats, dict):
        return None
    url = resolve_plain_text_url(formats)
    if not url:
        return None
    title = book.get("title")
    return MatchHit(
        gutenberg_id=int(gutenberg_id),
        match_method=method,
        source_url=url,
        title=str(title) if title else None,
    )


def _first_plain_hit(
    client: GutendexClient,
    query: str,
    method: MatchMethod,
) -> MatchHit | None:
    for book in client.search(query):
        hit = _hit_from_book(book, method)
        if hit is not None:
            return hit
    return None


def match_catalog_row(client: GutendexClient, row: pd.Series) -> MatchHit | None:
    """Resolve a catalog row to a Gutenberg plain-text URL, or ``None``."""
    isbn = _isbn_query(row)
    if isbn:
        hit = _first_plain_hit(client, isbn, "isbn")
        if hit is not None:
            return hit

    title_author = _title_author_query(row)
    if title_author:
        return _first_plain_hit(client, title_author, "title_author")
    return None
