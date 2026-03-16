import { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { ClipboardList, Loader2 } from 'lucide-react'
import { fetchProfiles } from '../../api/config'
import type { Profile } from '../../types/config'

interface Props {
  selected: string
  onSelect: (id: string) => void
  onNext: () => void
  switching?: boolean
}

const ICONS: Record<string, string> = {
  ecommerce: '🛒',
  internet: '💻',
  realestate: '🏠',
  education: '📚',
}

export default function IndustrySelect({ selected, onSelect, onNext, switching }: Props) {
  const [profiles, setProfiles] = useState<Profile[]>([])

  useEffect(() => {
    fetchProfiles().then(setProfiles).catch(() => {})
  }, [])

  const selectedProfile = profiles.find(p => p.id === selected)
  const hasPreviews = selectedProfile?.scenario_previews && selectedProfile.scenario_previews.length > 0

  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">选择你的行业</h2>
      <p className="text-text-secondary mb-8">我们将为你配置最适合的 AI Agent 团队</p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-4">
        {profiles.map(p => (
          <button
            key={p.id}
            onClick={() => onSelect(p.id)}
            className={`text-left p-6 rounded-xl border-2 transition-all ${
              selected === p.id
                ? 'border-accent bg-accent/5 shadow-md scale-[1.02]'
                : 'border-border bg-surface hover:border-primary/30 hover:shadow-sm'
            }`}
          >
            <span className="text-4xl block mb-3">{ICONS[p.industry] || '🏢'}</span>
            <h3 className="text-lg font-semibold text-text mb-1">{p.name}</h3>
            <p className="text-sm text-text-muted mb-3">{p.description}</p>
            <div className="flex gap-3 text-xs text-text-muted">
              <span className="px-2 py-0.5 bg-bg rounded-full">{p.agent_count} Agents</span>
              <span className="px-2 py-0.5 bg-bg rounded-full">{p.workflow_count} 工作流</span>
            </div>
          </button>
        ))}
      </div>

      {/* Scenario preview expansion */}
      <AnimatePresence>
        {hasPreviews && selectedProfile && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.3 }}
            className="overflow-hidden mb-6"
          >
            <div className="bg-surface border border-border rounded-xl p-4 text-left max-w-lg mx-auto">
              <div className="flex items-center gap-2 mb-3">
                <ClipboardList size={14} className="text-primary" />
                <span className="text-xs font-semibold text-text-secondary uppercase tracking-wider">
                  核心场景
                </span>
              </div>
              <div className="space-y-2">
                {selectedProfile.scenario_previews!.map((sp, idx) => (
                  <motion.div
                    key={idx}
                    initial={{ opacity: 0, x: -10 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: idx * 0.08 }}
                    className="flex items-start gap-2 text-sm"
                  >
                    <span className="text-text-muted">·</span>
                    <div>
                      <span className="font-medium text-text">{sp.name}</span>
                      <span className="text-text-muted"> — {sp.tagline}</span>
                    </div>
                  </motion.div>
                ))}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {!hasPreviews && <div className="mb-4" />}

      <button
        disabled={!selected || switching}
        onClick={onNext}
        className="inline-flex items-center gap-2 px-8 py-3 bg-primary text-white text-base font-medium rounded-xl hover:bg-primary-light transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
      >
        {switching && <Loader2 size={16} className="animate-spin" />}
        {switching ? '正在配置...' : '下一步'}
      </button>
    </div>
  )
}
