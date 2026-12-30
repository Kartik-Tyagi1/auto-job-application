import { useEffect, useState } from 'react'
import { api } from './api'
import type { FormEvent, ReactNode } from 'react'
import type { AppConfig, Contact, ContactChange, JobDetail, MessageDraft, Outreach, PeopleFound, Person } from './api'

// Hunter's department names, in the words people use.
const DEPARTMENTS: Record<string, string> = {
  it: 'Engineering / IT / security', product: 'Product', design: 'Design', marketing: 'Marketing', sales: 'Sales',
  finance: 'Finance', operations: 'Operations', support: 'Support', communication: 'Communications', legal: 'Legal',
  research: 'Research', consulting: 'Consulting', education: 'Education', health: 'Health', management: 'Management',
  executive: 'Executives', administrative: 'Administration', procurement: 'Procurement', hr: 'HR / recruiting',
}
const LINKEDIN_NOTE_LIMIT = 200

const day = (iso: string) => new Date(iso).toLocaleDateString()

export function OutreachTab({ job, config, onChange }: { job: JobDetail; config: AppConfig; onChange: () => void }) {
  const [data, setData] = useState<Outreach | null>(null)
  const [found, setFound] = useState<PeopleFound | null>(null)
  const [department, setDepartment] = useState<string | null>(null)
  const [domain, setDomain] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)

  useEffect(() => {
    api.outreach(job.id).then(setData).catch((e) => setError(e.message))
  }, [job.id])

  const act = async <T,>(label: string, fn: () => Promise<T>, done: (result: T) => void) => {
    setBusy(label)
    setError(null)
    setNote(null)
    try {
      done(await fn())
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(null)
    }
  }
  const save = (label: string, fn: () => Promise<Outreach>) =>
    act(label, fn, (result) => {
      setData(result)
      onChange() // the follow-up count may have changed
    })
  const add = (person: Person, findEmail = false) =>
    act(
      'add',
      () => api.addContact(job.id, { ...person, domain, find_email: findEmail }),
      (result) => {
        setData(result)
        if (findEmail && !result.email_found) setNote(`Hunter found no email for ${person.name}. You can still message them on LinkedIn.`)
      },
    )

  if (!data) return <p className="empty">{error ?? 'Loading…'}</p>

  const { plan } = data
  const team = department ?? plan?.department ?? 'it'
  const added = new Set(data.contacts.map((c) => c.name.toLowerCase()))
  const search = (dept: string) => act('search', () => api.findPeople(job.id, dept, domain), setFound)

  const personRow = (person: Person) => (
    <div key={person.email || person.name} className="person">
      <div>
        <strong>{person.name}</strong> <span className="muted">{person.position}</span>
        <div className="small muted">
          {person.email} <EmailQuality person={person} />
        </div>
      </div>
      <button className="secondary" disabled={!!busy || added.has(person.name.toLowerCase())} onClick={() => add(person)}>
        {added.has(person.name.toLowerCase()) ? 'Added' : 'Add'}
      </button>
    </div>
  )

  return (
    <div className="outreach">
      {!['applied', 'interviewing'].includes(job.status) && (
        <div className="banner">
          This is meant for after you apply, and the messages say you already have. Mark the job as applied to get follow-up reminders.
        </div>
      )}
      {error && <div className="banner error">{error}</div>}
      {note && <div className="banner">{note}</div>}

      {data.contacts.map((contact) => (
        <ContactCard
          key={contact.id}
          contact={contact}
          busy={busy}
          canDraft={config.has_api_key}
          onDraft={() => save(`draft-${contact.id}`, () => api.draftMessages(contact.id))}
          onUpdate={(change) => save('update', () => api.updateContact(contact.id, change))}
          onDelete={() => save('delete', () => api.deleteContact(contact.id))}
        />
      ))}

      <h3>1. Who to look for</h3>
      {plan ? (
        <>
          {plan.people.length > 0 ? (
            <>
              <div className="small muted">Named in the posting:</div>
              {plan.people.map(personRow)}
            </>
          ) : (
            <div>The posting doesn't name anyone.</div>
          )}
          <p className="muted small">
            {plan.team && <>Team: {plan.team}. </>}
            {plan.manager_titles.length > 0 && <>Likely hiring manager titles (a guess): {plan.manager_titles.join(', ')}.</>}
          </p>
        </>
      ) : (
        <div className="row">
          <button className="secondary" disabled={!!busy || !config.has_api_key} onClick={() => save('plan', () => api.planOutreach(job.id))}>
            {busy === 'plan' ? 'Reading the posting…' : 'Check the posting for names'}
          </button>
          <span className="muted small">Uses Claude. Also suggests the hiring manager's likely title.</span>
        </div>
      )}

      <h3>2. Search LinkedIn</h3>
      <div className="row">
        {data.searches.map((s) => (
          <a key={s.url} className="chip" href={s.url} target="_blank" rel="noreferrer">
            {s.label} ↗
          </a>
        ))}
        {job.url?.includes('linkedin.com') && (
          <a className="chip" href={job.url} target="_blank" rel="noreferrer">
            Posting (look for the hiring team) ↗
          </a>
        )}
      </div>
      <PersonForm busy={busy} hasHunter={config.has_hunter_key} onAdd={add} />

      <h3>3. Find emails with Hunter</h3>
      {config.has_hunter_key ? (
        <>
          <div className="row">
            <button className="secondary" disabled={!!busy} onClick={() => search('hr')}>
              {busy === 'search' ? 'Searching…' : 'Find recruiters'}
            </button>
            <button className="secondary" disabled={!!busy} onClick={() => search(team)}>
              Find people in
            </button>
            <select aria-label="Department" value={team} onChange={(e) => setDepartment(e.target.value)}>
              {Object.entries(DEPARTMENTS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          <div className="row">
            <input aria-label="Company website" placeholder="Company website, if the wrong company comes up" value={domain} onChange={(e) => setDomain(e.target.value)} />
          </div>
          <div className="muted small">Each search uses about one Hunter credit.</div>
          {found && (
            <>
              <p>
                {found.people.length
                  ? `${found.people.length} at ${found.organization ?? 'this company'} (${found.domain}). Check it's the right company. They work there, but may not be hiring for this role.`
                  : `No one found${found.domain ? ` at ${found.domain}` : ''}. Try another department or add the company website.`}
              </p>
              {found.people.map(personRow)}
            </>
          )}
        </>
      ) : (
        <div className="muted">
          To look up emails, get a free key from{' '}
          <a href="https://hunter.io/api-keys" target="_blank" rel="noreferrer">
            hunter.io
          </a>
          , add it to the .env file as HUNTER_API_KEY, and restart the server. Everything else here works without it.
        </div>
      )}
    </div>
  )
}

function EmailQuality({ person }: { person: Person }) {
  if (!person.email || person.confidence == null) return null
  return (
    <span className={`cov ${person.confidence >= 90 ? 'strong' : 'partial'}`} title="Hunter's estimate that this address is right">
      {person.confidence}% sure{person.verification === 'valid' ? ', verified' : ''}
    </span>
  )
}

function PersonForm(props: { busy: string | null; hasHunter: boolean; onAdd: (person: Person, findEmail: boolean) => Promise<boolean> }) {
  const empty = { name: '', position: '', email: '' }
  const [person, setPerson] = useState(empty)
  const lookUp = props.hasHunter && !person.email.trim()

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (await props.onAdd(person, lookUp)) setPerson(empty)
  }
  const field = (key: keyof typeof empty, label: string) => (
    <input aria-label={label} placeholder={label} value={person[key]} onChange={(e) => setPerson({ ...person, [key]: e.target.value })} />
  )
  return (
    <form onSubmit={submit}>
      <div className="muted small">Found someone? Add them here.</div>
      <div className="row">
        {field('name', 'Full name')}
        {field('position', 'Job title')}
        {field('email', 'Email (optional)')}
        <button className="secondary" disabled={!!props.busy || !person.name.trim()}>
          {props.busy === 'add' ? 'Adding…' : lookUp ? 'Add and find email' : 'Add'}
        </button>
      </div>
    </form>
  )
}

