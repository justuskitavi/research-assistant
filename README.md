# Research-Paper Assistant: Backend

The backend helps students and researchers **discover**, **ingest** and **ask questions
about** academic papers. Kenyan and East African research is kept visible next to
international sources.

- **Discovery**: hybrid search over a local metadata catalog (harvested from Kenyan
  repositories and OpenAlex), merged with live OpenAlex, Semantic Scholar and arXiv
  results. Results come back in separate `local` and `international` groups.
- **Ingestion**: asynchronous. A PDF is fetched from its original host when the user
  selects a paper, or uploaded by the user. It is then parsed (GROBID, falling back to
  PyMuPDF, with OCR for scans), chunked by section, embedded, and stored in pgvector.
- **Q&A**: `POST /ask` answers only from the requesting user's own papers, with
  citations (paper, section, pages). If nothing relevant is found it says so instead of
  answering.

External-API facts, and which ones are unverified, are in
[`docs/EXTERNAL_APIS.md`](docs/EXTERNAL_APIS.md).

---

## Architecture

```
                ┌──────────── FastAPI (app/main.py) ────────────┐
 client ──────▶ │ /search  /papers/*  /ask  /health             │
                └──┬───────────────┬──────────────┬─────────────┘
                   │ hybrid SQL    │ enqueue       │ owner-scoped retrieval
                   ▼               ▼               ▼
            Postgres + pgvector ◀── Celery worker (queue "ingest") ──▶ GROBID
            (catalog, library,      acquire → parse/OCR → chunk → embed → store
             chunks, RLS)        Celery harvester (queue "harvest", concurrency 1)
                   ▲               ◀── Celery beat (daily incremental harvest)
                   └── OAI-PMH repos / OpenAlex / CORE (harvest)
                       OpenAlex / Semantic Scholar / arXiv (live, at query time)
```

```
app/
  api/            routes (search, papers, ask, health), schemas, dependencies
  auth.py         bearer-token auth (swap for JWT/OAuth here)
  catalog/        normalization, dedup/merge upsert, harvest orchestration
  db/             SQLAlchemy models, async sessions
  ingestion/      acquire (SSRF-safe download), GROBID/PyMuPDF parsers, OCR, chunker, pipeline
  providers/      EmbeddingProvider (sentence-transformers | openai-compatible | hash), LLMProvider
  qa/             retrieval, reranking, grounded answering (summarize/compare go here later)
  repositories/   data access; owner_scoped.py enforces per-user isolation
  search/         discovery search service (hybrid + live merge)
  sources/        SourceConnector interface + OAI-PMH, OpenAlex, Semantic Scholar, arXiv, CORE
  worker/         Celery app, tasks, dispatcher seam
alembic/          migrations (0001 = full schema + row-level security)
config/           repositories.yaml (OAI-PMH sources), institutions.yaml (name aliases)
scripts/          create_user, harvest (identify/run/status/list), reembed
tests/            pytest suite; all external HTTP mocked, XML/JSON fixtures in tests/fixtures
```

### Database tables

| table | purpose |
|---|---|
| `users` | API users. Only a SHA-256 of each token is stored |
| `catalog_papers` | merged, deduplicated discovery records: **metadata only**. Has a generated `tsvector` (GIN index) and a title+abstract embedding (HNSW index) |
| `catalog_sources` | one row per `(source, source_record_id)`, so every source URL survives a merge |
| `harvest_state` | incremental `from` date and resumption token per source |
| `documents` | a user's library entry: status `queued → processing → ready \| failed`, `error_message`, `failure_landing_page_url`, `sha256` |
| `document_sections`, `document_references` | parsed outline and bibliography |
| `chunks` | text + page range + section + embedding (HNSW, cosine) |

---

## Quick start (Docker Compose)

```bash
cp .env.example .env            # set CONTACT_EMAIL, passwords, OPENALEX_API_KEY, ANTHROPIC_API_KEY
docker compose up -d --build    # postgres, redis, grobid, migrate, api, worker, harvester, beat
docker compose run --rm api python -m scripts.create_user you@example.org   # prints a token
```

```bash
TOKEN=...   # from create_user
# Discover
curl -s localhost:8000/search -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"query": "maize yield rainfall", "filters": {"kenya_only": false}, "page_size": 10}'
# Ingest a result (use its "ingest_ref")
curl -s localhost:8000/papers/ingest -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"catalog_paper_id": "…"}'          # or {"source": "openalex", "source_record_id": "W…"}
# Or upload your own PDF
curl -s localhost:8000/papers/upload -H "Authorization: Bearer $TOKEN" -F "file=@paper.pdf;type=application/pdf"
# Status and library
curl -s localhost:8000/papers/<id> -H "Authorization: Bearer $TOKEN"
curl -s localhost:8000/papers      -H "Authorization: Bearer $TOKEN"
# Ask
curl -s localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"question": "How does rainfall variability affect maize yields?", "paper_ids": null}'
```

OpenAPI docs are served at `http://localhost:8000/docs`.

