import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchPipelineRuns } from '../api/client'
import { History, ChevronLeft, ChevronRight } from 'lucide-react'

const PAGE_SIZE = 15

const STATUS_STYLES = {
  running: { dot: 'bg-brand animate-pulse', text: 'text-brand', label: 'Running' },
  success: { dot: 'bg-success', text: 'text-success', label: 'Success' },
  error: { dot: 'bg-danger', text: 'text-danger', label: 'Error' },
  interrupted: { dot: 'bg-warn', text: 'text-warn', label: 'Interrupted' },
  stopped: { dot: 'bg-info', text: 'text-info', label: 'Stopped' },
}

function duration(started, finished) {
  if (!started) return ''
  const s = Math.max(0, Math.floor(((finished ? new Date(finished) : new Date()) - new Date(started)) / 1000))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

function fmtTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function StatChip({ label }) {
  return <span className="text-[11px] font-semibold text-ink-soft bg-surface2 border border-line rounded-md px-2 py-0.5">{label}</span>
}

function statChips(r) {
  const s = r.stats || {}
  const chips = []
  if (s.scraped_saved) chips.push(`+${s.scraped_saved} jobs saved`)
  if (s.scored) chips.push(`${s.scored} scored`)
  if (s.duplicates_merged) chips.push(`${s.duplicates_merged} reposts merged`)
  if (s.embedded_jobs) chips.push(`${s.embedded_jobs} embedded`)
  if (s.apply_skipped) chips.push('apply skipped (scheduled)')
  if (s.apply_attempted) {
    chips.push(`${s.applied || 0} applied`)
    if (s.needs_manual) chips.push(`${s.needs_manual} need action`)
    if (s.failed) chips.push(`${s.failed} apply failed`)
  }
  if (s.emails) chips.push(`${s.emails} emails`)
  return chips
}

export default function Runs() {
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState('')

  const { data, isLoading, isError } = useQuery({
    queryKey: ['pipeline-runs', page, status],
    queryFn: () => fetchPipelineRuns({ page, page_size: PAGE_SIZE, status: status || undefined }),
    // Keep refreshing while the newest run is live; settle down otherwise.
    refetchInterval: (query) =>
      query.state.data?.runs?.[0]?.status === 'running' ? 5000 : false,
    retry: false,
  })

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1

  return (
    <div className="space-y-6 max-w-6xl mx-auto pb-12">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 flex-wrap">
        <div>
          <h2 className="text-2xl font-bold text-ink tracking-tight">Run History</h2>
          <p className="text-xs font-semibold text-ink-faint mt-0.5">
            Every pipeline run, newest first · survives restarts
          </p>
        </div>
        <select value={status} onChange={e => { setStatus(e.target.value); setPage(1) }} className="input cursor-pointer w-40">
          <option value="">All Statuses</option>
          <option value="running">Running</option>
          <option value="success">Success</option>
          <option value="error">Error</option>
          <option value="interrupted">Interrupted</option>
          <option value="stopped">Stopped</option>
        </select>
      </div>

      {isLoading ? (
        <div className="space-y-3">
          {[1, 2, 3].map(n => <div key={n} className="card p-5 animate-pulse"><div className="h-4 bg-surface3 rounded w-1/3"></div></div>)}
        </div>
      ) : isError ? (
        <div className="card p-10 text-center">
          <History className="w-10 h-10 text-ink-faint mx-auto mb-3" />
          <h3 className="text-base font-bold text-ink">Couldn't load run history</h3>
          <p className="text-xs text-ink-faint mt-1">Backend offline? Start Docker and retry.</p>
        </div>
      ) : !data?.runs || data.runs.length === 0 ? (
        <div className="card p-10 text-center">
          <History className="w-10 h-10 text-ink-faint mx-auto mb-3" />
          <h3 className="text-base font-bold text-ink">No runs recorded yet</h3>
          <p className="text-xs text-ink-faint mt-1 max-w-sm mx-auto">
            Trigger a pipeline from <a href="#/settings" className="text-brand font-semibold">Settings</a> —
            every run (manual or scheduled) is recorded here.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {data.runs.map(r => {
            const st = STATUS_STYLES[r.status] || STATUS_STYLES.running
            return (
              <div key={r.id} className="card p-5">
                <div className="flex items-start justify-between gap-4 flex-wrap">
                  <div className="flex items-center gap-3 min-w-0">
                    <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${st.dot}`} />
                    <span className={`text-sm font-bold ${st.text}`}>{st.label}</span>
                    <span className={`text-[10px] uppercase font-bold px-2 py-0.5 rounded ${r.trigger === 'scheduled' ? 'bg-surface2 text-ink-faint' : r.trigger === 'status_scan' ? 'bg-info/15 text-info' : 'bg-brand-soft text-brand-strong'}`}>
                      {r.trigger === 'status_scan' ? 'Status scan' : r.trigger}
                    </span>
                    <span className="text-xs font-semibold text-ink-faint num shrink-0">
                      {fmtTime(r.started_at)} · {duration(r.started_at, r.finished_at)}
                    </span>
                  </div>
                  {r.status === 'running' && (
                    <span className="text-xs font-semibold text-brand">{r.last_step || 'working…'}</span>
                  )}
                </div>

                {statChips(r).length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-3">
                    {statChips(r).map((c, i) => <StatChip key={i} label={c} />)}
                  </div>
                )}

                {r.status !== 'running' && r.last_step && (
                  <p className="text-[11px] text-ink-faint mt-2.5 truncate" title={r.last_step}>Last step: {r.last_step}</p>
                )}
                {r.error && (
                  <p className="text-xs font-semibold text-danger mt-2 leading-relaxed" title={r.error}>
                    {r.error.length > 300 ? r.error.slice(0, 300) + '…' : r.error}
                  </p>
                )}
              </div>
            )
          })}

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-2">
              <button disabled={page <= 1} onClick={() => setPage(p => p - 1)}
                className="btn-ghost text-xs disabled:opacity-40">
                <ChevronLeft className="w-3.5 h-3.5" /> Previous
              </button>
              <span className="text-xs font-semibold text-ink-faint num">{data.page} / {totalPages} · {data.total} runs</span>
              <button disabled={page >= totalPages} onClick={() => setPage(p => p + 1)}
                className="btn-ghost text-xs disabled:opacity-40">
                Next <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
