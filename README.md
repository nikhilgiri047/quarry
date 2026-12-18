# Quarry

**A search engine you can hold in your head.** Typo-tolerant, faceted, BM25F-ranked
full-text search with a SQL-shaped filter language — no Elasticsearch cluster, no vector
service, no cloud account. One Python process, one SQLite file, one static page.

```
36 documents · 579 terms · 0.5 ms per query, single process, cold file cache
```

Quarry is built from the parts that usually get hidden behind a vendor: an inverted index
with per-field statistics, a Damerau-Levenshtein matcher with a length-dependent typo
budget, a hand-written query parser, and a ranking pipeline whose every step can be
explained to the person who typed the query.

---

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

quarry seed                       # writes a 36-film demo index into ./data
quarry serve --port 8000          # API on /api/v1, dashboard on /
```

Open <http://127.0.0.1:8000>. Try `whhipalsh`, `intersteler`, or `villeneuve` — then press
`/` to jump back to the search box, and `↑`/`↓` to walk the results while the specimen
sheet explains each ranking.

No setup beyond that: with no API keys configured the server runs in **open development
mode** and seeds the demo catalog automatically.

### Same engine, no server

```bash
quarry search catalog "whhipalsh"                       # typo tolerance
quarry search catalog "" --filter 'rating >= 8.5 AND year >= 2000' --facets genre
quarry search catalog "space" --explain --json | jq '.hits[0].explain'
```

The CLI reads the same data directory as the server, so a one-off query shows exactly
what the HTTP API would return.

---

## Docker

```bash
docker compose up --build
```

The image is `python:3.12-slim`, runs as an unprivileged user, keeps all state in the
`quarry-data` volume, and ships a container-level healthcheck against
`/api/v1/health`. To require keys in production:

```bash
QUARRY_ADMIN_KEY=$(openssl rand -hex 24) \
QUARRY_SEARCH_KEY=$(openssl rand -hex 24) \
QUARRY_PEPPER=$(openssl rand -hex 24) \
docker compose up -d
```

---

## How a query runs

```
"drem villeneuve" 
   │
   ├─ parse        clauses, field scopes, phrases, negation        query/parser.py
   ├─ analyse      fold → tokenise → stop words → Porter stem      text/analyzer.py
   ├─ expand       exact → prefix → typo (budget) → synonyms       search/expander.py
   ├─ match        postings intersect, filter AST, exclusions      search/searcher.py
   ├─ score        BM25F: per-field tf, weight, single saturation  search/searcher.py
   ├─ rank         typo → words → proximity → attribute → score    index/settings.py
   └─ present      facets, pagination, highlights, explanations    api/routes.py
```

Three decisions worth knowing about:

**Ranking is a tuple, not a float.** `typo, words, proximity, attribute, exactness, score`
are compared in order. A typo-free hit always beats a typo hit, no matter how strong the
BM25F score of the typo match is. Blending those two questions into one number would hide
the answer to "did you understand me?".

**Typo budget is a function of word length.** Under 5 characters nothing is fuzzy
(`cat`/`car`/`cut`), 5–8 allow one edit, 9+ allow two. Transpositions cost 1, and a
mistake on the *first* character costs `FIRST_CHAR_TYPO_COST` (3) — people know how the
word starts, so a different initial is not an ordinary single-edit slip. That is what
keeps `caturday` away from `saturday`.

**Storage is a snapshot plus a journal.** Documents are appended to a JSONL journal and
folded into a snapshot every N writes (and on clean shutdown). Readers open a consistent
snapshot, so a restart mid-write never loses the index or leaves it half-built.

---

## API

All endpoints live under `/api/v1`. Authenticate with `X-Quarry-Key: <key>` when keys are
configured. Errors are always `{"error": {"code", "message"}}` so clients branch on
`code`, never on prose.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | liveness, version, index count |
| `GET` | `/meta` | auth mode, limits, index list, enabled features |
| `GET`/`POST` | `/indexes` | list / create an index |
| `GET`/`PATCH`/`DELETE` | `/indexes/{uid}` | inspect settings, update settings, drop |
| `POST` | `/indexes/{uid}/documents` | upsert documents (idempotent by primary key) |
| `GET`/`DELETE` | `/indexes/{uid}/documents/{pk}` | fetch or remove one document |
| `POST` | `/indexes/{uid}/search` | query, filter, facets, sort, highlight, explain |
| `POST` | `/indexes/{uid}/suggest` | prefix completions and typo corrections |
| `GET` | `/indexes/{uid}/stats` | documents, terms, per-field averages, postings |
| `GET`/`POST`/`DELETE` | `/keys` | issue and revoke API keys (admin scope) |
| `GET` | `/audit` | recent admin actions |

Interactive reference: `/docs`.

```bash
curl -s localhost:8000/api/v1/indexes/catalog/search \
  -H 'Content-Type: application/json' \
  -d '{"q":"intersteler","facets":["genre"],"explain":true}' | jq
```

## Filter language

```
genre = "science fiction"                     equality, case-insensitive
rating >= 8.5 AND year < 2010                 AND / OR / NOT, parentheses
director IN ["Denis Villeneuve", "Alex Garland"]
year BETWEEN 1990 AND 2005
language != "English"
streaming = true                              booleans, numbers, strings
```

Only fields marked `filterable` in the index settings may be filtered; the API returns the
character position of a syntax error rather than a generic 400.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `QUARRY_DATA_DIR` | `./data` | index snapshots, journals and the SQLite file |
| `QUARRY_ADMIN_KEY` | — | admin key; unset means open development mode |
| `QUARRY_SEARCH_KEY` | — | read-only key for the dashboard and search API |
| `QUARRY_PEPPER` | random per process | secret used to hash issued keys — **set this in production** |
| `QUARRY_RATE_LIMIT` | `1200` | requests per minute per key/IP |
| `QUARRY_MAX_BODY_BYTES` | `8388608` | request body ceiling |
| `QUARRY_SEED_DEMO` | `true` | seed the demo catalog on an empty data dir |
| `QUARRY_CORS_ORIGINS` | — | comma-separated allowed origins |

---

## Project layout

```
src/quarry/
  api/          FastAPI app, routes, schemas, key hashing, rate limiting
  index/        inverted index engine, field/typo/ranking settings
  query/        filter language parser + AST, query box parser
  search/       expander (exact/prefix/typo/synonyms), BM25F searcher, highlighter
  storage/      catalog: snapshot + journal persistence
  text/         folding, tokenising, Porter stemmer, Damerau-Levenshtein
  static/       dependency-free dashboard (HTML, CSS, canvas, vanilla JS)
tests/          173 tests: text, index, search, filters, storage, API
```

## Testing

```bash
pytest                                  # 173 tests, ~4 s
ruff check src tests                    # lint
python -m pip wheel . --no-deps -w dist # packaging sanity check
```

The suite covers ranking order, typo budgets, prefix and phrase matching, unicode
round-trips, journal recovery, filter parsing errors, API validation and auth scopes.

## Non-goals

No neural ranking, no remote services, no telemetry, no vendor SDKs. The dashboard loads
zero third-party assets — the CSP is `default-src 'self'`, and the whole UI works with the
network unplugged after the page is served.

## License

MIT — see [LICENSE](LICENSE).
