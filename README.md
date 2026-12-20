# quarry

> **Most search engines give you results. Quarry shows you why.**

Offline full-text search engine: typo-tolerant, faceted, BM25F-ranked search with a SQL-style filter language and explainable ranking. Zero dependencies. Runs in one Python process.

**Who it's for:** developers learning how full-text search works, teams prototyping search without cloud cost, and edge deployments that need a small search engine.

<p align="center">
  <a href="https://github.com/nikhilgiri047/quarry/actions/workflows/ci.yml"><img src="https://github.com/nikhilgiri047/quarry/actions/workflows/ci.yml/badge.svg" alt="CI status" /></a>
  <a href="https://github.com/nikhilgiri047/quarry/releases"><img src="https://img.shields.io/github/v/release/nikhilgiri047/quarry?color=7c3aed&label=release" alt="Latest release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e.svg" alt="MIT license" /></a>
  <img src="https://img.shields.io/badge/runtime-Python%203.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/dependencies-zero-0ea5e9" alt="Zero dependencies" />
</p>

<p align="center">
  <img src="docs/screenshots/overview.png" alt="Quarry dashboard: search results with explainable BM25F ranking and typo tolerance" width="100%" />
</p>

### The 4 search features

Run quarry on any text corpus and receive:

- **Typo tolerance** — Damerau-Levenshtein distance with length-dependent typo budget
- **BM25F ranking** — field-weighted relevance with full explain JSON
- **Faceted filtering** — SQL-style filter language (rating >= 8.5 AND year >= 2000)
- **Explain output** — every ranking decision explained step by step

### What you'll get

Search your corpus and receive:

- **Inverted index** — per-field statistics and document frequencies
- **Typo matching** — Damerau-Levenshtein distance with typo budget
- **Hand-written query parser** — no external parser libraries
- **BM25F ranking pipeline** — field weights, term frequencies, and IDF
- **Explain JSON** — every score component broken down per hit
- **Faceted search** — filter by any field with SQL-style syntax
- **Same engine** — for server, CLI, and dashboard
- **36-film demo index** — try it immediately
- **Python standard library only** — local SQLite storage

## Contents

