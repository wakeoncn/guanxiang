import type { ReactNode } from 'react'

import en from './dict/en.json'
import es from './dict/es.json'
import fr from './dict/fr.json'
import de from './dict/de.json'
import ja from './dict/ja.json'
import { LANGUAGES, getLanguage, setLanguage, type Lang } from './languages'

const DICTS: Record<Exclude<Lang, 'zh'>, Record<string, string>> = { en, ja, es, fr, de }

export function tr(source: string, params?: Array<string | number>): string {
  const lang = getLanguage()
  if (lang === 'zh') return source
  let text = DICTS[lang]?.[source] ?? source
  if (params) {
    params.forEach((value, index) => {
      text = text.split(`{${index}}`).join(String(value))
    })
  }
  return text
}

export function useI18n() {
  const lang = getLanguage()
  return { lang, tr }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = getLanguage()
  }
  return <>{children}</>
}

export function LanguageSwitcher({ className = '' }: { className?: string }) {
  const lang = getLanguage()
  return (
    <select
      className={className || 'lang-switcher'}
      aria-label="Language"
      value={lang}
      onChange={(event) => setLanguage(event.target.value as Lang)}
    >
      {LANGUAGES.map((item) => (
        <option key={item.code} value={item.code}>{item.label}</option>
      ))}
    </select>
  )
}

export { getLanguage, setLanguage }
export type { Lang }
