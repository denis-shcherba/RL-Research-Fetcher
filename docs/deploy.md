# Deploying rl-paper-tracker on a remote server

Sets up a daily cron job that fetches new arXiv papers, classifies them with
Claude against your interests, summarises the survivors, and emails the digest.

Setup time: ~15 minutes. After that it runs untouched.

The instructions below assume Linux (Debian/Ubuntu style). Adjust paths for
macOS or BSD as needed.

## 0. Prerequisites on the server

```bash
# Python 3.10+
python3 --version

# git, cron
which git crontab

# Claude Code CLI — sign in once, the session token persists
curl -fsSL https://claude.ai/install.sh | bash    # or your preferred install method
which claude && claude --version
claude            # one interactive run to authenticate; ^C out of the prompt
echo "say only the word ok" | claude -p --output-format text   # should print "ok"
```

After `claude` is authenticated, headless mode (`claude -p`) reuses the same
session token. You do not need an `ANTHROPIC_API_KEY` env var anywhere — your
Claude Pro/Max subscription covers the daily calls (very modest load: two
batched calls/day).

## 1. Clone the repo

```bash
cd ~
git clone https://github.com/<your-fork>/rl-researcher-fetcher.git
# or rsync from your laptop:
#   rsync -av --exclude data --exclude .git \
#       ~/path/to/rl-researcher-fetcher/ remote:~/rl-researcher-fetcher/
cd ~/rl-researcher-fetcher
chmod +x scripts/*.sh
```

Optional but recommended — install the package so console scripts work and
imports don't need `PYTHONPATH=src`:

```bash
pip install --user -e .
```

If you skip the install, `scripts/run.sh` and `scripts/test.sh` set
`PYTHONPATH` automatically — everything still works.

## 2. Build the watchlist (one-time, ~2 min)

```bash
python3 -m rl_paper_tracker.fetch_researchers \
    --top 1000 --sample 10000 -o data/researchers.json
```

This queries OpenAlex for the top-1000 robot-learning researchers by in-area
citations (topics T10653 + T10462). Regenerate every few months; it changes
slowly.

To track a different field, pass your own OpenAlex topic IDs:

```bash
python3 -m rl_paper_tracker.fetch_researchers \
    --topics T10883,T11122 --top 1000 --sample 10000 -o data/researchers.json
```

Find topic IDs at <https://api.openalex.org/topics?search=YOUR_AREA>.

## 3. Configure your interests

