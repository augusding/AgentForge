/**
 * 工作动态 — 增强版活水流
 *
 * 摘要统计 + 筛选 Tab + 时间分组 + 跟进事项
 * 吸收原右侧面板的常规事件（工作流状态、审批、跟进）
 */
import { useState, useEffect, useCallback, useMemo } from 'react'
import {
  CheckCircle2, Clock, Loader2, AlertTriangle,
  ChevronDown, ChevronRight, X, Zap,
  Eye, ThumbsUp, ThumbsDown, Activity,
  UserCheck, Users,
} from 'lucide-react'
import { fetchLiveFeed, dismissEvent } from '../../api/workstation'
import { useDailyContextStore } from '../../stores/useDailyContextStore'
import type { LiveFeedEvent } from '../../types/workstation'
import FeatureTip from './FeatureTip'

/* ── Types & Config ──────────────────────────────────────── */

type FilterTab = 'all' | 'workflow' | 'approval' | 'followup'

const FILTER_TABS: { key: FilterTab; label: string }[] = [
  { key: 'all',      label: '全部' },
  { key: 'workflow',  label: '工作流' },
  { key: 'approval',  label: '审批' },
  { key: 'followup',  label: '跟进' },
]

const EVENT_CONFIG: Record<string, {
  icon: typeof CheckCircle2
  color: string
  dotColor: string
  label: string
}> = {
  workflow_completed: {
    icon: CheckCircle2, color: 'text-success', dotColor: 'bg-success', label: '已完成',
  },
  workflow_running: {
    icon: Loader2, color: 'text-info', dotColor: 'bg-info', label: '处理中',
  },
  approval_needed: {
    icon: Clock, color: 'text-warning', dotColor: 'bg-warning', label: '等待操作',
  },
  approval_done: {
    icon: ThumbsUp, color: 'text-success', dotColor: 'bg-success', label: '已审批',
  },
  insight: {
    icon: Zap, color: 'text-accent', dotColor: 'bg-accent', label: '洞察',
  },
  schedule: {
    icon: Clock, color: 'text-text-muted', dotColor: 'bg-text-muted', label: '即将到来',
  },
}

/* ── Helpers ──────────────────────────────────────────────── */

function getDateGroup(iso: string): 'today' | 'yesterday' | 'earlier' {
  try {
    const d = new Date(iso)
    const now = new Date()
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
    const yesterday = new Date(today.getTime() - 86400000)
    if (d >= today) return 'today'
    if (d >= yesterday) return 'yesterday'
    return 'earlier'
  } catch { return 'earlier' }
}

const DATE_GROUP_LABELS: Record<string, string> = {
  today: '今天',
  yesterday: '昨天',
  earlier: '更早',
}

function formatTime(iso: string) {
  try {
    return new Date(iso).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
  } catch { return '' }
}

function matchesFilter(event: LiveFeedEvent, filter: FilterTab): boolean {
  if (filter === 'all') return true
  if (filter === 'workflow') return ['workflow_completed', 'workflow_running', 'schedule'].includes(event.event_type)
  if (filter === 'approval') return ['approval_needed', 'approval_done'].includes(event.event_type)
  return false
}

/* ── Main Component ──────────────────────────────────────── */

