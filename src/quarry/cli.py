"""Command line interface: serve, index, search, inspect.

The CLI talks to the same engine and the same data directory as the server, so a
one-off ``quarry search`` shows exactly what the API would return (without starting a
process).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from quarry import __version__
from quarry.config import Config
from quarry.query.filters import parse_filter
from quarry.search.searcher import Searcher
from quarry.seed import seed_demo
from quarry.storage.catalog import Catalog, StorageError


def _data_dir(args: argparse.Namespace) -> Path:
    if getattr(args, "data_dir", None):
        return Path(args.data_dir)
    return Path(os.getenv("QUARRY_DATA_DIR", "data"))


def _catalog(args: argparse.Namespace) -> Catalog:
    return Catalog(_data_dir(args) / "indexes")


def _print(payload: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    if isinstance(payload, list):
        for row in payload:
            print(json.dumps(row, ensure_ascii=False))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    if args.data_dir:
        os.environ["QUARRY_DATA_DIR"] = args.data_dir
    from quarry.api.app import create_app

    app = create_app(Config.from_env())
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    catalog = _catalog(args)
    uid = seed_demo(catalog)
    print(f"seeded index '{uid or 'catalog (already present)'}'")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    catalog = _catalog(args)
    settings = json.loads(Path(args.settings).read_text(encoding="utf-8")) if args.settings else {}
    handle = catalog.create_index(args.uid, settings)
    _print(handle.index.settings.to_dict(), args.json)
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    catalog = _catalog(args)
    payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
    documents = payload["documents"] if isinstance(payload, dict) else payload
    results = catalog.upsert_documents(args.uid, documents)
    print(f"indexed {len(results)} documents into '{args.uid}'")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    catalog = _catalog(args)
    index = catalog.get(args.uid).index
    filter_node = None
    if args.filter:
        filter_node = parse_filter(args.filter, index.settings.filterable_names())
    result = Searcher(index).search(
        args.query,
        filter_node=filter_node,
        facets=args.facets or [],
        limit=args.limit,
        explain=args.explain,
    )
    if args.json:
        _print(result.to_dict(), True)
        return 0
    print(
        f"{result.total} results in {result.processing_ms:.2f} ms"
        f"  (query={args.query!r}{f' filter={args.filter}' if args.filter else ''})"
    )
    for position, hit in enumerate(result.hits, start=1):
        document = hit["document"]
        name = document.get("title") or hit["primaryKey"]
        print(f"{position:>3}. {name}  [{hit['rankingScore']:.4f}]")
        for key, value in (hit.get("formatted") or {}).items():
            if key != "title":
                print(f"     {key}: {value}")
        if result.expansions:
            expanded = ", ".join(f"{k}->{v[0]['term']}" for k, v in result.expansions.items())
            print(f"     expanded: {expanded}")
    if result.facets:
        print("facets:")
        for name, values in result.facets.items():
            preview = ", ".join(f"{k}({v})" for k, v in list(values.items())[:8])
            print(f"  {name}: {preview}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    catalog = _catalog(args)
    if args.uid:
        handle = catalog.get(args.uid)
        payload = {**handle.index.stats(), "uid": args.uid, "journalEntries": handle.journal_lines}
    else:
        payload = {"indexes": catalog.list_indexes()}
    _print(payload, True)
    return 0


def cmd_drop(args: argparse.Namespace) -> int:
    _catalog(args).drop_index(args.uid)
    print(f"dropped '{args.uid}'")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quarry", description=f"Quarry {__version__} - typo-tolerant search engine"
    )
    parser.add_argument("--data-dir", help="data directory (default: $QUARRY_DATA_DIR or ./data)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="run the HTTP API and dashboard")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(func=cmd_serve)

    seed = subparsers.add_parser("seed", help="load the demo catalog index")
    seed.set_defaults(func=cmd_seed)

    create = subparsers.add_parser("create-index", help="create an empty index")
    create.add_argument("uid")
    create.add_argument("--settings", help="path to a JSON settings file")
    create.add_argument("--json", action="store_true")
    create.set_defaults(func=cmd_create)

    index = subparsers.add_parser("index", help="upsert documents from a JSON file")
    index.add_argument("uid")
    index.add_argument("file")
    index.set_defaults(func=cmd_index)

    search = subparsers.add_parser("search", help="run a query")
    search.add_argument("uid")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--filter", help="filter expression, e.g. 'rating > 8 AND year >= 2010'")
    search.add_argument("--facets", nargs="*", help="facet fields")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--explain", action="store_true")
    search.add_argument("--json", action="store_true")
    search.set_defaults(func=cmd_search)

    stats = subparsers.add_parser("stats", help="index statistics")
    stats.add_argument("uid", nargs="?")
    stats.set_defaults(func=cmd_stats)

    drop = subparsers.add_parser("drop-index", help="delete an index")
    drop.add_argument("uid")
    drop.set_defaults(func=cmd_drop)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except StorageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
