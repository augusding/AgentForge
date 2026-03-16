import { motion } from 'framer-motion'
import { Users, Zap, Brain, ArrowRight } from 'lucide-react'

interface Props {
  onNext: () => void
}

const VALUE_CARDS = [
  {
    icon: Users,
    title: 'AI 团队协作',
    description: '多个专业 AI Agent 各司其职，像真实团队一样协同工作',
    color: 'text-accent',
  },
  {
    icon: Zap,
    title: '自动化工作流',
    description: '可视化编排任务流程，7×24 小时自动执行',
    color: 'text-primary',
  },
  {
    icon: Brain,
    title: '知识驱动决策',
    description: '上传企业知识库，让 AI 基于真实数据做出精准判断',
    color: 'text-[#2ECC71]',
  },
]

export default function WelcomeStep({ onNext }: Props) {
  return (
    <div className="min-h-[70vh] flex flex-col items-center justify-center text-center">
      {/* Headline */}
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5 }}
      >
        <h2 className="text-3xl font-bold text-text font-heading mb-2">
          欢迎来到 AgentForge
        </h2>
        <p className="text-text-secondary mb-8">
          你的 AI 团队管理平台，让多个智能 Agent 协同工作，驱动业务增长
        </p>
      </motion.div>

      {/* Value proposition cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-10 w-full max-w-2xl">
        {VALUE_CARDS.map((card, index) => (
          <motion.div
            key={card.title}
            initial={{ opacity: 0, y: 30 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, delay: 0.1 * index }}
            className="bg-surface border border-border rounded-xl p-6 text-center hover:shadow-md transition-shadow"
          >
            <div className="flex justify-center mb-3">
              <card.icon size={28} className={card.color} />
            </div>
            <h3 className="text-sm font-semibold text-text mb-1">{card.title}</h3>
            <p className="text-xs text-text-muted leading-relaxed">{card.description}</p>
          </motion.div>
        ))}
      </div>

      {/* CTA button */}
      <motion.button
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.5, delay: 0.5 }}
        whileHover={{ scale: 1.05 }}
        whileTap={{ scale: 0.95 }}
        onClick={onNext}
        className="inline-flex items-center gap-2 px-8 py-3 bg-accent text-white text-base font-semibold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
      >
        开始体验
        <ArrowRight size={18} />
      </motion.button>
    </div>
  )
}
