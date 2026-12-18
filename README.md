# Quarry

A search engine you can hold in your head. Typo-tolerant, faceted, BM25F-ranked full-text search with a SQL-shaped filter language — no Elasticsearch cluster, no vector service, no cloud account. One Python process, one SQLite file, one static page.

![tests](https://img.shields.io/badge/tests-173%20passing-brightgreen)
![runtime deps](https://img.shields.io/badge/runtime%20deps-0-blue)
![network](https://img.shields.io/badge/network-offline-lightgrey)
![license](https://img.shields.io/badge/license-MIT-green)

A search engine you can hold in your head. Typo-tolerant, faceted, BM25F-ranked full-text search with a SQL-shaped filter language — no Elasticsearch cluster, no vector service, no cloud account. One Python process, one SQLite file, one static page.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\\\\Scripts\\\\activate
pip install -e .[dev]

quarry seed                      # writes a 36-film demo index into ./data
quarry serve --port 8000         # API on /api/v1, dashboard on /
```

Open `http://127.0.0.1:8000`. Try `whhipalsh`, `intersteler`, or `villeneuve` — then press `/` to jump back to the search box, and use `↑`/`↓` to walk the results while the specimen sheet explains each ranking.

## Why it exists

Most search engines require a vendor cluster or cloud account. Quarry is a single-process, zero-dependency search you run locally. Great for prototyping, learning how search works, or running on edge devices where you can't deploy Elasticsearch.

## Who it's for

- Developers learning how full-text search works
- Teams prototyping search features without cloud costs
- Edge deployments where Elasticsearch can't run
- Anyone who needs a static, single-file search engine

## Key features

- Inverted index with per-field statistics
- Damerau-Levenshtein matcher with length-dependent typo budget
- Hand-written query parser
- Ranking pipeline whose every step can be explained to the person who typed the query
- Faceted search with `rating >= 8.5 AND year >= 2000` style filters
- Explain JSON output for each hit
- Same engine for server and one-off CLI queries
- 173 tests passing

## Badges

![tests](https://img.shields.io/badge/tests-173%20passing-brightgreen)
![runtime deps](https://img.shields.io/badge/runtime%20deps-0-blue)
![network](https://img.shields.io/badge/network-offline-lightgrey)
![license](https://img.shields.io/badge/license-MIT-green)

## Documentation

- `docs/` — query parser, ranking pipeline, faceted search guide

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

See [SECURITY.md](SECURITY.md).


## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=nikhilgiri047/quarry&type=Date)](https://star-history.com/#nikhilgiri047/quarry&Date)

## License

MIT