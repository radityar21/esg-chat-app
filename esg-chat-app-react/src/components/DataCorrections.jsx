import { useEffect, useState } from 'react'
import { X, Loader2, Wrench, CheckCircle2, XCircle, Undo2, Ban } from 'lucide-react'
import { Pill, Button } from './ui'
import { api, platformEnabled, useLive } from '../lib/platform'
import { t } from '../lib/datahub'

// Maker-checker corrections (lambda/platform_api/adjustments.py). The server rebuilds the rows from the alert; only the
// numbers typed here are sent.

export function CorrectionModal({ alert, year, onClose, onDone }) {
  const [s, setS] = useState({ status: 'loading' })
  const [edits, setEdits] = useState({})
  const [reason, setReason] = useState('')
  const [evidence, setEvidence] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => {
    api(`/data/adjustments/suggest?year=${year}&alert_id=${encodeURIComponent(alert.id)}`)
      .then((d) => {
        setS({ status: 'ok', data: d })
        setEdits(Object.fromEntries(d.rows.map((r) => [r.key, { use: true, v: r.kind === 'metric_set' ? '' : r.quantity ?? '', est: r.is_estimated }])))
      })
      .catch((e) => setS({ status: 'error', error: e.message }))
  }, [alert.id, year])

  async function submit() {
    setBusy(true); setErr('')
    const rows = Object.fromEntries(Object.entries(edits).filter(([, e]) => e.use).map(([k, e]) => [k, { quantity: e.v, value: e.v, is_estimated: e.est }]))
    try {
      const r = await api('/data/adjustments/request', { method: 'POST', body: { year, alert_id: alert.id, reason, evidence_ref: evidence, rows } })
      onDone?.(r.message)
    } catch (e) { setErr(e.message) }
    setBusy(false)
  }
  const rows = s.data?.rows || []
  const inp = 'rounded-lg bg-white/[0.05] border border-white/10 px-2 py-1 text-xs text-white'
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center" onClick={onClose}>
      <div className="absolute inset-0 bg-black/60" />
      <div className="relative w-[760px] max-w-[95vw] max-h-[90vh] overflow-y-auto rounded-2xl bg-dark-900 border border-white/10 p-6" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-4 mb-4">
          <div><div className="eyebrow text-accent-teal mb-1">Correct data · {year}</div><div className="text-white font-semibold">{alert.title}</div><div className="text-xs text-white/45 mt-1">{alert.detail}</div></div>
          <button onClick={onClose} className="text-white/40 hover:text-white"><X size={18} /></button>
        </div>
        {s.status === 'loading' && <Loader2 className="w-5 h-5 animate-spin text-accent-blue" />}
        {s.status === 'error' && <p className="text-sm text-esg-red">{s.error}</p>}
        {s.status === 'ok' && (
          <>
            {s.data.pending.length > 0 && <p className="text-xs text-esg-amber mb-3">A correction for this alert is already waiting for approval ({s.data.pending.join(', ')}).</p>}
            <table className="w-full text-xs mb-4">
              <thead><tr className="text-left text-white/40 text-[10px] uppercase"><th className="py-1.5 w-8" /><th>What</th><th>Suggested</th><th>Value</th><th>Estimate</th></tr></thead>
              <tbody>
                {rows.map((r) => {
                  const e = edits[r.key] || {}
                  const set = (patch) => setEdits((x) => ({ ...x, [r.key]: { ...x[r.key], ...patch } }))
                  return (
                    <tr key={r.key} className="border-t border-white/[0.05] align-top">
                      <td className="py-2"><input type="checkbox" checked={Boolean(e.use)} onChange={() => set({ use: !e.use })} className="accent-accent-teal" /></td>
                      <td className="py-2 pr-3 text-white/80">{r.label}{r.facility_id ? ` · ${r.facility_id}` : ''}{r.reporting_month ? ` · month ${r.reporting_month}` : ''}
                        <div className="text-[10px] text-white/35">{r.kind === 'activity_replace' ? `Replaces ${t(r.original_quantity, 1)} ${r.unit}` : r.kind === 'activity_add' ? 'Adds a missing record' : 'Sets the missing metric'} · {r.note}</div></td>
                      <td className="py-2 pr-3 tabular-nums text-white/50">{r.suggested == null ? '—' : `${t(r.suggested, 1)} ${r.unit}`}</td>
                      <td className="py-2 pr-3"><input value={e.v ?? ''} onChange={(ev) => set({ v: ev.target.value })} className={`${inp} w-28`} inputMode="decimal" /> <span className="text-white/40">{r.unit}</span></td>
                      <td className="py-2"><input type="checkbox" checked={Boolean(e.est)} onChange={() => set({ est: !e.est })} className="accent-accent-teal" /></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            <div className="grid grid-cols-2 gap-3 mb-3">
              <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (required), e.g. meter migration, estimated from Jan-Sep" className={`${inp} py-2 text-sm`} />
              <input value={evidence} onChange={(e) => setEvidence(e.target.value)} placeholder="Evidence reference (invoice no., email, ticket)" className={`${inp} py-2 text-sm`} />
            </div>
            {err && <p className="text-xs text-esg-red mb-2">{err}</p>}
            <div className="flex items-center justify-between gap-3">
              <p className="text-[11px] text-white/40">The source database is not changed. Another administrator approves the correction; then it applies after a short sync.</p>
              <Button icon={busy ? Loader2 : Wrench} onClick={submit} disabled={busy || reason.trim().length < 5 || !Object.values(edits).some((e) => e.use)}>Submit for approval</Button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

const REQ_TONE = { pending: 'amber', approved: 'green', rejected: 'red', withdrawn: 'slate', revoked: 'slate' }
const LAKE = { waiting_for_sync: 'Waiting for the sync', applied: 'Applied', superseded: 'Source fixed: no longer needed', revoked: 'Revoked in the data' }

export function CorrectionsPanel({ year, isAdmin }) {
  const d = useLive(platformEnabled ? `/data/adjustments?year=${year}` : null)
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState(null)
  async function act(path, body, ask) {
    let note = ''
    if (ask) { note = window.prompt(ask) ?? null; if (note === null) return }
    setBusy(body.request_id); setMsg(null)
    try { const r = await api(path, { method: 'POST', body: { year, ...body, note } }); setMsg({ tone: 'green', text: r.message || r.status }); d.reload() } catch (e) { setMsg({ tone: 'red', text: e.message }) }
    setBusy('')
  }
  if (!platformEnabled) return <p className="text-sm text-white/50 py-4">Corrections need the live platform API.</p>
  if (d.status === 'loading') return <Loader2 className="w-5 h-5 animate-spin text-accent-blue" />
  if (d.status === 'error') return <p className="text-sm text-esg-red">{d.error}</p>
  const reqs = d.data?.requests || []
  return (
    <div className="space-y-3">
      {msg && <p className={`text-xs ${msg.tone === 'red' ? 'text-esg-red' : 'text-esg-green'}`}>{msg.text}</p>}
      {reqs.length === 0 && <p className="text-sm text-white/40 py-6 text-center">No corrections for {year}. Open a correctable alert and choose "Correct data".</p>}
      {reqs.map((r) => (
        <div key={r.id} className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-4">
          <div className="flex items-center gap-2 flex-wrap mb-1">
            <Pill tone={REQ_TONE[r.status]}>{r.status}</Pill>
            {r.lake_state && <Pill tone={r.lake_state === 'applied' ? 'green' : 'slate'}>{LAKE[r.lake_state]}</Pill>}
            <span className="text-[10px] font-mono text-white/30 ml-auto">{r.id} · {r.alert_id}</span>
          </div>
          <div className="text-sm text-white">{r.alert_title}</div>
          <div className="text-xs text-white/55 mt-1">{r.rows.length} row(s) · {r.reason}{r.evidence_ref ? ` · evidence ${r.evidence_ref}` : ''}</div>
          <div className="text-[11px] text-white/40 mt-1">Requested by {r.requested_by}{r.mine ? ' (you)' : ''} · {new Date(r.requested_at).toLocaleString()}{r.decided_by ? ` · ${r.status} by ${r.decided_by}` : ''}{r.decision_note ? ` · "${r.decision_note}"` : ''}</div>
          <details className="mt-2"><summary className="text-[11px] text-accent-teal cursor-pointer">Rows</summary>
            <ul className="mt-1 text-[11px] text-white/60 space-y-0.5">{r.rows.map((x, i) => <li key={i}>{x.kind === 'metric_set' ? `${x.metric} = ${t(x.value, 2)} ${x.unit || ''}` : `${x.facility_id} · ${x.activity_type} · month ${x.reporting_month}: ${x.original_quantity != null ? `${t(x.original_quantity, 1)} → ` : ''}${t(x.quantity, 1)} ${x.unit || ''}`}{x.is_estimated ? ' (estimate)' : ''}</li>)}</ul>
          </details>
          {isAdmin && (
            <div className="flex gap-2 mt-3">
              {r.can_decide && <Button icon={busy === r.id ? Loader2 : CheckCircle2} onClick={() => act('/data/adjustments/decide', { request_id: r.id, decision: 'approve' })} disabled={Boolean(busy)}>Approve</Button>}
              {r.can_decide && <Button variant="danger" icon={XCircle} onClick={() => act('/data/adjustments/decide', { request_id: r.id, decision: 'reject' }, 'Why is it rejected?')} disabled={Boolean(busy)}>Reject</Button>}
              {r.status === 'pending' && r.mine && <Button variant="ghost" icon={Undo2} onClick={() => act('/data/adjustments/decide', { request_id: r.id, decision: 'withdraw' })} disabled={Boolean(busy)}>Withdraw</Button>}
              {r.status === 'pending' && r.mine && <span className="text-[11px] text-white/40 self-center">Waiting for another administrator.</span>}
              {r.status === 'approved' && <Button variant="ghost" icon={Ban} onClick={() => act('/data/adjustments/revoke', { request_id: r.id }, 'Why is the correction revoked? (at least 5 characters)')} disabled={Boolean(busy)}>Revoke</Button>}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
