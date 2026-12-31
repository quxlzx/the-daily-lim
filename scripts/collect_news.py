#!/usr/bin/env python3
"""News dashboard collector — runs in GitHub Actions every 6 hours.

Collects RSS/API items for three sections (daily / ai / local), dedupes,
ranks, summarizes (extractive, or optional LLM via OpenAI-compatible API
configured through GitHub Secrets), and writes:

  news/data/latest.json          - current snapshot (the frontend reads this)
  news/data/archive/<date>.json  - one snapshot per UTC day (last write wins)
  news/data/archive-index.json   - list of archive dates

Failure recovery: if any section yields too few valid items the script exits
nonzero WITHOUT writing, so the previous data stays live.

Stdlib only (urllib, xml.etree, json, re). Optional env:
  NEWS_LLM_API_KEY / NEWS_LLM_BASE / NEWS_LLM_MODEL  - enable LLM summaries
"""
import html
import json
import os
import re
import sys
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) news-collector/1.0 (personal newsroom)"}
NS = {"media": "http://search.yahoo.com/mrss/", "atom": "http://www.w3.org/2005/Atom"}

SOURCES = {
    "daily": [
        ("BBC World", "http://feeds.bbci.co.uk/news/world/rss.xml"),
        ("BBC Politics", "http://feeds.bbci.co.uk/news/politics/rss.xml"),
        ("NYT World", "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"),
        ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
        ("NPR", "https://feeds.npr.org/1001/rss.xml"),
        ("Google News", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
        ("Google News Business", "https://news.google.com/rss/search?q=markets+OR+economy+when:1d&hl=en-US&gl=US&ceid=US:en"),
        ("Google News Science", "https://news.google.com/rss/search?q=science+OR+technology+when:1d&hl=en-US&gl=US&ceid=US:en"),
    ],
    "ai": [
        ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
        ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
        ("Ars Technica", "https://arstechnica.com/ai/feed/"),
        ("VentureBeat", "https://venturebeat.com/category/ai/feed/"),
        ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
        ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
        ("Google News AI", "https://news.google.com/rss/search?q=%22artificial+intelligence%22+OR+OpenAI+OR+Anthropic+OR+DeepSeek+when:1d&hl=en-US&gl=US&ceid=US:en"),
    ],
    "local": [
        ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
        ("NVIDIA Dev Blog", "https://developer.nvidia.com/blog/feed/"),
        ("Google News Local LLM", "https://news.google.com/rss/search?q=llama.cpp+OR+ollama+OR+vLLM+OR+GGUF+OR+%22local+LLM%22+when:2d&hl=en-US&gl=US&ceid=US:en"),
    ],
}
MAX_PER_SECTION = {"daily": 24, "ai": 20, "local": 18}
MIN_PER_SECTION = {"daily": 6, "ai": 5, "local": 4}
WORD_RE = re.compile(r"[a-z]+")
STOP = set("the a an and or of in on to for with at from by is are was were as it its this that into over after new says say said amid".split())


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clean(text):
    if not text:
        return ""
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()


def first_sentences(text, n=2):
    parts = re.split(r"(?<=[.!?])\s+", clean(text))
    out = []
    for p in parts:
        if len(p.split()) < 4:
            continue
        out.append(p)
        if len(out) >= n:
            break
    return " ".join(out)[:480]


def parse_feed(url):
    raw = fetch(url)
    root = ET.fromstring(raw)
    items = []
    # RSS 2.0
    for it in root.iter("item"):
        g = lambda t: (it.find(t).text if it.find(t) is not None and it.find(t).text else "")
        link = g("link")
        title = clean(g("title"))
        desc = g("description")
        pub = g("pubDate")
        img = ""
        enc = it.find("enclosure")
        if enc is not None and "image" in (enc.get("type") or ""):
            img = enc.get("url") or ""
        mi = it.find("media:content", NS)
        if mi is None:
            mi = it.find("media:thumbnail", NS)
        if mi is not None and (mi.get("url") or ""):
            img = mi.get("url")
        items.append({"title": title, "url": link, "desc": desc, "pub": pub, "img": img})
    # Atom
    if not items:
        for it in root.iter("{http://www.w3.org/2005/Atom}entry"):
            def gt(tag):
                e = it.find(tag, NS)
                return e.text if e is not None and e.text else ""
            link_e = it.find("{http://www.w3.org/2005/Atom}link")
            link = link_e.get("href", "") if link_e is not None else ""
            pub = gt("{http://www.w3.org/2005/Atom}updated") or gt("{http://www.w3.org/2005/Atom}published")
            items.append({"title": clean(gt("{http://www.w3.org/2005/Atom}title")),
                          "url": link, "desc": gt("{http://www.w3.org/2005/Atom}summary") or gt("{http://www.w3.org/2005/Atom}content"),
                          "pub": pub, "img": ""})
    return items


def parse_pubdate(pub):
    if not pub:
        return datetime.now(timezone.utc)
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(pub)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        try:
            return datetime.fromisoformat(pub.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(timezone.utc)


def norm_tokens(title):
    return {w for w in WORD_RE.findall(title.lower()) if w not in STOP and len(w) > 2}


def dedupe(articles):
    """Greedy: keep earlier (higher priority) items; merge sources of duplicates."""
    kept = []
    for a in articles:
        toks = a["_toks"]
        dup = None
        for k in kept:
            inter = len(toks & k["_toks"])
            union = len(toks | k["_toks"]) or 1
            if union and inter / union > 0.55:
                dup = k
                break
        if dup:
            if a["source"] not in [s["source"] for s in dup["also_from"]]:
                dup["also_from"].append({"source": a["source"], "url": a["url"]})
        else:
            kept.append(a)
    return kept


def rank(articles, section, now):
    scored = []
    for i, a in enumerate(articles):
        src_bonus = len(SOURCES[section]) - i  # source priority
        age_h = max(0.1, (now - a["_dt"]).total_seconds() / 3600)
        freshness = 48 / (age_h + 6)
        substance = min(6, len(a["summary"].split()) / 20)
        scored.append(((src_bonus * 0.8 + freshness + substance), a))
    scored.sort(key=lambda x: -x[0])
    return [a for _, a in scored]


def github_releases():
    repos = ["ggml-org/llama.cpp", "ollama/ollama", "vllm-project/vllm", "sgl-project/sglang",
             "ggerganov/llama.cpp", "openai/whisper.cpp", "microsoft/BitNet"]
    out = []
    for repo in repos:
        try:
            data = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=3").decode())
            for rel in data[:2]:
                pub = parse_pubdate(rel.get("published_at") or "")
                out.append({"title": f"{repo.split('/')[-1]} {rel.get('tag_name','')} released",
                            "url": rel.get("html_url", ""),
                            "desc": clean((rel.get("body") or ""))[:900],
                            "pub": rel.get("published_at", ""), "img": "", "source": f"GitHub · {repo}", "no_stale": True})
        except Exception as e:
            print(f"  gh release fail {repo}: {e}", file=sys.stderr)
    return out


def hf_trending_models():
    out = []
    try:
        data = json.loads(fetch("https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=15").decode())
        for m in data:
            if not (0.5e9 <= (m.get("safetensors") or {}).get("total", 0) <= 50e9):
                continue
            n = (m["safetensors"]["total"]) / 1e9
            out.append({"title": f"Trending on HF: {m['id']} ({n:.1f}B)",
                        "url": f"https://huggingface.co/{m['id']}",
                        "desc": f"{m.get('downloads',0)} downloads, {m.get('likes',0)} likes this month. Pipeline: {m.get('pipeline_tag','n/a')}.",
                        "pub": m.get("lastModified", ""), "img": "", "source": "Hugging Face", "no_stale": True})
    except Exception as e:
        print(f"  hf trending fail: {e}", file=sys.stderr)
    return out


def reddit_local():
    out = []
    try:
        data = json.loads(fetch("https://api.reddit.com/r/LocalLLaMA/hot?limit=20&raw_json=1").decode())
        for c in data.get("data", {}).get("children", []):
            d = c.get("data", {})
            if d.get("stickied") or d.get("upserted_comment_id"):
                continue
            score = d.get("score", 0)
            if score < 150:
                continue
            out.append({"title": d.get("title", ""),
                        "url": "https://www.reddit.com" + d.get("permalink", ""),
                        "desc": clean(d.get("selftext") or "")[:900],
                        "pub": datetime.fromtimestamp(d.get("created_utc", 0), timezone.utc).isoformat(),
                        "img": "", "source": f"r/LocalLLaMA ({score}+ up)", "no_stale": True})
    except Exception as e:
        print(f"  reddit fail: {e}", file=sys.stderr)
    return out


TAG_RULES = [
    (r"ukraine|russia|israel|gaza|iran|war|strike|ceasefire|conflict|nato", "conflict"),
    (r"election|senate|congress|white house|trump|parliament|vote|policy|supreme court", "politics"),
    (r"market|economy|inflation|fed|stocks|tariff|trade|gdp|bank", "business"),
    (r"\bai\b|artificial intelligence|openai|anthropic|deepseek|model|llm|neural", "ai"),
    (r"science|research|study|space|nasa|physics|medicine|health", "science"),
    (r"llama|ollama|vllm|sglang|gguf|quant|vram|gpu|homelab|local", "local-ai"),
]


def tags_for(a):
    blob = (a["title"] + " " + a["summary"]).lower()
    return [tag for pat, tag in TAG_RULES if re.search(pat, blob)][:4]


def llm_summarize(articles):
    key = os.environ.get("NEWS_LLM_API_KEY")
    if not key:
        return articles
    base = os.environ.get("NEWS_LLM_BASE", "https://openrouter.ai/api/v1")
    model = os.environ.get("NEWS_LLM_MODEL", "google/gemini-2.5-flash-lite")
    try:
        for a in articles[::3]:  # summarize every 3rd item to bound cost
            body = json.dumps({
                "model": model,
                "messages": [{"role": "user", "content":
                    f"Write a neutral 2-3 sentence news summary, then 'Why it matters:' in one sentence, "
                    f"then 2 bullet key takeaways, for: TITLE: {a['title']}\nSOURCE: {a['source']}\nTEXT: {a['_desc'][:1500]}"}],
                "max_tokens": 350}.encode())
            req = urllib.request.Request(f"{base}/chat/completions", data=body,
                                         headers={**UA, "Authorization": f"Bearer {key}",
                                                  "Content-Type": "application/json"})
            r = json.loads(urllib.request.urlopen(req, timeout=45).read())
            text = r["choices"][0]["message"]["content"]
            m = re.search(r"Why it matters:\s*(.+?)(?:\n|$)", text, re.S)
            if m:
                a["why_matters"] = clean(m.group(1))[:300]
            bullets = re.findall(r"^\s*[-*]\s+(.+)$", text, re.M)
            if bullets:
                a["takeaways"] = [clean(b)[:200] for b in bullets[:2]]
            sents = re.split(r"(?<=[.!?])\s+", clean(text))
            lead = [s for s in sents if s and not s.lower().startswith("why it matters") and not s.startswith(("-", "*"))]
            if lead:
                a["summary"] = " ".join(lead[:3])[:480]
            time.sleep(0.5)
    except Exception as e:
        print(f"  llm summarize partial/failed (keeping extractive): {e}", file=sys.stderr)
    return articles


def enrich(raw):
    dt = parse_pubdate(raw.get("pub", ""))
    desc = raw.get("desc") or ""
    return {"title": (raw.get("title") or "")[:220], "source": raw["source"], "url": raw["url"],
            "published": dt.isoformat(), "summary": first_sentences(desc),
            "takeaways": [], "why_matters": "", "image": raw.get("img", ""),
            "also_from": [], "_toks": norm_tokens(raw.get("title") or ""), "_dt": dt,
            "_desc": desc, "_no_stale": bool(raw.get("no_stale"))}


def build_section(section, now):
    raws = []
    for source_name, url in SOURCES[section]:
        try:
            raws += [dict(it, source=source_name) for it in parse_feed(url)[:30]]
        except Exception as e:
            print(f"  feed fail {source_name}: {e}", file=sys.stderr)
    if section == "local":
        raws = github_releases() + hf_trending_models() + reddit_local() + raws
    articles = []
    for raw in raws:
        if not raw.get("title") or not raw.get("url"):
            continue
        a = enrich(raw)
        if (now - a["_dt"]).total_seconds() > 36 * 3600 and not a["_no_stale"]:
            continue
        if len(a["summary"].split()) < 8:
            continue
        articles.append(a)
    articles = dedupe(articles)
    articles = rank(articles, section, now)[:MAX_PER_SECTION[section]]
    articles = llm_summarize(articles)
    for i, a in enumerate(articles):
        a.pop("_toks", None); a.pop("_dt", None); a.pop("_desc", None)
        a["id"] = f"{section}-{i}"
        a["category"] = section
        a["tags"] = tags_for(a)
        a["reading_time"] = max(1, round(len((a["summary"] + " ".join(a["takeaways"])).split()) / 220))
        if not a["why_matters"]:
            a["why_matters"] = a["tags"][0].title() + " — flagged for relevance to your interests." if a["tags"] else ""
    return articles


def trending_topics(sections):
    counts = {}
    for arts in sections.values():
        for a in arts:
            for w in WORD_RE.findall(a["title"].lower()):
                if w not in STOP and len(w) > 3:
                    counts[w] = counts.get(w, 0) + 1
    return [w for w, c in sorted(counts.items(), key=lambda x: -x[1]) if c >= 2][:12]


def main():
    now = datetime.now(timezone.utc)
    sections = {}
    for section in SOURCES:
        sections[section] = build_section(section, now)
        got = len(sections[section])
        need = MIN_PER_SECTION[section]
        print(f"{section}: {got} articles")
        if got < need:
            print(f"ABORT: {section} has {got} < {need} — keeping previous data", file=sys.stderr)
            return 1
    model_tracker = []
    for a in sections["local"]:
        if a["title"].startswith(("Trending on HF:",)) or "released" in a["title"]:
            model_tracker.append(a["id"])
    payload = {
        "updated_utc": now.isoformat(),
        "day": now.strftime("%Y-%m-%d"),
        "briefing": {
            "line": sections["daily"][0]["title"] if sections["daily"] else "",
            "top": [a["title"] for a in (sections["daily"][:3] + sections["ai"][:2])],
        },
        "trending": trending_topics(sections),
        "model_tracker": model_tracker,
        "sections": sections,
    }
    data_dir = ROOT / "data"
    arch = data_dir / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    (data_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False))
    day_file = arch / f"{now.strftime('%Y-%m-%d')}.json"
    day_file.write_text(json.dumps(payload, ensure_ascii=False))
    dates = sorted([p.stem for p in arch.glob("*.json")], reverse=True)
    (data_dir / "archive-index.json").write_text(json.dumps(dates))
    total = sum(len(v) for v in sections.values())
    print(f"OK wrote latest.json + archive/{now:%Y-%m-%d}.json ({total} articles, {len(dates)} archive days)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
