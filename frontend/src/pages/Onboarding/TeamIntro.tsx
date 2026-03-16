import { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { fetchAgents, fetchSquads } from '../../api/agents'
import type { Agent, Squad } from '../../types/agent'
import AgentAvatar from '../../components/AgentAvatar'
import { Loader2, Rocket, Users, Info } from 'lucide-react'

interface Props {
  profileId: string
  onBack: () => void
  onComplete: () => void
}

/** Agent 能力说明 — 根据角色关键字匹配 */
const ROLE_CAPABILITIES: Record<string, string[]> = {
  'CEO': ['战略规划与决策', '任务分配与优先级排序', '团队协调与冲突解决'],
  '分析': ['数据采集与清洗', '趋势分析与预测', '生成可视化报告'],
  '客服': ['多轮对话理解', '情感分析与安抚', '智能工单流转'],
  '内容': ['文案创作与优化', 'SEO 关键词布局', '多语言内容适配'],
  '开发': ['代码生成与审查', '技术方案设计', 'API 对接与调试'],
  '运营': ['用户行为分析', '活动策划与执行', '转化漏斗优化'],
  '营销': ['广告创意生成', '投放策略优化', '品牌传播规划'],
  'PM': ['需求分析与拆解', '项目进度跟踪', '跨团队协作推进'],
}

function getCapabilities(agent: Agent): string[] {
  for (const [keyword, caps] of Object.entries(ROLE_CAPABILITIES)) {
    if (agent.role?.includes(keyword) || agent.name?.includes(keyword)) {
      return caps
    }
  }
  // Default capabilities
  return ['任务理解与执行', '团队协作沟通', '持续学习优化']
}

function AgentCard({ agent, delay }: { agent: Agent; delay: number }) {
  const [showTooltip, setShowTooltip] = useState(false)
  const capabilities = getCapabilities(agent)

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay }}
      className="relative bg-surface border border-border rounded-xl p-3 text-center hover:shadow-md transition-shadow group"
      onMouseEnter={() => setShowTooltip(true)}
      onMouseLeave={() => setShowTooltip(false)}
    >
      <div className="flex justify-center mb-2">
        <AgentAvatar agentId={agent.id} name={agent.name} size="lg" />
      </div>
      <h4 className="text-sm font-semibold text-text">{agent.name}</h4>
      <p className="text-xs text-text-muted mt-0.5">{agent.role}</p>
      <p className="text-[10px] text-text-muted mt-1 italic line-clamp-1">"{agent.soul_core}"</p>

      {/* Capability indicator */}
      <div className="absolute top-2 right-2 text-text-muted opacity-0 group-hover:opacity-100 transition-opacity">
        <Info size={12} />
      </div>

      {/* Tooltip */}
      <AnimatePresence>
        {showTooltip && (
          <motion.div
            initial={{ opacity: 0, y: 5, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 5, scale: 0.95 }}
            transition={{ duration: 0.15 }}
            className="absolute z-20 left-1/2 -translate-x-1/2 top-full mt-2 w-48 bg-surface border border-border rounded-lg shadow-lg p-3 text-left"
          >
            <div className="text-[10px] font-semibold text-text-secondary uppercase tracking-wider mb-1.5">
              核心能力
            </div>
            <ul className="space-y-1">
              {capabilities.map((cap) => (
                <li key={cap} className="flex items-start gap-1.5 text-xs text-text-muted">
                  <span className="text-accent mt-0.5 shrink-0">•</span>
                  <span>{cap}</span>
                </li>
              ))}
            </ul>
            {/* Arrow */}
            <div className="absolute -top-1.5 left-1/2 -translate-x-1/2 w-3 h-3 bg-surface border-l border-t border-border rotate-45" />
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}

export default function TeamIntro({ profileId, onBack, onComplete }: Props) {
  const [agents, setAgents] = useState<Agent[]>([])
  const [squads, setSquads] = useState<Squad[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    Promise.all([fetchAgents(), fetchSquads()])
      .then(([a, s]) => { setAgents(a); setSquads(s) })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [profileId])

  // Group agents by squad
  const squadGroups = squads.length > 0
    ? squads.map(sq => ({
        squad: sq,
        members: agents.filter(a => a.squad_id === sq.id),
      })).filter(g => g.members.length > 0)
    : null

  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">认识你的 AI 团队</h2>
      <p className="text-text-secondary mb-2">他们将协同完成你的每一个任务</p>
      <p className="text-xs text-text-muted mb-8">悬停在 Agent 卡片上查看核心能力</p>

      {/* Loading state */}
      {loading && (
        <div className="flex flex-col items-center justify-center py-16 mb-10">
          <Loader2 size={32} className="text-primary animate-spin mb-3" />
          <p className="text-sm text-text-muted">正在加载团队...</p>
        </div>
      )}

      {/* Squad-grouped layout */}
      {!loading && squadGroups ? (
        <div className="space-y-6 mb-10 text-left">
          {squadGroups.map((group, gIdx) => (
            <motion.div
              key={group.squad.id}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.4, delay: gIdx * 0.15 }}
            >
              <div className="flex items-center gap-2 mb-3">
                <Users size={14} className="text-primary" />
                <span className="text-sm font-semibold text-text">{group.squad.name}</span>
                <span className="text-xs text-text-muted">({group.members.length})</span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {group.members.map((agent, i) => (
                  <AgentCard
                    key={agent.id}
                    agent={agent}
                    delay={gIdx * 0.15 + i * 0.08}
                  />
                ))}
              </div>
            </motion.div>
          ))}
        </div>
      ) : !loading ? (
        /* Fallback: flat grid if no squads */
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-10">
          {agents.map((agent, i) => (
            <AgentCard
              key={agent.id}
              agent={agent}
              delay={i * 0.1}
            />
          ))}
        </div>
      ) : null}

      <motion.div
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.5, delay: 0.8 }}
        className="mb-8"
      >
        <p className="text-lg font-semibold text-accent mb-6">你的 AI 团队已就绪！</p>
      </motion.div>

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
          onClick={onComplete}
          className="inline-flex items-center gap-2 px-8 py-3 bg-accent text-white text-base font-semibold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
        >
          <Rocket size={18} />
          下一步
        </motion.button>
      </div>
    </div>
  )
}
