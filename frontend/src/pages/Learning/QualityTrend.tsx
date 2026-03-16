import type { QualityPoint } from '../../types/learning'
import { TrendingUp } from 'lucide-react'

interface Props {
  history: QualityPoint[]
}

export default function QualityTrend({ history }: Props) {
  if (!history.length) {
    return (
      <div className="bg-surface border border-border rounded-lg p-4">
        <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
          <TrendingUp size={16} className="text-success" />
          质量趋势
        </h3>
        <p className="text-xs text-text-muted py-4 text-center">暂无质量数据</p>
      </div>
    )
  }

  // Show last 30 days, reversed for chronological order
  const data = [...history].reverse().slice(-30)
  const maxScore = 10
  const chartHeight = 120

  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
        <TrendingUp size={16} className="text-success" />
        质量趋势
      </h3>

      {/* Simple bar chart */}
      <div className="flex items-end gap-[2px] h-[120px]">
        {data.map((d, i) => {
          const h = (d.avg_score / maxScore) * chartHeight
          const color =
            d.avg_score >= 8 ? 'bg-success' :
            d.avg_score >= 6 ? 'bg-accent' :
            d.avg_score >= 4 ? 'bg-warning' : 'bg-danger'

          return (
            <div
              key={d.date}
              className="flex-1 min-w-0 group relative"
              style={{ height: `${chartHeight}px` }}
            >
              <div
                className={`absolute bottom-0 w-full rounded-t-sm ${color} opacity-70 hover:opacity-100 transition-opacity`}
                style={{ height: `${h}px` }}
              />
              <div className="hidden group-hover:block absolute -top-6 left-1/2 -translate-x-1/2 bg-surface-alt border border-border rounded px-1.5 py-0.5 text-[10px] text-text whitespace-nowrap z-10 shadow-sm">
                {d.date.slice(5)} | {d.avg_score} ({d.count})
              </div>
            </div>
          )
        })}
      </div>

      {/* X-axis labels */}
      <div className="flex justify-between mt-1">
        <span className="text-[10px] text-text-muted">
          {data[0]?.date.slice(5) || ''}
        </span>
        <span className="text-[10px] text-text-muted">
          {data[data.length - 1]?.date.slice(5) || ''}
        </span>
      </div>

      {/* Summary */}
      <div className="mt-3 flex gap-4 text-xs text-text-muted">
        <span>
          均分: {(data.reduce((s, d) => s + d.avg_score, 0) / data.length).toFixed(1)}
        </span>
        <span>
          共 {data.reduce((s, d) => s + d.count, 0)} 次执行
        </span>
      </div>
    </div>
  )
}
