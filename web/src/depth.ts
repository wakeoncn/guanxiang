
import { tr } from './i18n';/**
 * 思考深度档位（与后端 `backend/app/web_agent/depths.py` 一一对应）。
 *
 * 数值是每轮分析允许的最大模型决策步数；数据域越多，首页默认档越高。
 * 两边各写契约测试，调整档位时必须同步修改。
 */

export type DepthKey =
  | 'fast'
  | 'cross_domain'
  | 'multi_domain'
  | 'extended'
  | 'maximum'

export type DepthOption = {
  key: DepthKey
  label: string
  rounds: number
  /** 运行中进度区的预计耗时文案 */
  progress: string
}

export const DEPTH_OPTIONS: DepthOption[] = [
  { key: 'fast', label: tr("快速"), rounds: 20, progress: tr("通常需要 1–2 分钟") },
  { key: 'cross_domain', label: tr("跨域"), rounds: 40, progress: tr("通常需要 2–4 分钟") },
  { key: 'multi_domain', label: tr("多域"), rounds: 60, progress: tr("通常需要 3–6 分钟") },
  { key: 'extended', label: tr("更长"), rounds: 80, progress: tr("通常需要 5–10 分钟") },
  {
    key: 'maximum',
    label: tr("最高"),
    rounds: 200,
    progress: tr("可能超过 10 分钟，可以先去忙别的"),
  },
]

export const DEFAULT_DEPTH: DepthKey = 'fast'

const BY_KEY = new Map(DEPTH_OPTIONS.map((option) => [option.key, option]))

export function depthOption(value?: string | null): DepthOption {
  return BY_KEY.get(value as DepthKey) ?? DEPTH_OPTIONS[0]!
}

export function depthRank(key: DepthKey): number {
  return DEPTH_OPTIONS.findIndex((option) => option.key === key)
}

/** 数据域数量 → 自动档：1→20、2→40、3→60、≥4→80。 */
export function autoDepthForCount(count: number): DepthKey {
  if (count >= 4) return 'extended'
  if (count === 3) return 'multi_domain'
  if (count === 2) return 'cross_domain'
  return 'fast'
}

/** 自动档只升不降：当前比目标高时保持不变。 */
export function higherDepth(current: DepthKey, target: DepthKey): DepthKey {
  return depthRank(current) >= depthRank(target) ? current : target
}
