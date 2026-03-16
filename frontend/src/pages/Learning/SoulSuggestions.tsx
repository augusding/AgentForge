import { useState } from 'react'
import type { SoulSuggestion } from '../../types/learning'
import { resolveSoulSuggestion } from '../../api/learning'
import { Sparkles, Check, X } from 'lucide-react'
import toast from 'react-hot-toast'

interface Props {
  suggestions: SoulSuggestion[]
  agentId: string
}

export default function SoulSuggestions({ suggestions, agentId }: Props) {
  const [resolving, setResolving] = useState<string | null>(null)
  const [resolved, setResolved] = useState<Set<string>>(new Set())

  const handleResolve = async (id: string, action: 'accept' | 'ignore') => {
    if (!id) return
    setResolving(id)
    try {
      await resolveSoulSuggestion(id, action)
      setResolved((prev) => new Set([...prev, id]))
      toast.success(action === 'accept' ? '已采纳 Soul 建议' : '已忽略 Soul 建议')
    } catch {
      toast.error('操作失败，请重试')
    } finally {
      setResolving(null)
    }
  }

  const pending = suggestions.filter((s) => s.status === 'pending' && !resolved.has(s.id || ''))
  const history = suggestions.filter((s) => s.status !== 'pending' || resolved.has(s.id || ''))

  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
        <Sparkles size={16} className="text-warning" />
        Soul 演化建议
        {pending.length > 0 && (
          <span className="text-[10px] bg-warning/20 text-warning px-1.5 py-0.5 rounded-full">
            {pending.length} 待处理
          </span>
        )}
      </h3>

      {suggestions.length === 0 ? (
        <p className="text-xs text-text-muted py-4 text-center">暂无 Soul 演化建议</p>
      ) : (
        <div className="space-y-2 max-h-[300px] overflow-y-auto">
          {/* Pending suggestions */}
          {pending.map((s, i) => (
            <div
              key={s.id || i}
              className="p-2.5 rounded border border-warning/20 bg-warning/5"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex-1">
                  <span className="text-[10px] px-1.5 py-0.5 bg-warning/20 text-warning rounded">
                    {s.type}
                  </span>
                  <p className="text-xs text-text mt-1">{s.suggested_value}</p>
                  {s.reasoning && (
                    <p className="text-[10px] text-text-muted mt-1">{s.reasoning}</p>
                  )}
                  <div className="text-[10px] text-text-muted mt-1">
                    置信度: {(s.confidence * 100).toFixed(0)}%
                  </div>
                </div>
                <div className="flex gap-1 shrink-0">
                  <button
                    onClick={() => handleResolve(s.id || '', 'accept')}
                    disabled={resolving === s.id}
                    className="p-1 rounded hover:bg-success/20 text-success transition-colors"
                    title="采纳"
                  >
                    <Check size={14} />
                  </button>
                  <button
                    onClick={() => handleResolve(s.id || '', 'ignore')}
                    disabled={resolving === s.id}
                    className="p-1 rounded hover:bg-danger/20 text-danger transition-colors"
                    title="忽略"
                  >
                    <X size={14} />
                  </button>
                </div>
              </div>
            </div>
          ))}

          {/* History */}
          {history.map((s, i) => (
            <div
              key={s.id || `h-${i}`}
              className="p-2 rounded bg-surface-alt/30 opacity-60"
            >
              <div className="flex items-center gap-2">
                <span className="text-[10px] px-1.5 py-0.5 bg-border rounded">
                  {resolved.has(s.id || '') ? '刚处理' : s.status}
                </span>
                <span className="text-[10px] text-text-muted">{s.type}</span>
              </div>
              <p className="text-xs text-text-muted mt-1">{s.suggested_value}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
