/**
 * AI 洞察 — 工位右侧决策支持面板
 *
 * 4 个聚焦 Section（智慧流，非信息流）：
 * 1. 需要决策 — 待审批事项（附带决策上下文）
 * 2. 风险雷达 — AI 推理出的风险项
 * 3. 业务脉搏 — 关键指标异动
 * 4. 效率洞察 — AI 发现的模式 + 学习透明度 + 产出物
 */
import { useState, useEffect, useCallback, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Loader2, CheckCircle2, AlertTriangle,
  ThumbsUp, ThumbsDown, Eye, ChevronDown, ChevronRight,
  Zap, ArrowUpRight, ShieldAlert, TrendingUp,
  Brain, FileOutput, X, Sparkles, Lightbulb,
  Settings, BookOpen,
  type LucideIcon,
} from 'lucide-react'
import FeatureTip from './FeatureTip'
import { trackInsightAction, trackAdoption } from '../../utils/signalTracker'
import {
  fetchPatterns, deletePattern,
  fetchRecentOutcomes, fetchRisks, fetchInsights,
} from '../../api/workstation'
import type { RiskItem as RiskItemType } from '../../api/workstation'
import { useApprovalStore } from '../../stores/useApprovalStore'
import { useWorkstationStore } from '../../stores/useWorkstationStore'
import type { UserPattern, RecentOutcome } from '../../api/workstation'
import type { InsightItem } from '../../types/workstation'

interface Props {
  positionName: string
  positionId: string
  personality: string
  activeContext?: { type: string; title: string; data?: Record<string, any> } | null
}

/* ── Section config ──────────────────────────────────────── */

interface SectionDef {
  id: string
  label: string
  icon: LucideIcon
  color: string
  emptyText: string
}

const SECTIONS: SectionDef[] = [
  { id: 'decisions',  label: '需要决策',  icon: AlertTriangle,  color: 'text-warning',  emptyText: '暂无待决策事项' },
  { id: 'risk',       label: '风险雷达',  icon: ShieldAlert,    color: 'text-danger',   emptyText: '暂无风险项' },
  { id: 'metrics',    label: '业务脉搏',  icon: TrendingUp,     color: 'text-accent',   emptyText: '指标平稳' },
  { id: 'efficiency', label: '效率洞察',  icon: Lightbulb,      color: 'text-success',  emptyText: 'AI 学习中...' },
]

/* ── Component ───────────────────────────────────────────── */

