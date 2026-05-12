#!/usr/bin/env python3
"""Pull all cs.RO + cs.LG papers from arXiv in the last N days. Just the raw list."""
import sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
LOOKBACK = 7
PAGE = 200          # smaller pages = more reliable than 1000
DELAY = 3.5
RETRIES = 4

def fetch_page(query: str, start: int):
    url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": query,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
        "start": str(start),
        "max_results": str(PAGE),
    })
    last = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rl-fetcher/0.1 (mailto:dev@example.com)"})
            return urllib.request.urlopen(req, timeout=90).read()
        except Exception as e:
            last = e
            print(f"  [retry {attempt+1}/{RETRIES}] {e}", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise last

def parse_entries(xml_bytes):
    root = ET.fromstring(xml_bytes)
    for entry in root.findall("atom:entry", NS):
        aid = entry.findtext("atom:id", default="", namespaces=NS).rsplit("/", 1)[-1].split("v")[0]
        title = " ".join((entry.findtext("atom:title", default="", namespaces=NS) or "").split())
        pub = entry.findtext("atom:published", default="", namespaces=NS)
        cats = [c.attrib.get("term", "") for c in entry.findall("atom:category", NS)]
        primary = entry.find("arxiv:primary_category", NS)
        primary_cat = primary.attrib.get("term", "") if primary is not None else (cats[0] if cats else "")
        authors = [(a.findtext("atom:name", default="", namespaces=NS) or "").strip()
                   for a in entry.findall("atom:author", NS)]
        summary = " ".join((entry.findtext("atom:summary", default="", namespaces=NS) or "").split())
        yield {"arxiv_id": aid, "title": title, "published": pub, "categories": cats,
               "primary_category": primary_cat, "authors": authors, "abstract": summary,
               "url": f"https://arxiv.org/abs/{aid}", "pdf": f"https://arxiv.org/pdf/{aid}.pdf"}

def fetch_category(cat: str, cutoff: datetime):
    """Fetch all entries in category newer than cutoff, paginating by submittedDate desc."""
    start = 0
    out = []
    while True:
        body = fetch_page(f"cat:{cat}", start)
        entries = list(parse_entries(body))
        if not entries:
            break
        keep = []
        stop = False
        for e in entries:
            pub = datetime.fromisoformat(e["published"].replace("Z", "+00:00"))
            if pub < cutoff:
                stop = True
                break
            keep.append(e)
        out.extend(keep)
        print(f"  [{cat}] page start={start}, got {len(entries)}, keep {len(keep)}, total kept {len(out)}", file=sys.stderr)
        if stop or len(entries) < PAGE:
            break
        start += PAGE
        time.sleep(DELAY)
    return out

def main():
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK)
    print(f"Cutoff: papers submitted after {cutoff.isoformat()}", file=sys.stderr)

    all_papers = {}
    for cat in ("cs.RO", "cs.LG"):
        for e in fetch_category(cat, cutoff):
            # Dedup by arxiv_id (a paper cross-posted to RO and LG appears in both)
            if e["arxiv_id"] not in all_papers:
                all_papers[e["arxiv_id"]] = e
        time.sleep(DELAY)

    papers = sorted(all_papers.values(), key=lambda p: p["published"], reverse=True)
    print(f"\nTotal unique papers in cs.RO ∪ cs.LG ({LOOKBACK}d): {len(papers)}", file=sys.stderr)

    # Compact text listing — one line per paper
    for p in papers:
        cats = "+".join(c for c in p["categories"] if c.startswith("cs."))
        a0 = p["authors"][0] if p["authors"] else "?"
        more = f" +{len(p['authors'])-1}" if len(p['authors']) > 1 else ""
        print(f"{p['published'][:10]}  {p['arxiv_id']:<10}  {p['primary_category']:<6}  {cats[:24]:<24}  {a0[:22]}{more:<5}  {p['title'][:90]}")

    # Also dump full json for downstream use
    import json, os
    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "arxiv_7d.json")
    with open(out_path, "w") as f:
        json.dump(papers, f, indent=2, ensure_ascii=False)
    print(f"\nFull JSON written to {out_path}", file=sys.stderr)

if __name__ == "__main__":
    main()
