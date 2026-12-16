import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
import { I18nProvider } from './i18n'
import './styles.css'
import { tr } from './i18n';

const container = document.getElementById('root')
if (!container) {
  throw new Error(tr("缺少根节点"))
}

createRoot(container).render(
  <StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </StrictMode>,
)
