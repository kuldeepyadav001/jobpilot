import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { MessageSquareText, Plus, Pencil, Trash2, Save, X, Check } from 'lucide-react'
import { fetchQaList, createQa, updateQa, deleteQa } from '../api/client'

// Standard profile facts + common screener questions. The form auto-filler
// reads the first eight as its profile facts; the rest are useful answers
// that portals ask on application forms.
const STARTERS = [
  'What is your full name?',
  'What is your email address?',
  'What is your phone number?',
  'What is your current location?',
  'What is your expected salary?',
  'What is your total experience in years?',
  'When can you start?',
  'What is your highest qualification?',
  'Why are you interested in this role?',
  'What is your notice period?',
]

function fmtUpdated(ts) {
  if (!ts) return ''
  return new Date(ts).toLocaleDateString()
}

export default function QA() {
  const queryClient = useQueryClient()
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [formError, setFormError] = useState('')
  const [editing, setEditing] = useState(null)   // id being edited
  const [editQ, setEditQ] = useState('')
  const [editA, setEditA] = useState('')

  const { data: items = [], isLoading } = useQuery({
    queryKey: ['qa'],
    queryFn: fetchQaList,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['qa'] })

  const addMutation = useMutation({
    mutationFn: () => createQa({ question, answer }),
    onSuccess: () => { setQuestion(''); setAnswer(''); setFormError(''); invalidate() },
    onError: (err) => setFormError(err.response?.data?.detail || 'Could not save the answer.'),
  })
  const editMutation = useMutation({
    mutationFn: () => updateQa(editing, { question: editQ, answer: editA }),
    onSuccess: () => { setEditing(null); invalidate() },
    onError: (err) => setFormError(err.response?.data?.detail || 'Could not update the answer.'),
  })
  const delMutation = useMutation({
    mutationFn: deleteQa,
    onSuccess: invalidate,
  })

  const startEdit = (item) => { setEditing(item.id); setEditQ(item.question); setEditA(item.answer) }

  return (
    <div className="space-y-4 max-w-3xl">
      <div>
        <h2 className="text-2xl font-bold text-ink">Screener Q&amp;A</h2>
        <p className="text-xs text-ink-soft mt-1 max-w-xl">
          Answer each question once — JobPilot auto-fills it on every application form.
          Fields with no matching answer are left blank, never guessed.
        </p>
      </div>

      {/* Add form */}
      <div className="card p-4 space-y-3">
        <div className="flex items-center gap-2">
          <MessageSquareText className="w-4 h-4 text-brand" />
          <span className="text-sm font-bold text-ink">Add an answer</span>
        </div>
        <input
          value={question}
          onChange={(e) => { setQuestion(e.target.value); setFormError('') }}
          placeholder="Question (e.g. Why are you interested in this role?)"
          className="w-full bg-surface2 border border-line rounded-lg py-2 px-3 text-[13px] font-medium text-ink placeholder:text-ink-faint focus:border-brand focus:ring-2 focus:ring-brand-soft outline-none transition"
        />
        <textarea
          value={answer}
          onChange={(e) => { setAnswer(e.target.value); setFormError('') }}
          placeholder="Your answer (used verbatim on forms)"
          rows={2}
          className="w-full bg-surface2 border border-line rounded-lg py-2 px-3 text-[13px] font-medium text-ink placeholder:text-ink-faint focus:border-brand focus:ring-2 focus:ring-brand-soft outline-none transition resize-y"
        />
        {formError && <p className="text-xs font-semibold text-danger">{formError}</p>}
        <div className="flex justify-end">
          <button
            onClick={() => addMutation.mutate()}
            disabled={question.trim().length < 3 || !answer.trim() || addMutation.isPending}
            className="btn-primary !py-2 !px-4 text-[13px] disabled:opacity-50">
            <Plus className="w-4 h-4" /> Add answer
          </button>
        </div>
      </div>

      {isLoading && <p className="text-xs text-ink-faint">Loading…</p>}

      {/* Starter suggestions when the bank is empty */}
      {!isLoading && items.length === 0 && (
        <div className="card p-4 space-y-2.5">
          <p className="text-xs font-bold text-ink">Start with the standard set</p>
          <div className="flex flex-wrap gap-2">
            {STARTERS.map((s) => (
              <button key={s} onClick={() => { setQuestion(s); setFormError('') }}
                className="text-[11px] font-semibold rounded-lg px-2.5 py-1.5 border border-line text-ink-soft hover:border-brand hover:text-brand transition-colors">
                + {s}
              </button>
            ))}
          </div>
          <p className="text-[11px] text-ink-faint">Pick a question, type your answer, hit “Add answer”.</p>
        </div>
      )}

      {/* The bank */}
      <div className="space-y-2">
        {items.map((item) => (
          <div key={item.id} className="card p-4">
            {editing === item.id ? (
              <div className="space-y-2.5">
                <input value={editQ} onChange={(e) => setEditQ(e.target.value)}
                  className="w-full bg-surface2 border border-line rounded-lg py-2 px-3 text-[13px] font-semibold text-ink focus:border-brand outline-none" />
                <textarea value={editA} onChange={(e) => setEditA(e.target.value)} rows={2}
                  className="w-full bg-surface2 border border-line rounded-lg py-2 px-3 text-[13px] text-ink focus:border-brand outline-none resize-y" />
                <div className="flex justify-end gap-2">
                  <button onClick={() => setEditing(null)}
                    className="text-xs font-bold rounded-lg px-3 py-1.5 border border-line text-ink-soft hover:bg-surface2 transition-colors">
                    <X className="w-3.5 h-3.5 inline mr-1 -mt-px" /> Cancel
                  </button>
                  <button onClick={() => editMutation.mutate()}
                    disabled={editQ.trim().length < 3 || !editA.trim() || editMutation.isPending}
                    className="text-xs font-bold rounded-lg px-3 py-1.5 bg-brand text-white hover:opacity-90 transition disabled:opacity-50">
                    <Save className="w-3.5 h-3.5 inline mr-1 -mt-px" /> Save
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex items-start gap-3">
                <div className="flex-1 min-w-0">
                  <p className="text-[13px] font-bold text-ink">{item.question}</p>
                  <p className="text-[13px] text-ink-soft mt-1 whitespace-pre-wrap">{item.answer}</p>
                  <p className="text-[11px] text-ink-faint mt-1.5">Updated {fmtUpdated(item.updated_at)}</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <button onClick={() => startEdit(item)} title="Edit"
                    className="p-1.5 rounded-lg text-ink-faint hover:bg-surface2 hover:text-ink transition-colors">
                    <Pencil className="w-3.5 h-3.5" />
                  </button>
                  <button onClick={() => { if (window.confirm('Delete this answer?')) delMutation.mutate(item.id) }} title="Delete"
                    className="p-1.5 rounded-lg text-ink-faint hover:bg-danger/10 hover:text-danger transition-colors">
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>

      {items.length > 0 && (
        <p className="text-[11px] text-ink-faint flex items-center gap-1.5">
          <Check className="w-3 h-3" /> {items.length} answer(s) — used by the form auto-filler on new platforms.
        </p>
      )}
    </div>
  )
}
