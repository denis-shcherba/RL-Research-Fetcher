#!/usr/bin/env python3
"""
Fetch new robotics papers from arXiv (cs.RO) and rank by watchlist.

Source:   arXiv API directly (real-time; OpenAlex lags ~5-7 days).
Filter:   cat:cs.RO over the last N days. This catches both primary-cs.RO
          papers AND any paper cross-listed into cs.RO from cs.LG / cs.CV /
          cs.AI (the right "robot learning" signal).
Ranking:  papers whose authors appear in researchers.json (top-N OpenAlex
          robot-learning researchers) bubble to the top of the digest.
          Name match is best-effort — used only for ordering, never as a
          gate, so a missed match just means the paper appears lower.

State:    state/seen.json holds arXiv IDs already emailed. --no-state for
          dry runs.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from . import repo_root, state_dir

ARXIV_API = "https://export.arxiv.org/api/query"
NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
PAGE = 200          # smaller = more reliable than arXiv's 2000 max
DELAY_S = 3.5       # arXiv asks for >=3s
RETRIES = 5
# Backoff in seconds per attempt index. Long enough to ride out the morning
# 429s we were seeing — arXiv's burst limiter wants minutes, not seconds.
BACKOFF_S = [30, 60, 120, 240, 480]


def load_seen(state_path: Path) -> set[str]:
    if not state_path.exists():
        return set()
    return set(json.loads(state_path.read_text()).get("ids", []))


def save_seen(state_path: Path, ids: set[str]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"ids": sorted(ids)}, indent=2))


def fetch_page(query: str, start: int) -> bytes:
    url = f"{ARXIV_API}?" + urllib.parse.urlencode({
        "search_query": query, "sortBy": "submittedDate", "sortOrder": "descending",
        "start": str(start), "max_results": str(PAGE),
    })
    last: Exception | None = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "paper-tracker/3.0"})
            return urllib.request.urlopen(req, timeout=90).read()
        except urllib.error.HTTPError as e:
            last = e
            # Honor Retry-After when arXiv tells us how long to wait (429/503).
            retry_after = e.headers.get("Retry-After") if e.headers else None
            try:
                wait = int(retry_after) if retry_after else BACKOFF_S[attempt]
            except ValueError:
                wait = BACKOFF_S[attempt]
            print(f"  [arxiv] HTTP {e.code} on attempt {attempt + 1}/{RETRIES}; sleeping {wait}s",
                  file=sys.stderr)
            time.sleep(wait)
        except Exception as e:
            last = e
            wait = BACKOFF_S[attempt]
            print(f"  [arxiv] {type(e).__name__} on attempt {attempt + 1}/{RETRIES}; sleeping {wait}s",
                  file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"arXiv fetch failed after {RETRIES} attempts: {last}")


def parse_entries(xml_bytes: bytes):
    root = ET.fromstring(xml_bytes)
    for entry in root.findall("atom:entry", NS):
        aid = entry.findtext("atom:id", default="", namespaces=NS).rsplit("/", 1)[-1].split("v")[0]
        title = " ".join((entry.findtext("atom:title", default="", namespaces=NS) or "").split())
        summary = " ".join((entry.findtext("atom:summary", default="", namespaces=NS) or "").split())
        pub = entry.findtext("atom:published", default="", namespaces=NS)
        cats = [c.attrib.get("term", "") for c in entry.findall("atom:category", NS)]
        primary_el = entry.find("arxiv:primary_category", NS)
        primary = primary_el.attrib.get("term", "") if primary_el is not None else (cats[0] if cats else "")
        authors = [(a.findtext("atom:name", default="", namespaces=NS) or "").strip()
                   for a in entry.findall("atom:author", NS)]
        yield {
            "arxiv_id": aid, "title": title, "abstract": summary, "published": pub,
            "categories": cats, "primary_category": primary, "authors": authors,
            "url": f"https://arxiv.org/abs/{aid}", "pdf": f"https://arxiv.org/pdf/{aid}.pdf",
        }


def fetch_category(category: str, lookback_days: int) -> list[dict]:
    """Paginate `cat:<category>` submissions, stopping at the lookback cutoff."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    out = []
    start = 0
    while True:
        body = fetch_page(f"cat:{category}", start)
        entries = list(parse_entries(body))
        if not entries:
            break
        kept_this_page = 0
        stop = False
        for e in entries:
            try:
                pub_dt = datetime.fromisoformat(e["published"].replace("Z", "+00:00"))
            except ValueError:
                continue
            if pub_dt < cutoff:
                stop = True
                break
            out.append(e)
            kept_this_page += 1
        print(f"  [arxiv {category}] page start={start}, got {len(entries)}, kept {kept_this_page}", file=sys.stderr)
        if stop or len(entries) < PAGE:
            break
        start += PAGE
        time.sleep(DELAY_S)
    return out


