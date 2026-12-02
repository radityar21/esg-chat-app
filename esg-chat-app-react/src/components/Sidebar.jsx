import { LayoutGrid, MessageSquare, FileText, ShieldCheck, Flame, Layers, Cpu, UserCog, Leaf, LogOut, Sun, Moon, Languages } from 'lucide-react'
import { BANK } from '../data/bank'
import { platformEnabled } from '../lib/platform'
import { authEnabled, currentUser, logout } from '../lib/auth'
import { useTheme } from '../ThemeContext'
import { LANGUAGES, useI18n } from '../i18n'

// Few top-level sections; a section with several pages shows them as tabs above the page (SectionTabs in App.jsx).
export const SECTIONS = [
  { id: 'overview', icon: LayoutGrid, labelKey: 'nav.overview', pages: [{ id: 'home', labelKey: 'nav.overview' }] },
  { id: 'assistant', icon: MessageSquare, labelKey: 'nav.assistant', pages: [{ id: 'chat', labelKey: 'nav.assistant' }] },
  { id: 'reports', icon: FileText, labelKey: 'nav.reports', pages: [{ id: 'builder', labelKey: 'nav.build' }, { id: 'reports', labelKey: 'nav.history' }] },
  { id: 'compliance', icon: ShieldCheck, labelKey: 'nav.compliance', pages: [{ id: 'compliance', labelKey: 'nav.readiness' }, { id: 'frameworks', labelKey: 'nav.frameworks' },
    { id: 'datahub', labelKey: 'nav.evidence' }, { id: 'reference', labelKey: 'nav.reference' }] },
  { id: 'emissions', icon: Flame, labelKey: 'nav.emissions', pages: [{ id: 'ghg', labelKey: 'nav.inventory' }, { id: 'accounting', labelKey: 'nav.accounting' },
    { id: 'metrics', labelKey: 'nav.indicators' }] },
  { id: 'portfolio', icon: Layers, labelKey: 'nav.portfolio', pages: [{ id: 'portfolio', labelKey: 'nav.portfolioAnalysis' }] },
]
export const ADMIN = { labelKey: 'nav.admin', items: [{ id: 'governance', icon: Cpu, labelKey: 'nav.governance' }, { id: 'users', icon: UserCog, labelKey: 'nav.users', adminOnly: true }] }
export const sectionOf = (page) => SECTIONS.find((s) => s.pages.some((p) => p.id === page)) || null
// kept for App.jsx presenter shortcuts and other callers
export const NAV = [{ group: 'all', items: [...SECTIONS.flatMap((s) => s.pages.map((p) => ({ id: p.id }))), ...ADMIN.items] }]

function Segmented({ label, options, value, onChange }) {
  return (
    <div role="group" aria-label={label} className="inline-flex w-full p-1 rounded-xl bg-white/[0.05] border border-white/[0.08]">
      {options.map((o) => {
        const on = value === o.id
        return (
          <button key={o.id} type="button" aria-pressed={on} lang={o.lang} onClick={() => onChange(o.id)}
            className={`flex-1 min-w-0 min-h-[34px] px-1.5 inline-flex items-center justify-center gap-1.5 rounded-lg text-[11.5px] whitespace-nowrap font-medium transition-colors ${on ? 'bg-dark-800 text-white shadow-sm ring-1 ring-white/10' : 'text-white/65 hover:text-white'}`}>
            {o.icon && <o.icon size={14} aria-hidden="true" />}{o.label}
          </button>
        )
      })}
    </div>
  )
}

function NavButton({ icon: Icon, label, on, onClick }) {
  return (
    <button onClick={onClick} aria-current={on ? 'page' : undefined}
      className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-[13px] transition-all border ${on ? 'nav-on bg-gradient-to-r from-accent-blue/20 to-accent-teal/10 text-white border-accent-blue/25' : 'text-white/65 hover:text-white hover:bg-white/[0.05] border-transparent'}`}>
      <Icon size={17} className={on ? 'text-accent-teal' : ''} />
      <span className="flex-1 text-left">{label}</span>
    </button>
  )
}

export default function Sidebar({ active, onNavigate }) {
  const user = authEnabled ? currentUser() : null
  const { theme, setTheme } = useTheme()
  const { t, language, setLanguage } = useI18n()
  const section = sectionOf(active)
  const admin = ADMIN.items.filter((it) => !it.adminOnly || (authEnabled && user?.isAdmin))
  return (
    <aside aria-label={t('nav.label')} className="w-[248px] shrink-0 h-full flex flex-col relative z-20 bg-dark-800/90 backdrop-blur-xl border-r border-white/[0.06]">
      <div className="px-5 pt-6 pb-5">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-accent-blue to-accent-teal flex items-center justify-center shadow-neon-blue brand-mark"><Leaf className="w-5 h-5 text-ink" /></div>
          <div>
            <div className="font-display font-bold text-white text-[15px] leading-tight">ESG Intelligence</div>
            <div className="text-[11px] text-white/45">{BANK.name}</div>
          </div>
        </div>
      </div>

      <nav className="flex-1 px-3 overflow-y-auto pb-4">
        <div className="space-y-0.5">
          {SECTIONS.map((s) => <NavButton key={s.id} icon={s.icon} label={t(s.labelKey)} on={section?.id === s.id} onClick={() => onNavigate(s.pages[0].id)} />)}
        </div>
        {admin.length > 0 && (
          <div className="mt-6">
            <div className="eyebrow px-3 mb-2">{t(ADMIN.labelKey)}</div>
            <div className="space-y-0.5">{admin.map((it) => <NavButton key={it.id} icon={it.icon} label={t(it.labelKey)} on={active === it.id} onClick={() => onNavigate(it.id)} />)}</div>
          </div>
        )}
      </nav>

      <div className="px-3 pb-3 space-y-2">
        <Segmented label={t('lang.group')} value={language} onChange={setLanguage}
          options={LANGUAGES.map((l) => ({ id: l.id, label: l.label, lang: l.htmlLang, icon: l.id === 'en' ? Languages : null }))} />
        <Segmented label={t('theme.group')} value={theme} onChange={setTheme}
          options={[{ id: 'light', label: t('theme.light'), icon: Sun }, { id: 'dark', label: t('theme.dark'), icon: Moon }]} />
      </div>
      <div className="mx-3 mb-3 p-3.5 rounded-2xl bg-white/[0.03] border border-white/[0.07]">
        <div className="flex items-center gap-2 mb-1.5"><span className="w-2 h-2 rounded-full bg-esg-green animate-pulse" /><span className="text-[11px] text-white/65">{platformEnabled ? t('side.companyData') : t('side.sample')}</span></div>
        {user && (
          <div className="flex items-center gap-2 mb-2 pb-2 border-b border-white/[0.07]">
            <div className="min-w-0 flex-1"><div className="text-[11px] text-white/70 truncate" title={user.email}>{user.email}</div><div className="text-[10px] text-white/45">{user.roleLabel}</div></div>
            <button onClick={logout} title={t('side.signOut')} aria-label={t('side.signOut')} className="p-1.5 rounded-lg text-white/55 hover:text-white hover:bg-white/10"><LogOut size={14} /></button>
          </div>
        )}
        <div className="text-[10px] text-white/45 leading-relaxed">{platformEnabled ? t('side.latest') : t('side.synthetic')}<br />{t('side.madeBy')}</div>
      </div>
    </aside>
  )
}
