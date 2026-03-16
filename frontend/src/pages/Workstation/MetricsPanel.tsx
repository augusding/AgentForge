import { motion } from 'framer-motion'
import { TrendingUp, TrendingDown, Minus, Target } from 'lucide-react'
import type { PositionMetric } from '../../types/workstation'

interface Props {
  metrics: PositionMetric[]
}

function formatValue(value: number | null, unit: string): string {
  if (value == null) return '--'
  if (unit === '%') return `${value.toFixed(1)}%`
  if (unit === 'yuan' || unit === 'CNY') return `¥${value.toLocaleString()}`
  return value.toLocaleString()
}

function ChangeIndicator({ change, direction }: { change: number | null; direction: string }) {
  if (change == null) return null

  const isPositive = change > 0
  const isNeutral = change === 0

  // Determine color: for "lower_is_better", positive change is bad (red)
  let colorClass = 'text-text-muted'
  if (!isNeutral) {
    if (direction === 'lower_is_better') {
      colorClass = isPositive ? 'text-danger' : 'text-success'
    } else {
      colorClass = isPositive ? 'text-success' : 'text-danger'
    }
  }

  return (
    <span className={`inline-flex items-center gap-0.5 text-xs font-medium ${colorClass}`}>
      {isNeutral ? (
        <Minus size={12} />
      ) : isPositive ? (
        <TrendingUp size={12} />
      ) : (
        <TrendingDown size={12} />
      )}
      {isNeutral ? '0' : `${isPositive ? '+' : ''}${change.toFixed(1)}%`}
    </span>
  )
}

export default function MetricsPanel({ metrics }: Props) {
  if (!metrics.length) return null

  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      {metrics.map((m, i) => (
        <motion.div
          key={m.key}
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3, delay: i * 0.05 }}
          className="bg-surface border border-border rounded-xl p-5 hover:shadow-md transition-shadow"
        >
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-medium text-text-muted tracking-wide">
              {m.name}
            </span>
            <ChangeIndicator change={m.change} direction={m.direction} />
          </div>

          <div className="flex items-baseline gap-1.5">
            <span className="text-2xl font-bold text-text">
              {formatValue(m.value, m.unit)}
            </span>
            {m.unit && m.unit !== '%' && m.unit !== 'yuan' && m.unit !== 'CNY' && (
              <span className="text-sm text-text-muted">{m.unit}</span>
            )}
          </div>

          {m.target && (
            <div className="mt-2 flex items-center gap-1 text-xs text-text-muted">
              <Target size={11} />
              <span>目标: {m.target}</span>
            </div>
          )}
        </motion.div>
      ))}
    </div>
  )
}
