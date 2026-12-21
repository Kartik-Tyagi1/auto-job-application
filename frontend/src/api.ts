// Types and calls for the Python API in backend/src/jobapp/api.py.

export type Track = 'cybersecurity' | 'software_engineering'

export interface JobSummary {
  id: number
  company: string
  category: string | null
  ats: string
  title: string
  location: string | null
  remote: boolean
  url: string | null
  apply_url: string | null
  posted_at: string | null
  first_seen: string
  status: string
  score: number | null
  track: Track | null
  recommendation: 'apply' | 'maybe' | 'skip' | null
  scored_at: string | null
  tailored_at: string | null
  applied_at: string | null
  notes: string | null
}

export interface Requirement {
  requirement: string
  importance: 'must_have' | 'nice_to_have'
  coverage: 'strong' | 'partial' | 'none'
  evidence: string
}

export interface Assessment {
  score: number
  track: Track
  recommendation: string
  location_ok: boolean
  location_note: string
  seniority_fit: string
  dealbreakers: string[]
  summary: string
  matched_strengths: string[]
  gaps: string[]
  requirements: Requirement[]
  keywords: string[]
  angle: string
}

export interface Bullet {
  text: string
  source_fact_ids: string[]
  added_terms: string[]
}

export interface Tailored {
  headline: string
  summary: string
  skills: { label: string; items: string[] }[]
  experience: { role_id: string; bullets: Bullet[] }[]
  projects: { project_id: string; bullets: Bullet[] }[]
  cover_letter: { greeting: string; paragraphs: string[]; sign_off: string }
  notes_for_candidate: string[]
}

export interface Flag {
  level: 'warn' | 'info'
  message: string
}

export interface JobDetail extends JobSummary {
  description: string | null
  assessment: Assessment | null
  tailored: Tailored | null
  tailor_flags: Flag[] | null
  resume_pdf: string | null
  cover_pdf: string | null
  updated_at: string
}

export interface AppConfig {
  apply_threshold: number
  tailor_threshold: number
  scoring_model: string
  tailoring_model: string
  has_api_key: boolean
  profile_found: boolean
  statuses: string[]
}

export interface Stats {
  by_status: Record<string, number>
  strong_matches: number
  total: number
  unscored: number
  score_ranges: Record<string, number>
}

export interface RunStatus {
  running: boolean
  stage: string
  done: number
  total: number
  messages: string[]
  errors: string[]
  usage: Record<string, number>
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  config: () => request<AppConfig>('/config'),
  stats: () => request<Stats>('/stats'),
  quickCopy: () => request<{ label: string; value: string }[]>('/quick-copy'),
  jobs: (params: Record<string, string>) => request<JobSummary[]>(`/jobs?${new URLSearchParams(params)}`),
  job: (id: number) => request<JobDetail>(`/jobs/${id}`),
  update: (id: number, body: { status?: string; notes?: string }) =>
    request<JobDetail>(`/jobs/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  score: (id: number) => request<JobDetail>(`/jobs/${id}/score`, { method: 'POST' }),
  tailor: (id: number) => request<JobDetail>(`/jobs/${id}/tailor`, { method: 'POST' }),
  saveTailored: (id: number, tailored: Tailored) =>
    request<JobDetail>(`/jobs/${id}/tailored`, { method: 'PUT', body: JSON.stringify(tailored) }),
  run: (stages: string[]) => request<{ started: boolean }>('/pipeline/run', { method: 'POST', body: JSON.stringify({ stages }) }),
  runStatus: () => request<RunStatus>('/pipeline/status'),
  pdfUrl: (id: number, kind: 'resume' | 'cover', version?: string | null) =>
    `/api/jobs/${id}/${kind}.pdf${version ? `?v=${encodeURIComponent(version)}` : ''}`,
}
