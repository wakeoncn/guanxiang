import { useEffect, useState } from 'react'

import { getSponsor, type SponsorPayload } from '../api/sponsor'
import { tr } from '../i18n';

const FALLBACK: SponsorPayload = {
  enabled: true,
  source: 'fallback',
  ads: [{
    id: 'guanxiang-commercial',
    eyebrow: tr("商业版"),
    title: tr("需要开箱即用的 8 大经营数据域？"),
    body: tr("私有化部署、数据接入、语义建模、权限配置与持续支持，按需交付。"),
    cta: tr("访问 wakeon.cn"),
    url: 'http://www.wakeon.cn/',
  }],
  commercial_url: 'http://www.wakeon.cn/',
  copyright: {
    holder: tr("观象问数"),
    year: new Date().getFullYear(),
    license: 'AGPL-3.0',
    repo: 'https://github.com/wakeoncn/guanxiang',
  },
}

export default function SiteFooter() {
  const [data, setData] = useState<SponsorPayload>(FALLBACK)

  useEffect(() => {
    const controller = new AbortController()
    getSponsor()
      .then((payload) => {
        if (!controller.signal.aborted) setData(payload)
      })
      .catch(() => {
        // 后端不可达时保留静态兜底
      })
    return () => controller.abort()
  }, [])

  const ad = data.enabled ? data.ads[0] : undefined
  const copyright = data.copyright ?? FALLBACK.copyright
  const commercialUrl = data.commercial_url || FALLBACK.commercial_url

  return (
    <footer className="site-footer">
      {ad && (
        <aside className="footer-ad" aria-label={tr("商业版信息")}>
          <div className="footer-ad-copy">
            <span className="footer-ad-eyebrow">{tr(ad.eyebrow) || tr("商业版")}</span>
            <strong>{tr(ad.title)}</strong>
            {ad.body && <p>{tr(ad.body)}</p>}
          </div>
          <a
            className="btn btn-ghost"
            href={ad.url}
            target="_blank"
            rel="noopener noreferrer"
          >
            {tr(ad.cta) || tr("了解商业版")}
          </a>
        </aside>
      )}
      <div className="footer-meta">
        <span>© {copyright.year} {tr(copyright.holder)}</span>
        <a href={commercialUrl} target="_blank" rel="noopener noreferrer">
          wakeon.cn
        </a>
        <span>{copyright.license}</span>
        <a href={copyright.repo} target="_blank" rel="noopener noreferrer">
          GitHub
        </a>
      </div>
    </footer>
  )
}
