import React, { useEffect, useRef, useState } from 'react'
import Plotly from 'plotly.js/dist/plotly.min.js'

const NARROW = 520
const isTouch = () => window.matchMedia('(pointer: coarse)').matches

// Fit the server's figure to the space available.
const fit = (figure, width) => {
    const narrow = width < NARROW
    const touch = isTouch()
    const isMap = Boolean(figure.layout.mapbox)
    const height = Math.round(Math.max(260, Math.min(figure.layout.height * (width > 1100 ? 1.25 : 1), window.innerHeight * 0.75)))
    const hasScale = figure.data.some((trace) => trace.marker?.showscale)
    const scale = narrow
        ? { orientation: 'h', x: 0.5, xanchor: 'center', y: 0, yanchor: 'top', len: 1, thickness: 12, ypad: isMap ? 8 : 44 }
        // Leave the top right corner free for the zoom buttons.
        : { thickness: 16, y: 0, yanchor: 'bottom', len: Math.max(0.45, 1 - 130 / height) }

    const data = figure.data.map((trace) => (trace.marker?.showscale
        ? { ...trace, marker: { ...trace.marker, colorbar: { ...trace.marker.colorbar, ...scale, title: { ...trace.marker.colorbar?.title, side: narrow ? 'bottom' : 'top' } } } }
        : trace))
    const layout = {
        ...figure.layout,
        width,
        height,
        autosize: false,
        dragmode: isMap ? 'pan' : touch ? false : 'zoom',
        font: { ...figure.layout.font, size: narrow ? 11 : 12 },
    }
    if (isMap) {
        layout.margin = { l: 0, r: narrow ? 0 : 70, t: 0, b: 0 }
        // The same area needs a lower zoom level to fit a narrower map.
        layout.mapbox = { ...figure.layout.mapbox, zoom: Math.max(0, figure.layout.mapbox.zoom + Math.min(0, Math.log2(width / 800))) }
    } else {
        layout.margin = { ...figure.layout.margin, l: narrow ? 46 : 64, r: hasScale && !narrow ? 80 : 12, b: 50 }
        layout.xaxis = { ...figure.layout.xaxis, automargin: false, title: { ...figure.layout.xaxis?.title, standoff: 8 } }
        layout.yaxis = { ...figure.layout.yaxis, automargin: false, title: { ...figure.layout.yaxis?.title, standoff: 6 } }
    }
    const config = { displaylogo: false, displayModeBar: touch ? isMap : 'hover', scrollZoom: false,
        modeBarButtonsToRemove: ['select2d', 'lasso2d', 'toImage', ...(narrow ? ['zoom2d', 'pan2d', 'autoScale2d'] : [])] }
    return [data, layout, config]
}

// react-plotly.js hangs on maps when a component is unmounted while the map is
// still loading (React StrictMode does this), so draw with Plotly directly.
// Each mount gets its own element, so an abandoned map cannot block the next.
const Plot = ({ figure, onError }) => {
    const host = useRef(null)
    const handleError = useRef(onError)
    const [exploring, setExploring] = useState(false)
    const lockable = Boolean(figure.layout.mapbox) && isTouch()

    useEffect(() => {
        const element = document.createElement('div')
        host.current.append(element)
        let active = true
        let drawn = ''
        let timer
        const fail = (error) => { if (active) handleError.current(error) }
        const draw = () => {
            const width = Math.floor(host.current?.clientWidth || 0)
            const [data, layout, config] = fit(figure, width)
            const size = `${width}x${layout.height}`
            if (!active || !width || size === drawn) return
            drawn = size
            try {
                // Start afresh: updating in place keeps margins measured at the old size.
                Plotly.purge(element)
                Plotly.newPlot(element, data, layout, config).catch(fail)
            } catch (error) {
                fail(error)
            }
        }
        const redraw = () => { clearTimeout(timer); timer = setTimeout(draw, 150) }
        draw()
        // Covers rotation, window resizing, split screen and folding.
        const observer = new ResizeObserver(redraw)
        observer.observe(host.current)
        return () => {
            active = false
            clearTimeout(timer)
            observer.disconnect()
            Plotly.purge(element)
            element.remove()
        }
    }, [figure])

    return (
        <div className='relative'>
            <div ref={host} className='min-h-[260px] overflow-hidden' />
            {/* A live map swallows swipes, which would trap people scrolling past it on a phone. */}
            {lockable && !exploring && (
                <button onClick={() => setExploring(true)} className='absolute inset-0 w-full flex items-start justify-center pt-3 cursor-pointer touch-pan-y'>
                    <span className='bg-black/75 text-white text-sm rounded-full px-4 py-2'>Tap to move the map</span>
                </button>
            )}
            {lockable && exploring && (
                <button onClick={() => setExploring(false)} className='absolute top-2 left-2 min-h-11 bg-black/75 text-white text-sm rounded-full px-4 cursor-pointer'>
                    Done
                </button>
            )}
        </div>
    )
}

export default Plot
