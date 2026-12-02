import { useState, useMemo, useRef } from 'react'
import { RadarChart, PolarGrid, PolarAngleAxis, Radar, ResponsiveContainer } from 'recharts'
import { CheckCircle2, CircleDot, XCircle, HelpCircle, ScanSearch, FileDiff, Wrench, Globe2, Sparkles, History } from 'lucide-react'
import { CHECKLIST, PILLARS, pillarScores, score, SOURCES, ALERTS_BASE, ALERT_NEW } from '../data/compliance'
import { PageHeader, Panel, Gauge, Pill, Button, Tabs, C } from '../components/ui'
import SourceBadge from '../components/SourceBadge'
import { api, runScan, useLive, platformEnabled } from '../lib/platform'
import { authEnabled, currentUser } from '../lib/auth'

const statusMeta = {
  ready: { icon: CheckCircle2, color: 'text-esg-green', label: 'Ready', tone: 'green' },
  partial: { icon: CircleDot, color: 'text-esg-amber', label: 'Partial', tone: 'amber' },
  gap: { icon: XCircle, color: 'text-esg-red', label: 'Gap', tone: 'red' },
  unknown: { icon: HelpCircle, color: 'text-white/40', label: 'Not checked', tone: 'slate' },
}
const sev = { high: 'red', medium: 'amber', low: 'blue' }
const FINDING = {
  new: { label: 'New', tone: 'red' },
  reviewed: { label: 'Reviewed', tone: 'blue' },
  actioned: { label: 'Actioned', tone: 'green' },
  not_relevant: { label: 'Not relevant', tone: 'slate' },
}
const analyzePrompt = (a) => `Analyze regulatory finding ${a.id} ("${a.title}"): does it apply to us, which report sections, checklist items and data are affected, and propose concrete changes.`

