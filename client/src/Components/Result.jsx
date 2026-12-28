import React from 'react'
import Chart from './Chart'
import RichText from './RichText'

const Card = ({ title, children }) => (
    <section className='bg-white p-4 sm:p-5 rounded-lg shadow'>
        <h3 className='text-lg font-bold mb-3'>{title}</h3>
        {children}
    </section>
)

const LEVELS = {
    Warning: 'border-red-600 bg-red-50',
    Threat: 'border-red-600 bg-red-50',
    Red: 'border-red-600 bg-red-50',
    Advisory: 'border-orange-500 bg-orange-50',
    Orange: 'border-orange-500 bg-orange-50',
    Watch: 'border-yellow-500 bg-yellow-50',
}

const Item = ({ item }) => (
    <li className={`py-2 pl-3 border-l-4 ${LEVELS[item.level] || 'border-gray-300'}`}>
        {item.url
            ? <a href={item.url} target='_blank' rel='noreferrer' className='underline font-semibold break-words inline-block py-1'>{item.title}</a>
            : item.title}
        {item.detail && <span className='block text-sm text-gray-600'>{item.detail}</span>}
    </li>
)

const formatDate = (value) => (/^\d{4}$/.test(value) ? value : new Date(value).toLocaleDateString(undefined, { dateStyle: 'medium' }))

const Result = ({ result }) => (
    <div className='space-y-4'>
        <section className='bg-white p-4 sm:p-5 rounded-lg shadow border-l-4 border-blue-600'>
            <RichText text={result.summary} />
            {result.sources.length > 0 && (
                <p className='mt-4 pt-3 border-t border-gray-200 text-sm text-gray-600'>
                    Source:{' '}
                    {result.sources.map((s, i) => (
                        <React.Fragment key={s.title}>
                            {i > 0 && '; '}
                            <a href={s.url} target='_blank' rel='noreferrer' className='underline'>{s.provider}</a>
                            {s.as_of && `, data to ${formatDate(s.as_of)}`}
                        </React.Fragment>
                    ))}
                </p>
            )}
        </section>
        {result.tiles.length > 0 && (
            <section className='bg-white p-3 sm:p-4 rounded-lg shadow grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] gap-2 sm:gap-3'>
                {result.tiles.map(({ label, value }) => (
                    <div key={label} className='p-3 bg-gray-50 rounded'>
                        <p className='text-sm text-gray-600'>{label}</p>
                        <p className='text-base sm:text-lg font-bold break-words'>{value}</p>
                    </div>
                ))}
            </section>
        )}
        {result.groups?.map((group) => (
            <Card key={group.title} title={group.title}>
                <ul className='space-y-2 text-gray-800'>
                    {group.items.map((item) => <Item key={(item.url || '') + item.title} item={item} />)}
                </ul>
            </Card>
        ))}
        {result.issues?.length > 0 && (
            <Card title='Unusual readings'>
                {result.issues.map((issue) => (
                    <p key={issue.type} className='mb-2 text-gray-800'>{issue.message} ({issue.value}).</p>
                ))}
            </Card>
        )}
        {result.charts.length > 0 && (
            <div className='grid lg:grid-cols-2 gap-4'>
                {result.charts.map(({ title, figure }, i) => (
                    <div key={title} className={`min-w-0 ${i === 0 && result.charts.length % 2 ? 'lg:col-span-2' : ''}`}>
                        <Chart title={title} figure={figure} />
                    </div>
                ))}
            </div>
        )}
    </div>
)

export default Result