function ContactCard(props: {
  contact: Contact
  busy: string | null
  canDraft: boolean
  onDraft: () => void
  onUpdate: (change: ContactChange) => void
  onDelete: () => void
}) {
  const { contact, busy, onUpdate } = props
  const drafting = busy === `draft-${contact.id}`
  const status = contact.replied_at
    ? `Replied ${day(contact.replied_at)}`
    : contact.followed_up_at
      ? `Followed up ${day(contact.followed_up_at)}`
      : contact.sent_at
        ? `Sent ${day(contact.sent_at)}`
        : null

  return (
    <div className="contact">
      <div className="panel-head">
        <div>
          <strong>{contact.name}</strong> <span className="muted">{contact.position}</span>{' '}
          {contact.linkedin && (
            <a href={contact.linkedin} target="_blank" rel="noreferrer">
              LinkedIn ↗
            </a>
          )}
          <div className="small">
            {status && <span className="status applied">{status}</span>}{' '}
            {contact.follow_up_due && <span className="cov partial">Follow-up due</span>}
          </div>
        </div>
        <button className="link small" disabled={!!busy} onClick={() => window.confirm(`Remove ${contact.name} and their messages?`) && props.onDelete()}>
          Remove
        </button>
      </div>
      <div className="row">
        <input
          key={contact.email}
          type="email"
          aria-label={`Email for ${contact.name}`}
          placeholder="Email (none found yet)"
          defaultValue={contact.email}
          onBlur={(e) => e.target.value.trim() !== contact.email && onUpdate({ email: e.target.value })}
        />
        <EmailQuality person={contact} />
      </div>
      <div className="row">
        <button className={contact.draft ? 'secondary' : ''} disabled={!!busy || !props.canDraft} onClick={props.onDraft}>
          {drafting ? 'Writing…' : contact.draft ? 'Rewrite messages' : 'Draft messages'}
        </button>
        <button className="secondary" disabled={!!busy} onClick={() => onUpdate({ sent: !contact.sent_at })}>
          {contact.sent_at ? 'Undo sent' : 'Mark as sent'}
        </button>
        {contact.sent_at && (
          <>
            <button className="secondary" disabled={!!busy} onClick={() => onUpdate({ followed_up: !contact.followed_up_at })}>
              {contact.followed_up_at ? 'Undo follow-up' : 'Mark as followed up'}
            </button>
            <button className="secondary" disabled={!!busy} onClick={() => onUpdate({ replied: !contact.replied_at })}>
              {contact.replied_at ? 'Undo reply' : 'They replied'}
            </button>
          </>
        )}
      </div>
      {contact.draft_warnings?.map((w) => (
        <div key={w} className="flag warn">
          {w}
        </div>
      ))}
      {contact.draft && (
        <Messages key={JSON.stringify(contact.draft)} contact={contact} draft={contact.draft} onSave={(draft) => onUpdate({ draft })} />
      )}
    </div>
  )
}

