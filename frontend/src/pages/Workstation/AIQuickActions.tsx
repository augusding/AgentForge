/**
 * ZONE 3B — AI 智能能力（场景化快捷动作）
 * 根据岗位配置 + 今日上下文动态显示相关能力按钮
 */
import { useNavigate } from 'react-router-dom'
import {
  FileText, BarChart3, ListChecks, GitFork,
  Network, PenLine, Mail, MessageSquare,
  ClipboardList, AlertTriangle, BookOpen, ArrowRight,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useDailyContextStore } from '../../stores/useDailyContextStore'

interface Action {
  id: string
  label: string
  icon: LucideIcon
  color: string
  prompt: string
  dynamic?: boolean   // 动态出现（基于上下文）
}

// 通用动作（所有岗位都有）
const UNIVERSAL_ACTIONS: Action[] = [
  {
    id: 'report',
    label: '生成本期汇报',
    icon: ClipboardList,
    color: 'text-purple-400',
    prompt: '请基于我近期的工作情况，帮我生成一份本期工作汇报，包含完成项、进行中事项、风险和下期计划。格式要简洁专业。',
  },
  {
    id: 'weekly',
    label: '起草周报',
    icon: FileText,
    color: 'text-blue-400',
    prompt: '请帮我起草本周工作周报，重点突出本周完成的工作、遇到的问题及下周计划。',
  },
  {
    id: 'meeting_prep',
    label: '准备会议材料',
    icon: BookOpen,
    color: 'text-green-400',
    prompt: '请帮我准备接下来会议的相关材料，包括背景信息、可能的讨论点、需要决策的事项。',
  },
  {
    id: 'summary',
    label: '工作总结',
    icon: PenLine,
    color: 'text-yellow-400',
    prompt: '请帮我总结近期的工作成果、经验教训和改进建议，形成一份简洁的工作总结。',
  },
]

// 基于岗位的专属动作
const POSITION_ACTIONS: Record<string, Action[]> = {
  project_manager: [
    { id: 'risk', label: '识别项目风险', icon: AlertTriangle, color: 'text-orange-400',
      prompt: '请基于当前工作项和进展，分析存在的主要风险点，并提供应对建议。' },
    { id: 'tasklist', label: '任务拆解', icon: ListChecks, color: 'text-teal-400',
      prompt: '请帮我将目标拆解为具体可执行的任务清单，按优先级排序，包含负责人和截止时间建议。' },
    { id: 'mindmap', label: '生成思维导图', icon: Network, color: 'text-indigo-400',
      prompt: '请将以下内容整理成思维导图格式（Markdown 嵌套列表）：' },
  ],
  product_manager: [
    { id: 'prd', label: '撰写需求文档', icon: FileText, color: 'text-blue-400',
      prompt: '请帮我撰写一份完整的产品需求文档（PRD），包含背景、目标、功能描述、验收标准。' },
    { id: 'flowchart', label: '绘制流程图', icon: GitFork, color: 'text-purple-400',
      prompt: '请将以下流程用 Mermaid 流程图（flowchart TD）表示：' },
    { id: 'analysis', label: '竞品分析', icon: BarChart3, color: 'text-green-400',
      prompt: '请帮我对指定产品进行竞品分析，包括功能对比、差异化优势和借鉴建议。' },
  ],
  data_analyst: [
    { id: 'insight', label: '数据解读', icon: BarChart3, color: 'text-blue-400',
      prompt: '请帮我解读以下数据，分析趋势、异常点和背后可能的原因：' },
    { id: 'report_data', label: '生成数据报告', icon: FileText, color: 'text-green-400',
      prompt: '请基于以下数据生成一份简洁的数据分析报告，包含摘要、核心指标、趋势分析和建议。' },
    { id: 'chart', label: '可视化图表', icon: BarChart3, color: 'text-purple-400',
      prompt: '请根据以下数据生成可视化图表（使用 ECharts 代码块输出）：' },
  ],
  sales: [
    { id: 'proposal', label: '生成客户提案', icon: FileText, color: 'text-blue-400',
      prompt: '请帮我为客户撰写一份专业的广告投放提案，包含方案背景、核心策略、预期效果和投入产出分析。' },
    { id: 'follow_email', label: '起草跟进邮件', icon: Mail, color: 'text-green-400',
      prompt: '请帮我起草一封专业的客户跟进邮件，语气友好且有推进力，重点确认下一步计划。' },
    { id: 'compete', label: '竞争分析', icon: AlertTriangle, color: 'text-orange-400',
      prompt: '请帮我分析与主要竞争对手的差异化优势和劣势，以及应对客户比价时的话术策略。' },
  ],
  operations: [
    { id: 'copy', label: '生成活动文案', icon: PenLine, color: 'text-pink-400',
      prompt: '请帮我撰写一份活动推广文案，要求吸引眼球、重点突出，符合目标用户的阅读习惯。' },
    { id: 'strategy', label: '制定投放策略', icon: BarChart3, color: 'text-blue-400',
      prompt: '请基于活动目标和用户特征，帮我制定一份完整的广告投放策略，包含渠道选择、预算分配和核心指标。' },
  ],
}

