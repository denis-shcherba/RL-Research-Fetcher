#!/usr/bin/env python3
"""
Fetch the top-N most influential researchers in a research area, ranked by
citations-summed-across-their-in-topic-works. Output is crawl-ready: each
record has the OpenAlex author ID and a pre-built works API URL so a
downstream paper crawler can fetch the author's publications directly.

Uses the OpenAlex API (https://api.openalex.org) — free, no key required.
Set OPENALEX_MAILTO=you@example.com to join the polite pool (recommended).

Examples
--------
    # default: robot learning (T10653 + T10462), since 2015, top 1000
    python fetch_researchers.py -o researchers.json

    # custom area via topic IDs (look them up at api.openalex.org/topics)
    python fetch_researchers.py --topics T10883 --top 500 -o llm.json

    # narrower / wider
    python fetch_researchers.py --since 2018 --sample 15000 --min-papers 3
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterable

OPENALEX = "https://api.openalex.org"

# Canonical topic sets. Add more presets if you like.
AREA_PRESETS: dict[str, list[str]] = {
    "robot learning": ["T10653", "T10462"],
}


def _get(path: str, params: dict[str, Any], retries: int = 4) -> dict:
    mailto = os.environ.get("OPENALEX_MAILTO")
    if mailto:
        params = {**params, "mailto": mailto}
    url = f"{OPENALEX}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "rl-researcher-fetcher/0.2"})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed after {retries} attempts: {last}")


def resolve_topics(area: str | None, topics_arg: str | None) -> list[str]:
    if topics_arg:
        return [t.strip() for t in topics_arg.split(",") if t.strip()]
    if area and area.lower() in AREA_PRESETS:
        return AREA_PRESETS[area.lower()]
    if area:
        # fall back to a single best-match topic search
        r = _get("topics", {"search": area, "per_page": 1})
        if not r["results"]:
            raise SystemExit(f"No OpenAlex topic matched: {area!r}")
        return [r["results"][0]["id"].rsplit("/", 1)[-1]]
    raise SystemExit("Provide --area or --topics")


def stream_works(topic_ids: list[str], sample: int, since: int | None) -> Iterable[dict]:
    """Yield top-cited works across the given topics (OR), up to `sample` total."""
    filt = f"topics.id:{'|'.join(topic_ids)}"
    if since:
        filt += f",publication_year:>{since - 1}"
    select = "id,publication_year,cited_by_count,authorships"
    per_page = 200
    cursor = "*"
    fetched = 0
    while fetched < sample:
        page = _get(
            "works",
            {
                "filter": filt,
                "sort": "cited_by_count:desc",
                "per_page": min(per_page, sample - fetched),
                "cursor": cursor,
                "select": select,
            },
        )
        results = page.get("results", [])
        if not results:
            return
        for w in results:
            yield w
        fetched += len(results)
        cursor = page.get("meta", {}).get("next_cursor")
        if not cursor:
            return


@dataclass
class Researcher:
    author_id: str
    name: str
    citations: int = 0
    papers: int = 0
    institutions: dict[str, int] = field(default_factory=dict)  # name -> count
    orcid: str | None = None

    def add(self, work: dict, inst_name: str | None) -> None:
        self.citations += work["cited_by_count"]
        self.papers += 1
        if inst_name:
            self.institutions[inst_name] = self.institutions.get(inst_name, 0) + 1


def aggregate(works: Iterable[dict]) -> dict[str, Researcher]:
    authors: dict[str, Researcher] = {}
    for w in works:
        for a in w.get("authorships", []):
            author = a.get("author") or {}
            aid = author.get("id")
            if not aid:
                continue
            r = authors.get(aid)
            if r is None:
                r = Researcher(
                    author_id=aid,
                    name=author.get("display_name") or "?",
                    orcid=author.get("orcid"),
                )
                authors[aid] = r
            insts = a.get("institutions") or []
            r.add(w, (insts[0].get("display_name") if insts else None))
    return authors


def works_api_url(author_id: str, topic_ids: list[str], since: int | None) -> str:
    """A ready-to-crawl URL listing the author's works in the area."""
    short = author_id.rsplit("/", 1)[-1]
    filt = f"author.id:{short},topics.id:{'|'.join(topic_ids)}"
    if since:
        filt += f",publication_year:>{since - 1}"
    return f"{OPENALEX}/works?filter={urllib.parse.quote(filt, safe=':|,>')}&per_page=200"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--area", default="robot learning",
                   help="Named area (uses preset if known). Default: 'robot learning'")
    p.add_argument("--topics", default=None,
                   help="Comma-separated OpenAlex topic IDs (e.g. T10653,T10462). Overrides --area.")
    p.add_argument("--top", type=int, default=1000, help="Researchers to output (default 1000)")
    p.add_argument("--sample", type=int, default=10000, help="Top-cited works to scan (default 10000)")
    p.add_argument("--since", type=int, default=2015, help="Only count works from this year (default 2015)")
    p.add_argument("--min-papers", type=int, default=2,
                   help="Drop authors with fewer in-topic papers in the sample (default 2)")
    p.add_argument("-o", "--output", default="researchers.json", help="Output JSON path")
    args = p.parse_args()

    topics = resolve_topics(args.area, args.topics)
    print(f"Topics: {', '.join(topics)}", file=sys.stderr)
    print(f"Window: since {args.since}, sample {args.sample}, min papers {args.min_papers}", file=sys.stderr)

    t0 = time.time()
    progress = {"n": 0}

    def tee(it: Iterable[dict]) -> Iterable[dict]:
        for w in it:
            progress["n"] += 1
            if progress["n"] % 1000 == 0:
                print(f"  scanned {progress['n']} works...", file=sys.stderr)
            yield w

    authors = aggregate(tee(stream_works(topics, args.sample, args.since)))
    print(f"Scanned {progress['n']} works in {time.time() - t0:.1f}s; {len(authors)} unique authors", file=sys.stderr)

    filtered = [r for r in authors.values() if r.papers >= args.min_papers]
    filtered.sort(key=lambda r: (r.citations, r.papers), reverse=True)
    top = filtered[: args.top]

    out = {
        "topics": topics,
        "since": args.since,
        "sample_works": progress["n"],
        "min_papers": args.min_papers,
        "researchers": [
            {
                "rank": i,
                "name": r.name,
                "openalex_id": r.author_id,
                "orcid": r.orcid,
                "in_area_citations": r.citations,
                "in_area_papers": r.papers,
                "top_institution": max(r.institutions.items(), key=lambda kv: kv[1])[0] if r.institutions else None,
                "works_api_url": works_api_url(r.author_id, topics, args.since),
            }
            for i, r in enumerate(top, 1)
        ],
    }
    with open(args.output, "w") as f:
        json.dump(out, f, indent=2)
    print(f"Wrote {len(top)} researchers to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
