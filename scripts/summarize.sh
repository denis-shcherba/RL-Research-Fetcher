#!/usr/bin/env bash
# Reads JSON array of papers on stdin, asks Claude Code to write a digest,
# emits the digest text on stdout. Exits 0 even if no papers (writes a stub).
set -euo pipefail

PAPERS_JSON="$(cat)"

# If empty array, short-circuit
if [ "$(printf '%s' "$PAPERS_JSON" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))')" = "0" ]; then
  echo "__NO_PAPERS__"
  exit 0
fi

# Resolve repo root from this script's location: scripts/summarize.sh → ..
REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
INTERESTS_FILE="${INTERESTS_FILE:-$REPO_ROOT/config/interests.txt}"
if [ ! -f "$INTERESTS_FILE" ]; then
  echo "interests.txt not found at $INTERESTS_FILE" >&2
  EXAMPLE_FILE="$REPO_ROOT/config/interests.example.txt"
  [ -f "$EXAMPLE_FILE" ] && echo "  cp $EXAMPLE_FILE $INTERESTS_FILE    # then edit it" >&2
  exit 1
fi
INTERESTS="$(cat "$INTERESTS_FILE")"

PROMPT="You are summarizing arXiv robotics papers that have already been
pre-filtered for relevance to this researcher:

$INTERESTS

You will receive a JSON array of papers on stdin. Each has been classified
(field 'verdict' ∈ {relevant, maybe, unknown, error}, with 'verdict_reason').
'skip' papers have already been dropped upstream. Trust the verdict — don't
re-classify; use it to set the ordering and emphasis.

For each paper produce a compact entry in this plain-text format:

  ### <title>     [<verdict>]
  <comma-separated authors>  ·  <arxiv id>  ·  <url>
  Watched authors: <comma-separated, or 'none'>

  TL;DR: <one tight sentence — the actual contribution, not marketing>
  Why it matters: <1-2 sentences; use the classifier's 'verdict_reason' as a
    starting point, but expand using the abstract>
  Method note: <one sentence on the technical approach if non-obvious from title>

  ---

Rules:
- Be terse. No filler, no \"this paper presents\". Start sentences with the
  verb or noun that matters.
- If the abstract is vague or marketing-heavy, say so.
- Do not hallucinate results that aren't in the abstract.
- Preserve the input ordering (already sorted: relevant first, then maybe).
- Output ONLY the formatted entries. No preamble, no summary at the end."

# Feed both the prompt and the JSON via stdin to claude -p. The -p flag puts
# Claude Code in non-interactive print mode.
printf '%s\n\n=== PAPERS JSON ===\n%s\n' "$PROMPT" "$PAPERS_JSON" \
  | claude -p --output-format text
