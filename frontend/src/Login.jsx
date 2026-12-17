import React, { useState } from 'react'
import { ArrowRight, Eye, EyeOff, LockKeyhole, Mail, UserRound, ShieldCheck } from 'lucide-react'
import { api } from './api'

export function Brand() {
  return <div className="brand"><img src="/planet.svg" width="42" alt="" />Pluto</div>
}

export default function Login({ hosted, onLogin }) {
  const [signup, setSignup] = useState(false)
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const minimum = hosted ? 6 : 12

  async function submit(event) {
    event.preventDefault()
    const fields = event.currentTarget.elements
    setBusy(true)
    setNotice('')
    setError('')
    try {
      const result = await api('/login', 'POST', {
        username: fields.username.value, password: fields.password.value,
        remember: fields.remember.checked, signup,
      })
      if (result.notice) {
        setNotice(result.notice)
        setSignup(false)
        fields.password.value = ''
      } else onLogin(result)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return <main className="login">
    <section className="landscape">
      <Brand />
      <div className="intro">
        <h1>Space to reflect.<br />Clarity for tomorrow.</h1>
        <p>Your AI journal and accountability coach.</p>
      </div>
    </section>
    <section className="access">
      <form onSubmit={submit}>
        <h2>{signup ? 'Create an account' : 'Welcome back'}</h2>
        <p>{signup ? 'Start your private journal with Pluto.' : 'Sign in to your Pluto journal.'}</p>
        {notice && <div role="status">{notice}</div>}
        <label htmlFor="username">{hosted ? 'Email address' : 'Username'}</label>
        <div className="field">
          {hosted ? <Mail /> : <UserRound />}
          <input id="username" type={hosted ? 'email' : 'text'} autoComplete="username"
            maxLength={hosted ? 254 : 32} placeholder={hosted ? 'you@example.com' : 'Enter your username'} required />
        </div>
        <label htmlFor="password">Password</label>
        <div className="field">
          <LockKeyhole />
          <input id="password" type={visible ? 'text' : 'password'} maxLength={256}
            minLength={signup ? minimum : 1} autoComplete={signup ? 'new-password' : 'current-password'}
            placeholder={signup ? 'At least ' + minimum + ' characters' : 'Enter your password'} required />
          <button type="button" className="icon" aria-label={visible ? 'Hide password' : 'Show password'}
            onClick={() => setVisible(!visible)}>{visible ? <EyeOff /> : <Eye />}</button>
        </div>
        <label className="remember">
          <input type="checkbox" id="remember" defaultChecked />Keep me signed in for 30 days
        </label>
        {error && <div role="alert">{error}</div>}
        <button className="primary" disabled={busy}>
          {busy ? 'Please wait…' : signup ? 'Create account' : 'Sign in'} <ArrowRight />
        </button>
        <div className="switch">{signup ? 'Already have an account?' : 'New to Pluto?'}{' '}
          <button type="button" disabled={busy} className="link" onClick={() => {
            setSignup(!signup)
            setVisible(false)
            setError('')
            setNotice('')
          }}>{signup ? 'Sign in' : 'Create an account'}</button>
        </div>
      </form>
      <small className="privacy"><ShieldCheck />Your journal is private to your account</small>
    </section>
  </main>
}