Copy the example to a personal file (the personal file is gitignored, so
your edits don't accidentally end up in commits):

```bash
cp config/interests.example.txt config/interests.txt
$EDITOR config/interests.txt
```

Edit the "Primary work", "Adjacent areas", and "Out of scope" sections to
match your actual research focus. This file is the single source of truth
for what counts as `relevant` / `maybe` / `skip` — both the classifier and
the digest writer read it.

Rule of thumb: if you find unwanted papers slipping through, add a
one-liner to "Out of scope". If wanted papers are missed, broaden the
"Primary work" / "Adjacent areas" lines.

## 4. SMTP credentials (Gmail example)

You need a **Gmail App Password** (not your regular password). Requires 2FA
to be enabled on your Google account.

1. Enable 2-Step Verification: <https://myaccount.google.com/security>
2. Generate an app password: <https://myaccount.google.com/apppasswords>
   — name it `paper-tracker`, copy the 16-character string shown.
3. Use the template at `scripts/sample.env`:

```bash
cp scripts/sample.env ~/.paper-tracker.env
$EDITOR ~/.paper-tracker.env         # fill in your address + paste app password
chmod 600 ~/.paper-tracker.env
```

**Important**: single-quote the password value if it contains spaces.
Gmail formats App Passwords as `xxxx xxxx xxxx xxxx`. Without quotes, bash
treats words after the first space as commands when sourcing the file. The
sample template already has the right quoting.

Other SMTP providers (Fastmail, Migadu, ProtonMail Bridge, your own
Postfix) work the same way — change `PAPER_TRACKER_SMTP_HOST` /
`PAPER_TRACKER_SMTP_PORT` accordingly.

## 5. Verify the pipeline

```bash
./scripts/test.sh
```

You should see five sections, each PASSing or SKIPping cleanly:

1. Prerequisites
2. `fetch_papers` (live arXiv query — should return ~250 papers from 7d)
3. `classify` (one --dry-run pass + one real claude call on 3 papers)
4. `summarize` (real claude call producing digest)
5. `send` (env validation, no actual send)

The real claude call in step 3 costs ~3 classifications' worth of session
time. If `claude` is on PATH but `claude -p` hangs, re-run `claude`
interactively to refresh the session token.

## 6. First real run (manual, no cron)

```bash
./scripts/run.sh
tail -50 data/logs/run-*.log | tail
```

This will:

1. Fetch 7 days of cs.RO papers (~250 the first time — backlog).
2. Classify them with Claude (drops ~70% as skip).
3. Summarise the survivors with Claude.
4. Email the digest to your inbox.
5. Write `data/state/seen.json` so the next run only shows new papers.

**Expect a big first email** — it's the backlog. From the second run
onwards, daily emails are ~10–15 papers.

If anything fails, the log in `data/logs/` has full output. Common
failures: cron PATH not including `claude` (see below), or App Password
mistyped.

## 7. Cron entry

Once the manual run works, add to crontab:

```bash
crontab -e
```

```cron
# arXiv digest, weekdays at 08:00 local time
0 8 * * 1-5 /home/YOUR_USER/rl-researcher-fetcher/scripts/run.sh >/dev/null 2>&1
```

**Don't omit the redirect** — cron mails any unhandled stdout to your local
mail spool, which can fill up. The script writes its own logs to
`data/logs/` instead.

If you want weekend digests too, use `0 8 * * *`. arXiv barely posts on
weekends, so weekend emails are usually 0–3 papers.

## 8. Cron PATH gotcha

cron starts with a minimal PATH (`/usr/bin:/bin` typically). `scripts/run.sh`
extends PATH to common install locations:

```bash
PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
```

If `which claude` from a normal shell returns something else (e.g.
`~/.bun/bin/claude` or a node-managed install), edit the `PATH=` line in
`scripts/run.sh` to add that directory. Same applies to `python3` if it's
not on `/usr/bin`.

Test the cron-equivalent environment without committing to a cron entry:

```bash
env -i HOME="$HOME" PATH=/usr/bin:/bin bash -c '~/rl-researcher-fetcher/scripts/run.sh'
```

If that works, real cron will work.

## 9. What runs each day

```
fetch_papers   → arXiv cs.RO last 7d (~250 papers; data/state/seen.json
                 filters out already-emailed)
classify       → one Claude call, all-papers-batched, returns
                 relevant/maybe/skip per paper
summarize.sh   → one Claude call over survivors only, returns per-paper
                 digest
send           → SMTP email
```

Typical post-warmup day: 35 fetched, ~10 survivors, ~30s end-to-end.

State files:

- `data/state/seen.json` — arXiv IDs already emailed (cross-run dedup).
- `data/logs/run-*.log` — per-run output for debugging.
- `data/last_classification.json` — full classifier output (including
  skipped papers) for review.

## 10. Day-to-day tuning

- **Too much noise**: tighten `config/interests.txt`'s "Out of scope" list,
  then `./scripts/run.sh` manually to see the effect.
- **Missing something**: check `data/last_classification.json` for the
  classifier's reason — if it marked something `skip` you'd want, the
  classifier needs a hint in `interests.txt`.
- **Want a digest right now**: `./scripts/run.sh` works any time;
  cron and manual runs share `seen.json` so you won't get duplicates.
- **Force re-summarise**: delete or edit `data/state/seen.json` (the
  lookback is 7d so you can only force-replay the last week).
- **Track a different arXiv category**: set `ARXIV_CATEGORY=cs.LG` (or
  whatever) in `~/.paper-tracker.env`. `fetch_papers` reads this env var.

## 11. Refreshing the watchlist

`data/researchers.json` is the top-1000 authors in your chosen OpenAlex
topics. Regenerate every ~3 months:

```bash
python3 -m rl_paper_tracker.fetch_researchers \
    --top 1000 --sample 10000 -o data/researchers.json
```

Takes ~2 minutes. `fetch_papers` picks up the updated file on its next
run automatically.

## 12. Updating the code

```bash
cd ~/rl-researcher-fetcher
git pull
# cron will use the new version on its next firing.
```

## 13. Disabling / pausing

Either:

- Comment out the crontab line, or
- `touch ~/rl-researcher-fetcher/data/PAUSED` and add a check to the top
  of `scripts/run.sh` (not built in — DIY kill switch).

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `ModuleNotFoundError: No module named 'rl_paper_tracker'` | Package not installed and PYTHONPATH not set | Either `pip install --user -e .` or run via `scripts/run.sh` which sets PYTHONPATH |
| `claude: command not found` in cron log | PATH missing claude's dir | Edit `PATH=` in `scripts/run.sh` |
| `(535, ...Username and Password not accepted)` | App password mistyped or revoked | Regenerate at the apppasswords URL |
| `bviz: command not found` when sourcing env | Unquoted value with spaces | Wrap value in single quotes |
| Empty `seen.json` and email floods every day | `--no-state` accidentally in run.sh | Remove the flag |
| cron mails you the script's output | Missing `>/dev/null 2>&1` in crontab | Add the redirect |
| `[fetch] 0 cs.RO papers` | arXiv down or rate-limited | Wait, retry — script has built-in retries |
| Email arrives but is empty | Classifier marked all papers `skip` | Loosen `interests.txt` |
| `HTTP Error 429` from arXiv | Hammered the API too hard | Wait a few minutes; daily cron load is well below limits |
| Wrong arXiv category (e.g. you want cs.LG) | `ARXIV_CATEGORY` not set | Add `ARXIV_CATEGORY=cs.LG` to `~/.paper-tracker.env` |
