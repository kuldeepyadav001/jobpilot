import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchPipelineStatus, stopPipeline } from '../api/client'
import { Square, Activity } from 'lucide-react'

// The six phases of a pipeline cycle, in order. The current phase is inferred
// from the live step text the backend publishes.
const PHASES = ['Scrape', 'Embed', 'Score', 'Letters', 'Apply', 'Emails']

function phaseFromStep(step) {
  if (!step) return 0
  const s = step.toLowerCase()
  if (s.startsWith('writing cover letter')) return 3
  if (s.startsWith('applying') || s.startsWith('prepared')) return 4
  if (s.startsWith('syncing') || s.startsWith('scanned') || s.startsWith('saving daily')) return 5
  if (s.startsWith('scoring') || s.startsWith('scored')) return 2
  if (s.startsWith('embedding') || s.startsWith('rescoring')) return 1
  return 0 // scraping / start
}

function fmtElapsed(startedAt) {
  if (!startedAt) return ''
  const s = Math.max(0, Math.floor(Date.now() / 1000 - startedAt))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

const KIND_DOT = {
  success: 'bg-success',
  warn: 'bg-warn',
  error: 'bg-danger',
  info: 'bg-ink-faint',
}

export default function LiveRunPanel() {
  const [confirming, setConfirming] = useState(false)
  const [stopping, setStopping] = useState(false)

  const { data } = useQuery({
    queryKey: ['live-run-panel'],
    queryFn: fetchPipelineStatus,
    refetchInterval: 3000,
    retry: false,
  })

  // The Stop-confirm state must not outlive a run (or linger 3s after it ends).
  useEffect(() => {
    if (!data?.running || data?.stop_requested) setConfirming(false)
  }, [data?.running, data?.stop_requested])

  useEffect(() => {
    if (!confirming) return
    const t = setTimeout(() => setConfirming(false), 3500)
    return () => clearTimeout(t)
  }, [confirming])

  if (!data?.running) return null

  // B1: two kinds of live run — the full pipeline (phases apply) and the
  // status scan (read-only; no phases, no apply caps).
  const isScan = data.run_kind === 'status_scan'
  const phase = phaseFromStep(data.step)
  const events = [...(data.events || [])].reverse() // newest first
  const caps = data.apply_today || {}
  const capParts = Object.entries(caps).map(([p, n]) => `${p} ${n}/${data.apply_cap}`)

  const onStop = async () => {
    if (!confirming) {
      setConfirming(true)
      return
    }
    setConfirming(false)
    setStopping(true)
    try {
      await stopPipeline()
    } finally {
      setStopping(false)
    }
  }

  return (
    <div className="card border-brand/40 overflow-hidden">
      <div className="p-4 border-b border-line bg-surface2">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5">
            <Activity className="w-4 h-4 text-brand animate-pulse" />
            <span className="text-sm font-bold text-ink">{isScan ? 'Status scan running' : 'Pipeline running'}</span>
            <span className="text-xs font-semibold text-ink-faint num">{fmtElapsed(data.started_at)}</span>
            {data.stop_requested && (
              <span className="text-[11px] font-bold text-warn bg-warn/10 border border-warn/30 rounded-md px-2 py-0.5">
                Stopping at next safe point…
              </span>
            )}
          </div>
          <button onClick={onStop} disabled={data.stop_requested || stopping}
            className={`text-xs font-bold rounded-lg px-3 py-1.5 transition-colors disabled:opacity-50 ${
              confirming ? 'bg-danger text-white' : 'bg-danger/10 text-danger border border-danger/30 hover:bg-danger/20'
            }`}>
            <Square className="w-3 h-3 inline mr-1.5 -mt-px" />
            {confirming ? 'Click again to confirm stop' : 'Stop run'}
          </button>
        </div>

        {/* Phase stepper (pipeline runs only — a scan has no phases) */}
        {!isScan && (
          <div className="flex items-center gap-1.5 mt-3.5">
            {PHASES.map((p, i) => (
              <div key={p} className="flex items-center gap-1.5 flex-1 min-w-0">
                <div className={`h-1.5 rounded-full flex-1 ${
                  i < phase ? 'bg-brand/50' : i === phase ? 'bg-brand animate-pulse' : 'bg-surface3'
                }`} />
                <span className={`text-[10px] font-bold whitespace-nowrap ${
                  i === phase ? 'text-brand' : i < phase ? 'text-ink-soft' : 'text-ink-faint'
                }`}>{p}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="p-4">
        <p className="text-xs font-semibold text-ink mb-2.5 truncate" title={data.step}>{data.step || 'Starting…'}</p>
        <div className="max-h-44 overflow-y-auto space-y-1 pr-1">
          {events.map((e, i) => (
            <div key={`${e.at}-${i}`} className="flex items-start gap-2 text-xs">
              <span className={`w-1.5 h-1.5 rounded-full mt-1.5 shrink-0 ${KIND_DOT[e.kind] || KIND_DOT.info}`} />
              <span className={e.kind === 'error' ? 'text-danger font-semibold'
                : e.kind === 'warn' ? 'text-warn font-semibold'
                : e.kind === 'success' ? 'text-success font-semibold'
                : 'text-ink-soft'}>
                {e.msg}
              </span>
            </div>
          ))}
        </div>
        {!isScan && capParts.length > 0 && (
          <p className="text-[11px] font-semibold text-ink-faint mt-3 pt-2.5 border-t border-line">
            Today's applications: {capParts.join(' · ')}
          </p>
        )}
      </div>
    </div>
  )
}