function Messages({ contact, draft, onSave }: { contact: Contact; draft: MessageDraft; onSave: (draft: MessageDraft) => void }) {
  const [text, setText] = useState(draft)
  const [copied, setCopied] = useState<string | null>(null)

  const copy = async (key: keyof MessageDraft) => {
    await navigator.clipboard.writeText(text[key])
    setCopied(key)
    window.setTimeout(() => setCopied(null), 1500)
  }
  const saveIfChanged = () => JSON.stringify(text) !== JSON.stringify(draft) && onSave(text)
  const mailto = (subject: string, body: string) =>
    `mailto:${encodeURIComponent(contact.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
  const over = text.linkedin_note.length > LINKEDIN_NOTE_LIMIT

  const box = (key: keyof MessageDraft, label: string, rows: number, extra?: ReactNode) => (
    <>
      <div className="field-head">
        <span>{label}</span>
        <span>
          {extra}{' '}
          <button className="link small" onClick={() => copy(key)}>
            {copied === key ? 'Copied' : 'Copy'}
          </button>
        </span>
      </div>
      <textarea aria-label={label} rows={rows} value={text[key]} onChange={(e) => setText({ ...text, [key]: e.target.value })} onBlur={saveIfChanged} />
    </>
  )

  return (
    <>
      {box('subject', 'Subject', 1)}
      {box('email', 'Email', 11, contact.email && <a href={mailto(text.subject, text.email)}>Open in email app</a>)}
      {box(
        'linkedin_note',
        'LinkedIn note',
        3,
        <span className={over ? 'over' : 'muted'}>
          {text.linkedin_note.length}/{LINKEDIN_NOTE_LIMIT}
        </span>,
      )}
      {contact.sent_at &&
        box('follow_up', 'Follow-up', 6, contact.email && <a href={mailto(`Re: ${text.subject}`, text.follow_up)}>Open in email app</a>)}
    </>
  )
}
