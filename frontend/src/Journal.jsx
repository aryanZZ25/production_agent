import React, { useEffect, useState } from 'react'
import { Archive, Check, Clock, Pencil, Plus, Trash2, X, ArrowRight, ChartNoAxesCombined } from 'lucide-react'
import { api } from './api'

const reportSections = {
  actual_accomplishments: 'Completed work', work_in_progress: 'Work in progress',
  challenges_and_distractions: 'Challenges and distractions', previous_commitment_review: 'Commitment review',
  time_spent: 'Recorded time', lessons_learned: 'Lessons learned', important_observations: 'Observations',
  commitments_to_track: 'Confirmed commitments',
}

const weeklySections = {
  goal_and_completion_trends: 'Goal and completion trends', recurring_bottlenecks: 'Recurring bottlenecks',
  postponed_patterns: 'Postponed tasks', distraction_and_habit_shifts: 'Distractions and habits',
  weekly_improvements: 'What to try next week',
}

function List({ title, items }) {
  if (!items?.length) return null
  return <div className="list"><h3>{title}</h3><ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul></div>
}

function EditForm({ entry, cancel, save, busy }) {
  const report = entry.responses.report
  const fields = {
    summary: ['Daily overview', entry.summary],
    wins: ['Accomplishments', report ? report.actual_accomplishments?.join('\n') : entry.wins],
    ...(report && { progress: ['Work in progress', report.work_in_progress?.join('\n')] }),
    challenges: ['Challenges and distractions', report ? report.challenges_and_distractions?.join('\n') : entry.challenges],
    focus: report ? ['Tomorrow’s commitments', report.commitments_to_track?.join('\n')] : ['Tomorrow’s focus', entry.focus],
  }
  return <form className="edit" onSubmit={e => {
    e.preventDefault()
    save(Object.fromEntries(new FormData(e.currentTarget)))
  }}>
    {report && <small>Use one line per item in each list.</small>}
    {Object.entries(fields).map(([key, [label, value]]) =>
      <label key={key}>{label}<textarea rows={3} name={key} defaultValue={value} maxLength={32000} /></label>)}
    <div className="actions">
      <button disabled={busy} className="primary">Save changes</button>
      <button type="button" onClick={cancel}>Cancel</button>
    </div>
  </form>
}

