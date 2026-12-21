# Auto Job Application

A personal, local job search pipeline. It pulls open roles from company job boards, uses Claude to judge how well each one fits you, and writes a tailored resume and cover letter for the good ones. You review everything in a small dashboard and submit the application yourself.

```
collect ──▶ filter ──▶ score (Opus) ──▶ tailor (Sonnet) ──▶ render PDFs ──▶ review in dashboard
```

1. **Collect.** Every company in `data/companies.yaml` publishes its open roles through a free public API on Greenhouse, Lever or Ashby. About 125 companies are included: security vendors, fintech, crypto, trading firms, big tech with NYC offices, and startups.
2. **Filter.** Cheap keyword filters for title, location (NY/NJ or US remote) and excluded companies run before any model call, so you only pay to score plausible jobs.
3. **Score.** Claude Opus reads each posting against your profile. It returns a 0 to 100 fit score, the better resume track (cybersecurity or software engineering), strengths, gaps, dealbreakers, and a requirements brief. A score of 80 or more counts as a good fit.
4. **Tailor.** Claude Sonnet gets that brief, not the raw posting, plus your facts bank. It selects, reorders and rewords your real bullets and writes a cover letter. A checker then compares the draft against your facts. Invented numbers or unknown roles are flagged as warnings. Added keywords and skills are allowed, but they're flagged so you can confirm you can speak to them.
5. **Render.** The resume and cover letter are rendered to PDF with headless Chromium, using a template modeled on your current resume (Carlito, a Calibri-compatible font, is bundled).
6. **Review.** The dashboard lists jobs by score. For each one you can read the fit analysis, preview and edit the documents, open the application, and track its status.

## Layout

```
backend/    Python 3.12 + uv. FastAPI, Anthropic SDK, SQLite, Playwright
  src/jobapp/
    sources.py     Greenhouse / Lever / Ashby collectors
    filters.py     keyword prefilters
    scoring.py     Opus fit assessment (structured output)
    tailoring.py   Sonnet resume + cover letter, plus the facts checker
    render.py      HTML templates -> PDF
    pipeline.py    collect -> score -> tailor
    api.py         HTTP API for the dashboard
    cli.py         `uv run jobapp ...`
frontend/   React + TypeScript + Vite dashboard
data/
  companies.yaml         job boards to check (committed)
  profile.example.yaml   profile format (committed)
  profile.yaml           YOUR facts bank (gitignored)
  jobapp.db, output/     database and generated PDFs (gitignored)
```

## Setup

You need [uv](https://docs.astral.sh/uv/) and Node 20 or later.

```bash
make setup          # installs everything, creates .env and data/profile.yaml if missing
```

Then:

1. Put your Anthropic API key in `.env` (`ANTHROPIC_API_KEY=...`).
2. Fill in `data/profile.yaml`. Every resume bullet you've written goes in with an id. The tailoring model can only work from what's in there, so add a bullet before you expect it on a resume.

## Daily use

```bash
make build && make api      # dashboard + API at http://localhost:8000
# or, while changing the dashboard:
make dev                    # API on :8000, live-reloading dashboard on :5173
```

Click **Run full pipeline** in the dashboard, or use the CLI:

```bash
cd backend
uv run jobapp collect            # fetch + filter (free)
uv run jobapp score --limit 20   # score 20 new jobs with Opus
uv run jobapp tailor             # tailor everything scoring 80 or higher
uv run jobapp top                # print the best matches
uv run jobapp check-companies    # verify every job board still resolves
```

## Cost

Collecting is free. Model costs scale with how many jobs you score.

| Step | Model | Rough cost |
|---|---|---|
| Score one job | Opus 5.5 ($4 / $20 per million input / output tokens) | about 3 to 5 cents |
| Tailor one job | Sonnet 5.5 ($2 / $10 per million) | about 3 to 5 cents |

The first run finds about 1,100 matching postings, so scoring all of them would cost roughly $35 to $55. Use `--limit`, or `JOBAPP_MAX_SCORE_PER_RUN` (150 by default), to spread that out. After that, daily runs only score new postings. Your profile is prompt-cached between calls, so repeated calls cost less. The dashboard shows token usage for each run.

To cut costs, tighten `title_include` / `title_exclude` in your profile, or set `JOBAPP_SCORING_MODEL=claude-sonnet-5-5`.

## Adding companies

Open the company's careers page and look at where the "Apply" links go:

| Link | Add to `data/companies.yaml` |
|---|---|
| `job-boards.greenhouse.io/<slug>` | `{name: X, ats: greenhouse, slug: <slug>, category: ...}` |
| `jobs.lever.co/<slug>` | `{name: X, ats: lever, slug: <slug>, ...}` |
| `jobs.ashbyhq.com/<slug>` | `{name: X, ats: ashby, slug: <slug>, ...}` |

Run `uv run jobapp check-companies` to confirm. Companies on Workday, iCIMS or their own sites aren't supported yet.

## Privacy

The repository is public, so personal data stays local. `.env`, `data/profile.yaml`, the database and generated PDFs are all gitignored. Job postings and your profile are sent only to the Anthropic API.

## Roadmap

- **Phase 2:** browser auto-fill for Greenhouse, Lever and Ashby application forms. It fills in your details and uploads the PDFs, then stops so you can review and click Submit yourself.
- Scheduled daily runs with an email digest of new strong matches.
- More job sources (Workday, SmartRecruiters).
