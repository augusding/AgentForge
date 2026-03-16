import { motion } from 'framer-motion'
import { MessageSquare, LayoutDashboard, GitBranch, Rocket } from 'lucide-react'

interface Props {
  onComplete: () => void
}

const ACTION_CARDS = [
  {
    icon: MessageSquare,
    title: '开始对话',
    description: '与 AI 团队发起第一次任务对话',
    color: '#4ECDC4',        // accent
  },
  {
    icon: LayoutDashboard,
    title: '查看仪表盘',
    description: '了解团队运行状态和数据概览',
    color: '#1E3A5F',        // primary
  },
  {
    icon: GitBranch,
    title: '探索工作流',
    description: '编排自动化任务，提升团队效率',
    color: '#2ECC71',        // success
  },
]

/* ---- Confetti-like floating particles ---- */
const CONFETTI_PIECES = Array.from({ length: 24 }, (_, i) => ({
  id: i,
  x: Math.random() * 100,            // start x %
  delay: Math.random() * 2,          // animation delay
  size: 4 + Math.random() * 6,       // px
  duration: 2.5 + Math.random() * 2, // seconds
  color: ['#4ECDC4', '#1E3A5F', '#2ECC71', '#F39C12', '#8B5CF6', '#EC4899'][i % 6],
}))

export default function TryItStep({ onComplete }: Props) {
  return (
    <div className="min-h-[70vh] flex flex-col items-center justify-center text-center relative overflow-hidden">

      {/* ---------- Confetti particles ---------- */}
      <div className="pointer-events-none absolute inset-0" aria-hidden>
        {CONFETTI_PIECES.map((p) => (
          <motion.span
            key={p.id}
            initial={{ opacity: 0, y: -20, x: `${p.x}%` }}
            animate={{
              opacity: [0, 1, 1, 0],
              y: ['0%', '110%'],
              rotate: [0, 360 * (p.id % 2 === 0 ? 1 : -1)],
            }}
            transition={{
              duration: p.duration,
              delay: p.delay,
              repeat: Infinity,
              ease: 'linear',
            }}
            style={{
              position: 'absolute',
              left: `${p.x}%`,
              top: -12,
              width: p.size,
              height: p.size,
              borderRadius: p.id % 3 === 0 ? '50%' : '2px',
              backgroundColor: p.color,
            }}
          />
        ))}
      </div>

      {/* ---------- Title area — scale-up bounce ---------- */}
      <motion.div
        initial={{ opacity: 0, scale: 0.6 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ type: 'spring', stiffness: 260, damping: 18, duration: 0.6 }}
        className="relative z-10"
      >
        <h2 className="text-4xl font-bold text-text font-heading mb-3">
          {'\uD83C\uDF89'} 一切就绪！
        </h2>
        <p className="text-text-secondary text-base mb-10">
          你的 AI 团队已经准备好了，开始探索吧
        </p>
      </motion.div>

      {/* ---------- Quick-action cards ---------- */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-10 w-full max-w-2xl relative z-10">
        {ACTION_CARDS.map((card, index) => (
          <motion.div
            key={card.title}
            initial={{ opacity: 0, y: 30 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, delay: 0.3 + index * 0.12 }}
            className="bg-surface border border-border rounded-xl p-5 text-left hover:shadow-md transition-all"
          >
            {/* Colored icon circle */}
            <div
              className="w-10 h-10 rounded-full flex items-center justify-center mb-3"
              style={{ backgroundColor: `${card.color}15`, color: card.color }}
            >
              <card.icon size={20} />
            </div>

            <h3 className="text-sm font-semibold text-text mb-1">{card.title}</h3>
            <p className="text-xs text-text-muted leading-relaxed">{card.description}</p>
          </motion.div>
        ))}
      </div>

      {/* ---------- CTA button with pulse glow ---------- */}
      <motion.button
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{
          opacity: 1,
          scale: 1,
          boxShadow: [
            '0 0 20px rgba(78,205,196,0.15)',
            '0 0 40px rgba(78,205,196,0.35)',
            '0 0 20px rgba(78,205,196,0.15)',
          ],
        }}
        transition={{
          opacity: { duration: 0.5, delay: 0.7 },
          scale: { duration: 0.5, delay: 0.7 },
          boxShadow: { duration: 2, repeat: Infinity, ease: 'easeInOut', delay: 1.2 },
        }}
        whileHover={{ scale: 1.05 }}
        whileTap={{ scale: 0.95 }}
        onClick={onComplete}
        className="relative z-10 inline-flex items-center gap-2 px-10 py-4 bg-accent text-white text-lg font-bold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
      >
        <Rocket size={20} />
        进入 AgentForge
      </motion.button>
    </div>
  )
}