export default function WorkstationAssistant({ positionName }: Props) {
  const navigate = useNavigate()
  const [loading, setLoading] = useState(true)
  const [collapsedSections, setCollapsedSections] = useState<Set<string>>(new Set())
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set())

  // Approval store
  const approvals = useApprovalStore(s => s.approvals)
  const loadApprovals = useApprovalStore(s => s.load)
  const resolveApproval = useApprovalStore(s => s.resolve)

  // Risk data
  const [inferredRisks, setInferredRisks] = useState<RiskItemType[]>([])

  // Metrics from workstation home
  const homeMetrics = useWorkstationStore(s => s.home?.metrics ?? [])

  // Insights (absorbed from InsightBar)
  const [insights, setInsights] = useState<InsightItem[]>([])
  const [dismissedInsights, setDismissedInsights] = useState<Set<number>>(new Set())

  // Patterns (AI learning transparency)
  const [patterns, setPatterns] = useState<Record<string, UserPattern[]>>({})
  const [patternTotal, setPatternTotal] = useState(0)

  // Recent outcomes
  const [outcomes, setOutcomes] = useState<RecentOutcome[]>([])

  // Load data
  const loadRisks = useCallback(async () => {
    try {
      const data = await fetchRisks()
      setInferredRisks(data.risks || [])
    } catch { /* ignore */ }
  }, [])

  const loadPatterns = useCallback(async () => {
    try {
      const data = await fetchPatterns()
      setPatterns(data.patterns)
      setPatternTotal(data.total)
    } catch { /* ignore */ }
  }, [])

  const loadOutcomes = useCallback(async () => {
    try {
      const data = await fetchRecentOutcomes(8)
      setOutcomes(data)
    } catch { /* ignore */ }
  }, [])

  const loadInsights = useCallback(async () => {
    try {
      const data = await fetchInsights()
      setInsights(data)
    } catch { /* ignore */ }
  }, [])

  useEffect(() => {
    Promise.all([
      loadApprovals(),
      loadRisks(),
      loadPatterns(),
      loadOutcomes(),
      loadInsights(),
    ]).finally(() => setLoading(false))

    const timer = setInterval(() => { loadRisks(); loadApprovals() }, 30000)
    return () => clearInterval(timer)
  }, [loadApprovals, loadRisks, loadPatterns, loadOutcomes, loadInsights])

  // Pending approvals
  const pendingApprovals = useMemo(
    () => approvals.filter(a => a.status === 'pending'),
    [approvals],
  )

  // Metric anomalies (significant changes)
  const metricAnomalies = useMemo(
    () => homeMetrics.filter(m =>
      m.value !== null && m.change !== null && Math.abs(m.change) > 0
    ).sort((a, b) => Math.abs(b.change ?? 0) - Math.abs(a.change ?? 0)).slice(0, 5),
    [homeMetrics],
  )

  // Visible insights
  const visibleInsights = insights.filter((_, i) => !dismissedInsights.has(i))

  // Section counts
  const totalDecisions = pendingApprovals.length
  const totalRisks = inferredRisks.length
  const hasEfficiency = visibleInsights.length > 0 || patternTotal > 0 || outcomes.length > 0

  // Section data map
  const sectionHasContent: Record<string, boolean> = {
    decisions: totalDecisions > 0,
    risk: totalRisks > 0,
    metrics: metricAnomalies.length > 0,
    efficiency: hasEfficiency,
  }

  const sectionCounts: Record<string, number> = {
    decisions: totalDecisions,
    risk: totalRisks,
    metrics: metricAnomalies.length,
    efficiency: visibleInsights.length + patternTotal + outcomes.length,
  }

  const toggleSection = (id: string) => {
    setCollapsedSections(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleExpand = (id: string) => {
    setExpandedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const handleDeletePattern = async (patternId: string) => {
    try {
      await deletePattern(patternId)
      setPatterns(prev => {
        const next: Record<string, UserPattern[]> = {}
        for (const [k, v] of Object.entries(prev)) {
          const filtered = v.filter(p => p.id !== patternId)
          if (filtered.length > 0) next[k] = filtered
        }
        return next
      })
      setPatternTotal(prev => prev - 1)
    } catch { /* ignore */ }
  }

  const formatTime = (iso: string) => {
    try {
      return new Date(iso).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    } catch { return '' }
  }

  return (
    <div className="bg-surface border border-border rounded-xl flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-border shrink-0">
        <div className="flex items-center gap-2">
          <div className="p-1 rounded-md bg-accent/10 relative">
            <Lightbulb size={14} className="text-accent" />
            {(totalDecisions > 0 || totalRisks > 0) && (
              <span className="absolute -top-1 -right-1 w-2 h-2 rounded-full bg-warning animate-pulse" />
            )}
          </div>
          <div>
            <div className="flex items-center gap-1">
              <h3 className="text-sm font-semibold text-text">AI 洞察</h3>
              <FeatureTip
                sections={[
                  { title: '这是什么', items: [
                    '你的 AI 决策参谋 — 只展示需要你思考和判断的高价值信息',
                    '四大板块：待决策审批、风险预警、业务指标异动、效率洞察',
                  ]},
                  { title: '与左侧的区别', items: [
                    '左侧「工作动态」= 信息流：告诉你发生了什么',
                    '右侧「AI 洞察」= 智慧流：告诉你这意味着什么、该怎么办',
                    '每一条信息都经过 AI 分析加工，附带影响评估和行动建议',
                  ]},
                  { title: '如何用好', items: [
                    '关注风险雷达中标红的「严重」项，它们可能影响交付',
                    '业务脉搏会高亮偏离目标的指标，帮你提前干预',
                    '效率洞察会发现你的工作模式，建议可自动化的重复工作',
                  ]},
                ]}
                smartNote="AI 洞察会随着你的使用不断进化 — 它分析你的工作节奏、决策偏好和关注重点，逐渐从「通用提醒」进化为「懂你的参谋」，主动发现你还没注意到的风险和机会。"
              />
            </div>
            <p className="text-[10px] text-text-muted">{positionName}</p>
          </div>
        </div>
        {(totalDecisions > 0 || totalRisks > 0) && (
          <div className="flex items-center gap-1.5">
            {totalDecisions > 0 && (
              <span className="text-[9px] px-1.5 py-0.5 rounded-full bg-warning/10 text-warning font-medium">
                {totalDecisions} 待决策
              </span>
            )}
            {totalRisks > 0 && (
              <span className="text-[9px] px-1.5 py-0.5 rounded-full bg-danger/10 text-danger font-medium">
                {totalRisks} 风险
              </span>
            )}
          </div>
        )}
      </div>

      {/* Scrollable content */}
      <div className="flex-1 overflow-y-auto min-h-0">
        {loading ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 size={18} className="animate-spin text-text-muted" />
          </div>
        ) : !Object.values(sectionHasContent).some(Boolean) ? (
          <div className="flex flex-col items-center justify-center py-12 text-text-muted">
            <Lightbulb size={32} className="mb-3 opacity-15" />
            <p className="text-xs">AI 洞察待命中</p>
            <p className="text-[10px] mt-1">产生工作数据后，洞察会在这里呈现</p>
          </div>
        ) : (
          <div className="py-2">
            {SECTIONS.map(section => {
              const hasContent = sectionHasContent[section.id]
              // Always show decisions and risk even if empty; hide others if empty
              if (!hasContent && section.id !== 'decisions') return null

              const Icon = section.icon
              const isCollapsed = collapsedSections.has(section.id)
              const count = sectionCounts[section.id]

              return (
                <div key={section.id} className="mb-1">
                  {/* Section header */}
                  <button
                    onClick={() => toggleSection(section.id)}
                    className="w-full flex items-center gap-2 px-4 py-1.5 hover:bg-surface-hover transition-colors"
                  >
                    {isCollapsed
                      ? <ChevronRight size={11} className="text-text-muted" />
                      : <ChevronDown size={11} className="text-text-muted" />
                    }
                    <Icon size={12} className={section.color} />
                    <span className="text-[11px] font-medium text-text-secondary">{section.label}</span>
                    {count > 0 && (
                      <span className={`text-[9px] px-1 py-0.5 rounded-full ${section.color} font-medium ml-auto`}>
                        {count}
                      </span>
                    )}
                  </button>

                  {/* Section content */}
                  {!isCollapsed && (
                    <div className="px-3 pb-1">
                      {section.id === 'decisions' && (
                        <DecisionsContent
                          approvals={pendingApprovals}
                          expandedIds={expandedIds}
                          onToggleExpand={toggleExpand}
                          onResolve={resolveApproval}
                          onNavigate={() => navigate('/workstation/approvals')}
                          formatTime={formatTime}
                        />
                      )}
                      {section.id === 'risk' && (
                        <RiskContent risks={inferredRisks} />
                      )}
                      {section.id === 'metrics' && (
                        <MetricsContent anomalies={metricAnomalies} />
                      )}
                      {section.id === 'efficiency' && (
                        <EfficiencyContent
                          insights={visibleInsights}
                          onDismissInsight={(idx) => { setDismissedInsights(prev => new Set(prev).add(idx)); trackInsightAction(`insight_${idx}`, 'dismiss') }}
                          patterns={patterns}
                          patternTotal={patternTotal}
                          onDeletePattern={handleDeletePattern}
                          outcomes={outcomes}
                          expandedIds={expandedIds}
                          onToggleExpand={toggleExpand}
                          formatTime={formatTime}
                        />
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Footer — live indicator */}
      <div className="px-4 py-2 border-t border-border shrink-0 flex items-center gap-2">
        <span className="relative flex h-1.5 w-1.5">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-success opacity-75" />
          <span className="relative inline-flex rounded-full h-1.5 w-1.5 bg-success" />
        </span>
        <span className="text-[10px] text-text-muted">实时更新 · 30s</span>
        <button
          onClick={() => navigate('/chat')}
          className="ml-auto flex items-center gap-1 text-[10px] text-text-muted hover:text-accent transition-colors"
        >
          AI 对话 <ArrowUpRight size={10} />
        </button>
      </div>
    </div>
  )
}

/* ── Section 1: 需要决策 ──────────────────────────────────── */

function DecisionsContent({
  approvals, expandedIds, onToggleExpand, onResolve, onNavigate, formatTime,
}: {
  approvals: any[]
  expandedIds: Set<string>
  onToggleExpand: (id: string) => void
  onResolve: (id: string, action: string) => void
  onNavigate: () => void
  formatTime: (iso: string) => string
}) {
  if (approvals.length === 0) {
    return <p className="text-[10px] text-text-muted px-2 py-1.5">暂无待决策事项</p>
  }

  return (
    <div className="space-y-1.5">
      {approvals.map(approval => (
        <div
          key={approval.id}
          className="rounded-lg border border-warning/30 bg-warning/5 p-3"
        >
          <div className="flex items-center gap-1.5 mb-1">
            <AlertTriangle size={11} className="text-warning" />
            <span className="text-[10px] font-medium text-warning">审批请求</span>
            <span className="text-[9px] text-text-muted ml-auto">{formatTime(approval.created_at)}</span>
          </div>
          <p className="text-xs font-medium text-text mb-1">{approval.summary}</p>
          {expandedIds.has(approval.id) && approval.full_analysis && (
            <p className="text-[11px] text-text-secondary leading-relaxed mb-2">
              {approval.full_analysis}
            </p>
          )}
          <div className="flex items-center gap-1.5 mt-2">
            <button
              onClick={() => { onResolve(approval.id, 'approve'); trackAdoption('approval', approval.id) }}
              className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-success/10 text-success border border-success/20 hover:bg-success/20 transition-colors"
            >
              <ThumbsUp size={10} /> 批准
            </button>
            <button
              onClick={() => onResolve(approval.id, 'reject')}
              className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-danger/10 text-danger border border-danger/20 hover:bg-danger/20 transition-colors"
            >
              <ThumbsDown size={10} /> 拒绝
            </button>
            <button
              onClick={() => onToggleExpand(approval.id)}
              className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium rounded-md bg-surface border border-border text-text-secondary hover:text-text transition-colors"
            >
              <Eye size={10} /> 详情
            </button>
          </div>
        </div>
      ))}
      <button
        onClick={onNavigate}
        className="w-full mt-1.5 flex items-center justify-center gap-1 py-1.5 text-[10px] text-text-muted hover:text-accent transition-colors"
      >
        查看全部审批 <ArrowUpRight size={9} />
      </button>
    </div>
  )
}

/* ── Section 2: 风险雷达 ──────────────────────────────────── */

function RiskContent({ risks }: { risks: RiskItemType[] }) {
  if (risks.length === 0) {
    return <p className="text-[10px] text-text-muted px-2 py-1.5">暂无风险项</p>
  }

  return (
    <div className="space-y-1">
      {risks.map(item => <RiskCard key={item.id} item={item} />)}
    </div>
  )
}

function RiskCard({ item }: { item: RiskItemType }) {
  const isCritical = item.severity === 'critical'
  const isHigh = item.severity === 'high'

  const RISK_TYPE_LABELS: Record<string, string> = {
    delivery: '交付', dependency: '依赖', overload: '负荷',
    process: '流程', metric: '指标', trend: '趋势',
    compound: '复合', preparation: '准备', blind_spot: '盲区', synthesis: 'AI洞察',
  }
  const SEVERITY_LABELS: Record<string, string> = {
    critical: '严重', high: '高', medium: '中', low: '低',
  }

  return (
    <div className={`rounded-lg border p-2.5 ${
      isCritical ? 'border-danger/40 bg-danger/5' : isHigh ? 'border-warning/30 bg-warning/5' : 'border-border bg-bg'
    }`}>
      <div className="flex items-start gap-2">
        <ShieldAlert size={12} className={`mt-0.5 shrink-0 ${
          isCritical ? 'text-danger' : isHigh ? 'text-warning' : 'text-text-muted'
        }`} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] font-medium text-text truncate flex-1">{item.title}</span>
            <span className={`text-[9px] px-1.5 py-0.5 rounded-full font-medium ${
              isCritical ? 'bg-danger/10 text-danger' : isHigh ? 'bg-warning/10 text-warning' : 'bg-border text-text-muted'
            }`}>
              {SEVERITY_LABELS[item.severity] || item.severity}·{RISK_TYPE_LABELS[item.risk_type] || item.risk_type}
            </span>
          </div>
          <p className="text-[10px] text-text-secondary mt-1 leading-relaxed">{item.detail}</p>
          {item.suggested_action && (
            <p className="text-[9px] text-accent mt-1 flex items-center gap-1">
              <Sparkles size={9} /> {item.suggested_action}
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

/* ── Section 3: 业务脉搏 ──────────────────────────────────── */

function MetricsContent({ anomalies }: { anomalies: any[] }) {
  if (anomalies.length === 0) {
    return <p className="text-[10px] text-text-muted px-2 py-1.5">指标平稳</p>
  }

  return (
    <div className="space-y-1">
      {anomalies.map((m: any) => {
        const isGood = (m.direction === 'higher_is_better' && (m.change ?? 0) > 0)
          || (m.direction === 'lower_is_better' && (m.change ?? 0) < 0)
        const changeVal = m.change ?? 0
        return (
          <div key={m.key} className="rounded-lg border border-border bg-bg p-2.5">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-medium text-text flex-1 truncate">{m.name}</span>
              <span className={`text-[11px] font-semibold ${isGood ? 'text-success' : 'text-danger'}`}>
                {changeVal > 0 ? '+' : ''}{changeVal}{m.unit ? ` ${m.unit}` : ''}
              </span>
            </div>
            <div className="flex items-center gap-2 mt-1">
              <span className="text-[9px] text-text-muted">
                当前 {m.value}{m.unit} {m.target ? `/ 目标 ${m.target}` : ''}
              </span>
              <span className={`text-[9px] px-1 py-0.5 rounded-full ${isGood ? 'bg-success/10 text-success' : 'bg-danger/10 text-danger'}`}>
                {isGood ? '向好' : '关注'}
              </span>
            </div>
          </div>
        )
      })}
    </div>
  )
}

/* ── Section 4: 效率洞察 ──────────────────────────────────── */

const INSIGHT_ICONS: Record<string, LucideIcon> = {
  efficiency: TrendingUp,
  optimization: Settings,
  knowledge: BookOpen,
  trend: TrendingUp,
  pattern: Zap,
  risk: ShieldAlert,
}

const INSIGHT_COLORS: Record<string, string> = {
  efficiency: 'text-success',
  optimization: 'text-warning',
  knowledge: 'text-info',
  trend: 'text-accent',
  pattern: 'text-accent',
  risk: 'text-danger',
}

function EfficiencyContent({
  insights, onDismissInsight,
  patterns, patternTotal, onDeletePattern,
  outcomes, expandedIds, onToggleExpand, formatTime,
}: {
  insights: InsightItem[]
  onDismissInsight: (idx: number) => void
  patterns: Record<string, UserPattern[]>
  patternTotal: number
  onDeletePattern: (id: string) => void
  outcomes: RecentOutcome[]
  expandedIds: Set<string>
  onToggleExpand: (id: string) => void
  formatTime: (iso: string) => string
}) {
  const hasInsights = insights.length > 0
  const hasPatterns = patternTotal > 0
  const hasOutcomes = outcomes.length > 0

  if (!hasInsights && !hasPatterns && !hasOutcomes) {
    return (
      <div className="flex items-center gap-2 px-2 py-2">
        <Brain size={12} className="text-accent/40" />
        <p className="text-[10px] text-text-muted">
          AI 洞察引擎学习中 — 使用工作流和对话后，将自动发现效率模式和优化建议
        </p>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {/* Insights */}
      {hasInsights && (
        <div>
          <p className="text-[9px] text-text-muted font-medium px-1 py-0.5 uppercase tracking-wide mb-1">效率建议</p>
          <div className="space-y-1">
            {insights.map((insight, idx) => {
              const Icon = INSIGHT_ICONS[insight.type] || Lightbulb
              const color = INSIGHT_COLORS[insight.type] || 'text-accent'
              return (
                <div key={idx} className="group flex items-start gap-2.5 py-1.5 px-1 rounded hover:bg-surface-hover transition-colors">
                  <Icon size={13} className={`mt-0.5 shrink-0 ${color}`} />
                  <div className="flex-1 min-w-0">
                    <p className="text-xs font-medium text-text">{insight.title}</p>
                    <p className="text-[11px] text-text-muted leading-relaxed">{insight.detail}</p>
                  </div>
                  <button
                    onClick={() => onDismissInsight(idx)}
                    className="p-1 rounded text-text-muted hover:text-danger opacity-0 group-hover:opacity-100 transition-all shrink-0"
                  >
                    <X size={11} />
                  </button>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Patterns */}
      {hasPatterns && (
        <div>
          <p className="text-[9px] text-text-muted font-medium px-1 py-0.5 uppercase tracking-wide mb-1">
            AI 已学习偏好 · {patternTotal} 项
          </p>
          <div className="space-y-1">
            {Object.entries(patterns).map(([type, items]) => (
              <PatternGroup key={type} type={type} items={items} onDelete={onDeletePattern} />
            ))}
          </div>
        </div>
      )}

      {/* Outcomes */}
      {hasOutcomes && (
        <div>
          <p className="text-[9px] text-text-muted font-medium px-1 py-0.5 uppercase tracking-wide mb-1">最近 AI 产出</p>
          <div className="space-y-1">
            {outcomes.map(o => (
              <OutcomeCard
                key={o.id}
                outcome={o}
                isExpanded={expandedIds.has(`out-${o.id}`)}
                onToggleExpand={() => onToggleExpand(`out-${o.id}`)}
                formatTime={formatTime}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

/* ── Outcome Card ────────────────────────────────────────── */

function OutcomeCard({
  outcome, isExpanded, onToggleExpand, formatTime,
}: {
  outcome: RecentOutcome
  isExpanded: boolean
  onToggleExpand: () => void
  formatTime: (iso: string) => string
}) {
  const isWorkflow = outcome.type === 'workflow'
  return (
    <div className="group rounded-lg border border-border bg-bg hover:bg-surface-hover p-2.5 transition-all">
      <div className="flex items-start gap-2">
        {isWorkflow
          ? <Zap size={12} className="mt-0.5 shrink-0 text-accent" />
          : <FileOutput size={12} className="mt-0.5 shrink-0 text-success" />
        }
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] font-medium text-text truncate flex-1">{outcome.title}</span>
            <span className="text-[9px] text-text-muted shrink-0">{formatTime(outcome.created_at)}</span>
          </div>
          {!isExpanded && outcome.summary && (
            <p className="text-[10px] text-text-muted truncate mt-0.5">{outcome.summary}</p>
          )}
        </div>
      </div>
      {isExpanded && outcome.summary && (
        <div className="mt-2 pl-5">
          <p className="text-[11px] text-text-secondary leading-relaxed">{outcome.summary}</p>
          {outcome.context?.tokens && (
            <p className="text-[9px] text-text-muted mt-1">消耗 {outcome.context.tokens} tokens</p>
          )}
        </div>
      )}
      <div className="flex items-center gap-1 mt-1 pl-5 opacity-0 group-hover:opacity-100 transition-opacity">
        <button onClick={onToggleExpand} className="text-[9px] text-text-muted hover:text-text transition-colors">
          {isExpanded ? '收起' : '展开'}
        </button>
      </div>
    </div>
  )
}

/* ── Pattern Group ───────────────────────────────────────── */

const PATTERN_TYPE_LABELS: Record<string, string> = {
  style: '风格偏好',
  default: '常用默认值',
  format: '格式偏好',
  priority: '优先级偏好',
}

function PatternGroup({
  type, items, onDelete,
}: {
  type: string
  items: UserPattern[]
  onDelete: (id: string) => void
}) {
  return (
    <div>
      <p className="text-[9px] text-text-muted font-medium px-1 py-0.5 uppercase tracking-wide">
        {PATTERN_TYPE_LABELS[type] || type}
      </p>
      {items.map(p => (
        <div key={p.id} className="group flex items-center gap-2 px-1 py-1 rounded hover:bg-surface-hover transition-colors">
          <div className="flex-1 min-w-0">
            <span className="text-[10px] text-text truncate block">
              {p.key.replace(/^(param:|edit_pattern:|focus:|insight_pref:)/, '')}
            </span>
            <div className="flex items-center gap-2 mt-0.5">
              <div className="w-12 h-1 bg-border rounded-full overflow-hidden">
                <div className="h-full bg-accent rounded-full" style={{ width: `${Math.round(p.confidence * 100)}%` }} />
              </div>
              <span className="text-[8px] text-text-muted">{Math.round(p.confidence * 100)}%</span>
              <span className="text-[8px] text-text-muted">{p.hit_count}次</span>
            </div>
          </div>
          <button
            onClick={() => onDelete(p.id)}
            className="p-0.5 rounded text-text-muted hover:text-danger opacity-0 group-hover:opacity-100 transition-all shrink-0"
            title="删除此偏好"
          >
            <X size={10} />
          </button>
        </div>
      ))}
    </div>
  )
}
