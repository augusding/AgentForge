import type { SkillStat } from '../../types/learning'
import { Target } from 'lucide-react'

interface Props {
  skills: SkillStat[]
}

export default function SkillRadar({ skills }: Props) {
  if (!skills.length) {
    return (
      <div className="bg-surface border border-border rounded-lg p-4">
        <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
          <Target size={16} className="text-accent" />
          技能
        </h3>
        <p className="text-xs text-text-muted py-4 text-center">暂无技能数据</p>
      </div>
    )
  }

  const maxScore = 10

  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
        <Target size={16} className="text-accent" />
        技能 ({skills.length})
      </h3>
      <div className="space-y-3">
        {skills.map((s) => {
          const pct = (s.avg_score / maxScore) * 100
          const levelColor =
            s.level >= 4 ? 'bg-success' :
            s.level >= 3 ? 'bg-accent' :
            s.level >= 2 ? 'bg-warning' : 'bg-border'

          return (
            <div key={s.skill_id}>
              <div className="flex items-center justify-between mb-1">
                <span className="text-xs font-medium text-text truncate max-w-[60%]">
                  {s.skill_id.replace(/_/g, ' ')}
                </span>
                <div className="flex items-center gap-2">
                  <span className={`text-[10px] px-1.5 py-0.5 rounded ${levelColor} text-white`}>
                    Lv{s.level}
                  </span>
                  <span className="text-xs text-text-muted">
                    {s.avg_score}/10
                  </span>
                </div>
              </div>
              <div className="h-2 bg-border/50 rounded-full overflow-hidden">
                <div
                  className="h-full bg-accent rounded-full transition-all"
                  style={{ width: `${Math.min(pct, 100)}%` }}
                />
              </div>
              <div className="text-[10px] text-text-muted mt-0.5">
                {s.executions} 次执行
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