export default function LiveFeed() {
  const [events, setEvents] = useState<LiveFeedEvent[]>([])
  const [loading, setLoading] = useState(true)
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set())
  const [activeFilter, setActiveFilter] = useState<FilterTab>('all')

  // Follow-ups from daily context
  const dailyContext = useDailyContextStore(s => s.context)
  const toggleFollowUp = useDailyContextStore(s => s.toggleFollowUp)
  const activeFollowUps = useMemo(
    () => (dailyContext?.followups ?? []).filter(f => !f.done),
    [dailyContext?.followups],
  )

  const loadEvents = useCallback(async () => {
    try {
      const data = await fetchLiveFeed(50)
      setEvents(data)
    } catch { /* ignore */ }
    setLoading(false)
  }, [])

  useEffect(() => {
    loadEvents()
    const timer = setInterval(loadEvents, 30000)
    return () => clearInterval(timer)
  }, [loadEvents])

  const handleDismiss = async (e: React.MouseEvent, eventId: string) => {
    e.stopPropagation()
    try {
      await dismissEvent(eventId)
      setEvents(prev => prev.filter(ev => ev.id !== eventId))
    } catch { /* ignore */ }
  }

  const toggleExpand = (id: string) => {
    setExpandedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  // Active (non-dismissed) events
  const activeEvents = useMemo(
    () => events.filter(e => e.status !== 'dismissed'),
    [events],
  )

  // Summary stats
  const stats = useMemo(() => ({
    running: activeEvents.filter(e => e.event_type === 'workflow_running').length,
    completed: activeEvents.filter(e => e.event_type === 'workflow_completed').length,
    approval: activeEvents.filter(e => e.event_type === 'approval_needed').length,
  }), [activeEvents])

  // Filtered events
  const filteredEvents = useMemo(
    () => activeEvents.filter(e => matchesFilter(e, activeFilter)),
    [activeEvents, activeFilter],
  )

  // Grouped by date
  const grouped = useMemo(() => {
    const groups: Record<string, LiveFeedEvent[]> = { today: [], yesterday: [], earlier: [] }
    for (const e of filteredEvents) {
      const g = getDateGroup(e.created_at)
      groups[g].push(e)
    }
    return groups
  }, [filteredEvents])

  // Show followups tab content?
  const showFollowups = activeFilter === 'followup' || activeFilter === 'all'
  const isFollowupOnly = activeFilter === 'followup'

  const totalCount = activeEvents.length + activeFollowUps.length

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col">
      {/* Header */}
      <div className="flex items-center gap-2 mb-3">
        <div className="p-1 rounded-md bg-info/10">
          <Activity size={14} className="text-info" />
        </div>
        <h3 className="text-sm font-semibold text-text">工作动态</h3>
        <FeatureTip
          sections={[
            { title: '这是什么', items: [
              '你的工作全景时间线 — 工作流执行、审批处理、跟进事项全部汇聚于此',
              '每 30 秒自动刷新，支持按类型筛选和时间分组浏览',
            ]},
            { title: '如何用好', items: [
              '用筛选 Tab 快速定位：「审批」查待处理项，「跟进」查等人/等我的事',
              '在聊天中让 AI 记录工作进展或创建跟进事项，会自动出现在这里',
              '运行工作流后，执行状态会实时显示在动态流中',
            ]},
          ]}
          smartNote="你在聊天中提到的待办、跟进承诺，AI 会自动识别并记录到动态流 — 不用手动录入，对话即记录。"
        />
        {totalCount > 0 && (
          <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-info/10 text-info font-medium ml-auto">
            {totalCount}
          </span>
        )}
      </div>

      {/* Summary stats bar */}
      {(stats.running > 0 || stats.completed > 0 || stats.approval > 0) && (
        <div className="flex items-center gap-3 mb-3 px-1">
          {stats.running > 0 && (
            <span className="text-[10px] text-info flex items-center gap-1">
              <Loader2 size={10} className="animate-spin" /> {stats.running} 进行中
            </span>
          )}
          {stats.completed > 0 && (
            <span className="text-[10px] text-success flex items-center gap-1">
              <CheckCircle2 size={10} /> {stats.completed} 已完成
            </span>
          )}
          {stats.approval > 0 && (
            <span className="text-[10px] text-warning flex items-center gap-1">
              <Clock size={10} /> {stats.approval} 待审批
            </span>
          )}
        </div>
      )}

      {/* Filter tabs */}
      <div className="flex gap-1 mb-3">
        {FILTER_TABS.map(tab => (
          <button
            key={tab.key}
            onClick={() => setActiveFilter(tab.key)}
            className={`px-2.5 py-1 text-[10px] font-medium rounded-md transition-colors ${
              activeFilter === tab.key
                ? 'bg-accent/10 text-accent border border-accent/30'
                : 'text-text-muted hover:text-text hover:bg-bg border border-transparent'
            }`}
          >
            {tab.label}
            {tab.key === 'followup' && activeFollowUps.length > 0 && (
              <span className="ml-1 text-[9px]">({activeFollowUps.length})</span>
            )}
          </button>
        ))}
      </div>

      {/* Content */}
      {loading ? (
        <div className="flex-1 flex items-center justify-center py-8">
          <Loader2 size={18} className="animate-spin text-text-muted" />
        </div>
      ) : (isFollowupOnly ? activeFollowUps.length === 0 : filteredEvents.length === 0 && (!showFollowups || activeFollowUps.length === 0)) ? (
        <div className="flex-1 flex flex-col items-center justify-center py-8 text-text-muted">
          <Activity size={28} className="mb-2 opacity-20" />
          <p className="text-xs">暂无活动记录</p>
          <p className="text-[10px] mt-1">运行工作流、处理审批后，活动会在这里实时更新</p>
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto min-h-0">
          {/* Follow-ups section (in 'all' or 'followup' filter) */}
          {showFollowups && activeFollowUps.length > 0 && (
            <div className="mb-3">
              {!isFollowupOnly && (
                <p className="text-[10px] text-text-muted font-medium px-1 mb-1.5 flex items-center gap-1">
                  <Users size={10} /> 跟进事项
                </p>
              )}
              <div className="space-y-1">
                {activeFollowUps.map(fu => (
                  <FollowUpCard
                    key={fu.id}
                    followUp={fu}
                    onToggleDone={() => toggleFollowUp(fu.id, !fu.done)}
                  />
                ))}
              </div>
            </div>
          )}

          {/* Event groups by date */}
          {!isFollowupOnly && (['today', 'yesterday', 'earlier'] as const).map(group => {
            const items = grouped[group]
            if (items.length === 0) return null
            return (
              <div key={group} className="mb-3">
                <p className="text-[10px] text-text-muted font-medium px-1 mb-1.5">
                  {DATE_GROUP_LABELS[group]}
                </p>
                <div className="space-y-1">
                  {items.map(event => (
                    <EventRow
                      key={event.id}
                      event={event}
                      isExpanded={expandedIds.has(event.id)}
                      onToggleExpand={() => toggleExpand(event.id)}
                      onDismiss={handleDismiss}
                    />
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/* ── Event Row ───────────────────────────────────────────── */

function EventRow({
  event, isExpanded, onToggleExpand, onDismiss,
}: {
  event: LiveFeedEvent
  isExpanded: boolean
  onToggleExpand: () => void
  onDismiss: (e: React.MouseEvent, id: string) => void
}) {
  const config = EVENT_CONFIG[event.event_type] || EVENT_CONFIG.schedule
  const Icon = config.icon
  const isRunning = event.event_type === 'workflow_running'
  const needsAction = event.event_type === 'approval_needed'

  return (
    <div
      className={`group rounded-lg border transition-all ${
        needsAction
          ? 'border-warning/30 bg-warning/5 hover:border-warning/50'
          : 'border-border bg-bg hover:bg-surface-hover'
      }`}
    >
      {/* Compact row */}
      <div className="flex items-center gap-2.5 px-3 py-2.5">
        <div className={`w-1.5 h-1.5 rounded-full shrink-0 ${config.dotColor} ${isRunning ? 'animate-pulse' : ''}`} />
        <Icon
          size={13}
          className={`shrink-0 ${config.color} ${isRunning ? 'animate-spin' : ''}`}
        />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-text-muted shrink-0">{formatTime(event.created_at)}</span>
            <span className="text-xs text-text truncate font-medium">{event.title}</span>
          </div>
          {event.summary && !isExpanded && (
            <p className="text-[10px] text-text-muted truncate mt-0.5">{event.summary}</p>
          )}
        </div>

        <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">
          {event.context_data && Object.keys(event.context_data).length > 0 && (
            <button
              onClick={e => { e.stopPropagation(); onToggleExpand() }}
              className="p-1 rounded hover:bg-surface-hover text-text-muted"
            >
              {isExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            </button>
          )}
          <button
            onClick={e => onDismiss(e, event.id)}
            className="p-1 rounded hover:bg-surface-hover text-text-muted hover:text-danger"
          >
            <X size={11} />
          </button>
        </div>
      </div>

      {/* Expanded detail */}
      {isExpanded && event.summary && (
        <div className="px-3 pb-2.5 pt-0">
          <p className="text-[11px] text-text-secondary leading-relaxed pl-6">{event.summary}</p>
          {needsAction && (
            <div className="flex gap-1.5 mt-2 pl-6">
              <button className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-success/10 text-success border border-success/20 hover:bg-success/20 transition-colors">
                <ThumbsUp size={10} /> 批准
              </button>
              <button className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-danger/10 text-danger border border-danger/20 hover:bg-danger/20 transition-colors">
                <ThumbsDown size={10} /> 拒绝
              </button>
              <button className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-surface border border-border text-text-secondary hover:text-text transition-colors">
                <Eye size={10} /> 详情
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/* ── Follow-up Card ──────────────────────────────────────── */

function FollowUpCard({ followUp, onToggleDone }: {
  followUp: { id: string; text: string; direction: string; person: string; due_date: string; done: boolean }
  onToggleDone: () => void
}) {
  const isOverdue = followUp.due_date && new Date(followUp.due_date) < new Date()
  const isWaitingMe = followUp.direction === 'waiting_me'

  const formatDueDate = (d: string) => {
    try {
      const date = new Date(d)
      const today = new Date()
      const diff = Math.ceil((date.getTime() - today.getTime()) / 86400000)
      if (diff === 0) return '今天'
      if (diff === 1) return '明天'
      if (diff < 0) return `逾期 ${Math.abs(diff)} 天`
      return date.toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' })
    } catch { return d }
  }

  return (
    <div className={`group rounded-lg border p-2.5 transition-all ${
      isOverdue ? 'border-danger/30 bg-danger/5' : 'border-border bg-bg hover:bg-surface-hover'
    }`}>
      <div className="flex items-start gap-2">
        <button onClick={onToggleDone} className="mt-0.5 shrink-0">
          <div className={`w-3.5 h-3.5 rounded border-2 flex items-center justify-center transition-colors ${
            followUp.done ? 'bg-success border-success' : 'border-border hover:border-accent'
          }`}>
            {followUp.done && <CheckCircle2 size={8} className="text-white" />}
          </div>
        </button>
        <div className="flex-1 min-w-0">
          <p className="text-[11px] font-medium text-text truncate">{followUp.text}</p>
          <div className="flex items-center gap-2 mt-1">
            <span className={`inline-flex items-center gap-0.5 text-[9px] px-1.5 py-0.5 rounded-full font-medium ${
              isWaitingMe
                ? 'bg-warning/10 text-warning'
                : 'bg-info/10 text-info'
            }`}>
              {isWaitingMe ? <UserCheck size={8} /> : <Users size={8} />}
              {isWaitingMe ? '等我处理' : '等对方'}
            </span>
            {followUp.person && (
              <span className="text-[9px] text-text-muted">@{followUp.person}</span>
            )}
            {followUp.due_date && (
              <span className={`text-[9px] ${isOverdue ? 'text-danger font-medium' : 'text-text-muted'}`}>
                {formatDueDate(followUp.due_date)}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
