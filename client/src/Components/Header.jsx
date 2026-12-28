import React, { useState } from 'react'

const LINKS = [
    { label: 'GLOBE', prompt: 'Show a map of ARGO floats' },
    { label: 'DISASTERS', prompt: 'Any disasters or tsunami alerts?' },
]

// [dot colour, short text, detail shown when there is room]
const describeStatus = (status) => {
    if (status === undefined) return ['bg-blue-400', 'Connecting…']
    if (!status) return ['bg-red-500', 'Server offline']
    const newest = status.latest_profile && `newest ${new Date(status.latest_profile).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`
    return {
        live: ['bg-green-400', `Live: ${status.floats.toLocaleString()} floats`, newest],
        stale: ['bg-yellow-400', 'Feed delayed', newest],
        archive: ['bg-yellow-400', 'Historical data only'],
        loading: ['bg-blue-400', 'Loading live data…'],
        unavailable: ['bg-red-500', 'Live feed unavailable'],
    }[status.state]
}

const Header = ({ status, onAsk, disabled }) => {
    const [open, setOpen] = useState(false)
    const links = LINKS.map(({ label, prompt }) => (
        <button key={label} disabled={disabled} onClick={() => { setOpen(false); onAsk(prompt) }}
            className='min-h-11 px-2 text-white text-base tracking-wider transition-colors hover:text-gray-300 cursor-pointer'>
            {label}
        </button>
    ))
    const [dot, text, detail] = describeStatus(status)

    return (
        <header className='relative flex justify-between items-center gap-x-3 sm:gap-x-6 py-3 short:py-1 safe-x lg:px-10'>
            <h1 className='text-white text-2xl sm:text-3xl lg:text-5xl short:text-2xl font-light m-0'>FloatChat</h1>
            <nav className='hidden md:flex items-center gap-8 lg:gap-12'>{links}</nav>
            <div className='flex items-center gap-1 min-w-0'>
                <p className='flex items-center gap-2 min-w-0 bg-black/60 text-white text-xs sm:text-sm rounded-full px-3 py-1'>
                    <span className={`w-2 h-2 shrink-0 rounded-full ${dot}`} />
                    <span className='truncate'>{text}{detail && <span className='hidden sm:inline'>, {detail}</span>}</span>
                </p>
                <button onClick={() => setOpen(!open)} aria-expanded={open} aria-label='Menu'
                    className='md:hidden shrink-0 w-11 h-11 -mr-2 flex items-center justify-center text-white cursor-pointer'>
                    <svg width='28' height='28' viewBox='0 0 24 24' stroke='currentColor' strokeWidth='2' aria-hidden='true'>
                        <path d={open ? 'M5 5l14 14M19 5L5 19' : 'M4 6h16M4 12h16M4 18h16'} />
                    </svg>
                </button>
            </div>
            {open && (
                <nav className='md:hidden absolute top-full inset-x-4 z-40 p-3 rounded-lg bg-black/95 flex flex-col gap-1 items-stretch'>{links}</nav>
            )}
        </header>
    )
}

export default Header
