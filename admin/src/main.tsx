import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { I18nProvider } from './i18n'
import './styles.css'
import { tr } from './i18n';

const rootEl = document.getElementById('root')
if (!rootEl) throw new Error(tr("找不到 #root 挂载点"))

createRoot(rootEl).render(
  <StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </StrictMode>,
)
