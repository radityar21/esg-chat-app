import { useState } from 'react'
import { UserPlus, Loader2, RefreshCw, Trash2, KeyRound, Ban, CheckCircle2, ShieldAlert, History } from 'lucide-react'
import { PageHeader, Panel, Pill, Button } from '../components/ui'
import { api, platformEnabled, useLive } from '../lib/platform'
import { authEnabled, currentUser } from '../lib/auth'

// User management for administrators. The API enforces every rule (lambda/platform_api/users.py); the UI only hides
// buttons the caller is not allowed to use.
const ROLE_TONE = { 'master-administrator': 'purple', admin: 'blue', viewer: 'slate' }
const STATUS = { CONFIRMED: 'Active', FORCE_CHANGE_PASSWORD: 'Invitation pending', RESET_REQUIRED: 'Password reset pending', UNCONFIRMED: 'Unconfirmed' }

export default function UserManagement() {
  const me = currentUser()
  if (!platformEnabled || !authEnabled) {
    return <Shell><Panel><p className="text-sm text-white/60 py-4">User management needs the platform API and sign-in (Cognito).</p></Panel></Shell>
  }
  if (!me?.isAdmin) {
    return <Shell><Panel><p className="text-sm text-white/60 py-4">Only administrators can manage users.</p></Panel></Shell>
  }
  return <Users />
}

function Shell({ children, right }) {
  return (
    <div className="flex-1 overflow-y-auto p-10 animate-fade-in">
      <PageHeader eyebrow="Workspace · User management" title="Who can use the platform, and with which role"
        desc="Invite colleagues, set their role and disable access. Master administrators can also delete users, reset passwords and grant the master role."
        image="/img/forest-aerial-2.jpg" pos="center 50%">{right}</PageHeader>
      {children}
    </div>
  )
}