interface Props {
  positionId: string
  positionName: string
}

export default function AIQuickActions({ positionId, positionName }: Props) {
  const navigate = useNavigate()
  const { context } = useDailyContextStore()

  // 动态动作：基于今日上下文判断
  const dynamicActions: Action[] = []
  const atRiskItems = context?.work_items?.filter(w => w.status === 'at_risk' || w.status === 'blocked') ?? []
  if (atRiskItems.length > 0) {
    dynamicActions.push({
      id: 'risk_dynamic',
      label: `处理风险（${atRiskItems.length}项）`,
      icon: AlertTriangle,
      color: 'text-orange-400',
      dynamic: true,
      prompt: `当前有以下工作项处于风险/阻塞状态：\n${atRiskItems.map(i => `- ${i.title}（${i.status}）`).join('\n')}\n\n请帮我分析原因并提供解决建议。`,
    })
  }

  const todayMeetings = context?.schedule?.filter(s => !s.done) ?? []
  if (todayMeetings.length > 0) {
    dynamicActions.push({
      id: 'meeting_prep_dynamic',
      label: `准备「${todayMeetings[0].title}」`,
      icon: BookOpen,
      color: 'text-green-400',
      dynamic: true,
      prompt: `今天 ${todayMeetings[0].time} 有一个会议：「${todayMeetings[0].title}」。请帮我梳理准备材料、可能讨论的重点，以及需要我提前确认的事项。`,
    })
  }

  const positionActions = POSITION_ACTIONS[positionId] ?? []
  const allActions = [...dynamicActions, ...positionActions, ...UNIVERSAL_ACTIONS]

  const handleAction = (action: Action) => {
    // 跳转到 Chat，并预填 prompt（包含岗位上下文）
    const contextSummary = buildContextSummary(positionName, context)
    const fullPrompt = `${contextSummary}\n\n---\n\n${action.prompt}`
    navigate('/chat', { state: { prefillPrompt: fullPrompt } })
  }

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col gap-3 h-full">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-text">AI 智能助手</h3>
        <button
          onClick={() => navigate('/chat')}
          className="text-xs text-text-muted hover:text-accent flex items-center gap-1 transition-colors"
        >
          自由对话 <ArrowRight size={11} />
        </button>
      </div>

      <div className="grid grid-cols-2 gap-2 flex-1">
        {allActions.slice(0, 6).map(action => {
          const Icon = action.icon
          return (
            <button
              key={action.id}
              onClick={() => handleAction(action)}
              className={`flex items-center gap-2 px-3 py-2.5 rounded-lg border text-left transition-all hover:shadow-sm group ${
                action.dynamic
                  ? 'border-orange-400/30 bg-orange-400/5 hover:border-orange-400/50'
                  : 'border-border bg-bg hover:border-accent/40 hover:bg-accent/3'
              }`}
            >
              <Icon size={14} className={`${action.color} shrink-0`} />
              <span className={`text-xs leading-tight ${action.dynamic ? 'text-orange-300 font-medium' : 'text-text-secondary group-hover:text-text'}`}>
                {action.label}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function buildContextSummary(positionName: string, context: any): string {
  if (!context) return `【我的岗位】${positionName}`
  const parts = [`【我的岗位】${positionName}`]
  const pendingPriorities = context.priorities?.filter((p: any) => !p.done) ?? []
  if (pendingPriorities.length > 0) {
    parts.push(`【今日工作重心】\n${pendingPriorities.map((p: any) => `- ${p.text}`).join('\n')}`)
  }
  const activeItems = context.work_items?.filter((w: any) => w.status !== 'done') ?? []
  if (activeItems.length > 0) {
    parts.push(`【当前工作项】\n${activeItems.map((w: any) => `- ${w.title}（${w.status}，${w.progress_pct}%）`).join('\n')}`)
  }
  return parts.join('\n\n')
}
