# Auto Job Application

A local job search pipeline for one or more people. It pulls open roles from company job boards, uses Claude to judge how well each one fits you, and writes a tailored resume and cover letter for the good ones. You review everything in a small dashboard and submit the application yourself.

```
collect ──▶ filter ──▶ score (Opus) ──▶ tailor (Sonnet) ──▶ render PDFs ──▶ review in dashboard
```

1. **Collect.** Every company in `data/companies.yaml` publishes its open roles through a free public API on Greenhouse, Lever or Ashby. About 125 companies are included: security vendors, fintech, crypto, trading firms, big tech with NYC offices, and startups.
2. **Filter.** Cheap keyword filters for title, location and excluded companies run before any model call, so you only pay to score plausible jobs.
3. **Score.** Claude Opus reads each posting against your profile. It returns a 0 to 100 fit score, the best of your resume tracks, strengths, gaps, dealbreakers, and a requirements brief. A score of 80 or more counts as a good fit.
4. **Tailor.** Claude Sonnet gets that brief, not the raw posting, plus your facts bank. It selects, reorders and rewords your real bullets and writes a cover letter. A checker then compares the draft against your facts. Invented numbers or unknown roles are flagged as warnings. Added keywords and skills are allowed, but they're flagged so you can confirm you can speak to them.
5. **Render.** The resume and cover letter are rendered to PDF with headless Chromium, using a clean one-column template (Carlito, a Calibri-compatible font, is bundled).
6. **Review.** The dashboard lists jobs by score. For each one you can read the fit analysis, preview and edit the documents, open the application, and track its status.

## Setup

Everything runs on your own computer, with your own Anthropic API key. macOS and Linux work directly. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install) and run every step inside it.

### 1. Install the tools

- **git** and **make**. On a Mac, `xcode-select --install` gives you both.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which also installs the right Python version for you.
- **[Node.js](https://nodejs.org/)** 22.12 or later.

### 2. Get the code

```bash
git clone https://github.com/Kartik-Tyagi1/auto-job-application.git
cd auto-job-application
make setup
```

`make setup` installs the dependencies, downloads the browser used to make PDFs, and creates your `.env` file.

On Linux or WSL, the PDF browser may also need some system libraries (this asks for your password):

```bash
(cd backend && uv run playwright install-deps chromium)
```

### 3. Add your API key

Create a key in the [Claude Console](https://platform.claude.com) and make sure the account has credits. Then open `.env` in the project folder and fill in this line:

```
ANTHROPIC_API_KEY=sk-ant-...
```

While you're there, lower `JOBAPP_MAX_SCORE_PER_RUN` from 150 to about 20. That keeps your first run to about two dollars at most while you check that the matches make sense. See [Cost](#cost).

### 4. Start it

```bash
make build
make api
```

Open <http://localhost:8000>. Leave the terminal open while you use the app, and press Ctrl+C to stop it. Next time you only need `make api`.

### 5. Set up your profile

1. Add yourself by name.
2. In the **Profile** tab, choose your resume PDF(s), write a line or two about the roles and locations you want, and click **Draft profile with Claude**. It takes about a minute.
3. Check the draft before you save it. Fix anything that's wrong about you, and look closely at the `search` section at the bottom, which decides which jobs are collected:
   - `title_include` and `title_exclude`: words that job titles must or must not contain
   - `location_terms`: places you'd work
   - `allow_remote_us`: whether to include US-wide remote roles
4. Click **Save**.

Every resume bullet in the profile has an id. The tailoring model can only work from what's in there, so add a bullet before you expect it on a resume.

### 6. Find jobs

In the **Jobs** tab, click **Run full pipeline**, or paste a link to a job you've already found. The included company list leans towards tech, security and finance employers with New York offices, so [add companies](#adding-companies) if you're looking elsewhere.

### Updating

```bash
git pull
make setup
make build
```

Your profile, jobs and documents aren't touched.

If you want to change the company list, copy `data/companies.yaml` to `data/users/<id>/companies.yaml` and edit the copy. That way updates never clash with your changes.

### If something goes wrong

| Problem | Fix |
|---|---|
| The dashboard asks for `ANTHROPIC_API_KEY` | Add the key to `.env`, then stop and restart `make api`. |
| `localhost:8000` shows "Not Found" | Run `make build`, then restart `make api`. |
| "Address already in use" | Something else is using port 8000. Stop it, or run `cd backend && uv run jobapp serve --port 8010` and open that port instead. |
| Making a PDF fails on Linux | Install the system libraries from step 2, or set `JOBAPP_BROWSER_CHANNEL=chrome` in `.env` to use your installed Google Chrome. |
| Few or no jobs are found | Loosen `title_include` and `location_terms` in your profile. |
| A pasted link can't be read | Paste the title, company and description into the form that appears. |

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

### Reaching out after you apply

Mark a job as applied, then open its **Reach out** tab to contact someone at the company:

1. **Check the posting for names** has Claude look for a named recruiter or contact and suggest the hiring manager's likely title.
2. The **LinkedIn** buttons open people searches in your own browser. Add anyone who looks right. The app never reads LinkedIn profiles or searches itself.
3. **Find recruiters** looks up work emails with [Hunter](https://hunter.io). This part is optional: put a free key (50 credits a month, about one per search) in `.env` as `HUNTER_API_KEY` and restart the server.
4. **Draft messages** writes a short email, a LinkedIn note and a follow-up from your profile.

You send everything yourself. Click **Mark as sent** and the dashboard reminds you to follow up after a week without a reply.

People from Hunter work at the company, but may not be hiring for that role. Contact one or two people per job, not everyone.

## Cost

Collecting is free. Model costs scale with how many jobs you score.

| Step | Model | Rough cost |
|---|---|---|
| Score one job | Opus 5.6 ($4 / $20 per million input / output tokens) | about 3 to 5 cents |
| Tailor one job | Sonnet 5.6 ($2 / $10 per million) | about 3 to 5 cents |
| Check a posting for names, or draft messages to one person | Sonnet 5.6 | a cent or two each |

How many jobs match depends on your filters. As an example, one New York security and software search matched about 1,100 postings on its first run, which would cost roughly $35 to $55 to score in full. Use `--limit`, or `JOBAPP_MAX_SCORE_PER_RUN` (150 by default), to spread that out. After that, daily runs only score new postings. Your profile is prompt-cached between calls, so repeated calls cost less. The dashboard shows token usage for each run.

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

Your personal data stays on your computer. `.env` and everything under `data/users/` (profile, resumes, database and generated PDFs) are gitignored, so they won't end up in a commit or a fork. Job postings, your profile and any resume you upload are sent only to the Anthropic API. Adding a job by link opens that page from the computer running the app. If you use Hunter, it sees the companies and names you look up, but not your profile. The people you add are saved only in your own database.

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
    outreach.py    Who to contact after applying, email lookup, message drafts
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

## Roadmap

- **Phase 2:** browser auto-fill for Greenhouse, Lever and Ashby application forms. It fills in your details and uploads the PDFs, then stops so you can review and click Submit yourself.
- Scheduled daily runs with an email digest of new strong matches.
- More job sources (Workday, SmartRecruiters).

## License

[MIT](LICENSE). The bundled Carlito fonts have their own [license](backend/src/jobapp/templates/fonts/LICENSE.txt).
