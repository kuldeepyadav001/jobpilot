import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, BellOff, CheckCheck, Check } from 'lucide-react'
import { fetchAlerts, markAlertRead, markAllAlertsRead } from '../api/client'

const STATUS_CHIP = {
  offer: 'bg-success/15 text-success border-success/30',
  interview: 'bg-success/15 text-success border-success/30',
  responded: 'bg-info/15 text-info border-info/30',
  viewed: 'bg-ink-faint/15 text-ink-soft border-line-strong',
  applied: 'bg-ink-faint/15 text-ink-soft border-line-strong',
  rejected: 'bg-danger/15 text-danger border-danger/30',
}

function fmtAge(ts) {
  if (!ts) return ''
  const s = Math.floor((Date.now() - new Date(ts).getTime()) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export default function Alerts() {
  const queryClient = useQueryClient()

  const { data: alerts = [], isLoading } = useQuery({
    queryKey: ['alerts'],
    queryFn: () => fetchAlerts({ limit: 100 }),
    refetchInterval: 15000,
  })
  const unread = alerts.filter((a) => !a.read_at).length

  const onReadAll = async () => {
    await markAllAlertsRead()
    queryClient.invalidateQueries({ queryKey: ['alerts'] })
    queryClient.invalidateQueries({ queryKey: ['alert-count'] })
  }

  const onReadOne = async (id) => {
    await markAlertRead(id)
    queryClient.invalidateQueries({ queryKey: ['alerts'] })
    queryClient.invalidateQueries({ queryKey: ['alert-count'] })
  }

  return (
    <div className="space-y-4 max-w-3xl">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-2xl font-bold text-ink">Application Alerts</h2>
          <p className="text-xs text-ink-soft mt-1">
            The status scanner checks your applied jobs on each portal and raises an alert
            whenever one moves — viewed, shortlisted, interview, offer, or rejected.
          </p>
        </div>
        {alerts.length > 0 && (
          <button onClick={onReadAll}
            className="text-xs font-bold rounded-lg px-3 py-2 border border-line text-ink-soft hover:bg-surface2 hover:text-ink transition-colors">
            <CheckCheck className="w-3.5 h-3.5 inline mr-1.5 -mt-px" />
            Mark all read{unread > 0 ? ` (${unread})` : ''}
          </button>
        )}
      </div>

      {isLoading && <p className="text-xs text-ink-faint">Loading alerts…</p>}

      {!isLoading && alerts.length === 0 && (
        <div className="card p-10 text-center">
          <BellOff className="w-8 h-8 text-ink-faint mx-auto mb-3" />
          <p className="text-sm font-semibold text-ink">No alerts yet</p>
          <p className="text-xs text-ink-soft mt-1.5 max-w-sm mx-auto">
            When the scanner detects a status change on one of your applications
            (next daily scan, or run one from Settings), it will show up here.
          </p>
        </div>
      )}

      <div className="space-y-2">
        {alerts.map((a) => {
          const isUnread = !a.read_at
          return (
            <div key={a.id}
              className={`card p-4 flex items-start gap-3 ${isUnread ? 'border-brand/40' : 'opacity-75'}`}>
              <Bell className={`w-4 h-4 mt-0.5 shrink-0 ${isUnread ? 'text-brand' : 'text-ink-faint'}`} />
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-sm font-bold text-ink truncate" title={a.job_title}>{a.job_title}</span>
                  <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full border uppercase ${STATUS_CHIP[a.new_status] || STATUS_CHIP.applied}`}>
                    {a.new_status.replace('_', ' ')}
                  </span>
                </div>
                <p className="text-xs text-ink-soft mt-1">
                  {a.company ? `${a.company} · ` : ''}
                  {a.portal} · {a.old_status ? `${a.old_status.replace('_', ' ')} → ` : ''}
                  {a.portal_note ? <em className="text-ink-faint">“{a.portal_note}”</em> : null}
                </p>
                <p className="text-[11px] text-ink-faint mt-1 num">{fmtAge(a.created_at)}</p>
              </div>
              {isUnread && (
                <button onClick={() => onReadOne(a.id)}
                  className="shrink-0 text-[11px] font-bold rounded-lg px-2.5 py-1.5 border border-line text-ink-soft hover:bg-surface2 hover:text-ink transition-colors"
                  title="Mark as read">
                  <Check className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
