import { useEffect, useState } from 'react'
import { LayoutGrid, ShieldCheck, FileStack, Layers, Cpu, Flame, MessageSquare, FileText, BookOpen, Leaf, SlidersHorizontal, Database, Calculator, BarChart3, UserCog, ChevronDown, LogOut, Sun, Moon, Sparkles, MoreHorizontal } from 'lucide-react'
import { BANK } from '../data/bank'
import { platformEnabled } from '../lib/platform'
import { authEnabled, currentUser, logout } from '../lib/auth'
import { useTheme } from '../ThemeContext'

// Workspace (the MVP: assistant and report builder) first and always open; Command Center on its own;
// the rest in dropdown groups that open on click, so the sidebar stays short.
export const NAV = [
  { group: 'Workspace', fixed: true, items: [
    { id: 'chat', icon: MessageSquare, label: 'AI Assistant' },
    { id: 'builder', icon: SlidersHorizontal, label: 'Report Builder' },
  ] },
  { group: null, items: [
    { id: 'home', icon: LayoutGrid, label: 'Command Center' },
  ] },
  { group: 'Insights', icon: Sparkles, items: [
    { id: 'compliance', icon: ShieldCheck, label: 'Compliance Intelligence', badge: '1' },
    { id: 'frameworks', icon: FileStack, label: 'Reports & Scenarios', badge: '2' },
    { id: 'portfolio', icon: Layers, label: 'Portfolio Analytics', badge: '3' },
    { id: 'governance', icon: Cpu, label: 'AI Governance & FinOps', badge: '4' },
  ] },
  { group: 'Data & Accounting', icon: Database, items: [
    { id: 'datahub', icon: Database, label: 'ESG Data Hub' },
    { id: 'accounting', icon: Calculator, label: 'GHG Accounting' },
    { id: 'metrics', icon: BarChart3, label: 'ESG Metrics' },
    { id: 'ghg', icon: Flame, label: 'GHG Inventory' },
  ] },
  { group: 'More', icon: MoreHorizontal, items: [
    { id: 'reports', icon: FileText, label: 'Report Runs' },
    { id: 'reference', icon: BookOpen, label: 'Reference' },
    { id: 'users', icon: UserCog, label: 'User Management', adminOnly: true },
  ] },
]

function Item({ it, on, onNavigate, nested }) {
  return (
    <button onClick={() => onNavigate(it.id)}
      className={`w-full flex items-center gap-3 ${nested ? 'pl-5 pr-3 py-2' : 'px-3 py-2.5'} rounded-xl text-[13px] transition-all ${on ? 'bg-gradient-to-r from-accent-blue/20 to-accent-teal/10 text-white border border-accent-blue/25' : 'text-white/60 hover:text-white hover:bg-white/[0.05] border border-transparent'}`}>
      <it.icon size={nested ? 15 : 17} className={on ? 'text-accent-teal' : ''} />
      <span className="flex-1 text-left">{it.label}</span>
      {it.badge && <span className={`text-[10px] w-5 h-5 rounded-md flex items-center justify-center ${on ? 'bg-accent-teal/20 text-accent-teal' : 'bg-white/[0.06] text-white/40'}`}>{it.badge}</span>}
    </button>
  )
}

export default function Sidebar({ active, onNavigate }) {
  const user = authEnabled ? currentUser() : null
  const { isDark, toggleTheme } = useTheme()
  const visible = (g) => g.items.filter((it) => !it.adminOnly || (authEnabled && user?.isAdmin))
  const groupOf = (id) => NAV.find((g) => g.items.some((i) => i.id === id))?.group
  const [open, setOpen] = useState(() => new Set([groupOf(active)].filter(Boolean)))
  // the group of the page that is open always shows its items
  useEffect(() => { const g = groupOf(active); if (g) setOpen((o) => (o.has(g) ? o : new Set([...o, g]))) }, [active])
  const toggle = (g) => setOpen((o) => { const n = new Set(o); n.has(g) ? n.delete(g) : n.add(g); return n })

  return (
    <aside className="w-[272px] shrink-0 h-full flex flex-col relative z-20 bg-dark-800/90 backdrop-blur-xl border-r border-white/[0.06]">
      <div className="px-6 pt-7 pb-5">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-accent-blue to-accent-teal flex items-center justify-center shadow-neon-blue"><Leaf className="w-5 h-5 text-ink" /></div>
          <div>
            <div className="font-display font-bold text-white text-[15px] leading-tight">ESG Intelligence</div>
            <div className="text-[11px] text-white/45">{BANK.name}</div>
          </div>
        </div>
      </div>

      <nav className="flex-1 px-4 space-y-4 overflow-y-auto pb-4">
        {NAV.map((g, gi) => {
          const items = visible(g)
          if (!items.length) return null
          if (!g.group || g.fixed) {
            return (
              <div key={g.group || gi}>
                {g.group && <div className="eyebrow px-3 mb-2">{g.group}</div>}
                <div className="space-y-0.5">{items.map((it) => <Item key={it.id} it={it} on={active === it.id} onNavigate={onNavigate} />)}</div>
              </div>
            )
          }
          const isOpen = open.has(g.group)
          const hasActive = items.some((it) => it.id === active)
          return (
            <div key={g.group}>
              <button onClick={() => toggle(g.group)} aria-expanded={isOpen}
                className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all border border-transparent ${hasActive ? 'text-white' : 'text-white/60 hover:text-white hover:bg-white/[0.05]'}`}>
                <g.icon size={17} className={hasActive ? 'text-accent-teal' : ''} />
                <span className="flex-1 text-left">{g.group}</span>
                <ChevronDown size={15} className={`transition-transform ${isOpen ? 'rotate-180' : ''}`} />
              </button>
              {isOpen && <div className="mt-0.5 ml-3 pl-2 border-l border-white/[0.08] space-y-0.5">{items.map((it) => <Item key={it.id} it={it} nested on={active === it.id} onNavigate={onNavigate} />)}</div>}
            </div>
          )
        })}
      </nav>

      <div className="m-4 p-4 rounded-2xl bg-white/[0.03] border border-white/[0.07]">
        <div className="flex items-center gap-2 mb-1.5">
          <span className="w-2 h-2 rounded-full bg-esg-green animate-pulse" /><span className="text-[11px] text-white/60 flex-1">{platformEnabled ? 'Platform connected' : 'Demo mode'}</span>
          <button onClick={toggleTheme} title={isDark ? 'Switch to light mode' : 'Switch to dark mode'} aria-label="Toggle theme"
            className="p-1.5 rounded-lg text-white/55 hover:text-white hover:bg-white/10">{isDark ? <Sun size={14} /> : <Moon size={14} />}</button>
        </div>
        {user && (
          <div className="flex items-center gap-2 mb-2 pb-2 border-b border-white/[0.07]">
            <div className="min-w-0 flex-1"><div className="text-[11px] text-white/70 truncate" title={user.email}>{user.email}</div><div className="text-[10px] text-white/40">{user.roleLabel}</div></div>
            <button onClick={logout} title="Sign out" className="p-1.5 rounded-lg text-white/50 hover:text-white hover:bg-white/10"><LogOut size={14} /></button>
          </div>
        )}
        <div className="text-[10px] text-white/40 leading-relaxed">{platformEnabled ? 'Live data from AWS' : 'Synthetic demo data'}<br />Made by Tokaicom Mitra Indonesia</div>
      </div>
    </aside>
  )
}
