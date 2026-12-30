import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, setActiveUser } from './api'
import { OutreachTab } from './Outreach'
import type { FormEvent } from 'react'
import type { AppConfig, JobDetail, JobSummary, RunStatus, Stats, Tailored, User } from './api'

function trackLabel(config: AppConfig | null, track: string) {
  return config?.tracks[track] ?? track.replace(/_/g, ' ')
}
const STATUS_ACTIONS = ['applied', 'interviewing', 'offer', 'rejected', 'skipped'] as const

// Score range filter values: 'good' (threshold+), 'manual' (added by link), 'all', 'unscored', or 'min-max'.
const SCORE_RANGES = Array.from({ length: 10 }, (_, i) => (i === 0 ? [0, 10] : [i * 10 + 1, i * 10 + 10]))

function rangeParams(range: string, threshold: number): Record<string, string> {
  if (range === 'good') return { min_score: String(threshold) }
  if (range === 'scored') return { scored: 'true' }
  if (range === 'manual') return { manual: 'true' }
  if (range === 'follow_up') return { follow_up: 'true' }
  if (range === 'unscored') return { scored: 'false' }
  if (range.includes('-')) {
    const [min, max] = range.split('-')
    return { min_score: min, max_score: max }
  }
  return {}
}

function scoreClass(score: number | null, threshold: number) {
  if (score === null) return 'score none'
  if (score >= threshold) return 'score good'
  if (score >= threshold - 15) return 'score mid'
  return 'score low'
}

