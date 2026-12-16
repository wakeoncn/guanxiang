import { request } from './client'

export type SponsorAd = {
  id: string
  eyebrow: string
  title: string
  body: string
  cta: string
  url: string
}

export type SponsorPayload = {
  enabled: boolean
  source: string
  ads: SponsorAd[]
  commercial_url: string
  copyright: {
    holder: string
    year: number
    license: string
    repo: string
  }
}

export const getSponsor = () => request<SponsorPayload>('/api/public/sponsor')
