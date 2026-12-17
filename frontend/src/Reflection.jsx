import React, { useEffect, useRef } from 'react'
import { ArrowUp, CheckCheck, CalendarDays, ArrowRight, Plus, CircleCheck } from 'lucide-react'
import { Entry } from './Journal'

function Message({ role, content }) {
  return <div className={'message ' + role}>
    {role === 'assistant' && <img src="/planet.svg" alt="Pluto" />}
    <div>{content}</div>
  </div>
}

export default function Reflection({ chat, act, journal, open, busy, pending, mutate, draft, setDraft }) {
  const end = useRef(null)
  const input = useRef(null)
  const answers = chat.messages.filter(m => m.role === 'user').length
  const failed = chat.failed && chat.failed !== 'review'
  const locked = !!busy || failed || chat.turns >= chat.limit
  const date = new Date().toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })

  useEffect(() => {
    if (pending || chat.messages.length > 1) end.current?.scrollIntoView({ block: 'nearest' })
    if (!locked && chat.messages.length > 1) input.current?.focus({ preventScroll: true })
  }, [chat, pending, locked])

  function submit(event) {
    event.preventDefault()
    if (!locked && draft.trim()) act('send', draft.trim())
  }

  return <div className="reflection">
    <header className="banner">
      <p><CalendarDays />{date}</p>
      <h1>Daily reflection</h1>
    </header>
    {chat.saved ? <>
      <div className="saved"><CircleCheck /> Saved to memory and history · {answers} {answers === 1 ? 'message' : 'messages'}</div>
      <Entry id={chat.saved} {...{ journal, mutate, busy }} />
      <button className="primary" disabled={!!busy} onClick={() => act('new')}><Plus />New reflection</button>
    </> : <>
      <div className="messages" aria-live="polite">
        {chat.messages.map((m, i) => <Message key={i} {...m} />)}
        {chat.messages.length === 1 && !pending && open.length > 0 &&
          <details><summary>Open commitments from earlier</summary>
            {open.slice().sort((a, b) => b.postponed_count - a.postponed_count).slice(0, 4).map(c => <p key={c.id}>{c.text} <small>{c.source.replaceAll('_', ' ')}
              {c.postponed_count > 0 && ' · carried over ' + c.postponed_count + '×'}</small></p>)}
          </details>}
        {pending && <Message role="user" content={pending} />}
        {busy && <p className="waiting">{busy}</p>}
        {failed && !busy && <div role="alert">{chat.error}
          <div className="actions">
            {chat.failed === 'reply' && <>
              <button onClick={() => act('retry')}>Retry last reply</button>
              <button onClick={() => act('finish')}>Generate reflection anyway</button>
            </>}
            {chat.failed === 'report' && <>
              <button onClick={() => act('finish')}>Retry reflection</button>
              {chat.turns < chat.limit && <button onClick={() => act('continue')}>Keep chatting</button>}
              <button onClick={() => act('factual')}>Use factual reflection</button>
            </>}
            {chat.failed === 'save' && <button onClick={() => act('save')}>Retry saving</button>}
          </div>
        </div>}
        <div ref={end} />
      </div>
      <div className="composer">
        <div className="context">
          {chat.done > 0 && <span><CheckCheck />{chat.done} done</span>}
          {chat.ongoing > 0 && <span>{chat.ongoing} in progress</span>}
          {chat.challenges > 0 && <span>{chat.challenges} challenges</span>}
          {chat.planned && <span>Tomorrow planned</span>}
          {chat.rest && <span>Rest day</span>}
        </div>
        <form onSubmit={submit}>
          <textarea ref={input} disabled={locked} maxLength={32000} rows={2} placeholder="Message Pluto…"
            aria-label="Message Pluto" value={draft} onChange={e => setDraft(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) submit(e)
            }} />
          <button className="primary" aria-label="Send message" disabled={locked || !draft.trim()}><ArrowUp /></button>
        </form>
        <div className="meter">
          <span><span className="pips" aria-hidden>{Array.from({ length: chat.limit }, (_, i) =>
            <i key={i} className={i < chat.turns ? 'used' : ''} />)}</span>{chat.turns} of {chat.limit} messages</span>
          {chat.messages.length > 1 && !failed && <button disabled={!!busy} className={chat.ready ? 'primary' : 'link'}
            onClick={() => act('finish')}>{chat.ready ? 'Finish & generate reflection' : 'Finish early'}<ArrowRight /></button>}
        </div>
      </div>
    </>}
  </div>
}
