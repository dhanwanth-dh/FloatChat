import React, { useEffect, useRef, useState } from 'react'
import { askQuestion, getStatus } from './api'
import Dashboard from './Components/Dashboard'
import Header from './Components/Header'
import vid from './assets/0001-0500.mp4'

const App = () => {
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)
  const [status, setStatus] = useState(undefined) // undefined = not checked yet, null = offline
  const [sessionId] = useState(() => 'session_' + Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join(''))
  const nextId = useRef(0)

  useEffect(() => {
    let timer
    let active = true
    const check = async () => {
      const current = await getStatus().catch(() => null)
      if (!active) return
      setStatus(current)
      // Check often while data is arriving, then only now and again.
      timer = setTimeout(check, !current || current.state === 'loading' || current.refreshing ? 5000 : 60000)
    }
    check()
    return () => { active = false; clearTimeout(timer) }
  }, [])

  const add = (message) => setMessages((prev) => [...prev, { ...message, id: nextId.current++ }])

  const ask = async (prompt) => {
    if (loading) return
    setLoading(true)
    add({ role: 'user', text: prompt })
    try {
      add({ role: 'assistant', result: await askQuestion(prompt, sessionId) })
    } catch (error) {
      add({ role: 'error', text: error.message, prompt })
    } finally {
      setLoading(false)
    }
  }

  return (
    <main className='min-h-dvh flex flex-col'>
      <video autoPlay loop muted playsInline className='-z-100 fixed top-0 left-0 w-full h-full object-cover'>
        <source src={vid} type='video/mp4' />
      </video>
      <img src='/gradient.png' alt='' className='h-full w-full fixed inset-0 -z-10' />
      <Header status={status} onAsk={ask} disabled={loading} />
      <Dashboard messages={messages} loading={loading} onAsk={ask} />
    </main>
  )
}

export default App
