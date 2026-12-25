# Auto Job Application

A local job search pipeline for one or more people. It pulls open roles from company job boards, uses Claude to judge how well each one fits you, and writes a tailored resume and cover letter for the good ones. You review everything in a small dashboard and submit the application yourself.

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
    links.py       One posting from a pasted link
    scoring.py     Opus fit assessment (structured output)
    tailoring.py   Sonnet resume + cover letter, plus the facts checker
    render.py      HTML templates -> PDF
    pipeline.py    collect -> score -> tailor
    api.py         HTTP API for the dashboard
    cli.py         `uv run jobapp ...`
frontend/   React + TypeScript + Vite dashboard
data/
  companies.yaml         job boards to check (committed, shared by everyone)
  profile.example.yaml   profile format (committed)
  users/<id>/            one folder per person (gitignored)
    profile.yaml           their facts bank and job filters
    companies.yaml         optional: their own company list instead of the shared one
    jobapp.db, output/     their jobs, scores and generated PDFs
```

## Setup

You need [uv](https://docs.astral.sh/uv/) and Node 20 or later.

```bash
make setup          # installs everything, creates .env and data/profile.yaml if missing
```

Then:

1. Put your Anthropic API key in `.env` (`ANTHROPIC_API_KEY=...`).
2. Start the dashboard (below), add yourself, and open the **Profile** tab. Upload your resume PDF(s) and click **Draft profile with Claude**. Review the draft, especially the `search` section that decides which jobs are collected, then click Save.

Every resume bullet in the profile has an id. The tailoring model can only work from what's in there, so add a bullet before you expect it on a resume.

## Multiple people

Each person gets their own profile, job list, scores and documents under `data/users/<id>/`. Use the picker in the top right of the dashboard to switch between people. The **People** tab adds, renames and removes them. Removing someone permanently deletes their folder.

Profiles aren't tied to any field. Each one defines its own *tracks*, which are named versions of the resume (for example `cybersecurity` and `software_engineering`, or `brand_marketing` and `product_marketing`), plus its own title keywords, locations and excluded employers. The company list in `data/companies.yaml` is shared. To give someone their own list, put a `companies.yaml` in their user folder.

There are no passwords, because everything runs on your own computer.

If you used the single-user version, the first start copies `data/profile.yaml`, `data/jobapp.db` and `data/output/` into `data/users/<your-name>/`. The originals stay in place, so you can delete them once you're happy.

## Daily use

```bash
make build && make api      # dashboard + API at http://localhost:8000
# or, while changing the dashboard:
make dev                    # API on :8000, live-reloading dashboard on :5173
```

Click **Run full pipeline** in the dashboard, or use the CLI:

```bash
cd backend
uv run jobapp users list                      # who's set up
uv run jobapp users add "Name" -r resume.pdf --notes "Brand marketing roles in NYC"
uv run jobapp --user <id> collect             # every command takes --user (default: first user)
uv run jobapp collect            # fetch + filter (free)
uv run jobapp score --limit 20   # score 20 new jobs with Opus
uv run jobapp tailor             # tailor everything scoring 80 or higher
uv run jobapp top                # print the best matches
uv run jobapp check-companies    # verify every job board still resolves
```

### Adding a job yourself

Found something on LinkedIn or a company site? Paste its link into the box above the job list and click **Add job**. The job opens straight away. **Score now** checks the fit, and **Tailor now** writes the resume and cover letter whatever the score (it scores the job first if needed). Find these jobs again with the **Added by me** filter. Collecting never closes them.

Greenhouse, Lever and Ashby links are read through their public APIs. For other sites, the app opens that one page without signing in and looks for the job details. LinkedIn and some other sites sometimes refuse, and then the form asks you to paste the title, company and description instead.

## Cost

Collecting is free. Model costs scale with how many jobs you score.

| Step | Model | Rough cost |
|---|---|---|
| Score one job | Opus 5.6 ($4 / $20 per million input / output tokens) | about 3 to 5 cents |
| Tailor one job | Sonnet 5.6 ($2 / $10 per million) | about 3 to 5 cents |

The first run finds about 1,100 matching postings, so scoring all of them would cost roughly $35 to $55. Use `--limit`, or `JOBAPP_MAX_SCORE_PER_RUN` (150 by default), to spread that out. After that, daily runs only score new postings. Your profile is prompt-cached between calls, so repeated calls cost less. The dashboard shows token usage for each run.

To cut costs, tighten `title_include` / `title_exclude` in your profile, or set `JOBAPP_SCORING_MODEL=claude-sonnet-5-6`.

## Adding companies

Open the company's careers page and look at where the "Apply" links go:

| Link | Add to `data/companies.yaml` |
|---|---|
| `job-boards.greenhouse.io/<slug>` | `{name: X, ats: greenhouse, slug: <slug>, category: ...}` |
| `jobs.lever.co/<slug>` | `{name: X, ats: lever, slug: <slug>, ...}` |
| `jobs.ashbyhq.com/<slug>` | `{name: X, ats: ashby, slug: <slug>, ...}` |

Run `uv run jobapp check-companies` to confirm. Companies on Workday, iCIMS or their own sites aren't supported yet.

## Privacy

The repository is public, so personal data stays local. `.env`, `data/profile.yaml`, the database and generated PDFs are all gitignored. Job postings and your profile are sent only to the Anthropic API. Adding a job by link opens that page from the computer running the app.

## Roadmap

- **Phase 2:** browser auto-fill for Greenhouse, Lever and Ashby application forms. It fills in your details and uploads the PDFs, then stops so you can review and click Submit yourself.
- Scheduled daily runs with an email digest of new strong matches.
- More job sources (Workday, SmartRecruiters).