export function Entry({ id, journal, mutate, busy, close }) {
  const [entry, setEntry] = useState(null)
  const [error, setError] = useState('')
  const [mode, setMode] = useState('')
  const path = '/entries/' + id

  useEffect(() => {
    let active = true
    api(path).then(data => { if (active) { setEntry(data); setError('') } }).catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [path, journal])

  if (error) return <div role="alert">{error} <button onClick={() => location.reload()}>Reload</button></div>
  if (!entry) return <p>Opening entry…</p>
  if (mode === 'edit') return <EditForm entry={entry} busy={!!busy} cancel={() => setMode('')}
    save={async changes => { if (await mutate(path, 'PUT', changes, 'Changes saved.')) setMode('') }} />

  const { report, conversation } = entry.responses
  const linked = journal.commitments.filter(c => c.reflection_id === id)
  return <article>
    <h2>Daily overview</h2>
    <p>{entry.summary}</p>
    {report ? <>
      {Object.entries(reportSections).map(([key, title]) => <List key={key} title={title} items={report[key]} />)}
      {report.tomorrow_action_plan?.length > 0 && <div className="plan">
        <h3>Pluto’s recommendations</h3>
        {report.tomorrow_action_plan.map((item, i) => <p key={i}>
          <strong>{item.action}</strong> {item.estimated_duration}
          {item.rationale && <small>{item.rationale}</small>}
        </p>)}
      </div>}
    </> : [['Wins', entry.wins], ['Challenges', entry.challenges], ['Tomorrow’s focus', entry.focus]]
      .map(([title, value]) => <div key={title}><h3>{title}</h3><p>{value}</p></div>)}
    {linked.length > 0 && <details><summary>Commitment status</summary>
      {linked.map(c => <p key={c.id}>{c.text} · {c.status}</p>)}</details>}
    {conversation && <details><summary>View conversation</summary><p>{conversation}</p></details>}
    {mode === 'delete' ? <div role="alert">Permanently delete this journal entry?
      <div className="actions">
        <button className="danger" disabled={!!busy} onClick={async () => {
          if (await mutate(path, 'DELETE', null, 'Entry deleted.')) close()
        }}>Delete</button>
        <button onClick={() => setMode('')}>Cancel</button>
      </div>
    </div> : <div className="actions">
      <button onClick={() => setMode('edit')}><Pencil />Edit entry</button>
      {close && <button onClick={() => setMode('delete')}><Trash2 />Delete entry</button>}
    </div>}
  </article>
}

function Commitments({ open, mutate, busy }) {
  const [confirm, setConfirm] = useState(null)
  const [expanded, setExpanded] = useState(!open.length)
  async function add(event) {
    event.preventDefault()
    const form = event.currentTarget
    if (await mutate('/commitments', 'POST', Object.fromEntries(new FormData(form)), 'Added to your commitments.')) form.reset()
  }

  return <details className="commitments" open={expanded} onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>Active commitments and goals ({open.length})</summary>
    <form onSubmit={add}>
      <input aria-label="New commitment or goal" name="text" placeholder="What will you work on?" maxLength={2000} required />
      <select aria-label="Type" name="kind"><option value="commitment">Commitment</option><option value="goal">Goal</option></select>
      <button className="primary" disabled={!!busy}><Plus />Add</button>
    </form>
    {open.map(c => {
      const path = '/commitments/' + c.id
      const change = status => mutate(path, 'PATCH', { status }, 'Commitment updated.')
      return <div className="task" key={c.id}>
        <div>{c.text}<small>{c.source === 'user_commitment' ? 'Commitment' : 'Unfinished task'} · {c.status}
          {c.postponed_count > 0 && ' · carried over ' + c.postponed_count + '×'}</small></div>
        <div className="actions">
          {confirm === c.id ? <>
            <button disabled={!!busy} className="danger" onClick={() => mutate(path, 'DELETE', null, 'Commitment deleted.')}>Confirm delete</button>
            <button onClick={() => setConfirm(null)}>Cancel</button>
          </> : <>
            <button disabled={!!busy} onClick={() => change('completed')}><Check />Done</button>
            <button disabled={!!busy} onClick={() => change('postponed')}><Clock />Postpone</button>
            <button disabled={!!busy} onClick={() => change('dropped')}><X />Drop</button>
            <button className="icon" aria-label="Delete commitment" onClick={() => setConfirm(c.id)}><Trash2 /></button>
          </>}
        </div>
      </div>
    })}
  </details>
}

export function HistoryPage(props) {
  const { journal, go } = props
  const [selected, setSelected] = useState(null)
  let month = ''
  return <>
    <header><h1>History</h1><p>{journal.entries.length} saved {journal.entries.length === 1 ? 'reflection' : 'reflections'}</p></header>
    <Commitments {...props} />
    {!journal.entries.length && <section><h2>No reflections yet</h2>
      <button className="link" onClick={() => go('Reflection')}>Start a reflection <ArrowRight /></button></section>}
    {journal.entries.map(row => {
      const date = new Date(row.date)
      const current = isNaN(date) ? 'Undated' : date.toLocaleString('en', { month: 'long', year: 'numeric' })
      const first = current !== month
      month = current
      const expanded = selected === row.id
      return <div key={row.id}>
        {first && <h2 className="month">{month}</h2>}
        <button className="entry" aria-expanded={expanded} onClick={() => setSelected(expanded ? null : row.id)}>
          <div><small>{isNaN(date) ? row.date : date.toLocaleString('en', {
            weekday: 'long', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
          })}</small>{!expanded && row.summary}</div>
          {expanded ? <X /> : <ArrowRight />}
        </button>
        {expanded && <Entry {...props} id={row.id} close={() => setSelected(null)} />}
      </div>
    })}
  </>
}

export function Insights({ journal, chat, act, busy, mutate, go }) {
  const s = journal.stats
  const c = s.commitment_stats
  const tracked = [...s.active_goals, ...s.active_projects]
  return <>
    <header><h1>Insights</h1><p>Habits and commitment trends</p></header>
    <div className="stats">
      <div>Reflections<b>{s.total_reflections}</b><small>{s.unique_days_tracked} distinct {s.unique_days_tracked === 1 ? 'day' : 'days'}</small></div>
      <div>Day streak<b>{s.current_streak}</b><small>Best streak · {s.longest_streak}</small></div>
      <div>Completion<b>{c.completion_rate == null ? '—' : c.completion_rate + '%'}</b>
        <small>{c.resolved ? c.resolved_denominator : c.overall_denominator}</small></div>
    </div>
    <section>
      <h2>Weekly review</h2>
      {s.has_sufficient_data ? <>
        {chat.failed && chat.failed !== 'review' && <p>Resolve the error in your daily reflection to continue.</p>}
        {chat.failed === 'review' && <div role="alert">{chat.error}</div>}
        {chat.review && <>
          <p>{chat.review.executive_summary}</p>
          {Object.entries(weeklySections).map(([key, title]) => <List key={key} title={title} items={chat.review[key]} />)}
        </>}
        <button className="primary" disabled={!!busy || !!chat.failed && chat.failed !== 'review'} onClick={() => act('review')}>
          <ChartNoAxesCombined />{busy || (chat.review ? 'Refresh analysis' : 'Generate weekly review')}
        </button>
      </> : <>
        <p>Save reflections on two different days to unlock your review. You’ve recorded {s.unique_days_tracked} of 2 days.</p>
        <button className="link" onClick={() => go('Reflection')}>Go to reflection <ArrowRight /></button>
      </>}
    </section>
    <section>
      <h2>Reflection and follow-through</h2>
      <p>You reflected on {s.last_7_days} of the last 7 days and {s.prev_7_days} of the previous 7.</p>
      {s.rest_days > 0 && <p>Rest days logged · {s.rest_days}</p>}
      {c.total > 0 && <p>{c.total} {c.total === 1 ? 'commitment' : 'commitments'} · {c.completed} completed · {c.partial} partial · {c.postponed} postponed · {c.pending} pending · {c.dropped} dropped</p>}
      {c.open_incomplete_tasks > 0 && <p>Unfinished tasks carried over · {c.open_incomplete_tasks}</p>}
      <List title="Repeatedly postponed" items={s.repeatedly_postponed.map(t => t.text + ' · ' + t.postponed_count + '× · ' + t.status)} />
      {['challenges', 'distractions'].map(kind => {
        const recurring = s['recurring_' + kind]
        const items = recurring.length ? recurring : s['all_' + kind]
        return <List key={kind} title={(recurring.length ? 'Recurring ' : 'Logged ') + kind}
          items={items.map(i => i.content + ' · ' + i.distinct_days + (i.distinct_days === 1 ? ' day' : ' days'))} />
      })}
    </section>
    {tracked.length > 0 && <section><h2>Tracked projects and goals</h2>
      {tracked.map(item => <div className="task" key={item.id}>
        <div>{item.content}<small>{item.kind} · {item.distinct_days} {item.distinct_days === 1 ? 'day' : 'days'}</small></div>
        <button disabled={!!busy} onClick={() => mutate('/memory/' + item.id, 'DELETE', null, 'Archived.')}><Archive />Archive</button>
      </div>)}
    </section>}
  </>
}
