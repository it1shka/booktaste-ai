"""CLI entrypoint for crawler jobs: ingest, clean, crawl."""

from __future__ import annotations

import argparse

from crawler.jobs import clean, crawl, ingest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crawler",
        description="Booktaste crawler jobs (ingest / clean / crawl).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subparsers.add_parser(
        "ingest",
        help="Download rating datasets into S3 raw layout.",
    )
    ingest_parser.add_argument(
        "--dataset",
        default=None,
        help="Dataset id to ingest (default: all registered datasets).",
    )
    ingest_parser.set_defaults(func=ingest.run)

    clean_parser = subparsers.add_parser(
        "clean",
        help="Normalize raw rating metadata into the catalog.",
    )
    clean_parser.set_defaults(func=clean.run)

    crawl_parser = subparsers.add_parser(
        "crawl",
        help="Fetch public-domain book content (Gutenberg pool from catalog).",
    )
    crawl_parser.add_argument(
        "--limit",
        type=int,
        default=crawl.DEFAULT_LIMIT,
        help=f"Max catalog rows to attempt (default: {crawl.DEFAULT_LIMIT}).",
    )
    crawl_parser.add_argument(
        "--max-year",
        type=int,
        default=crawl.DEFAULT_MAX_YEAR,
        help=(
            "Keep books with publication_year <= this value "
            f"(default: {crawl.DEFAULT_MAX_YEAR}; PD heuristic, not legal)."
        ),
    )
    crawl_parser.set_defaults(func=crawl.run)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    kwargs = {k: v for k, v in vars(args).items() if k not in {"command", "func"}}
    args.func(**kwargs)
