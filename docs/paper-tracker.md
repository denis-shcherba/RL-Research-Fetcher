# paper-tracker internals

This doc covers the *why* of each pipeline stage. For the deployment
walkthrough, see [deploy.md](deploy.md). For a quick overview, see
the top-level [README](../README.md).

## Pipeline

```
fetch_papers   ──▶  classify   ──▶  summarize   ──▶  send
arXiv cs.RO         Claude          Claude            SMTP
(real-time)         (relevance)     (digest body)
```

Each stage produces JSON on stdout and reads JSON on stdin, so they can be
piped and inspected independently:

```bash
python -m rl_paper_tracker.fetch_papers --lookback 7 --no-state \
  | tee data/_fetch.json \
  | python -m rl_paper_tracker.classify \
  | tee data/_classified.json \
  | bash scripts/summarize.sh \
  | tee data/_digest.txt
```

## Design decisions worth knowing

### Why arXiv directly, not OpenAlex

OpenAlex is the right source for the *watchlist* (it has stable author IDs
and topic classification), but it lags arXiv by 5–7 days for fresh
preprints. For a daily digest that lag is disqualifying — we'd be reporting
last week's news. So `fetch_papers` hits arXiv directly via its Atom API.

### Why `cat:cs.RO` and not a keyword filter

The arXiv category system is the cleanest pre-filter we have. Papers
cross-listed into cs.RO from cs.LG / cs.CV / cs.AI come through too.
Empirically: 244 papers/week vs ~1850/week for the unfiltered cs.RO ∪ cs.LG
firehose, and the noise drop is dramatic.

### Why the watchlist is rank-only, not a filter

Author-name matching is brittle: "Yi Wu", "Rui Wang", "Jing Zhang" exist
many times over in the arXiv corpus. Using watchlist matches as a *gate*
would either silently drop relevant papers (when the author isn't in our
top-1000) or surface unrelated papers (homonyms). As a *ranking* signal it
just nudges interesting work up, with no risk of false negatives.

### Why classify in one batched call

244 papers × one prompt each would be 244 round-trips to `claude -p` and
cost ~10x the wall-clock. One batched call (prompt = research profile +
JSON of all papers) gives Claude shared context for consistency, and
finishes in 30–60s.

The classifier prompt asks for `relevant`/`maybe`/`skip` plus a
one-sentence reason. We drop skips, sort the rest by (verdict, watched
count, date), and pass to summarise.

### Why summarise is a separate Claude call

Two reasons:

1. Different role: classifier is judging, summariser is writing. Splitting
   them avoids the prompt instruction drift you get when one prompt has
   too many concerns.
2. The summariser only processes survivors (~30% of fetched), so the
   single-call output stays short and high-quality.

### Why fail-open in classify

If Claude errors or returns malformed JSON, classify marks every paper
`verdict="error"` and passes them all through unfiltered. Better to send
an over-stuffed digest you can scroll past than to miss a week of papers
because of an upstream hiccup.

## File map

| File | Role |
|---|---|
| `src/rl_paper_tracker/fetch_researchers.py` | OpenAlex → ranked author JSON (occasional run) |
| `src/rl_paper_tracker/fetch_papers.py` | arXiv cs.RO → JSON of recent papers (daily) |
| `src/rl_paper_tracker/classify.py` | Claude relevance classifier (daily) |
| `src/rl_paper_tracker/send.py` | SMTP sender (daily) |
| `scripts/summarize.sh` | Claude digest-writer (daily) |
| `scripts/run.sh` | Cron entrypoint, wires the four stages |
| `scripts/test.sh` | Stage-by-stage smoke test |
| `config/interests.txt` | Single source of truth for relevance criteria |
| `data/researchers.json` | Watchlist, built by fetch_researchers |
| `data/state/seen.json` | Cross-run dedup of emailed arXiv IDs |
| `data/last_classification.json` | Full classifier output for debugging |
| `data/logs/run-*.log` | Per-run output |

## Tuning levers

| Lever | Effect |
|---|---|
| `config/interests.txt` "Out of scope" list | Tighter `skip` decisions |
| `fetch_papers --lookback N` | How many days back to look for unseen papers |
| `fetch_papers --top N` | Watchlist depth for ranking (more = more cross-author matches) |
| `classify --relevant-only` | Email only `relevant`, skip `maybe` |
| Cron frequency | Daily is right; nothing changes hourly |

## Cost

Two Claude calls per day, on your Claude Max subscription:

- Classifier: ~60k input tokens, ~5k output → fits easily inside Max's window.
- Summariser: ~10k input, ~5k output.

Total session time per run: under a minute. Well under the daily Max limits
unless you're running many other heavy Claude Code sessions in parallel.
