#!/usr/bin/env bash
# End-to-end smoke test. Validates each stage in isolation without sending
# email or mutating state. Safe to run repeatedly.
#
# Usage:
#   ./scripts/test.sh                 # full pipeline (skips claude/SMTP if unavailable)
#   ./scripts/test.sh --skip-claude   # skip both claude-dependent stages
set -uo pipefail

# Resolve repo root from this script's location.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
export REPO_ROOT
export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

RESEARCHERS_DEFAULT="$REPO_ROOT/data/researchers.json"
RESEARCHERS_LEGACY="$REPO_ROOT/researchers.json"
if [ -f "$RESEARCHERS_DEFAULT" ]; then
  RESEARCHERS="$RESEARCHERS_DEFAULT"
elif [ -f "$RESEARCHERS_LEGACY" ]; then
  RESEARCHERS="$RESEARCHERS_LEGACY"
else
  RESEARCHERS="$RESEARCHERS_DEFAULT"
fi

pass() { printf '  \033[32mPASS\033[0m  %s\n' "$1"; }
fail() { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; FAILED=1; }
skip() { printf '  \033[33mSKIP\033[0m  %s\n' "$1"; }
hdr()  { printf '\n\033[1m=== %s ===\033[0m\n' "$1"; }

FAILED=0
SKIP_CLAUDE=0
[ "${1:-}" = "--skip-claude" ] && SKIP_CLAUDE=1

TMP_DIR="$REPO_ROOT/data/.test"
mkdir -p "$TMP_DIR"

# ── 1. Prerequisites ──────────────────────────────────────────────────────
hdr "1. Prerequisites"

command -v python3 >/dev/null && pass "python3 available" || fail "python3 missing"
[ -f "$RESEARCHERS" ] && pass "researchers.json found at $RESEARCHERS" \
                     || { fail "researchers.json missing — run python -m rl_paper_tracker.fetch_researchers"; exit 1; }

python3 - <<PY || fail "researchers.json shape invalid"
import json, sys
d = json.load(open("$RESEARCHERS"))
assert "researchers" in d and "topics" in d, "missing keys"
r = d["researchers"][0]
for k in ("openalex_id", "name", "in_area_citations"):
    assert k in r, f"researcher record missing {k}"
print(f"  → watchlist size: {len(d['researchers'])}, topics: {d['topics']}")
PY
[ $? -eq 0 ] && pass "researchers.json shape OK"

[ -f "$REPO_ROOT/config/interests.txt" ] && pass "interests.txt present" \
                                          || fail "config/interests.txt missing"

# ── 2. fetch_papers ───────────────────────────────────────────────────────
hdr "2. fetch_papers (arXiv cs.RO query + watchlist rank)"

TMP_JSON="$TMP_DIR/test-fetch.json"
TMP_LOG="$TMP_DIR/test-fetch.log"

if python3 -m rl_paper_tracker.fetch_papers --no-state --lookback 7 \
     --researchers "$RESEARCHERS" > "$TMP_JSON" 2> "$TMP_LOG"; then
    pass "fetch_papers exited 0"
else
    fail "fetch_papers exited nonzero"
    cat "$TMP_LOG"
    exit 1
fi
grep -E '^\[fetch\]' "$TMP_LOG" | sed 's/^/  /'

python3 - "$TMP_JSON" <<'PY' || fail "fetch_papers output shape invalid"
import json, sys
papers = json.load(open(sys.argv[1]))
assert isinstance(papers, list)
required = {"id", "arxiv_id", "title", "abstract", "authors", "published",
            "url", "categories", "primary_category", "matched_author",
            "watched_authors"}
for p in papers:
    missing = required - p.keys()
    assert not missing, f"paper missing fields: {missing}"
    assert isinstance(p["authors"], list)
    assert isinstance(p["watched_authors"], list)
    assert isinstance(p["categories"], list)
print(f"  → {len(papers)} papers, all with required fields")
if papers:
    p = papers[0]
    print(f"  → sample: {p['published']}  [{p['matched_author']}]  {p['title'][:60]}")
PY
[ $? -eq 0 ] && pass "fetch_papers JSON shape OK"

# ── 3. classify ───────────────────────────────────────────────────────────
hdr "3. classify (Claude relevance classifier)"

CLASSIFIED_JSON="$TMP_DIR/test-classified.json"
CLASSIFY_LOG="$TMP_DIR/test-classify.log"

if cat "$TMP_JSON" | python3 -m rl_paper_tracker.classify --dry-run \
       > "$CLASSIFIED_JSON" 2> "$CLASSIFY_LOG"; then
    pass "classify --dry-run exited 0"
else
    fail "classify --dry-run exited nonzero"
    cat "$CLASSIFY_LOG"
fi
grep -E '^\[classify\]' "$CLASSIFY_LOG" | sed 's/^/  /'

