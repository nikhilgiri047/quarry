<div align="center">
  <img src="docs/banner.svg" alt="Quarry banner" width="100%" />
</div>

<p align="center">
  <a href="https://github.com/nikhilgiri047/quarry/actions/workflows/ci.yml"><img src="https://github.com/nikhilgiri047/quarry/actions/workflows/ci.yml/badge.svg" alt="CI status" /></a>
  <a href="https://github.com/nikhilgiri047/quarry/releases"><img src="https://img.shields.io/github/v/release/nikhilgiri047/quarry?color=7c3aed&label=release" alt="Latest release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e.svg" alt="MIT license" /></a>
  <img src="https://img.shields.io/badge/runtime-Python%203.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <a href="https://github.com/nikhilgiri047/quarry/stargazers"><img src="https://img.shields.io/github/stars/nikhilgiri047/quarry?style=social" alt="GitHub stars" /></a>
</p>

<h3 align="center">Typo-tolerant, faceted full-text search with a SQL-style filter language — in one Python process.</h3>

<p align="center">Offline full-text search engine: typo-tolerant, faceted, BM25F-ranked search with a SQL-style filter language and explainable ranking.</p>

<p align="center">
  <a href="#quick-start"><strong>Quick start</strong></a> &middot;
  <a href="#key-features"><strong>Features</strong></a> &middot;
  <a href="#how-it-works"><strong>How it works</strong></a> &middot;
  <a href="https://github.com/nikhilgiri047/quarry/discussions"><strong>Discussions</strong></a>
</p>

<p align="center">
  <img src="docs/screenshots/overview.png" alt="Quarry dashboard" width="100%" />
</p>

## Why Quarry?

Most search engines require a vendor cluster or a cloud account. Quarry is a single-process, zero-dependency search you run locally. Great for prototyping, learning how search works, or edge devices where Elasticsearch cannot run.

| | Quarry | Typical alternative |
| --- | :---: | :---: |
| Explains every ranking decision | Yes | Score only |
| Typo tolerance with budgets | Yes | Plugin or cloud |
| Runs in one Python process offline | Yes | Elasticsearch cluster |

## Who it's for

- Developers learning how full-text search works
- Teams prototyping search without cloud cost
- Edge deployments that need a small search engine

## Key features

- Inverted index with per-field statistics
- Damerau-Levenshtein typo matcher with a length-dependent typo budget
- Hand-written query parser
- BM25F ranking pipeline that explains every step to the person who typed the query
- Faceted search with filters such as rating >= 8.5 AND year >= 2000
- Explain JSON output for each hit
- Same engine for the server, CLI, and dashboard; 36-film demo index
- Python standard library only; local SQLite storage

## Quick start

**Requirements:** Python 3.10+. Python standard library only.

```bash
python -m pip install -e .[dev]
quarry seed
quarry serve --port 8000
```

A local dashboard on http://127.0.0.1:8000 with a seeded film index. Try whhipalsh or intersteler.

## Usage

```bash
quarry search "villeneuve" --explain
quarry serve --port 8000
```

## How it works

The analysis is deterministic and explainable. Core building blocks:

- BM25F field-weighted ranking
- Damerau-Levenshtein typo distance
- Faceted filtering over inverted index

Every result is computed locally. No cloud calls, no telemetry, no hidden heuristics.

## Documentation

- [PRIOR_ART.md](PRIOR_ART.md) — prior art and where this project adds value
- [SECURITY.md](SECURITY.md) — how to report a vulnerability
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup and pull request rules
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — community standards

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, run the test suite, and keep changes focused.

## License

MIT &copy; [nikhilgiri047](https://github.com/nikhilgiri047/quarry). See [LICENSE](LICENSE).
