// Only the tab id is stored in JavaScript storage. Authentication uses an HttpOnly cookie.
const tab = sessionStorage.plutoTab ||= crypto.randomUUID()
let session

export function setSession(value) {
  session = value || undefined
}

export async function api(path, method = 'GET', body) {
  const headers = { 'X-Pluto': tab }
  if (session) headers['X-Session'] = session
  if (body) headers['Content-Type'] = 'application/json'
  const response = await fetch('/api' + path, {
    method, headers, body: JSON.stringify(body), cache: 'no-store',
  })
  if (headers['X-Session'] !== session) throw new Error('Session changed.')
  if (response.status === 401) window.dispatchEvent(new Event('expired'))
  const data = await response.json().catch(() => null)
  if (!response.ok) throw new Error(data?.detail || 'Pluto is unavailable. Please try again.')
  return data
}