function JobsView() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [filters, setFilters] = useState({ status: '', track: '', q: '', range: 'good' })
  const [stats, setStats] = useState<Stats | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [run, setRun] = useState<RunStatus | null>(null)

  const loadJobs = useCallback(async () => {
    const params: Record<string, string> = {}
    if (filters.status) params.status = filters.status
    if (filters.track) params.track = filters.track
    if (filters.q) params.q = filters.q
    if (config) Object.assign(params, rangeParams(filters.range, config.apply_threshold))
    try {
      setJobs(await api.jobs(params))
      api.stats().then(setStats).catch(() => null)
      setError(null)
    } catch (e) {
      setError(`Can't reach the API. Is "uv run jobapp serve" running? (${(e as Error).message})`)
    }
  }, [filters, config])

  useEffect(() => {
    api.config().then(setConfig).catch((e) => setError(`Can't reach the API: ${e.message}`))
    api.runStatus().then(setRun).catch(() => null)
  }, [])

  useEffect(() => {
    if (config) loadJobs()
  }, [config, loadJobs])

  // Poll the pipeline while a run is going, then refresh the list when it ends.
  useEffect(() => {
    if (!run?.running) return
    const timer = window.setTimeout(async () => {
      const status = await api.runStatus().catch(() => null)
      if (status) setRun(status)
      loadJobs()
    }, 2500)
    return () => window.clearTimeout(timer)
  }, [run, loadJobs])

  const startRun = async (stages: string[]) => {
    try {
      await api.run(stages)
      setRun({ running: true, stage: stages[0], done: 0, total: 0, messages: [], errors: [], usage: {} })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const j of jobs) c[j.status] = (c[j.status] ?? 0) + 1
    return c
  }, [jobs])

  return (
    <>
      <div className="toolbar">
        <div>
          {config && (
            <span className="muted">
              Scoring: {config.scoring_model} · Writing: {config.tailoring_model} · Good fit ≥ {config.apply_threshold}
            </span>
          )}
        </div>
        <div className="run">
          <button disabled={run?.running} onClick={() => startRun(['collect', 'score', 'tailor'])}>
            Run full pipeline
          </button>
          <button className="secondary" disabled={run?.running} onClick={() => startRun(['collect'])}>
            Collect only
          </button>
          <button className="secondary" disabled={run?.running} onClick={() => startRun(['score', 'tailor'])}>
            Score + tailor
          </button>
        </div>
      </div>

      <QuickCopy />

      {config && !config.has_api_key && (
        <div className="banner warn">Add your ANTHROPIC_API_KEY to the .env file in the project root, then restart the server.</div>
      )}
      {config && !config.profile_found && (
        <div className="banner warn">This person has no profile yet. Open the Profile tab and draft one from their resume.</div>
      )}
      {error && <div className="banner error">{error}</div>}
      {run && (run.running || run.messages.length > 0 || run.errors.length > 0) && <RunPanel run={run} />}

      {!!stats?.follow_ups_due && filters.range !== 'follow_up' && (
        <div className="banner">
          {stats.follow_ups_due === 1 ? '1 job is' : `${stats.follow_ups_due} jobs are`} due a follow-up message.{' '}
          <button className="link" onClick={() => setFilters({ status: '', track: '', q: '', range: 'follow_up' })}>
            Show
          </button>
        </div>
      )}

      <AddJob
        onAdded={(job) => {
          // Show the new job in the list as well as opening it.
          setFilters({ status: '', track: '', q: '', range: 'manual' })
          setSelected(job.id)
        }}
      />

      <div className="filters">
        <input
          placeholder="Search title, company, location"
          value={filters.q}
          onChange={(e) => setFilters({ ...filters, q: e.target.value })}
        />
        <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
          <option value="">All open statuses</option>
          {config?.statuses.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <select value={filters.track} onChange={(e) => setFilters({ ...filters, track: e.target.value })}>
          <option value="">All tracks</option>
          {Object.entries(config?.tracks ?? {}).map(([name, label]) => (
            <option key={name} value={name}>
              {label}
            </option>
          ))}
        </select>
        <select value={filters.range} onChange={(e) => setFilters({ ...filters, range: e.target.value })}>
          <option value="good">Good fits ({config?.apply_threshold ?? 80}+)</option>
          <option value="manual">Added by me</option>
          <option value="follow_up">Follow-ups due{stats ? ` (${stats.follow_ups_due})` : ''}</option>
          <option value="scored">All scored</option>
          {SCORE_RANGES.map(([min, max]) => {
            const count = stats?.score_ranges[String(min)]
            return (
              <option key={min} value={`${min}-${max}`}>
                Score {min}–{max}
                {count !== undefined ? ` (${count})` : ''}
              </option>
            )
          })}
          <option value="unscored">Not scored yet{stats ? ` (${stats.unscored})` : ''}</option>
          <option value="all">All jobs</option>
        </select>
        <span className="muted">
          {jobs.length} jobs
          {Object.entries(counts).map(([s, n]) => ` · ${n} ${s}`)}
        </span>
      </div>

      <main className={selected ? 'split' : ''}>
        <table className="jobs">
          <thead>
            <tr>
              <th>Score</th>
              <th>Track</th>
              <th>Role</th>
              <th>Location</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((job) => (
              <tr key={job.id} className={job.id === selected ? 'active' : ''} onClick={() => setSelected(job.id)}>
                <td>
                  <span className={scoreClass(job.score, config?.apply_threshold ?? 80)}>{job.score ?? '–'}</span>
                </td>
                <td>{job.track ? <span className={`track ${job.track}`}>{trackLabel(config, job.track)}</span> : null}</td>
                <td>
                  <div className="title">{job.title}</div>
                  <div className="muted">{job.company}</div>
                </td>
                <td className="muted small">{job.location}</td>
                <td>
                  <span className={`status ${job.status}`}>{job.status}</span>
                </td>
              </tr>
            ))}
            {jobs.length === 0 && (
              <tr>
                <td colSpan={5} className="empty">
                  No jobs match these filters yet. Run the pipeline, or pick a different score range.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {selected && config && (
          <JobPanel key={selected} id={selected} config={config} onClose={() => setSelected(null)} onChange={loadJobs} />
        )}
      </main>
    </>
  )
}

const NO_DETAILS = { title: '', company: '', location: '', description: '' }

function AddJob({ onAdded }: { onAdded: (job: JobDetail) => void }) {
  const [url, setUrl] = useState('')
  const [details, setDetails] = useState<typeof NO_DETAILS | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const job = await api.addJob({ url, ...details })
      setUrl('')
      setDetails(null)
      onAdded(job)
    } catch (err) {
      setError((err as Error).message)
      // The page couldn't be read, so ask for the details instead.
      setDetails((d) => d ?? NO_DETAILS)
    } finally {
      setBusy(false)
    }
  }

  const field = (name: 'title' | 'company' | 'location', label: string) => (
    <input
      type="text"
      aria-label={label}
      placeholder={label}
      required={name !== 'location'}
      value={details?.[name] ?? ''}
      onChange={(e) => setDetails({ ...(details ?? NO_DETAILS), [name]: e.target.value })}
    />
  )

  return (
    <form className="add-job" onSubmit={submit}>
      <div className="add-job-row">
        <input
          type="text"
          inputMode="url"
          className="add-job-url"
          aria-label="Job link"
          placeholder="Paste a job link (LinkedIn, Greenhouse, company site…)"
          required
          value={url}
          onChange={(e) => {
            setUrl(e.target.value)
            // Correcting the link: try reading it again unless details were already typed.
            if (details && !Object.values(details).some(Boolean)) setDetails(null)
          }}
        />
        <button disabled={busy || !url.trim()}>{busy ? 'Adding…' : 'Add job'}</button>
        {details && (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setDetails(null)
              setError(null)
            }}
          >
            Cancel
          </button>
        )}
      </div>
      {error && <div className="banner error">{error}</div>}
      {details && (
        <>
          <div className="muted small">Check the link, or copy the details from the posting and add it that way.</div>
          <div className="add-job-row">
            {field('title', 'Job title')}
            {field('company', 'Company')}
            {field('location', 'Location (optional)')}
          </div>
          <textarea
            rows={8}
            aria-label="Job description"
            placeholder="Paste the full job description"
            required
            value={details.description}
            onChange={(e) => setDetails({ ...details, description: e.target.value })}
          />
        </>
      )}
    </form>
  )
}

