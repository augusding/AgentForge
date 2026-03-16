import { motion } from 'framer-motion'
import {
  MessageCircle, BarChart3, FileCheck, Search,
  Rocket, CheckCircle2,
} from 'lucide-react'

interface Props {
  selected: string | null
  onSelect: (id: string | null) => void
  onBack: () => void
  onNext: () => void
}

const templates = [
  {
    id: 'customer_reply',
    name: '客户咨询自动回复',
    desc: 'AI 自动分析客户消息，生成专业回复，人工审核后发送',
    icon: MessageCircle,
    color: '#3B82F6',
  },
  {
    id: 'daily_report',
    name: '每日市场报告',
    desc: '自动采集行业数据，生成分析报告，每日定时推送',
    icon: BarChart3,
    color: '#10B981',
  },
  {
    id: 'content_review',
    name: '内容审核流水线',
    desc: '多 Agent 协作审核内容质量、合规性和 SEO 优化',
    icon: FileCheck,
    color: '#F59E0B',
  },
  {
    id: 'competitor_analysis',
    name: '竞品分析',
    desc: '定期追踪竞品动态，自动生成对比分析报告',
    icon: Search,
    color: '#8B5CF6',
  },
] as const

export default function WorkflowStep({ selected, onSelect, onBack, onNext }: Props) {
  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">选择一个工作流模板</h2>
      <p className="text-text-secondary mb-8">选择一个模板快速开始，或稍后自行创建</p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-8">
        {templates.map((tpl, idx) => {
          const Icon = tpl.icon
          const isSelected = selected === tpl.id
          return (
            <motion.button
              key={tpl.id}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.4, delay: idx * 0.1 }}
              onClick={() => onSelect(isSelected ? null : tpl.id)}
              className={`text-left p-5 rounded-xl border-2 transition-all ${
                isSelected
                  ? 'border-accent bg-accent/5 shadow-md scale-[1.02]'
                  : 'border-border bg-surface hover:border-primary/30 hover:shadow-sm'
              }`}
            >
              <div className="flex items-start gap-3">
                <div
                  className="shrink-0 w-10 h-10 rounded-lg flex items-center justify-center"
                  style={{ backgroundColor: `${tpl.color}15`, color: tpl.color }}
                >
                  <Icon size={20} />
                </div>
                <div className="flex-1 min-w-0">
                  <h3 className="text-sm font-semibold text-text">{tpl.name}</h3>
                  <p className="text-xs text-text-muted mt-0.5 line-clamp-2">{tpl.desc}</p>
                </div>
                {isSelected && (
                  <CheckCircle2 size={20} className="text-accent shrink-0 mt-0.5" />
                )}
              </div>
            </motion.button>
          )
        })}
      </div>

      <div className="flex items-center justify-center gap-4">
        <button
          onClick={onBack}
          className="px-6 py-3 text-sm font-medium text-text-secondary border border-border rounded-xl hover:bg-surface-hover transition-colors"
        >
          上一步
        </button>
        <motion.button
          whileHover={{ scale: 1.05 }}
          whileTap={{ scale: 0.95 }}
          onClick={onNext}
          className="inline-flex items-center gap-2 px-8 py-3 bg-accent text-white text-base font-semibold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
        >
          <Rocket size={18} />
          {selected ? '下一步' : '跳过'}
        </motion.button>
      </div>
    </div>
  )
}
