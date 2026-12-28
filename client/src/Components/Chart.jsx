import React, { Suspense, lazy, useState } from 'react'

// Plotly is several megabytes, so load it only when a chart is shown.
const Plot = lazy(() => import('./Plot'))

const Figure = ({ figure }) => {
    const [failed, setFailed] = useState(false)
    if (failed) return <p className='text-gray-700'>This chart couldn't be drawn in your browser.</p>
    return (
        <Suspense fallback={<p className='text-gray-600 h-[260px]'>Loading chart…</p>}>
            <Plot figure={figure} onError={(error) => { console.error('Chart failed:', error); setFailed(true) }} />
        </Suspense>
    )
}

const Chart = ({ title, figure }) => figure && (
    <section className='bg-white p-3 sm:p-4 rounded-lg shadow min-w-0 scroll-mt-2'>
        <h3 className='text-base sm:text-lg font-bold mb-3'>{title}</h3>
        <Figure figure={figure} />
    </section>
)

export default Chart