def normalize_name(s: str) -> str:
    """Lowercase, strip diacritics, strip non-letters. For loose name matching."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return "".join(c for c in s.lower() if c.isalpha() or c == " ").strip()


def build_watchlist(researchers_path: Path, top_n: int) -> dict[str, str]:
    """Return {normalized_name: original_name} for the top-N tracked researchers."""
    if not researchers_path.exists():
        print(f"[warn] no researchers.json at {researchers_path}; skipping watchlist ranking", file=sys.stderr)
        return {}
    data = json.loads(researchers_path.read_text())
    chosen = data["researchers"][:top_n]
    return {normalize_name(r["name"]): r["name"] for r in chosen if r.get("name")}


def match_watchlist(paper_authors: list[str], watchlist: dict[str, str]) -> list[str]:
    matches: list[str] = []
    seen: set[str] = set()
    for a in paper_authors:
        key = normalize_name(a)
        if key in watchlist and key not in seen:
            seen.add(key)
            matches.append(watchlist[key])
    return matches


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--researchers", default=None, help="Path to researchers.json (default: <repo>/data/researchers.json)")
    p.add_argument("--top", type=int, default=1000, help="Use top-N researchers for ranking (default 1000)")
    p.add_argument("--lookback", type=int, default=7, help="Days to look back (default 7)")
    p.add_argument("--category", default=os.environ.get("ARXIV_CATEGORY", "cs.RO"),
                   help="arXiv category to scan (default cs.RO; env: ARXIV_CATEGORY)")
    p.add_argument("--no-state", action="store_true", help="Don't read/write seen.json")
    args = p.parse_args()

    state_path = state_dir() / "seen.json"
    if args.researchers:
        researchers_path = Path(args.researchers)
    else:
        # Look in repo root first (legacy), then data/
        for candidate in (repo_root() / "researchers.json", repo_root() / "data" / "researchers.json"):
            if candidate.exists():
                researchers_path = candidate
                break
        else:
            researchers_path = repo_root() / "data" / "researchers.json"

    watchlist = build_watchlist(researchers_path, args.top)
    print(f"[fetch] watchlist size: {len(watchlist)}", file=sys.stderr)

    seen = set() if args.no_state else load_seen(state_path)

    t0 = time.time()
    papers = fetch_category(args.category, args.lookback)
    print(f"[fetch] {len(papers)} {args.category} papers in {args.lookback}d window ({time.time()-t0:.1f}s)", file=sys.stderr)

    new_papers: list[dict] = []
    new_seen: set[str] = set()
    for p in papers:
        new_seen.add(p["arxiv_id"])
        if p["arxiv_id"] in seen:
            continue
        watched = match_watchlist(p["authors"], watchlist)
        new_papers.append({
            "id": p["arxiv_id"],
            "arxiv_id": p["arxiv_id"],
            "title": p["title"],
            "abstract": p["abstract"],
            "authors": p["authors"],
            "published": p["published"],
            "categories": p["categories"],
            "primary_category": p["primary_category"],
            "url": p["url"],
            "pdf": p["pdf"],
            "watched_authors": watched,
            # Compat with old summarize.sh prompt; first watched author or empty.
            "matched_author": watched[0] if watched else "",
        })

    # Sort: papers with watched authors first (desc by count), then by date desc.
    new_papers.sort(key=lambda x: (len(x["watched_authors"]), x["published"]), reverse=True)

    n_watched = sum(1 for p in new_papers if p["watched_authors"])
    print(f"[fetch] {len(new_papers)} new papers; {n_watched} include a watched author", file=sys.stderr)

    print(json.dumps(new_papers, indent=2, ensure_ascii=False))

    if not args.no_state:
        save_seen(state_path, seen | new_seen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