Notes:
- The first ingestion downloads the embedding model (`BAAI/bge-small-en-v1.5`) into the
  `hf-cache` volume.
- The API and workers connect as the **non-superuser** role `ra_app`, created by
  `docker/postgres/init.sh`. Superusers bypass row-level security, so never point
  `DATABASE_URL` at `postgres`.

## Local development and tests

```bash
uv venv --python 3.12 .venv && uv pip install -e '.[dev]'     # add ',local-models' for real embeddings
# A pgvector Postgres for tests (docker or podman):
docker run -d --name ra-testdb -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=ra_test \
  -p 55432:5432 pgvector/pgvector:0.8.7-pg16
.venv/bin/pytest -q              # creates/destroys database ra_pytest, runs migrations, ~15 s
.venv/bin/ruff check app tests scripts
```

The tests use deterministic fakes (`EMBEDDING_PROVIDER=hash`, `LLM_PROVIDER=fake`) and
mock every external HTTP call (respx). DB tests are skipped if Postgres is unreachable.
Override the admin URL with `TEST_ADMIN_DATABASE_URL`.

What the suite covers:
- **Per-user isolation** (`tests/test_isolation.py`). One user cannot retrieve another
  user's chunks, even by passing that user's paper ids. RLS alone blocks raw SQL
  without an owner filter, and blocks cross-owner writes.
- OAI-PMH: resumption tokens, `from`/`set`, deleted records, `noRecordsMatch`, expired
  tokens with restart, resume after a crash, robots.txt, 503 + Retry-After.
- Normalization and dedup (DOI, then title + first author + year; conflicting DOIs never merge).
- Search grouping, the local boost, `kenya_only`, partial live-source failure and timeouts.
- Ingestion: upload limits, SHA-256 idempotency, catalog download, login wall →
  `failed` with landing page, `citation_pdf_url` discovery, SSRF via redirect,
  scanned-PDF handling, GROBID TEI page mapping, fallback to PyMuPDF.
- `/ask`: grounded answer with citations; "nothing relevant" without calling the LLM;
  LLM errors mapped to 502/503.

---

## Key design decisions

| decision | choice and reason |
|---|---|
| Job queue | **Celery + Redis.** Ingestion is CPU-bound (parsing, OCR, local embeddings), which suits Celery's process pool. It also provides acks-late redelivery, time limits, and **beat** for scheduled harvests. ARQ is asyncio-only, so CPU work would end up in threads. |
| Async code in Celery | Each task runs `asyncio.run(...)` with its own NullPool engine (`worker_session`), so the API and worker share one async code path. |
| PDF parsing | GROBID **CRF image** (`grobid/grobid:0.9.1-crf`, ~0.5 GB) in compose. The full deep-learning image is 10–15 GB and wants a GPU. PyMuPDF is the fallback when GROBID is down or returns little text. |
| Scanned PDFs | **OCR on by default** (OCRmyPDF + Tesseract in the image, `--skip-text`), capped at `OCR_MAX_PAGES`. Many older theses are scans. `OCR_ENABLED=false` instead fails such papers with a clear message. |
| Isolation | Two layers: (1) `DocumentsRepo` / `ChunksRepo` are constructed with an owner id and filter every query; (2) **Postgres RLS** with `FORCE` on all owner-scoped tables, keyed on the transaction-local `app.current_user_id`. |
| Idempotency | `UNIQUE(owner_id, sha256)` and `UNIQUE(owner_id, catalog_paper_id)`. Re-submitting a `failed` document re-queues it. Re-delivered jobs for `ready` documents are no-ops, and chunks are rewritten idempotently. |
| Search ranking | Reciprocal Rank Fusion of `websearch_to_tsquery` rank and cosine similarity. Local and international candidates are retrieved **separately**, so local papers can't be crowded out. `combined_top` applies `LOCAL_BOOST`. Live results go into the local group when their institution country is in `LOCAL_COUNTRY_CODES` (East African Community members by default). |
| Live results | Never written to the catalog at search time (S2's storage terms are unclear). On selection the server **re-fetches** the record from the source; client-supplied URLs are never trusted. |
| Downloads | Every redirect hop is checked: http(s) only, public IPs only. Streamed size cap, `%PDF-` magic check, and `citation_pdf_url` discovery on HTML landing pages. robots.txt is not applied to single user-initiated downloads; harvesting does apply it. |
| Vector index | HNSW (`vector_cosine_ops`) with `hnsw.iterative_scan = strict_order` (pgvector ≥ 0.8), so filtered queries still return k rows. |
| LLM | `claude-opus-5-5` via the Anthropic SDK, effort `medium` (configurable), with server-side refusal fallback enabled (`LLM_FALLBACKS_ENABLED`). The prompt allows only the numbered passages; `[n]` markers map to citations. |
| Licensing | The catalog stores metadata and links only. Full texts are fetched only on user selection, stored privately per user (`STORAGE_DIR/<owner>/<sha256>.pdf`), and never served back. The `license` field is recorded on both catalog records and documents. |

---

## Adding a new repository (OAI-PMH)

1. Find the repository's OAI-PMH base URL. Typical forms: DSpace `…/oai/request` (or
   `…/server/oai/request` on DSpace 7+); EPrints `…/cgi/oai2`; OJS `…/index.php/<journal>/oai`.
