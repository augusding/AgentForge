import type { LearningOverview } from '../../types/learning'
import { BarChart3, BookOpen, Sparkles, Lightbulb } from 'lucide-react'

interface Props {
  overview: LearningOverview | null
  loading: boolean
}

export default function OverviewCards({ overview, loading }: Props) {
  if (loading || !overview) {
    return (
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {[...Array(4)].map((_, i) => (
          <div key={i} className="bg-surface border border-border rounded-lg p-4 animate-pulse">
            <div className="h-4 bg-border rounded w-20 mb-2" />
            <div className="h-8 bg-border rounded w-16" />
          </div>
        ))}
      </div>
    )
  }

  const cards = [
    {
      label: '技能记录',
      value: overview.skill_tracking?.total_records ?? 0,
      sub: `${overview.skill_tracking?.agents ?? 0} 个 Agent，${overview.skill_tracking?.skills ?? 0} 项技能`,
      icon: <BarChart3 size={18} className="text-accent" />,
    },
    {
      label: 'Playbook 规则',
      value: overview.playbook?.active_rules ?? 0,
      sub: `平均置信度 ${(((overview.playbook?.avg_confidence) || 0) * 100).toFixed(0)}%`,
      icon: <BookOpen size={18} className="text-success" />,
    },
    {
      label: 'Soul 建议',
      value: overview.soul_suggestions?.pending ?? 0,
      sub: `${overview.soul_suggestions?.accepted ?? 0} 已采纳`,
      icon: <Sparkles size={18} className="text-warning" />,
    },
    {
      label: '技能发现',
      value: overview.skill_suggestions?.pending ?? 0,
      sub: `${overview.skill_suggestions?.accepted ?? 0} 已采纳`,
      icon: <Lightbulb size={18} className="text-info" />,
    },
  ]

  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      {cards.map((c) => (
        <div
          key={c.label}
          className="bg-surface border border-border rounded-lg p-4"
        >
          <div className="flex items-center gap-2 mb-2">
            {c.icon}
            <span className="text-xs text-text-muted">{c.label}</span>
          </div>
          <div className="text-2xl font-bold text-text">{(c.value ?? 0).toLocaleString()}</div>
          <div className="text-xs text-text-muted mt-1">{c.sub}</div>
        </div>
      ))}
    </div>
  )
}