python3 - "$CLASSIFIED_JSON" <<'PY' || fail "classify output shape invalid"
import json, sys
papers = json.load(open(sys.argv[1]))
assert isinstance(papers, list)
for p in papers:
    assert "verdict" in p and "verdict_reason" in p
print(f"  → {len(papers)} survivors with verdict/verdict_reason")
PY
[ $? -eq 0 ] && pass "classify JSON shape OK"

if [ "$SKIP_CLAUDE" -eq 1 ]; then
    skip "real claude call (--skip-claude was passed)"
elif ! command -v claude >/dev/null; then
    skip "real claude call (claude CLI not on PATH)"
else
    SUBSET="$TMP_DIR/test-subset.json"
    python3 -c "import json; ps=json.load(open('$TMP_JSON')); json.dump(ps[:3], open('$SUBSET','w'))"
    REAL_LOG="$TMP_DIR/test-classify-real.log"
    REAL_OUT="$TMP_DIR/test-classified-real.json"
    if cat "$SUBSET" | python3 -m rl_paper_tracker.classify > "$REAL_OUT" 2> "$REAL_LOG"; then
        pass "real classify exited 0"
        grep -E '^\[classify\]' "$REAL_LOG" | sed 's/^/  /'
        python3 -c "
import json
ps = json.load(open('$REAL_OUT'))
print('  verdicts:', {p['verdict']: p['title'][:60] for p in ps})
"
    else
        fail "real classify exited nonzero (check $REAL_LOG)"
    fi
fi

# ── 4. summarize ──────────────────────────────────────────────────────────
hdr "4. summarize (Claude digest)"

if [ "$SKIP_CLAUDE" -eq 1 ]; then
    skip "--skip-claude was passed"
elif ! command -v claude >/dev/null; then
    skip "claude CLI not on PATH"
else
    PAPER_COUNT="$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$CLASSIFIED_JSON")"
    if [ "$PAPER_COUNT" -eq 0 ]; then
        SYNTH='[{"id":"test.0001","arxiv_id":"test.0001",'
        SYNTH+='"title":"Test Paper for Pipeline Smoke","abstract":"Synthetic abstract.",'
        SYNTH+='"authors":["Test Author"],"published":"2026-01-01","url":"https://example.invalid",'
        SYNTH+='"pdf":null,"categories":["cs.RO"],"primary_category":"cs.RO",'
        SYNTH+='"matched_author":"","watched_authors":[],'
        SYNTH+='"verdict":"relevant","verdict_reason":"synthetic"}]'
        DIGEST="$(printf '%s' "$SYNTH" | bash "$REPO_ROOT/scripts/summarize.sh" 2>&1)"
    else
        DIGEST="$(cat "$CLASSIFIED_JSON" | bash "$REPO_ROOT/scripts/summarize.sh" 2>&1)"
    fi
    if [ -n "$DIGEST" ] && [ "$DIGEST" != "__NO_PAPERS__" ]; then
        LINES="$(printf '%s' "$DIGEST" | wc -l)"
        pass "summarize produced a digest ($LINES lines)"
        printf '  ── digest preview ──\n'
        printf '%s\n' "$DIGEST" | head -15 | sed 's/^/  │ /'
        printf '  ── end preview ──\n'
    else
        fail "summarize produced no digest"
    fi
fi

# ── 5. send (env validation, no actual send) ──────────────────────────────
hdr "5. send (SMTP env validation, no send)"

OUT="$(printf '__NO_PAPERS__' | python3 -m rl_paper_tracker.send 2>&1)"
RC=$?
if [ $RC -eq 0 ] && printf '%s' "$OUT" | grep -q "No new papers"; then
    pass "send honors __NO_PAPERS__ short-circuit"
elif [ $RC -eq 2 ]; then
    skip "SMTP env not configured (would fail in production: $OUT)"
else
    fail "send unexpected exit code $RC: $OUT"
fi

REQUIRED=(PAPER_TRACKER_TO PAPER_TRACKER_FROM PAPER_TRACKER_SMTP_HOST
          PAPER_TRACKER_SMTP_PORT PAPER_TRACKER_SMTP_USER PAPER_TRACKER_SMTP_PASS)
MISSING=()
for v in "${REQUIRED[@]}"; do [ -z "${!v:-}" ] && MISSING+=("$v"); done
if [ ${#MISSING[@]} -eq 0 ]; then
    pass "all SMTP env vars set"
else
    skip "SMTP env vars not set: ${MISSING[*]}"
fi

# ── Summary ───────────────────────────────────────────────────────────────
hdr "Result"
if [ $FAILED -eq 0 ]; then
    printf '  \033[32mAll critical checks passed.\033[0m\n'
    exit 0
else
    printf '  \033[31mOne or more checks failed.\033[0m\n'
    exit 1
fi
