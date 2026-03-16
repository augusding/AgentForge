import { useState } from 'react'
import { motion } from 'framer-motion'
import {
  Play,
  Clock,
  FileText,
  BarChart3,
  Mail,
  Search,
  Settings,
  Zap,
  Database,
  MessageSquare,
  type LucideIcon,
} from 'lucide-react'
import type { QuickWorkflow } from '../../types/workstation'

interface Props {
  workflows: QuickWorkflow[]
  onRun: (workflowId: string) => Promise<void>
}

/** Map icon name strings to lucide components */
const ICON_MAP: Record<string, LucideIcon> = {
  file: FileText,
  'file-text': FileText,
  chart: BarChart3,
  'bar-chart': BarChart3,
  mail: Mail,
  email: Mail,
  search: Search,
  settings: Settings,
  zap: Zap,
  database: Database,
  message: MessageSquare,
  chat: MessageSquare,
  play: Play,
  clock: Clock,
}

function resolveIcon(name: string): LucideIcon {
  const key = name.toLowerCase().replace(/[-_\s]+/g, '-')
  return ICON_MAP[key] || Zap
}

export default function QuickWorkflows({ workflows, onRun }: Props) {
  const [runningId, setRunningId] = useState<string | null>(null)

  if (!workflows.length) return null

  const handleRun = async (id: string) => {
    setRunningId(id)
    try {
      await onRun(id)
    } finally {
      setRunningId(null)
    }
  }

  return (
    <div>
      <h2 className="text-sm font-semibold text-text mb-3">快捷工作流</h2>
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {workflows.map((wf, i) => {
          const Icon = resolveIcon(wf.icon)
          const isRunning = runningId === wf.id

          return (
            <motion.button
              key={wf.id}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25, delay: i * 0.04 }}
              onClick={() => handleRun(wf.id)}
              disabled={isRunning}
              className="group text-left bg-surface border border-border rounded-xl p-4
                         hover:border-accent/40 hover:shadow-md transition-all
                         disabled:opacity-60 disabled:cursor-wait"
            >
              <div className="flex items-start gap-3">
                <div className="shrink-0 w-9 h-9 rounded-lg bg-accent/10 flex items-center justify-center
                                group-hover:bg-accent/20 transition-colors">
                  <Icon size={18} className="text-accent" />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-text truncate">
                      {wf.name}
                    </span>
                    <span
                      className={`shrink-0 text-[10px] px-1.5 py-0.5 rounded-full font-medium ${
                        wf.trigger === 'scheduled'
                          ? 'bg-info/10 text-info'
                          : 'bg-accent/10 text-accent'
                      }`}
                    >
                      {wf.trigger === 'scheduled' ? '定时' : '手动'}
                    </span>
                  </div>
                  <p className="text-xs text-text-muted mt-1 line-clamp-2">
                    {wf.description}
                  </p>
                </div>
              </div>

              {isRunning && (
                <div className="mt-2 flex items-center gap-1.5 text-xs text-accent">
                  <svg className="animate-spin w-3 h-3" viewBox="0 0 24 24" fill="none">
                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                  </svg>
                  运行中...
                </div>
              )}
            </motion.button>
          )
        })}
      </div>
    </div>
  )
}