function Users() {
  const d = useLive('/admin/users')
  const [email, setEmail] = useState('')
  const [role, setRole] = useState('viewer')
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState(null)

  async function act(action, body, confirmText) {
    if (confirmText && !window.confirm(confirmText)) return
    setBusy(`${action}:${body.username || body.email}`); setMsg(null)
    try {
      const r = await api(`/admin/users/${action}`, { method: 'POST', body })
      setMsg({ tone: 'green', text: r.message || 'Done.' })
      if (action === 'invite') setEmail('')
      d.reload()
    } catch (e) { setMsg({ tone: 'red', text: e.message }) }
    setBusy('')
  }

  const data = d.data
  const roles = data?.roles || []
  const assignable = new Set(data?.assignable_roles || ['admin', 'viewer'])
  const sel = 'rounded-lg bg-white/[0.05] border border-white/10 px-2.5 py-1.5 text-xs text-white/85'
  return (
    <Shell right={<Button variant="ghost" icon={RefreshCw} onClick={d.reload}>Refresh</Button>}>
      <div className="grid grid-cols-12 gap-5">
        <div className="col-span-8 space-y-5">
          <Panel title="Invite a user" subtitle="Cognito emails a temporary password; the user sets their own at the first sign-in.">
            <div className="flex gap-2">
              <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com" className="flex-1 rounded-xl bg-white/[0.05] border border-white/10 px-3 py-2 text-sm text-white" />
              <select value={role} onChange={(e) => setRole(e.target.value)} className={sel}>
                {roles.filter((r) => assignable.has(r.id)).map((r) => <option key={r.id} value={r.id} className="bg-dark-900">{r.label}</option>)}
              </select>
              <Button icon={busy.startsWith('invite') ? Loader2 : UserPlus} onClick={() => act('invite', { email, role })} disabled={!email.trim() || Boolean(busy)}>Invite</Button>
            </div>
            {msg && <p className={`text-xs mt-3 ${msg.tone === 'red' ? 'text-esg-red' : 'text-esg-green'}`}>{msg.text}</p>}
          </Panel>

          <Panel title={`Users${data ? ` · ${data.users.length}` : ''}`} subtitle={data?.note} pad={false}>
            {d.status === 'loading' && <div className="px-6 pb-6"><Loader2 className="w-5 h-5 animate-spin text-accent-blue" /></div>}
            {d.status === 'error' && <p className="px-6 pb-6 text-sm text-esg-red">Could not load users: {d.error}</p>}
            {data && (
              <table className="w-full text-sm">
                <thead><tr className="text-left text-white/40 text-[10px] uppercase tracking-wider">{['User', 'Role', 'Status', 'Actions'].map((h) => <th key={h} className="px-6 py-2.5 font-semibold">{h}</th>)}</tr></thead>
                <tbody>
                  {data.users.map((u) => {
                    const b = (a) => busy === `${a}:${u.username}`
                    return (
                      <tr key={u.username} className={`border-t border-white/[0.05] ${u.enabled ? '' : 'opacity-60'}`}>
                        <td className="px-6 py-3"><div className="text-white/85">{u.email}{u.is_self && <span className="text-[10px] text-accent-teal ml-2">you</span>}</div><div className="text-[10px] text-white/30 font-mono">{u.username}</div></td>
                        <td className="px-6 py-3">
                          {u.can.set_role ? (
                            <select value={u.role || ''} disabled={Boolean(busy)} onChange={(e) => act('role', { username: u.username, role: e.target.value }, `Change the role of ${u.email} to ${roles.find((r) => r.id === e.target.value)?.label}?`)} className={sel}>
                              {!u.role && <option value="" className="bg-dark-900">No role</option>}
                              {roles.filter((r) => assignable.has(r.id) || r.id === u.role).map((r) => <option key={r.id} value={r.id} className="bg-dark-900">{r.label}</option>)}
                            </select>
                          ) : <Pill tone={ROLE_TONE[u.role] || 'slate'}>{u.role_label}</Pill>}
                        </td>
                        <td className="px-6 py-3 text-xs">
                          <Pill tone={!u.enabled ? 'red' : u.status === 'CONFIRMED' ? 'green' : 'amber'}>{!u.enabled ? 'Disabled' : STATUS[u.status] || u.status}</Pill>
                        </td>
                        <td className="px-6 py-3">
                          <div className="flex gap-1.5">
                            {u.can.disable && (u.enabled
                              ? <IconBtn icon={b('enabled') ? Loader2 : Ban} title="Disable and sign out" onClick={() => act('enabled', { username: u.username, enabled: false }, `Disable ${u.email}? They are signed out and cannot sign in until enabled again.`)} />
                              : <IconBtn icon={b('enabled') ? Loader2 : CheckCircle2} title="Enable" onClick={() => act('enabled', { username: u.username, enabled: true })} />)}
                            {u.can.reset_password && <IconBtn icon={b('reset-password') ? Loader2 : KeyRound} title="Reset password" onClick={() => act('reset-password', { username: u.username }, `Reset the password of ${u.email}? They receive a code by email and must set a new password.`)} />}
                            {u.can.delete && <IconBtn danger icon={b('delete') ? Loader2 : Trash2} title="Delete user" onClick={() => act('delete', { username: u.username }, `Delete ${u.email} permanently? This cannot be undone.`)} />}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </Panel>
        </div>

        <div className="col-span-4 space-y-5">
          <Panel title="Roles">
            <ul className="space-y-3 text-xs text-white/60 leading-relaxed">
              <li><Pill tone="purple">Master administrator</Pill><div className="mt-1">Everything an administrator can do, plus deleting users, resetting passwords and granting the master role. There can be several; the last active one cannot be removed.</div></li>
              <li><Pill tone="blue">Administrator</Pill><div className="mt-1">Scans, attestations, Report Builder templates and configurations. Invites users and disables or enables administrators and viewers.</div></li>
              <li><Pill tone="slate">Viewer</Pill><div className="mt-1">Reads every page, chats with the assistant, runs scenarios. Cannot see this page.</div></li>
            </ul>
            <p className="text-[10px] text-white/35 mt-4 flex gap-1.5"><ShieldAlert size={12} className="shrink-0" />These rules apply in the app. The Cognito console and the AWS CLI are not restricted by them.</p>
          </Panel>
          <Panel title={<span className="flex items-center gap-2"><History size={14} />Recent changes</span>} subtitle="Last 50 user-management actions">
            {!data?.audit?.length ? <p className="text-xs text-white/40">No changes yet.</p> : (
              <ul className="space-y-2">
                {data.audit.map((a, i) => (
                  <li key={`${a.at}-${i}`} className="text-[11px] leading-snug">
                    <span className="text-white/80">{a.actor}</span> <span className="text-accent-teal">{a.action.replace('_', ' ')}</span> <span className="text-white/80">{a.target}</span>
                    {a.detail && <span className="text-white/40"> · {a.detail}</span>}
                    <div className="text-[10px] text-white/30">{new Date(a.at).toLocaleString()}</div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      </div>
    </Shell>
  )
}

function IconBtn({ icon: Icon, title, onClick, danger }) {
  return (
    <button title={title} onClick={onClick} className={`p-1.5 rounded-lg border ${danger ? 'border-esg-red/30 text-esg-red hover:bg-esg-red/15' : 'border-white/10 text-white/60 hover:text-white hover:bg-white/10'}`}>
      <Icon size={13} className={Icon === Loader2 ? 'animate-spin' : ''} />
    </button>
  )
}