function QuickCopy() {
  const [items, setItems] = useState<{ label: string; value: string }[]>([])
  const [copied, setCopied] = useState<string | null>(null)

  useEffect(() => {
    api.quickCopy().then(setItems).catch(() => null)
  }, [])

  const copy = async (value: string) => {
    await navigator.clipboard.writeText(value)
    setCopied(value)
    window.setTimeout(() => setCopied((c) => (c === value ? null : c)), 1500)
  }

  if (!items.length) return null
  return (
    <div className="quick-copy">
      <span className="muted small">Quick copy:</span>
      {items.map((item) => (
        <button key={item.value} className="chip" title={item.value} onClick={() => copy(item.value)}>
          {copied === item.value ? '✓ Copied' : `⧉ ${item.label}`}
        </button>
      ))}
    </div>
  )
}

function RunPanel({ run }: { run: RunStatus }) {
  const tokens = run.usage.output_tokens
    ? `${(run.usage.input_tokens ?? 0).toLocaleString()} in / ${run.usage.output_tokens.toLocaleString()} out tokens`
    : null
  return (
    <div className="banner run-panel">
      {run.running ? (
        <strong>
          Running {run.stage}… {run.total > 0 && `${run.done}/${run.total}`}
        </strong>
      ) : (
        <strong>Last run</strong>
      )}
      {tokens && <span className="muted"> · {tokens}</span>}
      {run.messages.slice(-3).map((m, i) => (
        <div key={i}>{m}</div>
      ))}
      {run.errors.length > 0 && (
        <details>
          <summary>{run.errors.length} problem(s)</summary>
          {run.errors.map((e, i) => (
            <div key={i} className="error-line">
              {e}
            </div>
          ))}
        </details>
      )}
    </div>
  )
}

type Tab = 'fit' | 'resume' | 'cover' | 'edit' | 'posting' | 'outreach'
const TAB_LABEL: Record<Tab, string> = {
  fit: 'Fit', resume: 'Resume', cover: 'Cover letter', edit: 'Edit', posting: 'Posting', outreach: 'Reach out',
}

