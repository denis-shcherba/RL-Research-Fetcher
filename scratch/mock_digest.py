#!/usr/bin/env python3
"""Produce a *preview* of what the daily email would look like, using the
existing classified JSON. Does NOT call Claude — the TL;DR / why-it-matters
lines are stubbed with a clear placeholder so the structure is faithful but
nothing is fabricated.

Usage: python3 scratch/mock_digest.py > data/sample_digest.txt
"""
import json, sys
from pathlib import Path

repo = Path(__file__).resolve().parent.parent
papers = json.loads((repo / "data" / "latest_papers.json").read_text())

# Limit preview to a manageable size — the real digest will include all survivors.
top = papers[:25]

print(f"Subject: arXiv digest 2026-05-12")
print(f"From: paper-tracker <denis@example.com>")
print(f"To: d.e.shcherba@gmail.com")
print()
print(f"--- DIGEST PREVIEW ({len(top)} of {len(papers)} survivors shown) ---")
print(f"Note: 'verdict' fields are 'unknown' here because the real classifier")
print(f"      (claude -p) wasn't available in the test sandbox. On prod the")
print(f"      verdict will be 'relevant' or 'maybe', and Claude will fill in")
print(f"      the TL;DR / why-it-matters / method-note lines.")
print()

for p in top:
    cats = "+".join(c for c in p["categories"] if c.startswith("cs."))
    authors = ", ".join(p["authors"][:4])
    if len(p["authors"]) > 4:
        authors += f", +{len(p['authors']) - 4} more"
    watched = ", ".join(p["watched_authors"]) if p["watched_authors"] else "none"
    print(f"### {p['title']}     [{p['verdict']}]")
    print(f"{authors}  ·  {p['arxiv_id']}  ·  {p['url']}")
    print(f"Watched authors: {watched}")
    print()
    print(f"TL;DR: <Claude will fill this in from the abstract>")
    print(f"Why it matters: <Claude will fill this in using interests.txt>")
    print(f"Method note: <Claude will fill this in if non-obvious>")
    print()
    print("---")
    print()
