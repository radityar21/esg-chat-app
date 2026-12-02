// Language (English / Bahasa Indonesia) for the platform chrome: navigation, sidebar, page headers, panels, tabs, buttons.
// Keys (t) cover the navigation; phrases (tr) translate English UI strings by exact match and fall back to English, so a
// string without a translation is never blank. Report language is chosen separately in the Report Builder.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import PHRASES_ID from './phrases.id.json'

export const LANGUAGES = [
  { id: 'en', label: 'English', htmlLang: 'en', locale: 'en-US' },
  { id: 'id', label: 'Bahasa Indonesia', htmlLang: 'id', locale: 'id-ID' },
]
const KEY = 'esg-language'

const KEYS = {
  en: {
    'nav.overview': 'Overview', 'nav.assistant': 'ESG Assistant', 'nav.reports': 'Reports', 'nav.compliance': 'Compliance',
    'nav.emissions': 'Emissions', 'nav.portfolio': 'Portfolio', 'nav.build': 'Build a report', 'nav.history': 'Report history',
    'nav.readiness': 'Readiness', 'nav.frameworks': 'Frameworks and scenarios', 'nav.evidence': 'Data and evidence',
    'nav.reference': 'Reference', 'nav.inventory': 'Emissions inventory', 'nav.accounting': 'Emissions accounting',
    'nav.indicators': 'ESG indicators', 'nav.portfolioAnalysis': 'Portfolio analysis', 'nav.admin': 'Administration',
    'nav.governance': 'AI governance', 'nav.users': 'Manage users', 'nav.sectionPages': '{section} pages', 'nav.label': 'Navigation',
    'side.companyData': 'Company data available', 'side.sample': 'Sample data', 'side.latest': 'Latest data available',
    'side.synthetic': 'Synthetic sample data', 'side.signOut': 'Sign out', 'side.madeBy': 'Made by Tokaicom Mitra Indonesia',
    'theme.group': 'Appearance', 'theme.light': 'Light', 'theme.dark': 'Dark', 'lang.group': 'Language',
  },
  id: {
    'nav.overview': 'Ringkasan', 'nav.assistant': 'Asisten ESG', 'nav.reports': 'Laporan', 'nav.compliance': 'Kepatuhan',
    'nav.emissions': 'Emisi', 'nav.portfolio': 'Portofolio', 'nav.build': 'Buat laporan', 'nav.history': 'Riwayat laporan',
    'nav.readiness': 'Kesiapan', 'nav.frameworks': 'Kerangka dan skenario', 'nav.evidence': 'Data dan bukti',
    'nav.reference': 'Referensi', 'nav.inventory': 'Inventaris emisi', 'nav.accounting': 'Perhitungan emisi',
    'nav.indicators': 'Indikator ESG', 'nav.portfolioAnalysis': 'Analisis portofolio', 'nav.admin': 'Administrasi',
    'nav.governance': 'Tata kelola AI', 'nav.users': 'Kelola pengguna', 'nav.sectionPages': 'Halaman {section}', 'nav.label': 'Navigasi',
    'side.companyData': 'Data perusahaan tersedia', 'side.sample': 'Contoh data', 'side.latest': 'Data terbaru tersedia',
    'side.synthetic': 'Contoh data sintetis', 'side.signOut': 'Keluar', 'side.madeBy': 'Dibuat oleh Tokaicom Mitra Indonesia',
    'theme.group': 'Tampilan', 'theme.light': 'Terang', 'theme.dark': 'Gelap', 'lang.group': 'Bahasa',
  },
}

const LanguageContext = createContext({ language: 'en', setLanguage: () => {}, t: (k) => k, tr: (s) => s, locale: 'en-US' })

function saved() {
  try { const v = window.localStorage.getItem(KEY); return LANGUAGES.some((l) => l.id === v) ? v : null } catch { return null }
}

export function LanguageProvider({ children }) {
  const [language, setLang] = useState(() => saved() || 'en')
  useEffect(() => { document.documentElement.lang = LANGUAGES.find((l) => l.id === language)?.htmlLang || 'en' }, [language])
  const setLanguage = useCallback((l) => { setLang(l); try { window.localStorage.setItem(KEY, l) } catch { /* private mode */ } }, [])
  const t = useCallback((key, vars) => {
    let s = KEYS[language]?.[key] ?? KEYS.en[key] ?? key
    for (const [k, v] of Object.entries(vars || {})) s = s.replace(`{${k}}`, v)
    return s
  }, [language])
  const tr = useCallback((s) => (language === 'id' && typeof s === 'string' ? PHRASES_ID[s] ?? s : s), [language])
  const value = useMemo(() => ({ language, setLanguage, t, tr, locale: LANGUAGES.find((l) => l.id === language)?.locale }), [language, setLanguage, t, tr])
  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
}

export const useI18n = () => useContext(LanguageContext)
