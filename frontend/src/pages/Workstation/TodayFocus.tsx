/**
 * 今日聚焦 — AI 根据待办+日程+工作流状态自动生成的行动清单
 */
import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Target, AlertCircle, Clock, CheckCircle2,
  Sparkles, Loader2,
} from 'lucide-react'
import { fetchFocusItems } from '../../api/workstation'
import type { FocusItem } from '../../types/workstation'
import { trackFocusClick } from '../../utils/signalTracker'
import FeatureTip from './FeatureTip'

const URGENCY_STYLES: Record<string, { dot: string; bg: string; border: string }> = {
  high: { dot: 'bg-danger', bg: 'bg-danger/5', border: 'border-danger/20' },
  mid: { dot: 'bg-warning', bg: 'bg-warning/5', border: 'border-warning/20' },
  low: { dot: 'bg-info/60', bg: 'bg-bg', border: 'border-border' },
}

const TYPE_ICONS: Record<string, typeof Target> = {
  action_needed: AlertCircle,
  priority: Target,
  schedule: Clock,
}

export default function TodayFocus() {
  const navigate = useNavigate()
  const [items, setItems] = useState<FocusItem[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    fetchFocusItems()
      .then(data => { if (!cancelled) setItems(data) })
      .catch(() => {})
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [])

  const handleAction = (item: FocusItem, action: string) => {
    if (action === 'ai_assist' || action === 'ai_prepare') {
      trackFocusClick(item.id, action)
      navigate('/chat', { state: { prefillPrompt: `帮我处理：${item.title}` } })
    }
  }

  const ACTION_LABELS: Record<string, { label: string; icon: typeof Sparkles }> = {
    ai_assist: { label: 'AI 协助', icon: Sparkles },
    ai_prepare: { label: 'AI 准备', icon: Sparkles },
  }

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col">
      <div className="flex items-center gap-2 mb-3">
        <div className="p-1 rounded-md bg-accent/10">
          <Target size={14} className="text-accent" />
        </div>
        <h3 className="text-sm font-semibold text-text">今日聚焦</h3>
        <FeatureTip
          sections={[
            { title: '这是什么', items: [
              'AI 每天自动扫描你的待办、日程、工作流状态，筛选出最需要关注的事项',
              '按紧急程度排序，红色=紧急，黄色=重要，蓝色=常规',
            ]},
            { title: '如何用好', items: [
              '点击「AI 协助」让 AI 帮你分析任务、准备材料、拆解步骤',
              '在聊天中告诉 AI 你的工作重点，它会学习并优化聚焦排序',
            ]},
          ]}
          smartNote="越多地与 AI 对话和记录工作，聚焦项会越精准 — AI 会学习你的优先级偏好，自动把真正重要的事排在最前面。"
        />
        {items.length > 0 && (
          <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-accent/10 text-accent font-medium ml-auto">
            {items.length} 项
          </span>
        )}
      </div>

      {loading ? (
        <div className="flex-1 flex items-center justify-center py-8">
          <Loader2 size={18} className="animate-spin text-text-muted" />
          <span className="text-xs text-text-muted ml-2">生成聚焦项...</span>
        </div>
      ) : items.length === 0 ? (
        <div className="flex-1 flex flex-col items-center justify-center py-8 text-text-muted">
          <CheckCircle2 size={28} className="mb-2 opacity-30" />
          <p className="text-xs">暂无紧急事项，专注深度工作</p>
        </div>
      ) : (
        <div className="space-y-2 flex-1 overflow-y-auto max-h-[320px]">
          {items.map(item => {
            const style = URGENCY_STYLES[item.urgency] || URGENCY_STYLES.low
            const Icon = TYPE_ICONS[item.type] || Target
            const validActions = item.actions.filter(a => a in ACTION_LABELS)
            return (
              <div
                key={item.id}
                className={`group rounded-lg border p-3 transition-all hover:shadow-sm ${style.bg} ${style.border}`}
              >
                <div className="flex items-start gap-2.5">
                  <div className={`mt-0.5 w-1.5 h-1.5 rounded-full shrink-0 ${style.dot}`} />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-1.5 mb-0.5">
                      <Icon size={12} className="text-text-muted shrink-0" />
                      <span className="text-xs font-medium text-text truncate">{item.title}</span>
                    </div>
                    {item.summary && (
                      <p className="text-[11px] text-text-muted leading-relaxed">{item.summary}</p>
                    )}
                    {validActions.length > 0 && (
                      <div className="flex gap-1.5 mt-2">
                        {validActions.map(action => {
                          const act = ACTION_LABELS[action]
                          const ActIcon = act.icon
                          return (
                            <button
                              key={action}
                              onClick={() => handleAction(item, action)}
                              className="flex items-center gap-1 px-2 py-1 text-[10px] font-medium rounded-md bg-surface border border-border text-text-secondary hover:text-accent hover:border-accent/40 transition-colors"
                            >
                              <ActIcon size={10} />
                              {act.label}
                            </button>
                          )
                        })}
                      </div>
                    )}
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
