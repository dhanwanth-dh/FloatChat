import React, { useEffect, useRef, useState } from 'react'
import Result from './Result'

const EXAMPLES = [
    'Surface temperature in the Indian Ocean',
    'How has the Atlantic warmed since 1950?',
    'Show a map of ocean currents near Japan',
    'Where are the highest waves now?',
    'How much Arctic sea ice is there?',
    'Compare oxygen in the Arabian Sea and Bay of Bengal',
    'Is there coral bleaching in the Coral Sea?',
    'What data do you have?',
]

const Dashboard = ({ messages, loading, onAsk }) => {
    const [prompt, setPrompt] = useState('')
    const latest = useRef(null)

    useEffect(() => {
        latest.current?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
    }, [messages.length])

    const submit = (event) => {
        event.preventDefault()
        if (!prompt.trim() || loading) return
        onAsk(prompt.trim())
        setPrompt('')
    }

    const lastQuestion = messages.findLastIndex((m) => m.role === 'user')

    return (
        <div className='flex-1 flex flex-col w-full max-w-5xl 2xl:max-w-7xl mx-auto safe-x'>
            <div className='flex-1 space-y-4 py-4 short:py-2' aria-live='polite'>
                {messages.length === 0 && (
                    <div className='pt-[6dvh] md:pt-[14dvh] short:pt-0 text-center text-white'>
                        <h2 className='text-2xl md:text-3xl font-light mb-6 short:mb-3 text-balance'>Ask about the ocean right now</h2>
                        <div className='flex flex-wrap justify-center gap-2'>
                            {EXAMPLES.map((text) => (
                                <button key={text} onClick={() => onAsk(text)}
                                    className='min-h-11 bg-white/90 hover:bg-white text-gray-900 rounded-3xl px-4 py-2 text-sm cursor-pointer'>
                                    {text}
                                </button>
                            ))}
                        </div>
                    </div>
                )}
                {messages.map((message, i) => (
                    <div key={message.id} ref={i === lastQuestion ? latest : null} className='scroll-mt-4'>
                        {message.role === 'user' && (
                            <p className='ml-auto w-fit max-w-[85%] bg-blue-600 text-white rounded-2xl px-4 py-2 break-words'>{message.text}</p>
                        )}
                        {message.role === 'assistant' && <Result result={message.result} />}
                        {message.role === 'error' && (
                            <div role='alert' className='bg-red-50 border-l-4 border-red-600 rounded-lg p-4 text-red-900'>
                                {message.text}{' '}
                                <button onClick={() => onAsk(message.prompt)} disabled={loading} className='underline cursor-pointer min-h-11 px-2'>Try again</button>
                            </div>
                        )}
                    </div>
                ))}
                {loading && <p className='w-fit bg-white rounded-2xl px-4 py-2 text-gray-700'>Checking the latest data…</p>}
            </div>

            <form onSubmit={submit} className='sticky bottom-0 z-10 flex gap-2 pt-3 short:pt-2 safe-bottom -mx-2 px-2 rounded-t-2xl bg-neutral-900'>
                <input
                    type='text'
                    value={prompt}
                    maxLength={1000}
                    onChange={(e) => setPrompt(e.target.value)}
                    aria-label='Your question'
                    placeholder='Ask about the ocean'
                    enterKeyHint='send'
                    autoComplete='off'
                    className='bg-white rounded-full w-full min-w-0 h-12 short:h-11 text-base border-2 border-gray-300 px-4 shadow-lg'
                />
                <button type='submit' disabled={loading || !prompt.trim()}
                    className='bg-blue-600 hover:bg-blue-700 text-white rounded-full px-5 sm:px-6 h-12 short:h-11 shadow-lg cursor-pointer disabled:bg-gray-500 disabled:cursor-default'>
                    Ask
                </button>
            </form>
        </div>
    )
}

export default Dashboard
