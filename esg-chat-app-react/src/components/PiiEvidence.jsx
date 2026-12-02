// PII control evidence (UU PDP): run the server-side synthetic control test, show the latest result per control,
// download the evidence PDF, and keep a history of every run (each with its own PDF).
// Only fixed synthetic data is used by the backend; no employee record is read.
import { useState } from 'react'
import { ShieldCheck, ShieldAlert, AlertTriangle, CircleDashed, Play, FileDown, History } from 'lucide-react'
import { Panel, Pill, Button } from './ui'
import { api, useLive, platformEnabled } from '../lib/platform'
import { authEnabled, currentUser } from '../lib/auth'
import { useI18n } from '../i18n'

const STATUS = {
  passed: { label: 'Passed', tone: 'green', icon: ShieldCheck },
  partial: { label: 'Partial', tone: 'amber', icon: AlertTriangle },
  not_configured: { label: 'Not configured', tone: 'amber', icon: AlertTriangle },
  failed: { label: 'Failed', tone: 'red', icon: ShieldAlert },
  not_tested: { label: 'Not tested', tone: 'slate', icon: CircleDashed },
}
const OVERALL = {
  passed: 'All controls passed',
  partial: 'Partial protection',
  failed: 'Control test failed',
}
const RESIDUAL = {
  PERSON: 'Person names', NIK: 'NIK', NPWP: 'NPWP', EMAIL: 'Email addresses', PHONE: 'Phone numbers',
  ADDRESS: 'Addresses', EMPLOYEE_ID: 'Employee IDs', BANK_ACCOUNT: 'Bank account numbers', CARD: 'Payment card numbers',
  EMAIL_TEXT: 'Email addresses in free text', PHONE_TEXT: 'Phone numbers in free text',
}
const guardrailStatus = (g) => (!g?.enabled || g.action === 'not_configured' ? 'not_configured' : g.action === 'GUARDRAIL_INTERVENED' ? 'passed' : 'failed')

function StatusPill({ value }) {
  const { tr } = useI18n()
  const s = STATUS[value] || STATUS.not_tested
  return <Pill tone={s.tone}><s.icon size={12} aria-hidden="true" />{tr(s.label)}</Pill>
}

async function openReport(runId) {
  const q = runId ? `?run_id=${encodeURIComponent(runId)}` : ''
  const { download_url: url } = await api(`/governance/pii-evidence/report${q}`)
  window.open(url, '_blank', 'noopener,noreferrer')
}

