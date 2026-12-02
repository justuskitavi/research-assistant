# External APIs: verified facts and open questions

Checked against official documentation on **2026-12-02**. Items marked **UNVERIFIED**
could not be confirmed from an official page. Re-check before going to production:
several of these services changed their access rules during 2026.

## OpenAlex (connector: `openalex`; used for live search and for the Kenya harvest)
- Base URL: `https://api.openalex.org/works`. Docs: https://help.openalex.org
- Search: `search=<text>`. Kenya filter: `filter=authorships.institutions.country_code:KE`.
- Paging: `per_page` up to 100. Cursor paging (`cursor=*`, then `meta.next_cursor`) **requires
  an API key**; without one, the second page returns 401.
- Abstracts are only provided as `abstract_inverted_index`. We rebuild the plain text.
- Auth: `api_key` query parameter or `Authorization: Bearer`. Free key at
  https://openalex.org/settings/api (requires email verification).
- **Pricing and limits (changed in 2026):**
  - Usage is budgeted per day: $1/day with a free key, $0.10/day without one (per IP).
  - Cost per 1,000 calls: search $1, list/filter $0.10, single-record lookups free.
  - Rate limits: 10 req/s without a key, 30 req/s with a free key.
  - The `mailto` "polite pool" is retired.
  - In practice: without a key, live search is capped at roughly 100 searches per day.
- Terms: data is CC0. Storing and redistributing metadata is allowed.

## Semantic Scholar (connector: `semantic_scholar`; live search only)
- `GET https://api.semanticscholar.org/graph/v1/paper/search` with `query`, `fields`,
  `offset`, `limit`, `year=YYYY-YYYY`. API key goes in the `x-api-key` header.
- Unauthenticated requests share a global pool and may be throttled. A new key starts at
  1 request per second.
- Smoke test on 2026-12-02 without a key returned 429 (shared pool throttled), so
  **get a key** for reliable live search.
- License: limited, revocable license; attribution to "Semantic Scholar" required;
  no redistribution of the API itself. **Whether we may cache or store records is
  UNVERIFIED**, so S2 results are only written to our catalog when a user selects one
  for ingestion.

## arXiv (connector: `arxiv`; live search only)
- `export.arxiv.org/api/query?search_query=...&start=&max_results=` returns Atom. The manual
  documents `http://`, which redirected to `https://` when tested (2026-12-02), so we
  default to https.
- **Smoke test on 2026-12-02 returned HTTP 403 from our dev network** with any User-Agent,
  so the block looks network-level. Verify access from the deployment network. Search
  reports arXiv in `sources_failed` and continues.
- Terms of use: **at most 1 request every 3 seconds, one connection at a time**, across all
  of our machines. Our rate limiter is per process (see README, open items).
- Metadata is CC0. PDFs are copyrighted; we only fetch them on user selection, for that
  user's private use.

## CORE API v3 (connector: `core`; **disabled by default**)
- `GET https://api.core.ac.uk/v3/search/works?q=...&limit=&offset=`. Key via
  `Authorization: Bearer`.
- Kenya filtering is two-step: `GET /v3/search/data-providers?q=location.countryCode:ke`,
  then `q=dataProviders:<id> OR ...`.
- Field naming is inconsistent between the docs' schema (snake_case) and the query language
  (camelCase). The connector accepts both.
- **Terms concern:** CORE asks services that "duplicate a CORE service (API, search,
  discovery system, recommender)" to contact them for a licence. A discovery front-end
  with a cached metadata database likely falls in that category.
  **Contact CORE before enabling.**

## AJOL (African Journals Online; OAI-PMH; **disabled by default**)
- AJOL runs Open Journal Systems. `https://www.ajol.info/index.php/index/oai` answered
  `Identify` on 2026-12-02 with repositoryName "African Journals Online", and it supports
  `oai_dc`. Per-journal endpoints follow the pattern `/index.php/<journal>/oai`.
- **No official documentation and no harvesting terms found (UNVERIFIED).** Ask
  support@ajol.info before bulk harvesting.

## BASE (Bielefeld Academic Search Engine): **not implemented**
- The official pages returned 403 when checked. According to secondary sources
  (UNVERIFIED), the API is non-commercial only and needs IP whitelisting or a key
  requested through BASE's contact form. Register before considering it.

## GROBID
- Images: `grobid/grobid:0.9.1-crf` (about 0.5 GB, CRF models only, **used by default**)
  and `grobid/grobid:0.9.1-full` (10–15 GB, deep-learning models, GPU recommended).
- `POST /api/processFulltextDocument` (multipart field `input`) returns TEI.
  We use `teiCoordinates=s` + `segmentSentences=1` to recover page numbers.
  A 503 response means the server is busy; retry it.
- Memory: about 4 GB for full-text processing.

## Kenyan institutional repositories: **all TODO**
None of the OAI-PMH base URLs in `config/repositories.yaml` have been verified, and
none were guessed. See README, "Open items".