2. Add an entry to `config/repositories.yaml`, or fill in an existing TODO entry:
   ```yaml
   - name: myuni                  # unique; source becomes "oai:myuni"
     institution: My University   # canonical name (also add aliases to config/institutions.yaml)
     country_code: KE
     base_url: https://repository.myuni.ac.ke/oai/request
     set: null                    # optional, e.g. a theses collection
     rate_limit_per_sec: 0.5      # be gentle with small servers
     enabled: true
   ```
3. Verify the endpoint (a valid `<Identify>` response is required):
   `python -m scripts.harvest identify myuni`
4. Run a first harvest: `python -m scripts.harvest run --source myuni`
   (or `docker compose run --rm harvester python -m scripts.harvest run --source myuni`).
   Check the result with `python -m scripts.harvest status`. After this, the daily beat
   job harvests incrementally.

## Adding a new source type

Subclass `SourceConnector` (`app/sources/base.py`) and implement `harvest()` and/or
`search()` (plus `fetch_record()` for live sources), mapping records to
`NormalizedRecord`. Register the class in `app/sources/registry.py`: live sources go in
`LIVE_CONNECTORS`, harvest sources in `build_harvest_connectors`. Nothing else
changes. Add recorded fixtures under `tests/fixtures/` and mock HTTP with respx.

## Changing the embedding model

`EMBEDDING_DIM` is fixed in the schema (`vector(384)`).
- Same dimension: set `EMBEDDING_MODEL` and run `python -m scripts.reembed`.
- Different dimension: add a migration that alters both vector columns and recreates the
  HNSW indexes (see the docstring of `scripts/reembed.py`), then re-embed.

---

## Open items you must verify manually

**Endpoints (none were guessed):**
1. OAI-PMH base URLs for **Egerton University, University of Nairobi, Kenyatta
   University, JKUAT and Moi University**. All are `TODO` in `config/repositories.yaml`.
   For each one, find the URL, run `scripts.harvest identify`, review robots.txt and any
   usage policy, and consider emailing the repository admin before the first full
   harvest.
2. **AJOL**: the OAI endpoint answered `Identify` on 2026-12-02, but no harvesting terms
   were found. Ask support@ajol.info before setting `enabled: true`. AJOL covers all of
   Africa, so per-journal country mapping (for local grouping) is not implemented.

**API terms and access:**
3. **CORE**: their terms appear to require a licence agreement for a discovery service
   built on cached metadata. Contact CORE before setting `CORE_ENABLED=true`. Also
   confirm the `location.countryCode:ke` and `dataProviders:<id>` query syntax and the
   response field names against live output.
4. **OpenAlex**: get a free API key (budgeted usage since 2026; keyless ≈ 100
   searches/day; the Kenya harvest needs a key for cursor paging). Confirm the
   `from_publication_date` / `to_publication_date` filter names at
   `https://api.openalex.org/properties/works`. A smoke test with the Kenya filter
   worked on 2026-12-02.
5. **Semantic Scholar**: request an API key (keyless calls returned 429 in testing), and
   confirm the licence allows storing records that a user selects for ingestion
   (caching is unaddressed in the licence).
6. **arXiv**: requests from the dev network returned **403** on 2026-12-02 with every
   User-Agent tried. Verify access from the production network. The ToU limit (1
   request / 3 s, one connection) is enforced per process only, so keep live search to
   one API process or add a shared Redis limiter.
7. **BASE**: not implemented. The API needs registration / IP allow-listing (UNVERIFIED;
   their site returned 403).

**Tuning and deployment:**
8. `SEARCH_MIN_VECTOR_SIMILARITY` and `ASK_MIN_SIMILARITY` depend on the model. Tune them
   on real data with the real embedding model; the defaults are starting points.
9. `LOCAL_COUNTRY_CODES` defaults to EAC members. Confirm that this is the "local"
   definition you want.
10. Run workers with egress limited to the public internet. The SSRF guard validates DNS
    before connecting but cannot fully prevent DNS rebinding.
11. `CONTACT_EMAIL` must be a monitored address; it is sent to every repository.
12. The OAI-PMH fixtures in `tests/fixtures/oai` were written by hand to match the
    OAI-PMH 2.0 spec and typical DSpace/EPrints output, because no verified Kenyan
    endpoint was available to record from. Once endpoints are confirmed, replace them
    with recorded responses (`curl '<base>?verb=ListRecords&metadataPrefix=oai_dc' > …`).

## Known limitations / next steps

- Token counts for chunking are estimated (words × 1.3), not tokenizer-exact.
- Rate limiting is per process (in memory), not shared across processes.
- `international.total` / `local.total` are the sizes of the ranked candidate pools, not
  exact global counts.
- No delete endpoint for library documents yet.
- Summarize/compare endpoints: reuse `app/qa/answer.retrieve()` together with
  `LLMProvider`.
