/**
 * 我的工位 V4 — 信息流 vs 智慧流
 *
 * 布局：左侧65%（今日聚焦+工作动态） | 右侧35%（AI洞察）
 * 核心理念：左侧执行视角，右侧决策视角
 */
import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Briefcase, Zap, ChevronRight } from 'lucide-react'
import { useWorkstationStore } from '../../stores/useWorkstationStore'
import { useDailyContextStore } from '../../stores/useDailyContextStore'
import LoadingSpinner from '../../components/LoadingSpinner'
import PositionPicker from './PositionPicker'
import TodayFocus from './TodayFocus'
import LiveFeed from './LiveFeed'
import WorkstationAssistant from './WorkstationAssistant'

const fade = (delay = 0) => ({
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0 },
  transition: { duration: 0.25, delay },
})

export default function Workstation() {
  const { home, loading, error, loadHome } = useWorkstationStore()
  const { load: loadContext } = useDailyContextStore()
  const navigate = useNavigate()

  useEffect(() => { loadHome() }, [])

  useEffect(() => {
    if (home?.assigned) loadContext()
  }, [home?.assigned])

  if (loading && !home) return <LoadingSpinner fullPage label="加载工位中..." />
  if (!loading && (!home || !home.assigned)) return <PositionPicker />
  if (error && (!home || !home.assigned)) return <PositionPicker />
  if (!home) return null

  const { position, assistant = {} as any } = home

  return (
    <div className="h-full flex flex-col p-4 max-w-[1440px] mx-auto">

      {/* Header — compact */}
      <motion.div {...fade()} className="flex items-center gap-3 mb-4 shrink-0">
        <div className="w-8 h-8 rounded-lg flex items-center justify-center"
          style={{ backgroundColor: `${position.color}15` }}>
          <Briefcase size={16} style={{ color: position.color }} />
        </div>
        <div className="flex-1 min-w-0">
          <h1 className="text-sm font-bold text-text leading-tight">{position.display_name}</h1>
          {position.description && (
            <p className="text-[11px] text-text-muted truncate">{position.description}</p>
          )}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <span className="text-[11px] text-text-muted">
            {new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' })}
          </span>
          <button
            onClick={() => navigate('/workflows')}
            className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-medium text-accent border border-accent/30 rounded-md hover:bg-accent/5 transition-colors"
          >
            <Zap size={11} /> 工作流 <ChevronRight size={10} />
          </button>
        </div>
      </motion.div>

      {/* Main content — 2-column layout */}
      <div className="flex-1 flex gap-4 min-h-0 overflow-hidden">

        {/* Left column: 执行视角 — 今日聚焦 + 工作动态 (65%) */}
        <div className="flex-[65] flex flex-col gap-4 min-w-0 overflow-y-auto">
          <motion.div {...fade(0.05)}>
            <TodayFocus />
          </motion.div>

          <motion.div {...fade(0.1)} className="flex-1">
            <LiveFeed />
          </motion.div>
        </div>

        {/* Right column: 决策视角 — AI 洞察 (35%) */}
        <motion.div {...fade(0.08)} className="flex-[35] min-w-[280px] max-w-[380px]">
          <WorkstationAssistant
            positionName={position.display_name}
            positionId={position.position_id}
            personality={assistant.personality || ''}
          />
        </motion.div>
      </div>
    </div>
  )
}
