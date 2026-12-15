import { useState, useMemo, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { DragDropContext, Droppable, Draggable } from '@hello-pangea/dnd'
import { fetchApplications, updateAppStatus, updateAppNotes, fetchPipelineStatus } from '../api/client'
import LiveRunPanel from '../components/LiveRunPanel'
import { Search, X, Save, ExternalLink, Check, LayoutGrid, Camera } from 'lucide-react'

const ALL_COLUMNS = [
  { id: 'applied', title: 'Applied', color: 'border-brand', accent: 'text-brand' },
  { id: 'viewed', title: 'Viewed', color: 'border-info', accent: 'text-info' },
  { id: 'responded', title: 'Responded', color: 'border-info', accent: 'text-info' },
  { id: 'interview', title: 'Interview', color: 'border-success', accent: 'text-success' },
  { id: 'offer', title: 'Offer', color: 'border-success', accent: 'text-success' },
  { id: 'rejected', title: 'Rejected', color: 'border-danger', accent: 'text-danger' },
  { id: 'pending', title: 'Pending', color: 'border-line-strong', accent: 'text-ink-soft' },
  { id: 'needs_manual_action', title: 'Needs Action', color: 'border-warn', accent: 'text-warn' },
  { id: 'failed', title: 'Failed', color: 'border-danger', accent: 'text-danger' },
]

const STATUS_ACCENT = {
  applied: 'border-brand', viewed: 'border-info', responded: 'border-info',
  interview: 'border-success', offer: 'border-success', rejected: 'border-danger',
  pending: 'border-line-strong', needs_manual_action: 'border-warn', failed: 'border-danger',
}

// Default visible columns (you can toggle any off in the 'Columns' menu).
const DEFAULT_VISIBLE = ['applied', 'viewed', 'responded', 'interview', 'offer', 'rejected', 'needs_manual_action', 'failed']

// Why an application is not a clean "applied" (mirrors backend REASON_LABELS).
const REASON_LABELS = {
  ok: 'No problem',
  not_logged_in: 'Not logged in — refresh the cookie',
  no_apply_button: 'No apply button found on the page',
  external_redirect: 'Applies on an external site (company / LinkedIn)',
  no_submit: 'No final submit button found',
  not_confirmed: 'Submitted but could not confirm success',
  unsupported_portal: 'This portal has no supported auto-apply',
  recaptcha: 'A reCAPTCHA challenge blocked it',
  no_recipient_email: 'No recruiter email found',
  email_send_failed: 'Failed to send the email',
  error: 'An error occurred',
}

function loadVisible() {
  try {
    const raw = localStorage.getItem('jobpilot-kanban-cols')
    if (raw) return JSON.parse(raw)
  } catch {}
  return DEFAULT_VISIBLE
}

export default function Kanban() {
  const queryClient = useQueryClient()
  const [selectedApp, setSelectedApp] = useState(null)
  const [query, setQuery] = useState('')
  const [notesDraft, setNotesDraft] = useState({})
  const [visible, setVisible] = useState(loadVisible)
  const [colMenuOpen, setColMenuOpen] = useState(false)

  useEffect(() => {
    localStorage.setItem('jobpilot-kanban-cols', JSON.stringify(visible))
  }, [visible])

  const tidyVisible = useMemo(() => ALL_COLUMNS.filter(c => visible.includes(c.id)), [visible])

  // A4 live tracking: while a run is active, refresh the board every 5s so new
  // "Applied" / "Needs Action" cards (with their reason + screenshot) appear as
  // the run creates them.
  const { data: live } = useQuery({ queryKey: ['kanban-live-run'], queryFn: fetchPipelineStatus, refetchInterval: 5000, retry: false })

  const { data: applications = [], isLoading } = useQuery({
    queryKey: ['applications'],
    queryFn: fetchApplications,
    refetchInterval: live?.running ? 5000 : false,
  })

  const statusMutation = useMutation({
    mutationFn: ({ id, status }) => updateAppStatus(id, status),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['applications'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      if (selectedApp && selectedApp.id === data.id) setSelectedApp(data)
    },
  })
  const notesMutation = useMutation({
    mutationFn: ({ id, notes }) => updateAppNotes(id, notes),
    onSuccess: (data) => { if (selectedApp && selectedApp.id === data.id) setSelectedApp(data) },
  })

  const onDragEnd = (result) => {
    const { destination, source, draggableId } = result
    if (!destination) return
    if (destination.droppableId === source.droppableId && destination.index === source.index) return
    statusMutation.mutate({ id: parseInt(draggableId, 10), status: destination.droppableId })
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return applications
    return applications.filter(a =>
      (a.job_title || '').toLowerCase().includes(q) || (a.company_name || '').toLowerCase().includes(q) || (a.method || '').toLowerCase().includes(q))
  }, [applications, query])

  const toggleCol = (id) => {
    setVisible(prev => prev.includes(id) ? prev.filter(c => c !== id) : [...prev, id])
  }

  if (isLoading) return <p className="text-ink-soft">Loading Kanban pipeline...</p>

  const cols = tidyVisible.length ? tidyVisible : ALL_COLUMNS

  return (
    <div className="h-[calc(100vh-120px)] flex flex-col relative">
      <div className="flex items-center justify-between mb-4 gap-4 flex-wrap">
        <div className="flex items-center gap-3">
          <h2 className="text-2xl font-bold text-ink shrink-0">Application Pipeline</h2>
          <span className="text-sm text-ink-faint">{filtered.length} apps</span>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-60">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-ink-faint" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter jobs, companies…"
              className="input w-full pl-9 pr-9" />
            {query && <button onClick={() => setQuery('')} className="absolute right-3 top-1/2 -translate-y-1/2 text-ink-faint hover:text-ink"><X className="w-4 h-4" /></button>}
          </div>

          {/* Column visibility menu */}
          <div className="relative">
            <button onClick={() => setColMenuOpen(o => !o)} className="btn-ghost" title="Toggle columns">
              <LayoutGrid className="w-4 h-4" /> Columns
            </button>
            {colMenuOpen && (
              <div className="absolute right-0 mt-2 z-20 card p-3 w-56 shadow-xl">
                <p className="label mb-2">Show / hide columns</p>
                <div className="space-y-1">
                  {ALL_COLUMNS.map(c => (
                    <label key={c.id} className="flex items-center gap-2.5 text-xs font-semibold text-ink cursor-pointer hover:bg-surface2 rounded-md px-2 py-1.5">
                      <input type="checkbox" checked={visible.includes(c.id)} onChange={() => toggleCol(c.id)}
                        className="accent-[var(--brand)]" />
                      <span className={`w-2.5 h-2.5 rounded-full border ${c.color}`} />
                      {c.title}
                    </label>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <LiveRunPanel />

      <DragDropContext onDragEnd={onDragEnd}>
        <div className="flex gap-3 flex-1 overflow-x-auto pb-2">
          {cols.map((col) => {
            const colApps = filtered.filter((a) => a.status === col.id)
            return (
              <div key={col.id} className="shrink-0 w-[240px] bg-surface2 border border-line rounded-xl flex flex-col h-full">
                <div className={`px-3 py-2 border-b border-line border-t-2 rounded-t-xl ${col.color} flex justify-between items-center`}>
                  <span className="font-semibold text-sm text-ink flex items-center gap-2">
                    <span className={`w-2.5 h-2.5 rounded-full border ${col.color}`} />
                    {col.title}
                  </span>
                  <span className="text-xs bg-surface text-ink-soft px-2 py-0.5 rounded-full">{colApps.length}</span>
                </div>
                <Droppable droppableId={col.id}>
                  {(provided, snapshot) => (
                    <div ref={provided.innerRef} {...provided.droppableProps}
                      className={`p-2 flex-1 overflow-y-auto space-y-2 transition-colors rounded-b-xl ${snapshot.isDraggingOver ? 'bg-brand-soft/60' : ''}`}>
                      {colApps.map((app, index) => (
                        <Draggable key={app.id} draggableId={String(app.id)} index={index}>
                          {(provided, snapshot) => (
                            <div ref={provided.innerRef} {...provided.draggableProps} {...provided.dragHandleProps}
                              onClick={() => { setSelectedApp(app); setNotesDraft({ [app.id]: app.notes || '' }) }}
                              className={`bg-surface border ${STATUS_ACCENT[app.status] || 'border-line'} rounded-lg p-3 text-xs shadow-sm hover:border-brand transition cursor-pointer group ${snapshot.isDragging ? 'shadow-lg border-brand' : ''}`}>
                              <div className="flex items-start justify-between gap-1 mb-1">
                                <p className="font-bold text-ink line-clamp-1">
                                  <span className={`inline-block align-middle mr-1.5 text-[9px] font-bold px-1.5 py-0.5 rounded ${app.job_type === 'internship' ? 'bg-warn-soft text-warn' : 'bg-brand-soft text-brand-strong'}`} title={app.job_type === 'internship' ? 'Internship' : 'Job'}>{app.job_type === 'internship' ? 'I' : 'J'}</span>
                                  {app.job_title}
                                </p>
                                {app.job_url && (
                                  <a href={app.job_url} target="_blank" rel="noopener noreferrer"
                                    onClick={(e) => e.stopPropagation()} title="Open job on portal"
                                    className="p-1 -m-1 rounded text-ink-faint hover:text-brand hover:bg-brand-soft transition shrink-0">
                                    <ExternalLink className="w-3.5 h-3.5" />
                                  </a>
                                )}
                              </div>
                              <p className="text-ink-soft mb-2">{app.company_name}</p>
                              <div className="flex justify-between items-center text-[10px] text-ink-faint pt-1 border-t border-line">
                                <span className="uppercase">{app.method}</span>
                                <span>{new Date(app.applied_at).toLocaleDateString()}</span>
                              </div>
                              {app.status === 'needs_manual_action' && (
                                <div className="flex gap-1.5 pt-2" onClick={(e) => e.stopPropagation()}>
                                  {app.job_url && (
                                    <a href={app.job_url} target="_blank" rel="noopener noreferrer"
                                      className="flex-1 inline-flex items-center justify-center gap-1 px-1.5 py-1 bg-brand text-white rounded-md text-[10px] font-bold hover:bg-brand-strong transition">
                                      <ExternalLink className="w-3 h-3" /> Apply
                                    </a>
                                  )}
                                  <button onClick={() => statusMutation.mutate({ id: app.id, status: 'applied' })}
                                    className="flex-1 inline-flex items-center justify-center gap-1 px-1.5 py-1 bg-success/15 text-success rounded-md text-[10px] font-bold hover:bg-success/25 transition">
                                    <Check className="w-3 h-3" /> Done
                                  </button>
                                </div>
                              )}
                            </div>
                          )}
                        </Draggable>
                      ))}
                      {provided.placeholder}
                    </div>
                  )}
                </Droppable>
              </div>
            )
          })}
        </div>
      </DragDropContext>

      {selectedApp && (
        <div className="fixed inset-0 bg-black/60 dark:bg-black/75 flex items-center justify-center z-50 p-4 backdrop-blur-sm">
          <div className="card w-full max-w-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="p-5 border-b border-line flex justify-between items-start bg-surface2">
              <div>
                <span className="text-xs uppercase font-mono tracking-wider text-brand">Application Details</span>
                <h3 className="text-xl font-bold text-ink mt-1">{selectedApp.job_title}</h3>
                <p className="text-sm text-ink-soft">{selectedApp.company_name}</p>
              </div>
              <button onClick={() => setSelectedApp(null)} className="text-ink-faint hover:text-ink text-xl font-bold bg-surface3 hover:bg-surface2 w-8 h-8 rounded-full flex items-center justify-center transition">×</button>
            </div>

            <div className="p-6 overflow-y-auto space-y-5 text-sm">
              {selectedApp.status === 'needs_manual_action' && (
                <div className="bg-warn/10 border border-warn/30 text-warn rounded-xl p-3.5 text-xs leading-relaxed">
                  <strong className="font-bold">Needs your action.</strong> JobPilot couldn't auto-apply to this one
                  (it links out to an external/company site, or that portal's auto-apply isn't built yet).
                  Open the job, apply manually, then click <strong>Mark Applied</strong> to move it out of "Needs Action".
                </div>
              )}
              {(selectedApp.failure_reason || selectedApp.screenshot_url) && (
                <div className="bg-surface2 border border-line rounded-xl p-3.5 text-xs space-y-2">
                  {selectedApp.failure_reason && (
                    <div>
                      <p className="label uppercase tracking-wide">Why it's not applied</p>
                      <p className="mt-0.5 font-semibold text-ink">
                        {REASON_LABELS[selectedApp.failure_reason] || selectedApp.failure_reason}
                      </p>
                    </div>
                  )}
                  {selectedApp.screenshot_url && (
                    <a href={selectedApp.screenshot_url} target="_blank" rel="noopener noreferrer"
                       className="btn-ghost text-xs inline-flex items-center gap-1.5">
                      <Camera className="w-3.5 h-3.5" /> View failure screenshot
                    </a>
                  )}
                </div>
              )}
              <div className="grid grid-cols-3 gap-4 bg-surface2 p-3.5 border border-line rounded-lg">
                <div>
                  <p className="label">Channel</p>
                  <p className="text-sm font-semibold text-ink mt-0.5 uppercase">{selectedApp.method}</p>
                </div>
                <div>
                  <p className="label">Applied</p>
                  <p className="text-sm font-semibold text-ink mt-0.5">{new Date(selectedApp.applied_at).toLocaleString()}</p>
                </div>
                <div>
                  <p className="label">Status</p>
                  <select value={selectedApp.status}
                    onChange={(e) => statusMutation.mutate({ id: selectedApp.id, status: e.target.value })}
                    className="input mt-0.5 w-full text-xs">
                    {ALL_COLUMNS.map(col => <option key={col.id} value={col.id}>{col.title}</option>)}
                  </select>
                </div>
              </div>

              <div className="space-y-1.5">
                <p className="label uppercase tracking-wide">Cover Letter</p>
                <div className="bg-surface2 border border-line rounded-lg p-4 font-mono text-xs text-ink-soft leading-relaxed max-h-48 overflow-y-auto whitespace-pre-wrap">
                  {selectedApp.cover_letter || "No cover letter recorded."}
                </div>
              </div>

              <div className="space-y-1.5">
                <p className="label uppercase tracking-wide">Notes</p>
                <textarea value={notesDraft[selectedApp.id] ?? selectedApp.notes ?? ''}
                  onChange={(e) => setNotesDraft(prev => ({ ...prev, [selectedApp.id]: e.target.value }))}
                  rows={3} placeholder="Add notes about this application…" className="input w-full" />
                <button onClick={() => notesMutation.mutate({ id: selectedApp.id, notes: notesDraft[selectedApp.id] ?? '' })}
                  className="btn-primary text-xs"><Save className="w-3.5 h-3.5" /> Save Notes</button>
              </div>
            </div>

            <div className="p-4 bg-surface2 border-t border-line flex items-center justify-between">
              <div className="flex gap-2">
                {selectedApp.job_url && (
                  <a href={selectedApp.job_url} target="_blank" rel="noopener noreferrer" className="btn-ghost text-xs">
                    <ExternalLink className="w-3.5 h-3.5" /> Open Job
                  </a>
                )}
                {selectedApp.status === 'needs_manual_action' && (
                  <button onClick={() => statusMutation.mutate({ id: selectedApp.id, status: 'applied' })}
                    className="btn-primary text-xs"><Check className="w-3.5 h-3.5" /> Mark Applied</button>
                )}
              </div>
              <button onClick={() => setSelectedApp(null)} className="btn-ghost text-xs">Close</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