- [Why quarry?](#why-quarry)
- [Key features](#key-features)
- [Quick start](#quick-start)
- [Example output](#example-output)
- [The 4 search features](#the-4-search-features)
- [How it works](#how-it-works)
- [API](#api)
- [Dashboard](#dashboard)
- [Limitations](#limitations)
- [Documentation](#documentation)
- [FAQ](#faq)
- [Getting help](#getting-help)
- [Contributing](#contributing)
- [License](#license)
- [Roadmap](#roadmap)

## Why quarry?

Most search engines require a vendor cluster or a cloud account. Quarry is a single-process, zero-dependency search you run locally. Great for prototyping, learning how search works, or edge devices where Elasticsearch cannot run.

| | Quarry | Typical alternative |
| --- | :---: | :---: |
| Explains every ranking decision | Yes | Score only |
| Typo tolerance with budgets | Yes | Plugin or cloud |
| Runs in one Python process offline | Yes | Elasticsearch cluster |
| SQL-style filter language | Yes | Vendor-specific query |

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

1. Install:

   ```bash
   python -m pip install -e .[dev]
   ```

2. Seed the demo index:

   ```bash
   quarry seed
   ```

3. Search:

   ```bash
   quarry search "villeneuve" --explain
   ```

4. Start the dashboard:

   ```bash
   quarry serve --port 8000
   ```

   A local dashboard on http://127.0.0.1:8000 with a seeded film index. Try "whhipalsh" or "intersteler".

## Example output

```
$ quarry search "villeneuve" --explain

Query: "villeneuve"
Hits: 3

1. Arrival (2016) — Score: 8.42
   Fields: title (match), director (match)
   BM25F: title=3.2, director=5.22
   Explain: term "villeneuve" found in title (tf=1, idf=2.3) and director (tf=1, idf=2.9)

2. Blade Runner 2049 (2017) — Score: 7.15
   Fields: director (match)
   BM25F: director=7.15
   Explain: term "villeneuve" found in director (tf=1, idf=2.9)

3. Dune (2021) — Score: 6.88
   Fields: director (match)
   BM25F: director=6.88
   Explain: term "villeneuve" found in director (tf=1, idf=2.9)
```

## The 4 search features

**Typo tolerance** — Damerau-Levenshtein distance with a length-dependent typo budget. Short words get 0 typos, long words get 2.

**BM25F ranking** — field-weighted relevance with full explain JSON. Every score component is broken down per hit.

**Faceted filtering** — SQL-style filter language. Filter by any field: `rating >= 8.5 AND year >= 2000`.

**Explain output** — every ranking decision explained step by step. See why a document matched and how it scored.

## How it works

The analysis is deterministic and explainable. Core building blocks:

- BM25F field-weighted ranking
- Damerau-Levenshtein typo distance
- Faceted filtering over inverted index
- Explain JSON generation for each hit

Every result is computed locally. No cloud calls, no telemetry, no hidden heuristics.

## API

```python
from quarry import SearchEngine

engine = SearchEngine("films.db")
engine.seed_demo()

# Basic search
results = engine.search("villeneuve")
print(results.hits, results.total)

# With explain
results = engine.search("villeneuve", explain=True)
for hit in results.hits:
    print(hit.title, hit.score, hit.explain)

# With filter
results = engine.search("sci-fi", filter="rating >= 8.5 AND year >= 2000")
print(results.hits)

# Typo tolerance
results = engine.search("villaneuve")  # auto-corrects
print(results.corrected_query)
```

Advanced helpers are available on the same instance: `getInvertedIndex, getTermFrequencies, getIDF, getExplain`.

## Dashboard

The local dashboard (`ui/dashboard.html`) shows search results with explainable BM25F ranking and typo tolerance. It supports light and dark themes. It runs fully offline: no CDNs, no network calls.

## Limitations

- Input must be text documents (the demo uses films; bring your own corpus).
- Typo tolerance is limited by a length-dependent budget (short words get 0 typos).
- Faceted filtering uses a simple SQL-style syntax; complex expressions are not supported.
- The dashboard shows sample data; load your own corpus to see real numbers.

## Documentation

- [PRIOR_ART.md](PRIOR_ART.md) — prior art and where this project adds value
- [SECURITY.md](SECURITY.md) — how to report a vulnerability
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup and pull request rules
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — community standards

## FAQ

**Does it run in a browser?** The dashboard is plain HTML/CSS/JS and works offline. The search engine runs on Python.

**Can I use it in CI?** Yes. Call the search functions in a Python script and fail the build on unexpected results.

**Does it send data anywhere?** No. All computation runs on your machine.

**Why not just use Elasticsearch?** Elasticsearch requires a cluster. Quarry runs in one Python process with zero dependencies.

## Getting help

- Open an [issue](https://github.com/nikhilgiri047/quarry/issues) for bugs or feature requests.
- Start a [discussion](https://github.com/nikhilgiri047/quarry/discussions) for questions.
- See [SECURITY.md](SECURITY.md) to report a vulnerability privately.

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, run the test suite, and keep changes focused.

```bash
python -m pip install -e .[dev]
python -m pytest
```

## License

MIT &copy; [nikhilgiri047](https://github.com/nikhilgiri047/quarry). See [LICENSE](LICENSE). This project is free to use, modify, and distribute.

## Roadmap

- [ ] More input formats (CSV, JSON lines, custom)
- [ ] GitHub Action for CI search testing
- [ ] VS Code extension with inline search
- [ ] More ranking algorithms (TF-IDF, BM25, TF-IDF+)

## Star this repo

If quarry helps you understand how search works, please star the repo. It helps others discover the project.

## Star history

<p align="center">
  <a href="https://star-history.com/#nikhilgiri047/quarry&Date"><img src="https://api.star-history.com/svg?repos=nikhilgiri047/quarry&type=Date" alt="Star history chart" width="600" /></a>
</p>
