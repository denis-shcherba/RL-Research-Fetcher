#!/usr/bin/env python3
"""
Classify arXiv papers by relevance to Denis's research interests using Claude.

Reads the fetch.py JSON on stdin. For each paper, asks Claude (one batched
call, via `claude -p`) to assign a verdict of relevant / maybe / skip.
Drops "skip" papers, sorts the rest (relevant first, then by watched-author
count, then by date), and writes the survivors to stdout in the same shape
as the input plus two new fields:

  verdict        "relevant" | "maybe" | "skip" | "unknown"
  verdict_reason one short sentence

Side effects:
  data/last_classification.json   full classification record (all verdicts
                                  including skips) for review/debugging.

Failure modes:
  - claude binary missing → exit nonzero unless --dry-run
  - claude output unparseable → all papers passed through with verdict="error"
    (fail-open: better to send an unfiltered digest than no digest at all).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import config_dir, data_dir

VALID_VERDICTS = {"relevant", "maybe", "skip"}


def load_interests(path: Path) -> str:
    if not path.exists():
        msg = [f"interests file not found: {path}"]
        example = path.parent / (path.stem + ".example" + path.suffix)
        if example.exists():
            msg.append(f"  cp {example} {path}    # then edit it for your interests")
        sys.exit("\n".join(msg))
    return path.read_text().strip()


def build_prompt(interests: str, papers: list[dict]) -> str:
    """Compact prompt: research focus + per-paper title+abstract, JSON-out."""
    lines = [
        "You are filtering newly-released arXiv robotics papers for a researcher.",
        "",
        "=== RESEARCHER PROFILE ===",
        interests,
        "",
        "=== TASK ===",
        "For EACH paper below, output ONE classification object. Verdict must be exactly one of:",
        '  "relevant" — directly connects to the primary work (same method family OR same problem statement)',
        '  "maybe"    — adjacent / useful background / interesting development in a related area',
        '  "skip"     — clearly off-topic per the researcher profile',
        "",
        "Be strict. Default to 'skip' unless the abstract makes the connection clear.",
        "",
        "Output ONLY a JSON array. No prose, no markdown fences, no preamble.",
        "Each object has exactly these keys:",
        '  {"id": "<arxiv id from input>", "verdict": "relevant|maybe|skip", "reason": "<one short sentence>"}',
        "",
        "=== PAPERS ===",
    ]
    for p in papers:
        # Compact form: id, title, abstract. Authors/categories add tokens with little signal here.
        lines.append(json.dumps({
            "id": p["arxiv_id"],
            "title": p["title"],
            "abstract": p["abstract"][:1200],  # cap to keep tokens bounded
        }, ensure_ascii=False))
    return "\n".join(lines)


def call_claude(prompt: str) -> str:
    """Run `claude -p --output-format text` and return stdout. Raises on nonzero exit."""
    if not shutil.which("claude"):
        raise RuntimeError("claude CLI not found on PATH")
    result = subprocess.run(
        ["claude", "-p", "--output-format", "text"],
        input=prompt,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"claude exited {result.returncode}: {result.stderr[:500]}")
    return result.stdout


def parse_classifications(raw: str) -> list[dict]:
    """Parse Claude's output. Be defensive: it may wrap JSON in fences or prose."""
    s = raw.strip()
    # Strip ```json fences if present
    m = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", s, re.DOTALL)
    if m:
        s = m.group(1)
    # Strip any prose before the first '['
    if not s.startswith("["):
        i = s.find("[")
        if i >= 0:
            s = s[i:]
    # Strip prose after the last ']'
    if s.endswith("```"):
        s = s.rsplit("]", 1)[0] + "]"
    data = json.loads(s)
    if not isinstance(data, list):
        raise ValueError("classification output was not a JSON array")
    return data


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--interests", default=None, help="Path to interests.txt (default: <repo>/config/interests.txt)")
    p.add_argument("--include-maybe", action="store_true", default=True,
                   help="Include 'maybe' verdicts in output (default: on)")
    p.add_argument("--relevant-only", action="store_true",
                   help="Only emit 'relevant' verdicts (excludes 'maybe')")
    p.add_argument("--dry-run", action="store_true",
                   help="Skip Claude call; pass everything through with verdict='unknown'.")
    args = p.parse_args()

    interests_path = Path(args.interests) if args.interests else (config_dir() / "interests.txt")

    raw_stdin = sys.stdin.read()
    if not raw_stdin.strip():
        print("[]")
        return 0
    papers = json.loads(raw_stdin)
    if not isinstance(papers, list):
        sys.exit("stdin must be a JSON array of papers")

    if not papers:
        print("[]")
        return 0

    print(f"[classify] {len(papers)} papers to classify", file=sys.stderr)

    if args.dry_run:
        print("[classify] --dry-run: skipping claude call, marking all 'unknown'", file=sys.stderr)
        verdicts = [{"id": p["arxiv_id"], "verdict": "unknown", "reason": "dry-run"} for p in papers]
    else:
        interests = load_interests(interests_path)
        prompt = build_prompt(interests, papers)
        print(f"[classify] calling claude -p ({len(prompt):,} chars prompt)", file=sys.stderr)
        try:
            raw = call_claude(prompt)
            verdicts = parse_classifications(raw)
            print(f"[classify] received {len(verdicts)} classifications", file=sys.stderr)
        except Exception as e:
            print(f"[classify] ERROR: {e}; passing all papers through unfiltered", file=sys.stderr)
            verdicts = [{"id": p["arxiv_id"], "verdict": "error", "reason": str(e)[:200]} for p in papers]

    # Merge classifications back into paper records
    verdict_by_id = {v.get("id"): v for v in verdicts if isinstance(v, dict)}
    annotated = []
    for p in papers:
        v = verdict_by_id.get(p["arxiv_id"]) or {"verdict": "unknown", "reason": "no classification returned"}
        verdict = v.get("verdict", "unknown")
        if verdict not in VALID_VERDICTS and verdict not in ("unknown", "error"):
            verdict = "unknown"
        annotated.append({**p, "verdict": verdict, "verdict_reason": v.get("reason", "")})

    # Save full record (including skips) to data/ for review
    full_path = data_dir() / "last_classification.json"
    full_path.write_text(json.dumps(annotated, indent=2, ensure_ascii=False))

    # Build output: drop "skip" papers; emit "relevant" + optionally "maybe"
    keep_verdicts = {"relevant", "unknown", "error"}
    if args.relevant_only:
        pass
    elif args.include_maybe:
        keep_verdicts.add("maybe")
    survivors = [p for p in annotated if p["verdict"] in keep_verdicts]

    # Stable-sort in reverse priority order: final order is verdict ascending,
    # then watched-count descending, then date descending.
    rank = {"relevant": 0, "maybe": 1, "unknown": 2, "error": 3}
    survivors.sort(key=lambda x: x["published"], reverse=True)
    survivors.sort(key=lambda x: -len(x.get("watched_authors", [])))
    survivors.sort(key=lambda x: rank.get(x["verdict"], 9))

    by_verdict: dict[str, int] = {}
    for p in annotated:
        by_verdict[p["verdict"]] = by_verdict.get(p["verdict"], 0) + 1
    print(f"[classify] verdicts: {by_verdict}; emitting {len(survivors)} papers", file=sys.stderr)
    print(f"[classify] full record at {full_path}", file=sys.stderr)

    print(json.dumps(survivors, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
