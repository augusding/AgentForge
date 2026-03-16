import type { PlaybookRule } from '../../types/learning'
import { BookOpen } from 'lucide-react'

interface Props {
  rules: PlaybookRule[]
}

export default function PlaybookRanking({ rules }: Props) {
  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
        <BookOpen size={16} className="text-success" />
        Playbook 规则 ({rules.length})
      </h3>

      {rules.length === 0 ? (
        <p className="text-xs text-text-muted py-4 text-center">暂无 Playbook 规则</p>
      ) : (
        <div className="space-y-2 max-h-[300px] overflow-y-auto">
          {rules.map((r, i) => (
            <div
              key={i}
              className="flex items-start gap-2 p-2 rounded bg-surface-alt/50"
            >
              <div className="shrink-0 mt-0.5">
                <div
                  className={`w-2 h-2 rounded-full ${
                    r.confidence >= 0.8 ? 'bg-success' :
                    r.confidence >= 0.6 ? 'bg-accent' : 'bg-warning'
                  }`}
                />
              </div>
              <div className="flex-1 min-w-0">
                <p className="text-xs text-text leading-relaxed">{r.rule}</p>
                <div className="flex gap-3 mt-1 text-[10px] text-text-muted">
                  <span>置信度: {(r.confidence * 100).toFixed(0)}%</span>
                  <span>应用: {r.applied_count} 次</span>
                  <span>成功: {r.success_count} 次</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
