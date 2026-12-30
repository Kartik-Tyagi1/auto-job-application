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

export interface User {
  id: string
  name: string
  has_profile: boolean
}

export interface ProfileState {
  exists: boolean
  yaml: string
  error: string | null
}

export interface AppConfig {
  user: string
  tracks: Record<string, string>
  preferred_track: string | null
  apply_threshold: number
  tailor_threshold: number
  scoring_model: string
  tailoring_model: string
  has_api_key: boolean
  has_hunter_key: boolean
  profile_found: boolean
  statuses: string[]
}

export interface Stats {
  by_status: Record<string, number>
  strong_matches: number
  total: number
  unscored: number
  follow_ups_due: number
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

export interface MessageDraft {
  subject: string
  email: string
  linkedin_note: string
  follow_up: string
}

export interface Person {
  name: string
  position: string
  email: string
  confidence?: number | null
  verification?: string | null
  linkedin?: string | null
}

export interface Contact extends Person {
  id: number
  draft: MessageDraft | null
  draft_warnings: string[] | null
  sent_at: string | null
  followed_up_at: string | null
  replied_at: string | null
  follow_up_due: boolean
}

export interface Outreach {
  plan: { people: Person[]; team: string; manager_titles: string[]; department: string } | null
  searches: { label: string; url: string }[]
  contacts: Contact[]
}

export interface PeopleFound {
  organization: string | null
  domain: string | null
  people: Person[]
  credits_used: string | null
}

export interface ContactChange {
  email?: string
  draft?: MessageDraft
  sent?: boolean
  followed_up?: boolean
  replied?: boolean
}

export interface NewJob {
  url: string
  title?: string
  company?: string
  location?: string
  description?: string
}

// Every request acts as the user picked in the dashboard.
let activeUser: string | null = null
export function setActiveUser(user: string | null) {
  activeUser = user
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {}
  if (!(init?.body instanceof FormData)) headers['Content-Type'] = 'application/json'
  if (activeUser) headers['X-Jobapp-User'] = activeUser
  const response = await fetch(`/api${path}`, { ...init, headers })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  users: () => request<User[]>('/users'),
  addUser: (name: string) => request<User>('/users', { method: 'POST', body: JSON.stringify({ name }) }),
  renameUser: (id: string, name: string) =>
    request<User>(`/users/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteUser: (id: string) => request<{ deleted: boolean }>(`/users/${id}`, { method: 'DELETE' }),
  profile: () => request<ProfileState>('/profile'),
  saveProfile: (yaml: string) => request<ProfileState>('/profile', { method: 'PUT', body: JSON.stringify({ yaml }) }),
  draftProfile: (files: File[], notes: string) => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    form.append('notes', notes)
    return request<{ yaml: string }>('/profile/from-resume', { method: 'POST', body: form })
  },
  config: () => request<AppConfig>('/config'),
  stats: () => request<Stats>('/stats'),
  quickCopy: () => request<{ label: string; value: string }[]>('/quick-copy'),
  jobs: (params: Record<string, string>) => request<JobSummary[]>(`/jobs?${new URLSearchParams(params)}`),
  addJob: (job: NewJob) => request<JobDetail>('/jobs', { method: 'POST', body: JSON.stringify(job) }),
  job: (id: number) => request<JobDetail>(`/jobs/${id}`),
  update: (id: number, body: { status?: string; notes?: string }) =>
    request<JobDetail>(`/jobs/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  score: (id: number) => request<JobDetail>(`/jobs/${id}/score`, { method: 'POST' }),
  tailor: (id: number) => request<JobDetail>(`/jobs/${id}/tailor`, { method: 'POST' }),
  saveTailored: (id: number, tailored: Tailored) =>
    request<JobDetail>(`/jobs/${id}/tailored`, { method: 'PUT', body: JSON.stringify(tailored) }),
  outreach: (id: number) => request<Outreach>(`/jobs/${id}/outreach`),
  planOutreach: (id: number) => request<Outreach>(`/jobs/${id}/outreach/plan`, { method: 'POST' }),
  findPeople: (id: number, department: string, domain: string) =>
    request<PeopleFound>(`/jobs/${id}/outreach/search`, { method: 'POST', body: JSON.stringify({ department, domain }) }),
  addContact: (id: number, person: Person & { domain?: string; find_email?: boolean }) =>
    request<Outreach & { email_found: boolean }>(`/jobs/${id}/contacts`, { method: 'POST', body: JSON.stringify(person) }),
  updateContact: (id: number, change: ContactChange) =>
    request<Outreach>(`/contacts/${id}`, { method: 'PATCH', body: JSON.stringify(change) }),
  deleteContact: (id: number) => request<Outreach>(`/contacts/${id}`, { method: 'DELETE' }),
  draftMessages: (id: number) => request<Outreach>(`/contacts/${id}/draft`, { method: 'POST' }),
  run: (stages: string[]) => request<{ started: boolean }>('/pipeline/run', { method: 'POST', body: JSON.stringify({ stages }) }),
  runStatus: () => request<RunStatus>('/pipeline/status'),
  pdfUrl: (id: number, kind: 'resume' | 'cover', version?: string | null) =>
    `/api/jobs/${id}/${kind}.pdf?${new URLSearchParams({ user: activeUser ?? '', v: version ?? '' })}`,
}
