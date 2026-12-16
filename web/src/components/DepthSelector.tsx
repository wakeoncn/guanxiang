import { DEPTH_OPTIONS, type DepthKey } from '../depth'
import { tr } from '../i18n';

type Props = {
  value: DepthKey
  onChange: (key: DepthKey) => void
  /** 分析运行中：预算已锁定，改档只对下一问生效。 */
  disabled?: boolean
}

export function DepthSelector({ value, onChange, disabled = false }: Props) {
  return (
    <div className="depth-picker">
      <div className="depth-picker-head">
        <span className="depth-picker-label">{tr("思考深度")}</span>
        <div className="depth-tabs" role="group" aria-label={tr("思考深度")}>
          {DEPTH_OPTIONS.map((option) => (
            <button
              key={option.key}
              type="button"
              className="depth-tab"
              aria-label={`${option.label} ${option.rounds}`}
              aria-pressed={value === option.key}
              disabled={disabled}
              onClick={() => onChange(option.key)}
            >
              {option.label}
              <span className="depth-rounds">{option.rounds}</span>
            </button>
          ))}
        </div>
      </div>
      <p className="hint depth-picker-hint">
        {disabled
          ? tr("分析进行中，完成后可修改；新档位用于下一问")
          : tr("数值越大，分析越深入，耗时也越长")}
      </p>
    </div>
  )
}