function JobPanel(props: { id: number; config: AppConfig; onClose: () => void; onChange: () => void }) {
  const { id, config, onClose, onChange } = props
  const [job, setJob] = useState<JobDetail | null>(null)
  const [tab, setTab] = useState<Tab>('fit')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.job(id).then(setJob).catch((e) => setError(e.message))
  }, [id])

  const act = async (label: string, fn: () => Promise<JobDetail>) => {
    setBusy(label)
    setError(null)
    try {
      setJob(await fn())
      onChange()
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(null)
    }
  }

  if (!job) return <aside className="panel">{error ?? 'Loading…'}</aside>
  const a = job.assessment

  return (
    <aside className="panel">
      <div className="panel-head">
        <div>
          <h2>{job.title}</h2>
          <div className="muted">
            {job.company} · {job.location} · via {job.ats}
          </div>
        </div>
        <button className="secondary" onClick={onClose}>
          Close
        </button>
      </div>

      <div className="actions">
        {job.apply_url && (
          <a className="button" href={job.apply_url} target="_blank" rel="noreferrer">
            Open application ↗
          </a>
        )}
        <button className="secondary" disabled={!!busy} onClick={() => act('score', () => api.score(id))}>
          {busy === 'score' ? 'Scoring…' : a ? 'Re-score' : 'Score now'}
        </button>
        <button className="secondary" disabled={!!busy} onClick={() => act('tailor', () => api.tailor(id))}>
          {busy === 'tailor' ? 'Writing… (about a minute)' : job.tailored ? 'Re-tailor' : 'Tailor now'}
        </button>
        <select value="" onChange={(e) => e.target.value && act('status', () => api.update(id, { status: e.target.value }))}>
          <option value="">Mark as…</option>
          {STATUS_ACTIONS.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <span className={`status ${job.status}`}>{job.status}</span>
      </div>
      {error && <div className="banner error">{error}</div>}

      <nav className="tabs">
        {(Object.keys(TAB_LABEL) as Tab[]).map((t) => (
          <button key={t} className={tab === t ? 'tab active' : 'tab'} onClick={() => setTab(t)}>
            {TAB_LABEL[t]}
          </button>
        ))}
      </nav>

      {tab === 'fit' &&
        (a ? (
          <div className="fit">
            <div className="fit-head">
              <span className={scoreClass(a.score, config.apply_threshold)}>{a.score}</span>
              <div>
                <strong>
                  {a.recommendation.toUpperCase()} · {trackLabel(config, a.track)} resume · seniority {a.seniority_fit.replace('_', ' ')}
                </strong>
                <p>{a.summary}</p>
                <p className="muted">
                  <b>Angle:</b> {a.angle}
                </p>
              </div>
            </div>
            {!a.location_ok && <div className="banner warn">Location: {a.location_note}</div>}
            {a.dealbreakers.length > 0 && <div className="banner error">Dealbreakers: {a.dealbreakers.join('; ')}</div>}
            <div className="cols">
              <List title="Strengths" items={a.matched_strengths} />
              <List title="Gaps" items={a.gaps} />
            </div>
            <h3>Requirements</h3>
            <table className="reqs">
              <tbody>
                {a.requirements.map((r, i) => (
                  <tr key={i}>
                    <td>
                      <span className={`cov ${r.coverage}`}>{r.coverage}</span>
                    </td>
                    <td>
                      {r.requirement}
                      {r.importance === 'must_have' && <span className="must"> must</span>}
                      <div className="muted small">{r.evidence}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="muted small">Keywords: {a.keywords.join(', ')}</p>
          </div>
        ) : (
          <p className="empty">Not scored yet.</p>
        ))}

      {(tab === 'resume' || tab === 'cover') &&
        (job.tailored ? (
          <>
            <Flags flags={job.tailor_flags} notes={job.tailored.notes_for_candidate} />
            <iframe
              className="pdf"
              title={tab}
              src={api.pdfUrl(id, tab === 'resume' ? 'resume' : 'cover', job.updated_at)}
            />
          </>
        ) : (
          <p className="empty">No tailored documents yet. Click "Tailor now".</p>
        ))}

      {tab === 'edit' &&
        (job.tailored ? (
          <Editor
            tailored={job.tailored}
            saving={busy === 'save'}
            onSave={async (t) => {
              if (await act('save', () => api.saveTailored(id, t))) setTab('resume')
            }}
          />
        ) : (
          <p className="empty">Nothing to edit yet.</p>
        ))}

      {tab === 'posting' && <pre className="posting">{job.description}</pre>}

      {tab === 'outreach' && <OutreachTab job={job} config={config} onChange={onChange} />}

      <Notes job={job} onSave={(notes) => act('notes', () => api.update(id, { notes }))} />
    </aside>
  )
}

function List({ title, items }: { title: string; items: string[] }) {
  return (
    <div>
      <h3>{title}</h3>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </div>
  )
}

function Flags({ flags, notes }: { flags: JobDetail['tailor_flags']; notes: string[] }) {
  const warns = flags?.filter((f) => f.level === 'warn').length ?? 0
  const infos = (flags?.filter((f) => f.level === 'info').length ?? 0) + notes.length
  if (!warns && !infos) return null
  return (
    <details className="flags" open={warns > 0}>
      <summary>
        Review before sending: {warns} warning(s), {infos} note(s)
      </summary>
      {flags?.map((f, i) => (
        <div key={i} className={`flag ${f.level}`}>
          {f.message}
        </div>
      ))}
      {notes.map((n, i) => (
        <div key={`n${i}`} className="flag info">
          {n}
        </div>
      ))}
    </details>
  )
}

function Editor({ tailored, saving, onSave }: { tailored: Tailored; saving: boolean; onSave: (t: Tailored) => void }) {
  const [draft, setDraft] = useState<Tailored>(() => structuredClone(tailored))
  const update = (fn: (d: Tailored) => void) =>
    setDraft((d) => {
      const next = structuredClone(d)
      fn(next)
      return next
    })

  return (
    <div className="editor">
      <p className="muted small">Edit the text, then save to re-check it against your facts bank and regenerate both PDFs.</p>
      <label>Headline</label>
      <input value={draft.headline} onChange={(e) => update((d) => void (d.headline = e.target.value))} />
      <label>Summary</label>
      <textarea rows={4} value={draft.summary} onChange={(e) => update((d) => void (d.summary = e.target.value))} />
      <label>Skills (one group per line, "Label: item, item")</label>
      <textarea
        rows={5}
        defaultValue={draft.skills.map((g) => `${g.label}: ${g.items.join(', ')}`).join('\n')}
        onBlur={(e) =>
          update(
            (d) =>
              void (d.skills = e.target.value
                .split('\n')
                .filter((line) => line.includes(':'))
                .map((line) => {
                  const [label, ...rest] = line.split(':')
                  return { label: label.trim(), items: rest.join(':').split(',').map((s) => s.trim()).filter(Boolean) }
                })),
          )
        }
      />
      {draft.experience.map((role, r) => (
        <fieldset key={role.role_id}>
          <legend>{role.role_id}</legend>
          {role.bullets.map((b, i) => (
            <textarea
              key={i}
              rows={3}
              value={b.text}
              onChange={(e) => update((d) => void (d.experience[r].bullets[i].text = e.target.value))}
            />
          ))}
        </fieldset>
      ))}
      {draft.projects.map((project, p) => (
        <fieldset key={project.project_id}>
          <legend>{project.project_id}</legend>
          {project.bullets.map((b, i) => (
            <textarea
              key={i}
              rows={3}
              value={b.text}
              onChange={(e) => update((d) => void (d.projects[p].bullets[i].text = e.target.value))}
            />
          ))}
        </fieldset>
      ))}
      <fieldset>
        <legend>Cover letter</legend>
        <input value={draft.cover_letter.greeting} onChange={(e) => update((d) => void (d.cover_letter.greeting = e.target.value))} />
        {draft.cover_letter.paragraphs.map((para, i) => (
          <textarea
            key={i}
            rows={5}
            value={para}
            onChange={(e) => update((d) => void (d.cover_letter.paragraphs[i] = e.target.value))}
          />
        ))}
      </fieldset>
      <button disabled={saving} onClick={() => onSave(draft)}>
        {saving ? 'Saving…' : 'Save and regenerate PDFs'}
      </button>
    </div>
  )
}

function Notes({ job, onSave }: { job: JobDetail; onSave: (notes: string) => void }) {
  const [notes, setNotes] = useState(job.notes ?? '')
  return (
    <div className="notes">
      <h3>Notes</h3>
      <textarea
        rows={2}
        value={notes}
        placeholder="Referral, recruiter name, follow-up date…"
        onChange={(e) => setNotes(e.target.value)}
        onBlur={() => notes !== (job.notes ?? '') && onSave(notes)}
      />
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Users and profiles

const USER_KEY = 'jobapp.user'

export default function App() {
  const [users, setUsers] = useState<User[] | null>(null)
  const [user, setUser] = useState<string | null>(null)
  const [view, setView] = useState<'jobs' | 'profile' | 'people'>('jobs')
  const [error, setError] = useState<string | null>(null)

  const loadUsers = useCallback(async (select?: string) => {
    try {
      const list = await api.users()
      setUsers(list)
      const wanted = select ?? localStorage.getItem(USER_KEY)
      const next = list.find((u) => u.id === wanted)?.id ?? list[0]?.id ?? null
      setActiveUser(next)
      setUser(next)
      if (next) localStorage.setItem(USER_KEY, next)
      return list
    } catch (e) {
      setError(`Can't reach the API. Is "make api" running? (${(e as Error).message})`)
      return []
    }
  }, [])

  useEffect(() => {
    loadUsers()
  }, [loadUsers])

  const switchUser = (id: string) => {
    setActiveUser(id)
    localStorage.setItem(USER_KEY, id)
    setUser(id)
    const picked = users?.find((u) => u.id === id)
    setView(picked && !picked.has_profile ? 'profile' : 'jobs')
  }

  const current = users?.find((u) => u.id === user)

  return (
    <div className="app">
      <header>
        <h1>Job Applications</h1>
        {users && users.length > 0 && (
          <div className="userbar">
            <select value={user ?? ''} onChange={(e) => switchUser(e.target.value)} aria-label="Current user">
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name}
                </option>
              ))}
            </select>
            <nav className="views">
              {(['jobs', 'profile', 'people'] as const).map((v) => (
                <button key={v} className={view === v ? 'tab active' : 'tab'} onClick={() => setView(v)}>
                  {{ jobs: 'Jobs', profile: 'Profile', people: 'People' }[v]}
                </button>
              ))}
            </nav>
          </div>
        )}
      </header>
      {error && <div className="banner error">{error}</div>}

      {users && users.length === 0 && (
        <div className="onboarding">
          <h2>Who's using this?</h2>
          <p className="muted">Add yourself first. Each person gets their own profile, job list and documents.</p>
          <AddUser
            onAdded={async (u) => {
              await loadUsers(u.id)
              setView('profile')
            }}
          />
        </div>
      )}

      {user && view === 'jobs' && <JobsView key={user} />}
      {user && view === 'profile' && (
        <ProfileView
          key={user}
          name={current?.name ?? user}
          onSaved={() => loadUsers(user)}
        />
      )}
      {users && users.length > 0 && view === 'people' && (
        <PeopleView
          users={users}
          current={user}
          onChange={async (select) => {
            const list = await loadUsers(select)
            if (select) {
              setView(list.find((u) => u.id === select)?.has_profile ? 'jobs' : 'profile')
            }
          }}
        />
      )}
    </div>
  )
}

function AddUser({ onAdded }: { onAdded: (u: User) => void }) {
  const [name, setName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const add = async () => {
    try {
      onAdded(await api.addUser(name))
      setName('')
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <div className="add-user">
      <input placeholder="Full name" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && name.trim() && add()} />
      <button disabled={!name.trim()} onClick={add}>
        Add person
      </button>
      {error && <span className="error-line">{error}</span>}
    </div>
  )
}

function PeopleView({ users, current, onChange }: { users: User[]; current: string | null; onChange: (select?: string) => void }) {
  const [error, setError] = useState<string | null>(null)

  const remove = async (u: User) => {
    const typed = window.prompt(
      `This permanently deletes ${u.name}'s profile, jobs, scores and documents.\n\nType their name to confirm:`,
    )
    if (typed?.trim() !== u.name) return
    try {
      await api.deleteUser(u.id)
      onChange(u.id === current ? undefined : current ?? undefined)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const rename = async (u: User) => {
    const name = window.prompt('New display name', u.name)
    if (!name?.trim() || name === u.name) return
    await api.renameUser(u.id, name).catch((e) => setError(e.message))
    onChange(current ?? undefined)
  }

  return (
    <div className="people">
      <h2>People</h2>
      <p className="muted">Everyone here has their own profile, job list, scores and documents. Data stays on this computer.</p>
      {error && <div className="banner error">{error}</div>}
      <table className="jobs">
        <tbody>
          {users.map((u) => (
            <tr key={u.id}>
              <td>
                <div className="title">{u.name}</div>
                <div className="muted small">
                  data/users/{u.id} {u.has_profile ? '' : '· no profile yet'}
                </div>
              </td>
              <td className="row-actions">
                <button className="secondary" onClick={() => onChange(u.id)}>
                  Switch to
                </button>
                <button className="secondary" onClick={() => rename(u)}>
                  Rename
                </button>
                <button className="danger" onClick={() => remove(u)}>
                  Remove
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Add someone</h3>
      <AddUser onAdded={(u) => onChange(u.id)} />
    </div>
  )
}

function ProfileView({ name, onSaved }: { name: string; onSaved: () => void }) {
  const [state, setState] = useState<{ exists: boolean; error: string | null } | null>(null)
  const [text, setText] = useState('')
  const [dirty, setDirty] = useState(false)
  const [message, setMessage] = useState<{ kind: 'ok' | 'error' | 'warn'; text: string } | null>(null)
  const [files, setFiles] = useState<File[]>([])
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState<'save' | 'draft' | null>(null)

  useEffect(() => {
    api.profile().then((p) => {
      setState({ exists: p.exists, error: p.error })
      setText(p.yaml)
    })
  }, [])

  const save = async () => {
    setBusy('save')
    try {
      const p = await api.saveProfile(text)
      setState({ exists: p.exists, error: p.error })
      setDirty(false)
      setMessage({ kind: 'ok', text: 'Saved. New scores and documents will use this profile.' })
      onSaved()
    } catch (e) {
      setMessage({ kind: 'error', text: (e as Error).message })
    } finally {
      setBusy(null)
    }
  }

  const draft = async () => {
    setBusy('draft')
    setMessage(null)
    try {
      const result = await api.draftProfile(files, notes)
      setText(result.yaml)
      setDirty(true)
      setMessage({
        kind: 'warn',
        text: 'Draft ready below. It is NOT saved yet: check it (especially the search section at the bottom), then click Save.',
      })
    } catch (e) {
      setMessage({ kind: 'error', text: (e as Error).message })
    } finally {
      setBusy(null)
    }
  }

  if (!state) return <p className="muted">Loading…</p>

  return (
    <div className="profile">
      <div className="profile-cols">
        <section className="draft">
          <h2>{state.exists ? `${name}'s profile` : `Set up ${name}'s profile`}</h2>
          <p className="muted">
            The profile is the "facts bank" every tailored resume is built from, plus the filters that decide which jobs are
            collected. The quickest way to make one is to draft it from a resume.
          </p>
          <h3>Draft from resume</h3>
          <input
            type="file"
            accept="application/pdf"
            multiple
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
          />
          <p className="muted small">
            One PDF per version of the resume (for example a security resume and an engineering resume). Each becomes a
            "track".
          </p>
          <textarea
            rows={4}
            value={notes}
            placeholder="What are you looking for? e.g. Product marketing or brand roles, mid-level, in NYC or remote. Prefer consumer tech. Don't want agency roles."
            onChange={(e) => setNotes(e.target.value)}
          />
          <button disabled={!files.length || busy !== null} onClick={draft}>
            {busy === 'draft' ? 'Reading resume… (about a minute)' : 'Draft profile with Claude'}
          </button>
        </section>

        <section className="yaml">
          <div className="yaml-head">
            <h3>Profile (YAML)</h3>
            <button disabled={!dirty || busy !== null} onClick={save}>
              {busy === 'save' ? 'Saving…' : 'Save'}
            </button>
          </div>
          {message && <div className={`banner ${message.kind === 'ok' ? '' : message.kind}`}>{message.text}</div>}
          {state.error && !dirty && <div className="banner error">The saved profile has a problem: {state.error}</div>}
          {!state.exists && !dirty && (
            <div className="banner warn">Nothing saved yet. Below is the example format; draft from a resume or edit it, then Save.</div>
          )}
          <textarea
            className="yaml-editor"
            spellCheck={false}
            value={text}
            onChange={(e) => {
              setText(e.target.value)
              setDirty(true)
            }}
          />
        </section>
      </div>
    </div>
  )
}
