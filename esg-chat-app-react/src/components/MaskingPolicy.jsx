import { useEffect, useState } from 'react'
import { Loader2, Plus, Trash2, Save, Upload, Eye, Lock, AlertTriangle } from 'lucide-react'
import { Panel, Pill, Button, Tabs } from './ui'
import { api, platformEnabled, useLive } from '../lib/platform'
import { authEnabled, currentUser } from '../lib/auth'

// Masking policy (lambda/platform_api/masking.py): admins save drafts, master administrators publish.
// Built-in detectors are always on; the Bedrock guardrail is configured in CDK and is not shown here.
const SAMPLE = 'Bapak Budi Santoso (NIK 3201012345670001) transfer ke rekening 1234567890, kartu 4111 1111 1111 1111, alamat Jl. Melati Indah No. 5, ID EMP-004211.'

export default function MaskingPolicy() {
  const me = currentUser()
  const isAdmin = !authEnabled || Boolean(me?.isAdmin)
  const isMaster = !authEnabled || Boolean(me?.isMaster)
  const d = useLive(platformEnabled ? '/governance/masking-policy' : null)
  const [draft, setDraft] = useState(null)
  const [note, setNote] = useState('')
  const [text, setText] = useState(SAMPLE)
  const [pv, setPv] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (d.data && !draft) setDraft(JSON.parse(JSON.stringify(d.data.live))) }, [d.data, draft])

  if (!platformEnabled) return <Panel title="Masking policy"><p className="text-sm text-white/50">The masking policy is managed with the live platform API.</p></Panel>
  if (!d.data || !draft) return <Panel title="Masking policy">{d.status === 'error' ? <p className="text-sm text-esg-red">{d.error}</p> : <Loader2 className="w-5 h-5 animate-spin text-accent-blue" />}</Panel>

  const setMode = (k, v) => setDraft({ ...draft, modes: { ...draft.modes, [k]: v } })
  const setOpt = (k) => setDraft({ ...draft, optional: { ...draft.optional, [k]: !draft.optional[k] } })
  const setCustom = (i, patch) => setDraft({ ...draft, custom: draft.custom.map((c, j) => (j === i ? { ...c, ...patch } : c)) })
  const body = () => ({ ...draft, custom: draft.custom.map(({ type, keywords, ...c }) => (type === 'keywords' ? { ...c, pattern: undefined, keywords } : c)) })

  async function preview() {
    setBusy(true); setMsg(null)
    try { setPv(await api('/governance/masking-policy/preview', { method: 'POST', body: { text, policy: body() } })) } catch (e) { setMsg({ tone: 'red', text: e.message }) }
    setBusy(false)
  }
  async function save() {
    setBusy(true); setMsg(null)
    try {
      const r = await api('/governance/masking-policy/draft', { method: 'POST', body: { policy: body(), note } })
      if (!r.saved) setMsg({ tone: 'red', text: r.problems.join(' ') })
      else { setMsg({ tone: 'green', text: `Draft ${r.version} saved.${r.loosening.length ? ` Note: it masks less than the live policy (${r.loosening.join('; ')}).` : ''} A master administrator publishes it.` }); setNote(''); d.reload() }
    } catch (e) { setMsg({ tone: 'red', text: e.message }) }
    setBusy(false)
  }
  async function publish(v, confirm) {
    setBusy(true); setMsg(null)
    try {
      const r = await api('/governance/masking-policy/publish', { method: 'POST', body: { version: v, confirm_loosening: confirm } })
      if (!r.published && r.loosening && window.confirm(`${v} masks less than the live policy:\n- ${r.loosening.join('\n- ')}\n\nPublish anyway?`)) { setBusy(false); return publish(v, true) }
      setMsg({ tone: r.published ? 'green' : 'red', text: r.message }); setDraft(null); d.reload()
    } catch (e) { setMsg({ tone: 'red', text: e.message }) }
    setBusy(false)
  }
  const inp = 'rounded-lg bg-white/[0.05] border border-white/10 px-2 py-1.5 text-xs text-white'
  const ro = !isAdmin
  return (
    <Panel title="Masking policy" subtitle={`Live version ${d.data.published}. ${d.data.note}`} right={<Pill tone={isMaster ? 'purple' : isAdmin ? 'blue' : 'slate'}>{isMaster ? 'You can publish' : isAdmin ? 'You can prepare drafts' : 'Read only'}</Pill>}>
      <div className="grid grid-cols-12 gap-5">
        <div className="col-span-7 space-y-4">
          <div>
            <div className="eyebrow mb-2 flex items-center gap-1.5"><Lock size={11} />Built-in detectors (always on)</div>
            <div className="space-y-1.5">
              {d.data.builtin.map((b) => (
                <div key={b.id} className="flex items-center justify-between rounded-lg bg-white/[0.03] px-3 py-2">
                  <span className="text-xs text-white/80">{b.label}</span>
                  {ro ? <Pill>{draft.modes[b.id]}</Pill> : <Tabs value={draft.modes[b.id]} onChange={(v) => setMode(b.id, v)} tabs={[{ id: 'token', label: 'Token' }, { id: 'redact', label: 'Redact' }]} />}
                </div>
              ))}
            </div>
            <p className="text-[10px] text-white/35 mt-1.5">Token: a stable pseudonym (data can still be joined). Redact: removed completely (stricter).</p>
          </div>
          <div>
            <div className="eyebrow mb-2">Optional detectors</div>
            <div className="space-y-1.5">
              {d.data.optional.map((o) => (
                <label key={o.id} className="flex items-center gap-3 rounded-lg bg-white/[0.03] px-3 py-2 cursor-pointer">
                  <input type="checkbox" disabled={ro} checked={Boolean(draft.optional[o.id])} onChange={() => setOpt(o.id)} className="accent-accent-teal" />
                  <span className="text-xs text-white/80">{o.id.replace('_', ' ')}</span><span className="text-[10px] text-white/40">{o.label}</span>
                </label>
              ))}
            </div>
          </div>
          <div>
            <div className="flex items-center justify-between mb-2"><span className="eyebrow">Own patterns</span>
              {!ro && <button onClick={() => setDraft({ ...draft, custom: [...draft.custom, { name: '', type: 'keywords', keywords: '', pattern: '', mode: 'token' }] })} className="text-[11px] text-accent-teal inline-flex items-center gap-1"><Plus size={11} />Add</button>}</div>
            {draft.custom.length === 0 && <p className="text-[11px] text-white/35">None. Add employee IDs, project code names or other words that must never reach the model.</p>}
            <div className="space-y-1.5">
              {draft.custom.map((c, i) => (
                <div key={i} className="grid grid-cols-12 gap-2 items-center">
                  <input disabled={ro} value={c.name} onChange={(e) => setCustom(i, { name: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, '') })} placeholder="NAME" className={`${inp} col-span-3 font-mono`} />
                  <select disabled={ro} value={c.type || 'regex'} onChange={(e) => setCustom(i, { type: e.target.value })} className={`${inp} col-span-2`}><option value="regex" className="bg-dark-900">Regex</option><option value="keywords" className="bg-dark-900">Keywords</option></select>
                  {c.type === 'keywords'
                    ? <input disabled={ro} value={c.keywords || ''} onChange={(e) => setCustom(i, { keywords: e.target.value })} placeholder="Project Garuda, Proyek Nusa" className={`${inp} col-span-4`} />
                    : <input disabled={ro} value={c.pattern} onChange={(e) => setCustom(i, { pattern: e.target.value })} placeholder="\\bEMP-\\d{6}\\b" className={`${inp} col-span-4 font-mono`} />}
                  <select disabled={ro} value={c.mode} onChange={(e) => setCustom(i, { mode: e.target.value })} className={`${inp} col-span-2`}><option value="token" className="bg-dark-900">Token</option><option value="redact" className="bg-dark-900">Redact</option></select>
                  {!ro && <button onClick={() => setDraft({ ...draft, custom: draft.custom.filter((_, j) => j !== i) })} className="col-span-1 text-white/30 hover:text-esg-red"><Trash2 size={13} /></button>}
                </div>
              ))}
            </div>
          </div>
          {!ro && (
            <div className="flex gap-2">
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What changed and why" className={`${inp} flex-1 py-2`} />
              <Button icon={busy ? Loader2 : Save} onClick={save} disabled={busy || !note.trim()}>Save draft</Button>
            </div>
          )}
          {msg && <p className={`text-xs ${msg.tone === 'red' ? 'text-esg-red' : 'text-esg-green'}`}>{msg.text}</p>}
        </div>

        <div className="col-span-5 space-y-4">
          <div>
            <div className="eyebrow mb-2">Test before saving</div>
            <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} className="w-full bg-black/25 border border-white/10 rounded-xl p-3 text-xs text-white/85 font-mono" />
            {isAdmin && <Button variant="ghost" icon={busy ? Loader2 : Eye} onClick={preview} disabled={busy}>Compare live and draft</Button>}
            {pv && (
              <div className="space-y-2 mt-2 text-[11px] font-mono">
                <div className="rounded-lg bg-white/[0.03] p-2.5"><div className="eyebrow mb-1">Live · {pv.live.findings} found</div><div className="text-white/70 whitespace-pre-wrap">{pv.live.masked}</div></div>
                {pv.candidate && <div className="rounded-lg bg-esg-green/[0.06] border border-esg-green/20 p-2.5"><div className="eyebrow mb-1 text-esg-green">Draft · {pv.candidate.findings} found</div><div className="text-white/85 whitespace-pre-wrap">{pv.candidate.masked}</div>
                  {pv.candidate.loosening.length > 0 && <div className="text-esg-amber mt-1.5 flex gap-1"><AlertTriangle size={11} className="mt-0.5 shrink-0" />Masks less than live: {pv.candidate.loosening.join('; ')}</div>}</div>}
                {pv.problems?.length > 0 && <div className="text-esg-red">{pv.problems.join(' ')}</div>}
              </div>
            )}
          </div>
          <div>
            <div className="eyebrow mb-2">Versions</div>
            <ul className="space-y-1.5 max-h-60 overflow-y-auto">
              {d.data.versions.map((v) => (
                <li key={v.version} className="rounded-lg bg-white/[0.03] px-3 py-2 text-[11px]">
                  <div className="flex items-center gap-2"><span className="text-white font-semibold">{v.version}</span><Pill tone={{ published: 'green', draft: 'amber', archived: 'slate' }[v.status]}>{v.status}</Pill>
                    {isMaster && v.status !== 'published' && <button onClick={() => publish(v.version, false)} disabled={busy} className="ml-auto text-accent-teal inline-flex items-center gap-1"><Upload size={11} />{v.status === 'draft' ? 'Publish' : 'Restore'}</button>}</div>
                  <div className="text-white/40 mt-0.5">{v.author}{v.created_at ? ` · ${new Date(v.created_at).toLocaleString()}` : ''}{v.published_by ? ` · published by ${v.published_by}` : ''}</div>
                  {v.note && <div className="text-white/55 mt-0.5">{v.note}</div>}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </Panel>
  )
}
