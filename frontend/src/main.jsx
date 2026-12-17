import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, ArrowRight, ChartNoAxesCombined, History, House, LogOut,
  NotebookPen, PanelLeftClose, PanelLeftOpen, X,
} from 'lucide-react'
import { api, setSession } from './api'
import Login, { Brand } from './Login'
import Reflection from './Reflection'
import { HistoryPage, Insights } from './Journal'
import './style.css'

const pages = [
  ['Home', House], ['Reflection', NotebookPen], ['History', History], ['Insights', ChartNoAxesCombined],
]

function App() {
  const [account, setAccount] = useState(null)
  const [error, setError] = useState('')

  function identify(result) {
    setSession(result.session)
    setAccount(result)
  }

  useEffect(() => {
    api('/session').then(identify).catch(err => setError(err.message))
    function expired() {
      setSession(null)
      setAccount(previous => ({ ...previous, user: null }))
    }
    window.addEventListener('expired', expired)
    return () => window.removeEventListener('expired', expired)
  }, [])

  if (error) return <main className="center"><Brand /><p role="alert">{error}</p>
    <button onClick={() => location.reload()}>Retry</button></main>
  if (!account) return <main className="center"><Brand />Opening your journal…</main>
  if (!account.user) return <Login hosted={account.hosted} onLogin={identify} />
  return <Workspace name={account.user} signOut={() => identify({ hosted: account.hosted })} />
}

function Workspace({ name, signOut }) {
  const [page, setPage] = useState('Reflection')
  const [sidebarOpen, setSidebarOpen] = useState(() => sessionStorage.plutoSidebar !== 'closed')
  const sidebarLabel = sidebarOpen ? 'Close sidebar' : 'Open sidebar'
  const [journal, setJournal] = useState(null)
  const [chat, setChat] = useState(null)
  const [pending, setPending] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [diagnostics, setDiagnostics] = useState(null)
  const [draft, setDraft] = useState('')
  const open = journal?.commitments.filter(c => ['pending', 'partial', 'postponed'].includes(c.status)) || []

  function go(next) {
    setPage(next)
    setNotice('')
    window.scrollTo(0, 0)
  }

  async function run(work, message = '') {
    setBusy('Please wait…')
    setError('')
    setNotice('')
    try {
      await work()
      setNotice(message)
      return true
    } catch (err) {
      setError(err.message)
      window.scrollTo(0, 0)
      return false
    } finally {
      setBusy('')
      setPending('')
    }
  }

  async function sync(result) {
    while (result.busy) {
      setBusy(result.busy)
      await new Promise(resolve => setTimeout(resolve, 1200))
      result = await api('/reflection')
    }
    if (chat && result.saved && result.saved !== chat.saved) setJournal(await api('/journal'))
    setChat(result)
  }

  function reload() {
    return run(async () => {
      const [data, result] = await Promise.all([api('/journal'), api('/reflection')])
      setJournal(data)
      await sync(result)
      if (result.busy) setJournal(await api('/journal'))
    })
  }

  useEffect(() => { reload() }, [])

  function act(action, text = '') {
    if (busy) return
    if (action === 'new') window.scrollTo(0, 0)
    setPending(text)
    return run(async () => {
      const result = await api('/reflection', 'POST', { action, text, revision: chat.revision })
      if (action === 'send') setDraft('')
      await sync(result)
    })
  }

  function mutate(path, method, data, message) {
    return run(async () => {
      await api(path, method, data)
      setJournal(await api('/journal'))
      if (path === '/entries/' + chat.saved && method === 'DELETE') await sync(await api('/reflection'))
    }, message)
  }

  const shared = { chat, busy, act, mutate, journal, open, go }
  return <div className={sidebarOpen ? 'workspace' : 'workspace sidebar-closed'}>
    <aside>
      <div className="sidebar-heading">
        <Brand />
        <button className="icon sidebar-toggle" title={sidebarLabel} aria-label={sidebarLabel}
          aria-expanded={sidebarOpen} aria-controls="journal-navigation"
          onClick={() => {
            sessionStorage.plutoSidebar = sidebarOpen ? 'closed' : 'open'
            setSidebarOpen(!sidebarOpen)
          }}>
          {sidebarOpen ? <PanelLeftClose /> : <PanelLeftOpen />}
        </button>
      </div>
      <nav id="journal-navigation">{pages.map(([label, Icon]) =>
        <button key={label} aria-current={page === label ? 'page' : undefined}
          onClick={() => go(label)}><Icon />{label}</button>)}</nav>
      {journal && <div className="counts">
        <small>YOUR JOURNAL</small>
        <div>Saved reflections <b>{journal.entries.length}</b></div>
        <div>Open commitments <b>{open.length}</b></div>
      </div>}
      <div className="account">
        <button className="icon" title="Developer diagnostics" aria-label="Developer diagnostics"
          disabled={!!busy} onClick={() => run(async () => setDiagnostics(await api('/diagnostics')))}>
          <Activity /></button>
        <span title={name}>{name}</span>
        <button className="icon" title="Sign out" aria-label="Sign out"
          onClick={() => run(async () => { await api('/logout', 'POST'); signOut() })}><LogOut /></button>
      </div>
    </aside>
    <main className="content">
      {error && <div role="alert">{error} <button onClick={reload} disabled={!!busy}>Reload journal</button></div>}
      {notice && <div role="status">{notice}</div>}
      {(!chat || !journal) && busy && <p role="status">Opening your journal…</p>}
      {chat && journal && <>
        {page === 'Home' && <Home {...shared} />}
        {page === 'Reflection' && <Reflection {...shared} pending={pending} draft={draft} setDraft={setDraft} />}
        {page === 'History' && <HistoryPage {...shared} />}
        {page === 'Insights' && <Insights {...shared} />}
      </>}
    </main>
    {diagnostics && <dialog ref={node => { if (node && !node.open) node.showModal() }}
        onClose={() => setDiagnostics(null)}>
      <button className="icon" aria-label="Close" onClick={() => setDiagnostics(null)}><X /></button>
      <h2>Developer diagnostics</h2>
      <p>{diagnostics.model} · {diagnostics.reasoning || 'default'} reasoning</p>
      <p>{diagnostics.usage.total_calls} calls · {diagnostics.usage.total_tokens} tokens</p>
      <details open={diagnostics.expanded}><summary>Usage and recent API calls</summary>
        <pre>{JSON.stringify(diagnostics.usage, null, 2)}</pre></details>
    </dialog>}
  </div>
}

function Home({ chat, open, journal, go }) {
  const title = chat.saved ? 'View reflection' : chat.messages.length > 1 ? 'Resume reflection' : 'Start daily reflection'
  return <>
    <header className="banner"><p>Pluto</p><h1>Your journal</h1></header>
    <button className="primary" onClick={() => go('Reflection')}>{title}<ArrowRight /></button>
    <section><h2>Open commitments</h2>
      {open.length ? <ul>{open.slice(0, 4).map(c => <li key={c.id}>{c.text}</li>)}</ul> : <p>No open commitments.</p>}
      <button className="link" onClick={() => go('History')}>History and commitments <ArrowRight /></button>
    </section>
    <section><h2>Weekly insights</h2>
      <p>You reflected on {journal.stats.last_7_days} of the last 7 days.</p>
      <button className="link" onClick={() => go('Insights')}>View insights <ArrowRight /></button>
    </section>
  </>
}

createRoot(document.getElementById('root')).render(<App />)
