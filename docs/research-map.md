# Research map maintenance

The interactive research map is a static GitHub Pages asset built locally. It uses the title and abstract of each public research record, sends them only through the local Ollama tunnel, clusters the returned vectors with BERTopic, and exports a bounded semantic-neighbor graph.

## One-time setup

Use Python 3.12 or later and Node.js 20 or later:

```bash
PYTHON_BIN=python3.12 scripts/install-research-map-dependencies.sh
```

The local embedding cache at `.cache/research-map/embeddings.npz` is intentionally ignored by Git. `research-map/research_graph.json`, `research-map/research_summary.json`, and the bundled `research-map/graph.js` are generated artifacts that are committed for GitHub Pages.

## Update flow

Open the SSH tunnel to the GW HPC Ollama host, then verify the local endpoint and model:

```bash
curl http://127.0.0.1:11435/api/tags
OLLAMA_BASE_URL=http://127.0.0.1:11435 .venv/bin/python scripts/build_research_map.py
npm run build:research-map-ui
quarto render
```

Or use the wrapper:

```bash
PYTHON_BIN=.venv/bin/python scripts/update-research-map.sh
```

The builder requires `qwen3-embedding:latest` to already be installed. It uses no hosted APIs and does not pull models. It defaults to batches of 12, BERTopic topic clusters of at least 8 papers, `min_samples=1`, five cosine-similarity neighbors per paper, a similarity threshold of `0.42`, and a hard cap of eight semantic links per paper. The cached vector is invalidated only when a paper's title or abstract changes. BERTopic receives the precomputed Ollama vectors and uses deterministic PCA plus HDBSCAN; PCA keeps the local setup portable where a Numba-compatible UMAP wheel is unavailable.

The graph layout is a fixed-seed NetworkX spring layout that is saved in JSON; the browser does not recompute it. Topic labels are deterministic BERTopic keyword lists. They are useful discovery labels rather than editorially authored research claims.

## Exploring time

The map offers topic colors or a sequential year color scale. The year slider is cumulative: it shows dated papers through the selected year, combined with the existing search and topic filters. Unknown-year papers are gray in year mode and can be included or hidden separately. Topic hubs are dark gray in year mode and disappear when none of their papers match. Reset restores the complete collection and topic colors.

The source CSV stores `date`, `date_type`, `date_source`, `date_status`, and `date_review_reason`. Dates retain their available precision (`YYYY`, `YYYY-MM`, or `YYYY-MM-DD`). The policy is the earliest public date verified among checked sources: first preprint posting or publication. This does not establish that no earlier version exists elsewhere. A dated record requires `date_status=verified`, a type (`preprint_posted` or `published`), and an HTTPS source. Uncertain records have blank date/type/source fields, `date_status=review`, and a reason. The browser does not infer years from URLs or abstract text.

The interface reports visible and undated counts, and paper details link to the date source. Positions, clusters, and semantic links always come from the full mapped collection, so slider movement preserves spatial context rather than reclustering a subset. This is a selected reading collection, not a measure of field-wide publication activity.

Time helpers can be checked without Ollama: `node --test tests/test_research_map_time.mjs`. UI-only changes require `npm run build:research-map-ui` and `quarto render research.qmd`; they do not require new embeddings.

## Verifying public dates

Run `.venv/bin/python scripts/enrich_research_dates.py` to check repository identifiers, publisher metadata, and Crossref DOI records. It updates the CSV and writes `data/research_dates_audit.json` plus a focused `data/research_dates_review.csv`. Review those files and the CSV diff before committing. The command recomputes date fields for every record; preserve any manual corrections separately before rerunning it. HTTP responses are cached locally under the ignored `.cache/research-map/date-metadata/` directory; removing a cached response permits that URL to be checked again.

Verification excludes creation, indexing, deposition, and revision timestamps. arXiv uses the API's original `published` value, not `updated`. OSF requires the published version-one record, not a later version's posting. Verified dates require an exact normalized title match tied to the supplied identifier or source page. Title-only Crossref search matches are recorded as candidates for author/version review and leave the CSV date blank. Missing records, title mismatches, ambiguous matches, and ambiguous ordering between partial dates also remain for review. Full API responses are not committed; the audit records checked URLs, candidate dates, retrieval timestamps, and outcomes. Some sources block automated requests or provide insufficient metadata, so review flags are expected.

For a metadata-only refresh without Ollama, use `.venv/bin/python scripts/build_research_map.py --dates-only`. This updates dates only for existing map nodes and rejects changed titles, abstracts, or removed records. It preserves positions, edges, and clusters and reports new CSV records that still need a full semantic rebuild. New date fields are also preserved by the normal full builder. Date-only changes do not invalidate embedding hashes.

Validate metadata behavior with `.venv/bin/python -m unittest tests/test_research_dates.py tests/test_build_research_map.py`. When appending records, preserve the expanded CSV header and fill unused date fields with blanks; rerun verification for new records before rebuilding.