export default function Compliance({ onNavigate }) {
  const [tab, setTab] = useState('gap')
  const [fixed, setFixed] = useState(new Set())
  const [pillar, setPillar] = useState('all')

  const readiness = useLive('/compliance/readiness?year=2024')
  const alertsLive = useLive('/compliance/alerts')
  const CHECK = readiness.status === 'live' ? readiness.data.items : CHECKLIST
  const base = score(CHECK)
  const now = score(CHECK, fixed)
  const ps = useMemo(() => pillarScores(fixed, CHECK), [fixed, CHECK])
  const open = CHECK.filter((i) => (i.status === 'partial' || i.status === 'gap') && !fixed.has(i.id))
  const unknownCount = CHECK.filter((i) => i.status === 'unknown').length
  const list = CHECK.filter((i) => pillar === 'all' || i.pillar === pillar)

  const toggle = (id) => setFixed((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  // regulatory scan
  const [scanState, setScanState] = useState('idle') // idle | scanning | done
  const [progress, setProgress] = useState(-1)
  const [showDiff, setShowDiff] = useState(false)
  const [scanResult, setScanResult] = useState(null)
  const [scanError, setScanError] = useState(null)
  const timer = useRef()
  const canScan = !authEnabled || Boolean(currentUser()?.isAdmin)
  const runScanClick = () => {
    setScanState('scanning'); setProgress(0); setShowDiff(false); setScanError(null)
    let i = 0
    const live = platformEnabled
    // Live: the animation keeps cycling until the API answers. Demo: it plays once and reveals the simulated alert.
    timer.current = setInterval(() => {
      i += 1; setProgress(live ? i % SOURCES.length : i)
      if (!live && i >= SOURCES.length) { clearInterval(timer.current); setTimeout(() => setScanState('done'), 500) }
    }, 650)
    if (live) {
      runScan()
        .then((r) => { setScanResult({ new: r.alerts.filter((a) => a.isNew).length, errors: r.errors }); alertsLive.reload() })
        .catch((e) => setScanError(e.message))
        .finally(() => { clearInterval(timer.current); setProgress(SOURCES.length); setScanState('done') })
    }
  }
  const liveAlerts = alertsLive.status === 'live' ? alertsLive.data.alerts : null
  const allAlerts = liveAlerts ?? (scanState === 'done' ? [ALERT_NEW, ...ALERTS_BASE] : ALERTS_BASE)
  const [findingFilter, setFindingFilter] = useState('relevant')
  const [statusError, setStatusError] = useState(null)
  const isOpen = (a) => a.relevant !== false && (a.status || 'new') !== 'actioned' && a.status !== 'not_relevant'
  const filters = {
    relevant: (a) => a.relevant !== false && a.status !== 'not_relevant',
    new: (a) => (a.status || 'new') === 'new',
    open: isOpen,
    all: () => true,
  }
  const alerts = allAlerts.filter(filters[findingFilter])
  const scans = alertsLive.data?.scans || []
  const counts = alertsLive.data?.counts
  const setStatus = async (a, status) => {
    setStatusError(null)
    try { await api('/compliance/alerts/status', { method: 'POST', body: { alert_id: a.id, status } }); alertsLive.reload() } catch (e) { setStatusError(`${a.id}: ${e.message}`) }
  }

  return (
    <div className="flex-1 overflow-y-auto p-10 animate-fade-in">
      <PageHeader
        eyebrow="Capability 1 · Compliance Intelligence Engine"
        title="How ready are we for PSPK, and what just changed?"
        desc="Existing curated data is scored against the PSPK 1 & 2 checklist, while regulatory sources are watched continuously for changes that touch your report templates."
        image="/img/forest-aerial-2.jpg"
        badge={<SourceBadge status={readiness.status} error={readiness.error} />}
      >
        <Tabs value={tab} onChange={setTab} tabs={[{ id: 'gap', label: 'Gap Analyzer' }, { id: 'reg', label: 'Regulatory Change Detection' }]} />
      </PageHeader>

      {tab === 'gap' && (
        <>
          <div className="grid grid-cols-12 gap-5 mb-5">
            <Panel className="col-span-4" title="Compliance readiness score" subtitle="Weighted by disclosure criticality">
              <div className="flex flex-col items-center pt-2">
                <Gauge value={Math.round(now ?? 0)} label={now == null ? 'Could not be checked' : 'Ready for PSPK'}
                  sublabel={fixed.size && now != null && base != null ? `+${(now - base).toFixed(1)} pts from simulated fixes` : unknownCount ? `${unknownCount} item(s) could not be checked and are left out` : 'Based on current curated data'} />
                <div className={`grid ${unknownCount ? 'grid-cols-4' : 'grid-cols-3'} gap-2 w-full mt-4 text-center`}>
                  {['ready', 'partial', 'gap', ...(unknownCount ? ['unknown'] : [])].map((s) => {
                    const n = CHECK.filter((i) => (fixed.has(i.id) ? 'ready' : i.status) === s).length
                    return <div key={s} className="rounded-xl bg-white/[0.04] py-2"><div className={`text-xl font-display font-bold ${statusMeta[s].color}`}>{n}</div><div className="text-[10px] uppercase tracking-wider text-white/40">{statusMeta[s].label}</div></div>
                  })}
                </div>
              </div>
            </Panel>

            <Panel className="col-span-4" title="Readiness by pillar" subtitle="Governance · Strategy · Risk · Metrics">
              <div className="h-[290px]">
                <ResponsiveContainer>
                  <RadarChart data={ps.map((p) => ({ pillar: p.name, score: Math.round(p.score ?? 0), full: 100 }))} outerRadius="58%">
                    <PolarGrid stroke="rgba(255,255,255,0.1)" />
                    <PolarAngleAxis dataKey="pillar" tick={{ fill: 'rgba(255,255,255,0.65)', fontSize: 11 }} />
                    <Radar dataKey="score" stroke={C.teal} fill={C.teal} fillOpacity={0.3} strokeWidth={2} />
                  </RadarChart>
                </ResponsiveContainer>
              </div>
            </Panel>

            <Panel className="col-span-4" title="Pillar breakdown" subtitle="Click a pillar to filter the checklist">
              <div className="space-y-4 mt-1">
                {ps.map((p) => (
                  <button key={p.id} onClick={() => setPillar(pillar === p.id ? 'all' : p.id)} className="w-full text-left">
                    <div className="flex justify-between text-sm mb-1.5">
                      <span className={pillar === p.id ? 'text-white font-medium' : 'text-white/70'}>{p.name}</span>
                      <span className="font-semibold text-white tabular-nums">{p.score == null ? '—' : `${Math.round(p.score)}%`}</span>
                    </div>
                    <div className="h-2 rounded-full bg-white/[0.07] overflow-hidden"><div className="h-full rounded-full transition-all duration-700" style={{ width: (p.score ?? 0) + '%', background: `linear-gradient(90deg, ${p.color}, ${p.color}aa)` }} /></div>
                  </button>
                ))}
              </div>
              <div className="mt-6 rounded-xl border border-esg-amber/25 bg-esg-amber/[0.06] p-3.5">
                <div className="text-xs text-esg-amber font-semibold mb-1">{open.length} items need data</div>
                <div className="text-[11px] text-white/55 leading-relaxed">Largest weight at stake: {[...open].sort((a, b) => b.w - a.w)[0]?.req.toLowerCase() || '—'}.</div>
              </div>
            </Panel>
          </div>

          <Panel title="PSPK 1 & 2 checklist" subtitle="Toggle “Simulate fix” to see the score move once the data is collected" pad={false}
            right={pillar !== 'all' && <button className="text-xs text-accent-teal" onClick={() => setPillar('all')}>Show all pillars</button>}>
            <div className="divide-y divide-white/[0.05]">
              {list.map((i) => {
                const st = fixed.has(i.id) ? 'ready' : i.status
                const M = statusMeta[st]
                const p = PILLARS.find((x) => x.id === i.pillar)
                return (
                  <div key={i.id} className="px-6 py-3.5 flex items-start gap-4 row-hover">
                    <M.icon size={18} className={`${M.color} mt-0.5 shrink-0`} />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm text-white">{i.req}</span>
                        <span className="text-[10px] px-2 py-0.5 rounded-full" style={{ background: p.color + '22', color: p.color }}>{p.name}</span>
                        <span className="text-[10px] text-white/30">weight {i.w}</span>
                      </div>
                      {i.evidence && <div className="text-[11px] text-white/35 mt-1">Evidence: {i.evidence}</div>}
                      {(i.status === 'partial' || i.status === 'gap') && (
                        <div className="mt-1.5 text-xs text-white/55 leading-relaxed">
                          <span className="text-white/35">Source system:</span> <span className="text-accent-blue">{i.system}</span><br />
                          <span className="text-white/35">Recommendation:</span> {i.rec}
                        </div>
                      )}
                    </div>
                    {(i.status === 'partial' || i.status === 'gap') && (
                      <button onClick={() => toggle(i.id)} className={`shrink-0 text-xs px-3 py-1.5 rounded-lg border transition ${fixed.has(i.id) ? 'bg-esg-green/15 border-esg-green/30 text-esg-green' : 'bg-white/[0.04] border-white/10 text-white/70 hover:bg-white/10'}`}>
                        <Wrench size={12} className="inline mr-1.5 -mt-0.5" />{fixed.has(i.id) ? 'Fixed (simulated)' : 'Simulate fix'}
                      </button>
                    )}
                    {i.status === 'ready' && <Pill tone="green">Ready</Pill>}
                    {i.status === 'unknown' && <Pill tone="slate">Not checked</Pill>}
                  </div>
                )
              })}
            </div>
          </Panel>
        </>
      )}

      {tab === 'reg' && (
        <div className="grid grid-cols-12 gap-5">
          <Panel className="col-span-4" title="Monitored sources" subtitle="Scheduled crawler · daily"
            right={<Button icon={ScanSearch} onClick={runScanClick} disabled={scanState === 'scanning' || !canScan}>{scanState === 'scanning' ? 'Scanning…' : 'Run scan now'}</Button>}>
            <div className="space-y-2.5">
              {SOURCES.map((s, idx) => {
                const done = scanState !== 'idle' && progress > idx
                const active = scanState === 'scanning' && progress === idx
                return (
                  <div key={s.id} className="relative overflow-hidden rounded-xl bg-white/[0.04] border border-white/[0.06] px-4 py-3 flex items-center gap-3">
                    {active && <div className="absolute inset-x-0 bottom-0 h-px scanline" />}
                    <Globe2 size={16} className={done ? 'text-esg-green' : active ? 'text-accent-teal animate-pulse' : 'text-white/30'} />
                    <span className="text-[13px] text-white/80 flex-1">{s.name}</span>
                    {done && <CheckCircle2 size={15} className="text-esg-green" />}
                  </div>
                )
              })}
            </div>
            {!canScan && <div className="mt-4 text-xs text-white/45">Only administrators can start a scan.</div>}
            {scanError && <div className="mt-4 text-xs text-esg-red">Scan failed: {scanError}</div>}
            {scanResult && <div className="mt-4 text-xs text-white/60">{scanResult.new} new item(s) found{scanResult.errors?.length ? `, ${scanResult.errors.length} source(s) unreachable` : ''}.</div>}
            <div className="mt-5 text-[11px] text-white/35 leading-relaxed">Detected changes are classified by an LLM against the section map of your report templates, then routed to the owning team.</div>
            {platformEnabled && (
              <div className="mt-6">
                <div className="eyebrow mb-2 flex items-center gap-1.5"><History size={12} />Scan history</div>
                {scans.length === 0 ? <div className="text-xs text-white/35">No scans recorded yet.</div> : (
                  <ul className="space-y-1.5">
                    {scans.map((sc) => (
                      <li key={sc.at} className="rounded-lg bg-white/[0.03] px-3 py-2 text-[11px] flex items-center justify-between gap-2">
                        <span className="text-white/65">{new Date(sc.at).toLocaleString()}</span>
                        <span className="text-white/45">{sc.new} new · {sc.relevant} relevant{sc.errors ? <span className="text-esg-amber"> · {sc.errors} unreachable</span> : ''}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </Panel>

          <Panel className="col-span-8" title="Regulatory findings" subtitle="Every finding is kept. Impact is mapped to report sections and checklist items; follow up each one with the AI."
            right={<Tabs value={findingFilter} onChange={setFindingFilter} tabs={[
              { id: 'relevant', label: 'Relevant' },
              { id: 'new', label: `New${counts ? ` · ${counts.new}` : ''}` },
              { id: 'open', label: 'Open' },
              { id: 'all', label: `All · ${allAlerts.length}` },
            ]} />}>
            {statusError && <div className="mb-3 text-xs text-esg-red">Could not update {statusError}</div>}
            {alerts.length === 0 && <div className="text-sm text-white/40 py-6 text-center">No findings in this view.</div>}
            <div className="space-y-3">
              {alerts.map((a) => (
                <div key={a.id} className={`rounded-xl border p-4 ${a.isNew ? 'border-esg-red/40 bg-esg-red/[0.06] ticker-in' : 'border-white/[0.07] bg-white/[0.025]'}`}>
                  <div className="flex items-center gap-2 mb-1.5">
                    <Pill tone={sev[a.severity]}>{a.severity}</Pill>
                    {a.isNew && <Pill tone="red">NEW</Pill>}
                    {liveAlerts && <Pill tone={FINDING[a.status || 'new']?.tone}>{FINDING[a.status || 'new']?.label}</Pill>}
                    <span className="text-[11px] text-white/40 flex-1">{a.source} · {a.date} · {a.id}</span>
                    {liveAlerts && canScan && (
                      <select value={a.status || 'new'} onChange={(e) => setStatus(a, e.target.value)} className="rounded-lg bg-white/[0.05] border border-white/10 px-2 py-1 text-[11px] text-white/80">
                        {Object.entries(FINDING).map(([k, v]) => <option key={k} value={k} className="bg-dark-900">{v.label}</option>)}
                      </select>
                    )}
                  </div>
                  <div className="text-sm font-medium text-white leading-snug">{a.url ? <a href={a.url} target="_blank" rel="noreferrer" className="hover:underline">{a.title}</a> : a.title}</div>
                  <div className="text-xs text-white/50 mt-1.5">Impacts: {(a.impact || []).join(' · ')} {a.checklist && <span className="text-white/25">| checklist {a.checklist}</span>}</div>
                  <div className="text-xs text-white/70 mt-1">Suggested: {a.action}</div>
                  {a.relevance && <div className={`text-[11px] mt-1 ${a.relevant === false ? 'text-white/35' : 'text-accent-teal/80'}`}>{a.relevant === false ? 'Not relevant: ' : 'Why it matters: '}{a.relevance}</div>}
                  {a.status_by && <div className="text-[10px] text-white/30 mt-1">{FINDING[a.status]?.label} by {a.status_by} on {a.status_at}{a.status_note ? ` · ${a.status_note}` : ''}</div>}
                  {onNavigate && (
                    <div className="mt-3"><Button variant="ghost" icon={Sparkles} onClick={() => onNavigate('chat', { prompt: analyzePrompt(a) })}>Analyze with AI</Button></div>
                  )}
                  {!liveAlerts && a.isNew && a.templateBefore && (
                    <div className="mt-3">
                      <Button variant="ghost" icon={FileDiff} onClick={() => setShowDiff(!showDiff)}>{showDiff ? 'Hide' : 'Preview'} template update</Button>
                      {showDiff && (
                        <div className="grid grid-cols-2 gap-3 mt-3 text-xs">
                          <div className="rounded-lg bg-white/[0.04] p-3 border border-white/10"><div className="eyebrow mb-2">Current template</div><p className="text-white/60 leading-relaxed whitespace-pre-wrap">{a.templateBefore}</p></div>
                          <div className="rounded-lg bg-esg-green/[0.06] p-3 border border-esg-green/25"><div className="eyebrow mb-2 text-esg-green">Proposed by AgentCore</div><p className="text-white/80 leading-relaxed whitespace-pre-wrap">{a.templateAfter}</p></div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </Panel>
        </div>
      )}
    </div>
  )
}
