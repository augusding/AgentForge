import { useEffect, useState } from 'react'
import type { SkillSuggestion } from '../../types/learning'
import { fetchSkillSuggestions, resolveSkillSuggestion } from '../../api/learning'
import { Lightbulb, Check, X, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'

export default function SkillSuggestions() {
  const [suggestions, setSuggestions] = useState<SkillSuggestion[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [resolving, setResolving] = useState<string | null>(null)

  useEffect(() => {
    loadSuggestions()
  }, [])

  const loadSuggestions = async () => {
    try {
      setError(false)
      const res = await fetchSkillSuggestions()
      setSuggestions(res.suggestions || [])
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  const handleResolve = async (id: string, action: 'accept' | 'ignore') => {
    setResolving(id)
    try {
      await resolveSkillSuggestion(id, action)
      setSuggestions((prev) => prev.filter((s) => s.id !== id))
      toast.success(action === 'accept' ? '已采纳技能建议' : '已忽略技能建议')
    } catch {
      toast.error('操作失败，请重试')
    } finally {
      setResolving(null)
    }
  }

  const parseTools = (toolsStr: string): string[] => {
    try {
      return JSON.parse(toolsStr)
    } catch {
      return []
    }
  }

  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <h3 className="text-sm font-medium text-text mb-3 flex items-center gap-2">
        <Lightbulb size={16} className="text-info" />
        已发现技能模式
        {suggestions.length > 0 && (
          <span className="text-[10px] bg-info/20 text-info px-1.5 py-0.5 rounded-full">
            {suggestions.length}
          </span>
        )}
      </h3>

      {loading ? (
        <div className="py-6 flex justify-center">
          <Loader2 size={20} className="animate-spin text-text-muted" />
        </div>
      ) : error ? (
        <p className="text-xs text-danger py-6 text-center">
          加载失败，请刷新重试
        </p>
      ) : suggestions.length === 0 ? (
        <p className="text-xs text-text-muted py-6 text-center">
          暂无新发现的技能模式。系统会从重复的工具使用模式中自动发现技能。
        </p>
      ) : (
        <div className="space-y-3">
          {suggestions.map((s) => {
            const tools = parseTools(s.required_tools)
            return (
              <div
                key={s.id}
                className="p-3 rounded border border-info/20 bg-info/5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-text">
                        {s.suggested_name}
                      </span>
                      <span className="text-[10px] text-text-muted">
                        ({s.occurrences} 次出现)
                      </span>
                    </div>
                    {s.description && (
                      <p className="text-xs text-text-secondary mt-1">{s.description}</p>
                    )}
                    {tools.length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2">
                        {tools.map((t) => (
                          <span
                            key={t}
                            className="text-[10px] px-1.5 py-0.5 bg-surface-alt rounded border border-border"
                          >
                            {t}
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="text-[10px] text-text-muted mt-1">
                      置信度: {(s.confidence * 100).toFixed(0)}%
                    </div>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    <button
                      onClick={() => handleResolve(s.id, 'accept')}
                      disabled={resolving === s.id}
                      className="p-1.5 rounded hover:bg-success/20 text-success transition-colors"
                      title="采纳"
                    >
                      <Check size={14} />
                    </button>
                    <button
                      onClick={() => handleResolve(s.id, 'ignore')}
                      disabled={resolving === s.id}
                      className="p-1.5 rounded hover:bg-danger/20 text-danger transition-colors"
                      title="忽略"
                    >
                      <X size={14} />
                    </button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
