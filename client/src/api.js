// In production the server also serves this site, so the address is empty (same origin).
const API_URL = (import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? 'http://localhost:8000' : '')).replace(/\/$/, '')

const request = async (path, options = {}, timeout = 45000) => {
    let res
    try {
        res = await fetch(API_URL + path, { ...options, signal: AbortSignal.timeout(timeout) })
    } catch (error) {
        throw new Error(error.name === 'TimeoutError'
            ? 'The server took too long to answer. Please try again.'
            : "Can't reach the FloatChat server. Check that it is running, then try again.", { cause: error })
    }
    if (res.status === 429) throw new Error('Too many questions in a short time. Please wait a minute.')
    if (!res.ok) throw new Error(`The server returned an error (${res.status}). Please try again.`)
    return res.json()
}

export const askQuestion = (prompt, sessionId) => request('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt, session_id: sessionId }),
})

export const getStatus = () => request('/status', {}, 10000)