export default function PiiEvidence() {
  const { tr, locale } = useI18n()
  const latest = useLive('/governance/pii-evidence/latest')
  const hist = useLive('/governance/pii-evidence/history?limit=30')
  const me = authEnabled ? currentUser() : null
  const canRun = platformEnabled && (!authEnabled || Boolean(me?.isAdmin))
  const [running, setRunning] = useState(false)
  const [runErr, setRunErr] = useState(null)
  const [pdfBusy, setPdfBusy] = useState(null)
  const [pdfErr, setPdfErr] = useState(null)
  const when = (iso) => (iso ? new Date(iso).toLocaleString(locale) : '—')

  const run = async () => {
    setRunning(true); setRunErr(null)
    try { await api('/governance/pii-evidence/run', { method: 'POST', body: {}, timeout: 60000 }); latest.reload(); hist.reload() } catch (e) { setRunErr(e.message || 'unknown error') } finally { setRunning(false) }
  }
  const pdf = async (runId) => {
    setPdfBusy(runId || 'latest'); setPdfErr(null)
    try { await openReport(runId) } catch (e) { setPdfErr(e.message || 'unknown error') } finally { setPdfBusy(null) }
  }

  const runBtn = canRun ? <Button onClick={run} icon={Play} disabled={running}>{running ? 'Running control test…' : 'Run synthetic control test'}</Button> : null
  const m = latest.data

  let body
  if (latest.status === 'demo') {
    body = <p className="text-sm text-white/60">{tr('The control test runs on the platform API. Connect the platform to record evidence.')}</p>
  } else if (latest.status === 'loading') {
    body = <p className="text-sm text-white/60">{tr('Checking the latest control evidence…')}</p>
  } else if (latest.status === 'error') {
    body = <p role="alert" className="text-sm text-esg-red">{latest.error}</p>
  } else if (!m || m.status === 'not_tested') {
    body = <p className="text-sm text-white/60">{tr('No control test has been recorded yet.')} {canRun ? tr('Run the synthetic control test to create the first evidence record.') : tr('Ask an administrator to run the synthetic control test.')}</p>
  } else {
    const controls = [
      { label: 'Application masking', status: m.application_masking, note: 'Every synthetic identifier is replaced by a token before any model call.' },
      { label: 'Bedrock Guardrail', status: guardrailStatus(m.guardrail), note: 'Second layer: must intervene on the unmasked synthetic text.' },
      { label: 'Report-generation data boundary', status: m.data_boundary, note: 'The report generator rejects input from the raw or curated zones.' },
      { label: 'Evidence storage', status: m.evidence_storage, note: 'The manifest was written to the evidence store and read back unchanged.' },
    ]
    const residual = [...new Set((m.residual_types || []).map((r) => RESIDUAL[r] || r))]
    const detections = Object.entries(m.detector_counts || {}).map(([k, v]) => `${k}: ${v}`).join(' · ')
    const overall = STATUS[m.status] || STATUS.not_tested
    body = (
      <>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
          <Pill tone={overall.tone}><overall.icon size={13} aria-hidden="true" />{tr(OVERALL[m.status] || overall.label)}</Pill>
          <div className="text-xs text-white/55">{tr('Policy')} {m.policy_version || 'default'} · {when(m.created_at)}{m.actor ? ` · ${m.actor}` : ''}</div>
        </div>
        <div className="flex flex-wrap items-center gap-3 pt-4">
          <Button variant="ghost" icon={FileDown} onClick={() => pdf(null)} disabled={pdfBusy === 'latest'}>{pdfBusy === 'latest' ? 'Preparing PDF…' : 'Download evidence PDF'}</Button>
        </div>
        <dl className="grid grid-cols-1 md:grid-cols-2 gap-3 py-4">
          {controls.map((c) => (
            <div key={c.label} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-xl border border-white/10 bg-white/[0.03] p-3">
              <dt className="text-sm text-white/80">{tr(c.label)}</dt>
              <dd><StatusPill value={c.status} /></dd>
              <dd className="basis-full text-xs leading-relaxed text-white/60">{tr(c.note)}</dd>
            </div>
          ))}
        </dl>
        {residual.length > 0 && (
          <div className="mb-4 rounded-xl border border-esg-amber/25 bg-esg-amber/[0.06] p-3">
            <h4 className="text-sm font-medium text-white/85">{tr('Categories to remediate')}</h4>
            <p className="mt-1 text-xs leading-relaxed text-white/65">{tr('Synthetic values in these categories survived masking. Fix the masking rule for each one, publish the policy, then run the control test again.')}</p>
            <ul className="mt-2 flex flex-wrap gap-2">{residual.map((r) => <li key={r}><Pill tone="amber">{tr(r)}</Pill></li>)}</ul>
          </div>
        )}
        {detections && <p className="text-xs text-white/50 break-words">{tr('Synthetic detections')}: {detections}</p>}
        <p className="mt-3 text-xs text-white/50">{tr('Technical control evidence, not a legal compliance certificate.')}</p>
      </>
    )
  }

  const runs = hist.status === 'live' ? hist.data.runs || [] : []
  return (
    <>
      <Panel title="PII control evidence" subtitle="Server-side synthetic control test · no employee record is used" right={runBtn}>
        {runErr && <p role="alert" className="mb-3 text-sm text-esg-red">{tr('The control test could not run')}: {runErr}</p>}
        {pdfErr && <p role="alert" className="mb-3 text-sm text-esg-red">{tr('Could not prepare the evidence PDF')}: {pdfErr}</p>}
        {body}
      </Panel>

      {latest.status !== 'demo' && (
        <Panel title="Evidence history" subtitle={hist.status === 'live' ? `${hist.data.total || 0} ${tr('runs recorded · newest first')}` : 'Every control test run is kept'}
          right={<History size={16} className="text-white/40" />} pad={false}>
          {hist.status === 'loading' && <p className="px-6 pb-6 text-sm text-white/60">{tr('Loading…')}</p>}
          {hist.status === 'error' && <p role="alert" className="px-6 pb-6 text-sm text-esg-red">{hist.error}</p>}
          {hist.status === 'live' && runs.length === 0 && <p className="px-6 pb-6 text-sm text-white/60">{tr('No control test has been recorded yet.')}</p>}
          {runs.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-white/50 text-left">
                    {['Executed at', 'Executed by', 'Result', 'Masking', 'Guardrail', 'Data boundary', 'Values surviving', 'Policy', ''].map((h) => <th key={h} className="px-4 py-2 font-medium">{tr(h)}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.run_id} className="border-t border-white/[0.06] row-hover">
                      <td className="px-4 py-2 text-white/80 whitespace-nowrap">{when(r.created_at)}</td>
                      <td className="px-4 py-2 text-white/70">{r.actor || '—'}</td>
                      <td className="px-4 py-2"><StatusPill value={r.status} /></td>
                      <td className="px-4 py-2"><StatusPill value={r.application_masking} /></td>
                      <td className="px-4 py-2"><StatusPill value={r.guardrail} /></td>
                      <td className="px-4 py-2"><StatusPill value={r.data_boundary} /></td>
                      <td className="px-4 py-2 tabular-nums text-white/80">{r.residual_value_count ?? '—'}</td>
                      <td className="px-4 py-2 text-white/70">{r.policy_version || 'default'}</td>
                      <td className="px-4 py-2 text-right">
                        <button onClick={() => pdf(r.run_id)} disabled={pdfBusy === r.run_id} className="inline-flex items-center gap-1 text-accent-teal hover:underline disabled:opacity-40">
                          <FileDown size={13} />{pdfBusy === r.run_id ? tr('Preparing PDF…') : 'PDF'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      )}
    </>
  )
}
