import { useEffect } from 'react'
import { motion } from 'framer-motion'
import {
  Package, TrendingUp, MessageCircle, ClipboardList,
  GraduationCap, UserPlus, Rocket, Bug, CalendarRange,
  FileEdit, Home, Users, Shield, Clock, CheckCircle2, Loader2
} from 'lucide-react'
import { useScenarioStore } from '../../stores/useScenarioStore'
import type { Scenario } from '../../types/scenario'

const iconMap: Record<string, React.ComponentType<any>> = {
  'package': Package,
  'trending-up': TrendingUp,
  'message-circle': MessageCircle,
  'clipboard-list': ClipboardList,
  'graduation-cap': GraduationCap,
  'user-plus': UserPlus,
  'rocket': Rocket,
  'bug': Bug,
  'calendar-range': CalendarRange,
  'file-edit': FileEdit,
  'home': Home,
  'users': Users,
  'shield': Shield,
}

interface Props {
  selected: Scenario | null
  onSelect: (scenario: Scenario | null) => void
  onBack: () => void
  onComplete: () => void
}

export default function ScenarioPick({ selected, onSelect, onBack, onComplete }: Props) {
  const scenarioData = useScenarioStore(s => s.data)
  const loading = useScenarioStore(s => s.loading)
  const loadScenarios = useScenarioStore(s => s.load)

  // 每次组件挂载都重新加载（profile 可能已切换）
  useEffect(() => {
    if (!scenarioData) loadScenarios()
  }, [scenarioData, loadScenarios])

  const scenarios = scenarioData?.scenarios || []

  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">选择体验场景</h2>
      <p className="text-text-secondary mb-8">选一个场景，立刻体验 AI 团队的协作能力</p>

      {loading && scenarios.length === 0 && (
        <div className="flex flex-col items-center justify-center py-16 mb-8">
          <Loader2 size={32} className="text-primary animate-spin mb-3" />
          <p className="text-sm text-text-muted">正在加载场景...</p>
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-8">
        {scenarios.map((scenario, idx) => {
          const Icon = iconMap[scenario.icon] || Package
          const isSelected = selected?.id === scenario.id
          return (
            <motion.button
              key={scenario.id}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.4, delay: idx * 0.1 }}
              onClick={() => onSelect(isSelected ? null : scenario)}
              className={`text-left p-5 rounded-xl border-2 transition-all ${
                isSelected
                  ? 'border-accent bg-accent/5 shadow-md scale-[1.02]'
                  : 'border-border bg-surface hover:border-primary/30 hover:shadow-sm'
              }`}
            >
              <div className="flex items-start gap-3 mb-3">
                <div
                  className="shrink-0 w-10 h-10 rounded-lg flex items-center justify-center"
                  style={{ backgroundColor: `${scenario.color}15`, color: scenario.color }}
                >
                  <Icon size={20} />
                </div>
                <div className="flex-1 min-w-0">
                  <h3 className="text-sm font-semibold text-text">{scenario.name}</h3>
                  <p className="text-xs text-text-muted mt-0.5 line-clamp-2">{scenario.tagline}</p>
                </div>
                {isSelected && (
                  <CheckCircle2 size={20} className="text-accent shrink-0 mt-0.5" />
                )}
              </div>

              <div className="flex items-center justify-between text-[11px] text-text-muted">
                <span>{scenario.agents_involved.length} 人协作 · {scenario.expected_outputs.length} 项产出</span>
                <span className="flex items-center gap-1">
                  <Clock size={11} />
                  约 {scenario.estimated_minutes} 分钟
                </span>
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
          onClick={onComplete}
          className="inline-flex items-center gap-2 px-8 py-3 bg-accent text-white text-base font-semibold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
        >
          <Rocket size={18} />
          {selected ? '开始体验' : '跳过，进入系统'}
        </motion.button>
      </div>
    </div>
  )
}
