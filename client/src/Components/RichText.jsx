import React from 'react'

// Renders the small markup the server uses: **bold**, "- " lists and blank lines.
const RichText = ({ text }) => (
    <div className='text-gray-800 leading-relaxed break-words'>
        {text.split('\n').map((line, i) => {
            if (!line.trim()) return <div key={i} className='h-3' />
            const bullet = line.startsWith('- ')
            const parts = (bullet ? line.slice(2) : line).split(/\*\*(.+?)\*\*/g)
            return (
                <p key={i} className={bullet ? 'pl-5 relative before:content-["•"] before:absolute before:left-1' : ''}>
                    {parts.map((part, j) => (j % 2 ? <strong key={j}>{part}</strong> : part))}
                </p>
            )
        })}
    </div>
)

export default RichText
