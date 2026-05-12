# rl-paper-tracker

Daily arXiv paper digest delivered to your inbox. A cron job pulls every new
submission in your chosen arXiv category (default `cs.RO`), asks Claude which
ones are relevant to your stated research interests, summarises the survivors,
and emails the result.

Designed for daily research workflow on a remote box; runs unattended once
configured. No API key needed — `claude` is invoked as a subprocess, using your
Claude Pro/Max session.

```
arXiv cs.RO  ──▶  fetch_papers  ──▶  classify  ──▶  summarize  ──▶  send
                  (~250/week)        Claude          Claude          SMTP
                  ranked by                       (drops "skip")    (Gmail)
                  watchlist
```

The watchlist defaults to the top-1000 robot-learning researchers by in-area
citations (built from OpenAlex topics `T10653` + `T10462`), but you can point
it at any OpenAlex topic. It is used to **rank** the digest — papers from
well-cited authors bubble to the top, but nothing is dropped because of
missing-author matches.

Zero runtime dependencies: stdlib only.


## Quick start

```bash
# 0. Get the repo and (optionally) install as a package
git clone https://github.com/<you>/rl-researcher-fetcher.git
cd rl-researcher-fetcher
pip install -e .          # optional — also works via PYTHONPATH=src

# 1. Build the watchlist (one-time, ~2 min)
python -m rl_paper_tracker.fetch_researchers --top 1000 --sample 10000 \
    -o data/researchers.json

# 2. Configure your interests (the example file is committed; your copy isn't)
cp config/interests.example.txt config/interests.txt
$EDITOR config/interests.txt

# 3. Configure SMTP (Gmail app password — see docs/deploy.md)
cp scripts/sample.env ~/.paper-tracker.env && $EDITOR ~/.paper-tracker.env
chmod 600 ~/.paper-tracker.env

# 4. Verify
./scripts/test.sh

# 5. Manual end-to-end run (first run = backlog email, ~70 papers)
./scripts/run.sh
```

Full remote-server deployment instructions: **[docs/deploy.md](docs/deploy.md)**.


## Layout

```
.
├── README.md                       you are here
├── LICENSE                         MIT
├── pyproject.toml                  package metadata, console scripts
├── config/
│   ├── interests.example.txt       template for the relevance profile
│   └── interests.txt               your edited copy (gitignored)
├── src/rl_paper_tracker/           the Python package
│   ├── fetch_researchers.py        OpenAlex → watchlist (occasional)
│   ├── fetch_papers.py             arXiv → recent papers (daily)
│   ├── classify.py                 Claude relevance filter (daily)
│   └── send.py                     SMTP digest sender (daily)
├── scripts/
│   ├── run.sh                      cron entrypoint: fetch → classify → summarize → send
│   ├── summarize.sh                Claude-based digest writer
│   ├── test.sh                     stage-by-stage smoke test
│   └── sample.env                  SMTP env template (copy to ~/.paper-tracker.env)
├── docs/
│   ├── deploy.md                   remote-server deployment guide
│   └── paper-tracker.md            internals and tuning notes
└── data/                           gitignored: state, run outputs, logs
    ├── researchers.json            built by fetch_researchers
    ├── state/seen.json             arXiv IDs already emailed
    └── logs/run-*.log              per-run output
```


## Components

### Watchlist builder — `fetch_researchers`

Queries OpenAlex for top-cited authors in the topics
`T10653 Robot Manipulation and Learning` and `T10462 Reinforcement Learning in
Robotics`, ranks by sum of in-topic citations, writes a JSON file.

```bash
python -m rl_paper_tracker.fetch_researchers --top 1000 --sample 10000 \
    --since 2015 -o data/researchers.json
```

Re-run every few months — the list changes slowly.

### Paper fetcher — `fetch_papers`

Pulls all arXiv submissions in your chosen category from the last N days
(default `cs.RO`, last 7 days), enriches each with the watchlist match,
dedupes against `data/state/seen.json`. Emits JSON to stdout.

Change the category with `--category` or by setting `ARXIV_CATEGORY` in
`~/.paper-tracker.env` (e.g. `cs.LG`, `cs.CV`, `stat.ML`).

Why arXiv directly and not OpenAlex? Empirically, OpenAlex lags arXiv by 5–7
days for preprints. For a daily digest that lag is disqualifying.

### Classifier — `classify`

Takes the fetched JSON on stdin, sends one batched `claude -p` call with the
papers and `config/interests.txt`, asks Claude to tag each paper
`relevant` / `maybe` / `skip`. Drops skips. Sorts the rest:
relevant → maybe, then by watched-author count, then by date desc.

Fail-open: if Claude errors or returns garbage, all papers pass through with
`verdict="error"`. Better to over-send than to silently drop.

### Summariser — `scripts/summarize.sh`

Takes the survivors on stdin, calls `claude -p` once with a digest-writing
prompt informed by `interests.txt`. Returns plain-text digest entries.

### Sender — `send`

Reads digest on stdin, sends via SMTP. Credentials live in
`~/.paper-tracker.env` (chmod 600). Honors a `__NO_PAPERS__` sentinel so
zero-paper days don't email an empty body.


## Configuration

| File | Purpose |
|---|---|
| `config/interests.example.txt` | Committed template. Copy to `interests.txt` and edit. |
| `config/interests.txt` | Plain-text description of your research focus + "out of scope" list. Both classifier and summariser read this. Gitignored — your personal copy. |
| `~/.paper-tracker.env` | SMTP credentials + optional `ARXIV_CATEGORY` override. Outside the repo on purpose. |
| `data/researchers.json` | Watchlist. Regenerate with `fetch_researchers`. |
| `data/state/seen.json` | arXiv IDs already emailed (dedup across runs). Delete to force a replay of the last 7 days. |


## Development

The package is intentionally dependency-free — everything uses the Python
stdlib. If you want a console-script install:

```bash
pip install -e .
# now available: rl-fetch-researchers, rl-fetch-papers, rl-classify, rl-send
```

Without installing, set `PYTHONPATH=src` and invoke as a module:

```bash
PYTHONPATH=src python -m rl_paper_tracker.fetch_papers --lookback 1 --no-state
```

`scripts/run.sh` and `scripts/test.sh` set `PYTHONPATH` automatically.


## Deployment

See [docs/deploy.md](docs/deploy.md) for the full remote-server install
walkthrough: Claude Code auth, OpenAlex topic selection, Gmail app password
setup, cron entry, PATH gotchas, troubleshooting table.


## License

MIT.
