# News dashboard — architecture & maintenance

`quxlzx.github.io/news/` is a static newsroom fed by GitHub Actions. No server, no credentials required.

## How it works
1. **`.github/workflows/refresh-and-deploy.yml`** runs every 6 hours (and on manual dispatch): checks out the repo, runs `scripts/collect_news.py`, and commits changed files under `data/`. Pushing to `main` triggers the normal Pages rebuild.
2. **`scripts/collect_news.py`** (stdlib only) fetches RSS feeds + GitHub release APIs + Hugging Face trending + r/LocalLLaMA, dedupes by title similarity, ranks (source priority × freshness × substance), writes:
   - `data/latest.json` — current edition the frontend reads
   - `data/archive/<YYYY-MM-DD>.json` — one snapshot per day (searchable archive)
   - `data/archive-index.json`
   **Failure recovery:** if any section falls under its minimum article count the script exits nonzero *before writing anything*, so the last good edition stays live.
3. **`index.html` + `assets/`** render everything client-side: three category tabs, search, topic/publisher filters, archive picker, bookmarks (localStorage), trending chips, morning briefing, release tracker, story overlays, light/dark (defaults to the portfolio's dark palette). No JS dependencies.

## Sources
Edit the `SOURCES` dict in `scripts/collect_news.py`. Section caps: `MAX_PER_SECTION`, health floors: `MIN_PER_SECTION`.

## Optional LLM summaries
By default summaries are extractive (first sentences of the source description) — zero cost, zero keys. To upgrade, set repo **Secrets/Variables**:
- Secret `NEWS_LLM_API_KEY` — any OpenAI-compatible key (e.g. OpenRouter)
- Variable `NEWS_LLM_BASE` — e.g. `https://openrouter.ai/api/v1`
- Variable `NEWS_LLM_MODEL` — e.g. `google/gemini-2.5-flash-lite`
The script summarizes every 3rd article to bound cost; on any API failure it keeps the extractive text.

## Testing locally
```bash
python3 scripts/collect_news.py      # regenerates data/
python3 -m http.server 8070 --directory .   # then open the site
```

## Operations
- Manual refresh: Actions → news-refresh → Run workflow.
- Run history / failures: Actions tab; a failed collector leaves data untouched (watch for a red X).
- Reddit may 403 from some IPs; the section still fills from GitHub releases + HF trending.

## Privacy notes
Bookmarks and theme live only in the visitor's browser (localStorage). Nothing is tracked or analytic'd.
