export type Lang = 'zh' | 'en' | 'ja' | 'es' | 'fr' | 'de'

export const LANGUAGES: Array<{ code: Lang; label: string }> = [
  { code: 'zh', label: '中文' },
  { code: 'en', label: 'English' },
  { code: 'ja', label: '日本語' },
  { code: 'es', label: 'Español' },
  { code: 'fr', label: 'Français' },
  { code: 'de', label: 'Deutsch' },
]

export const LANG_STORAGE_KEY = 'gx_lang'

const SUPPORTED = new Set(LANGUAGES.map((item) => item.code))

export function normalizeLanguage(value: string | null | undefined): Lang | null {
  const code = String(value || '').trim().toLowerCase().split('-')[0]
  return SUPPORTED.has(code as Lang) ? (code as Lang) : null
}

export function detectLanguage(): Lang {
  const meta = import.meta as unknown as { env?: { MODE?: string } }
  if (meta.env?.MODE === 'test') {
    return normalizeLanguage(localStorage.getItem(LANG_STORAGE_KEY)) || 'zh'
  }
  try {
    const stored = normalizeLanguage(localStorage.getItem(LANG_STORAGE_KEY))
    if (stored) return stored
  } catch {
    // localStorage may be unavailable in private mode
  }
  const candidates = typeof navigator !== 'undefined'
    ? [navigator.language, ...(navigator.languages || [])]
    : []
  for (const candidate of candidates) {
    const matched = normalizeLanguage(candidate)
    if (matched) return matched
  }
  return 'zh'
}

export function getLanguage(): Lang {
  return detectLanguage()
}

export function setLanguage(lang: Lang): void {
  try {
    localStorage.setItem(LANG_STORAGE_KEY, lang)
  } catch {
    // ignore storage failures; the document still reloads in the selected language
  }
  document.documentElement.lang = lang
  window.location.reload()
}
