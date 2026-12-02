import { useState, useEffect } from 'react'
import { ThemeProvider } from './ThemeContext'
import Sidebar, { NAV, sectionOf } from './components/Sidebar'
import { LanguageProvider, useI18n } from './i18n'
import Home from './pages/Home'
import Compliance from './pages/Compliance'
import Frameworks from './pages/Frameworks'
import Portfolio from './pages/Portfolio'
import Governance from './pages/Governance'
import GhgInventory from './pages/GhgInventory'
import Chat from './pages/Chat'
import Reports from './pages/Reports'
import Reference from './pages/Reference'
import ReportBuilder from './pages/ReportBuilder'
import DataHub from './pages/DataHub'
import GhgAccounting from './pages/GhgAccounting'
import EsgMetrics from './pages/EsgMetrics'
import UserManagement from './pages/UserManagement'
import AuthGate from './components/AuthGate'

// Presenter shortcuts keep their original numbering, independent of the sidebar layout
const ORDER = ['home', 'compliance', 'frameworks', 'portfolio', 'governance', 'ghg', 'datahub', 'accounting', 'metrics']
  .filter((id) => NAV.some((g) => g.items.some((i) => i.id === id)))

function AppContent() {
  const [page, setPageRaw] = useState('home')
  const [chatSeed, setChatSeed] = useState(null) // a prompt another page asks the assistant (for example "analyse finding A-1")
  const setPage = (p, opts = {}) => { if (opts.prompt) setChatSeed({ prompt: opts.prompt, at: Date.now() }); setPageRaw(p) }

  // Presenter shortcuts: keys 1-9 jump between pages
  useEffect(() => {
    const onKey = (e) => {
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName) || e.metaKey || e.ctrlKey) return
      const n = Number(e.key)
      if (n >= 1 && n <= ORDER.length) setPageRaw(ORDER[n - 1])
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const pages = {
    home: <Home onNavigate={setPage} />,
    compliance: <Compliance onNavigate={setPage} />,
    frameworks: <Frameworks />,
    portfolio: <Portfolio />,
    governance: <Governance />,
    ghg: <GhgInventory />,
    datahub: <DataHub onNavigate={setPage} />,
    accounting: <GhgAccounting onNavigate={setPage} />,
    metrics: <EsgMetrics onNavigate={setPage} />,
    chat: <Chat seed={chatSeed} onSeedUsed={() => setChatSeed(null)} />,
    builder: <ReportBuilder />,
    reports: <Reports />,
    reference: <Reference />,
    users: <UserManagement />,
  }

  return (
    <div className="app-shell flex h-screen overflow-hidden bg-dark-900">
      <div className="app-glow fixed inset-0 pointer-events-none overflow-hidden">
        <div className="absolute -top-40 -right-40 w-[28rem] h-[28rem] bg-accent-blue/[0.07] rounded-full blur-3xl" />
        <div className="absolute -bottom-40 -left-20 w-[28rem] h-[28rem] bg-accent-teal/[0.06] rounded-full blur-3xl" />
        <div className="absolute top-1/3 left-1/2 w-[34rem] h-[34rem] bg-accent-purple/[0.04] rounded-full blur-3xl" />
      </div>
      <Sidebar active={page} onNavigate={setPage} />
      <main className="flex-1 overflow-hidden flex flex-col relative z-10">
        <SectionTabs page={page} onNavigate={setPage} />
        <div key={page} className="flex-1 overflow-hidden flex flex-col">{pages[page]}</div>
      </main>
    </div>
  )
}

// Pages of the current section as tabs (only when the section has more than one page)
function SectionTabs({ page, onNavigate }) {
  const { t } = useI18n()
  const s = sectionOf(page)
  if (!s || s.pages.length < 2) return null
  return (
    <div role="tablist" aria-label={t('nav.sectionPages', { section: t(s.labelKey) })} className="section-tabs shrink-0 flex gap-1 px-10 pt-4 border-b border-white/[0.07]">
      {s.pages.map((p) => {
        const on = p.id === page
        return (
          <button key={p.id} role="tab" aria-selected={on} onClick={() => onNavigate(p.id)}
            className={`-mb-px px-4 py-2.5 text-[13px] border-b-2 transition-colors ${on ? 'border-accent-teal text-white font-medium' : 'border-transparent text-white/60 hover:text-white'}`}>
            {t(p.labelKey)}
          </button>
        )
      })}
    </div>
  )
}

export default function App() {
  return (
    <LanguageProvider>
    <ThemeProvider>
      <AuthGate>
        <AppContent />
      </AuthGate>
    </ThemeProvider>
    </LanguageProvider>
  )
}
