import { useState, useEffect } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import { ArrowLeft, ListChecks, Clock, CheckCircle2, XCircle, AlertTriangle, Target, BookOpen, TrendingUp, Brain } from 'lucide-react'
import AgentAvatar from '../../components/AgentAvatar'
import StatusBadge from '../../components/StatusBadge'
import { formatTokenCount } from '../../utils/formatToken'
import { useAgentStore } from '../../stores/useAgentStore'
import LoadingSpinner from '../../components/LoadingSpinner'
import { fetchMissions } from '../../api/missions'
import { fetchAgentGrowth } from '../../api/learning'
import type { Mission } from '../../types/mission'
import type { AgentGrowth } from '../../types/learning'

type Tab = 'overview' | 'history' | 'memory' | 'config'

export default function AgentDetail() {
  const { agent_id } = useParams<{ agent_id: string }>()
  const navigate = useNavigate()
  const agents = useAgentStore(s => s.agents)
  const load = useAgentStore(s => s.load)
  const [tab, setTab] = useState<Tab>('overview')

  useEffect(() => { load() }, [load])

  const agent = agents.find(a => a.id === agent_id)

  if (!agent) {
    return <LoadingSpinner fullPage size="lg" label="Loading agent..." />
  }

  const tabs: { key: Tab; label: string }[] = [
    { key: 'overview', label: '概览' },
    { key: 'history', label: '任务历史' },
    { key: 'memory', label: '记忆' },
    { key: 'config', label: '配置' },
  ]

  return (
    <div>
      {/* Back + Header */}
      <button
        onClick={() => navigate('/team')}
        className="flex items-center gap-1.5 text-sm text-text-secondary hover:text-text mb-4 transition-colors"
      >
        <ArrowLeft size={16} /> 返回团队
      </button>

      <div className="flex items-start gap-5 mb-6">
        <AgentAvatar agentId={agent.id} name={agent.name} size="xl" status={agent.status} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-3 mb-1">
            <h1 className="text-2xl font-bold text-text">{agent.name}</h1>
            <StatusBadge status={agent.status} />
          </div>
          <p className="text-sm text-text-secondary">{agent.role} · {agent.squad_name}</p>
          <p className="text-sm text-text-muted mt-1">{agent.description}</p>
        </div>
      </div>

      {/* Tabs */}
      <div className="flex border-b border-border mb-6">
        {tabs.map(t => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`px-4 py-2.5 text-sm font-medium transition-colors border-b-2 -mb-px ${
              tab === t.key
                ? 'text-accent border-accent'
                : 'text-text-muted border-transparent hover:text-text'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab content */}
      {tab === 'overview' && <OverviewTab agent={agent} />}
      {tab === 'history' && <HistoryTab agentId={agent.id} />}
      {tab === 'memory' && <MemoryTab agentId={agent.id} />}
      {tab === 'config' && <ConfigTab agent={agent} />}
    </div>
  )
}

/* ── Overview Tab ──────────────────────── */

function OverviewTab({ agent }: { agent: ReturnType<typeof useAgentStore.getState>['agents'][0] }) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
      {/* Soul Core */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">Soul Core</h3>
        <p className="text-sm text-text">{agent.soul_core}</p>
      </div>

      {/* Stats */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3">今日统计</h3>
        <div className="grid grid-cols-3 gap-4 text-center">
          <div>
            <div className="text-2xl font-bold text-primary">{agent.today_tasks}</div>
            <div className="text-xs text-text-muted mt-0.5">任务</div>
          </div>
          <div>
            <div className="text-2xl font-bold text-accent font-mono">{formatTokenCount(agent.today_tokens)}</div>
            <div className="text-xs text-text-muted mt-0.5">Token</div>
          </div>
          <div>
            <div className={`text-2xl font-bold ${(agent.quality_score || 0) >= 0.85 ? 'text-success' : 'text-warning'}`}>
              {((agent.quality_score || 0) * 100).toFixed(0)}%
            </div>
            <div className="text-xs text-text-muted mt-0.5">质量</div>
          </div>
        </div>
      </div>

      {/* Capabilities */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">能力 / 工具</h3>
        <div className="flex flex-wrap gap-1.5">
          {agent.capabilities.map(cap => (
            <span key={cap} className="px-2.5 py-1 bg-primary/5 text-primary text-xs rounded-full font-medium">
              {cap}
            </span>
          ))}
        </div>
      </div>

      {/* Collaborators */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">协作者</h3>
        <div className="flex flex-wrap gap-1.5">
          {agent.collaborators.map(id => (
            <span key={id} className="px-2.5 py-1 bg-accent/10 text-accent text-xs rounded-full font-medium">
              {id}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

/* ── History Tab ───────────────────────── */

function HistoryTab({ agentId }: { agentId: string }) {
  const [missions, setMissions] = useState<Mission[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    fetchMissions()
      .then((all) => {
        const filtered = all.filter(
          (m) => m.involved_agents?.includes(agentId)
        )
        // Sort by created_at descending
        filtered.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
        setMissions(filtered)
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [agentId])

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <LoadingSpinner size="md" label="Loading mission history..." />
      </div>
    )
  }

  if (missions.length === 0) {
    return (
      <div className="bg-surface border border-border rounded-md p-8 text-center">
        <ListChecks size={36} className="mx-auto mb-2 text-text-muted opacity-30" />
        <p className="text-sm text-text-muted">No mission history</p>
        <p className="text-xs text-text-muted mt-1">Missions involving this agent will appear here</p>
      </div>
    )
  }

  const statusIcon = (status: string) => {
    switch (status) {
      case 'completed': return <CheckCircle2 size={14} className="text-success" />
      case 'failed': return <XCircle size={14} className="text-danger" />
      case 'in_progress': return <Clock size={14} className="text-accent animate-pulse" />
      case 'waiting_approval': return <AlertTriangle size={14} className="text-warning" />
      default: return <Clock size={14} className="text-text-muted" />
    }
  }

  const statusLabel = (status: string) => {
    const map: Record<string, string> = {
      pending: 'Pending',
      in_progress: 'Running',
      completed: 'Completed',
      failed: 'Failed',
      cancelled: 'Cancelled',
      waiting_approval: 'Awaiting Approval',
    }
    return map[status] || status
  }

  const formatDuration = (ms: number) => {
    if (ms < 1000) return `${ms}ms`
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
    return `${(ms / 60000).toFixed(1)}m`
  }

  return (
    <div className="space-y-3">
      {missions.map((m) => (
        <Link
          key={m.id}
          to={`/missions/${m.id}`}
          className="block bg-surface border border-border rounded-md p-4 hover:border-accent/40 transition-colors"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-1">
                {statusIcon(m.status)}
                <span className="text-sm font-medium text-text truncate">{m.title || m.input?.slice(0, 60) || m.id}</span>
              </div>
              {m.description && (
                <p className="text-xs text-text-secondary line-clamp-2">{m.description}</p>
              )}
              <div className="flex items-center gap-3 mt-2 text-[11px] text-text-muted">
                <span>{statusLabel(m.status)}</span>
                <span>{new Date(m.created_at).toLocaleDateString()}</span>
                {m.duration_ms > 0 && <span>{formatDuration(m.duration_ms)}</span>}
                {m.total_tokens > 0 && <span>{formatTokenCount(m.total_tokens)} tokens</span>}
                {m.quality_score != null && (
                  <span className={m.quality_score >= 0.85 ? 'text-success' : 'text-warning'}>
                    Q: {(m.quality_score * 100).toFixed(0)}%
                  </span>
                )}
              </div>
            </div>
            {m.mode && (
              <span className="shrink-0 text-[10px] px-2 py-0.5 bg-accent/10 text-accent rounded-full">
                {m.mode}
              </span>
            )}
          </div>
        </Link>
      ))}
    </div>
  )
}

/* ── Memory Tab ────────────────────────── */

function MemoryTab({ agentId }: { agentId: string }) {
  const [growth, setGrowth] = useState<AgentGrowth | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    fetchAgentGrowth(agentId)
      .then(setGrowth)
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [agentId])

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <LoadingSpinner size="md" label="Loading memory data..." />
      </div>
    )
  }

  if (!growth) {
    return (
      <div className="bg-surface border border-border rounded-md p-8 text-center">
        <Brain size={36} className="mx-auto mb-2 text-text-muted opacity-30" />
        <p className="text-sm text-text-muted">No memory data yet</p>
        <p className="text-xs text-text-muted mt-1">
          Agent memory (skills, quality, playbook rules) will appear after task executions
        </p>
      </div>
    )
  }

  const skills = growth.skills || []
  const qualityHistory = growth.quality_history || []
  const playbookRules = growth.playbook_rules || []
  const maxScore = 10

  return (
    <div className="space-y-6">
      {/* Skills Section */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3 flex items-center gap-2">
          <Target size={14} className="text-accent" />
          Skills ({skills.length})
        </h3>
        {skills.length === 0 ? (
          <p className="text-xs text-text-muted py-3 text-center">No skill records yet</p>
        ) : (
          <div className="space-y-3">
            {skills.map((s) => {
              const pct = (s.avg_score / maxScore) * 100
              const levelColor =
                s.level >= 4 ? 'bg-success' :
                s.level >= 3 ? 'bg-accent' :
                s.level >= 2 ? 'bg-warning' : 'bg-border'

              return (
                <div key={s.skill_id}>
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-xs font-medium text-text truncate max-w-[60%]">
                      {s.skill_id.replace(/_/g, ' ')}
                    </span>
                    <div className="flex items-center gap-2">
                      <span className={`text-[10px] px-1.5 py-0.5 rounded ${levelColor} text-white`}>
                        Lv{s.level}
                      </span>
                      <span className="text-xs text-text-muted">
                        {s.avg_score.toFixed(1)}/10
                      </span>
                    </div>
                  </div>
                  <div className="h-2 bg-border/50 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-accent rounded-full transition-all"
                      style={{ width: `${Math.min(pct, 100)}%` }}
                    />
                  </div>
                  <div className="text-[10px] text-text-muted mt-0.5">
                    {s.executions} executions
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Quality History Section */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3 flex items-center gap-2">
          <TrendingUp size={14} className="text-success" />
          Quality History ({qualityHistory.length} data points)
        </h3>
        {qualityHistory.length === 0 ? (
          <p className="text-xs text-text-muted py-3 text-center">No quality data yet</p>
        ) : (
          <div className="space-y-1.5">
            {qualityHistory.slice(-10).map((q, i) => (
              <div key={i} className="flex items-center gap-3 text-xs">
                <span className="text-text-muted w-20 shrink-0">{q.date}</span>
                <div className="flex-1 h-2 bg-border/50 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full ${q.avg_score >= 0.85 ? 'bg-success' : q.avg_score >= 0.7 ? 'bg-warning' : 'bg-danger'}`}
                    style={{ width: `${q.avg_score * 100}%` }}
                  />
                </div>
                <span className={`w-10 text-right font-mono ${q.avg_score >= 0.85 ? 'text-success' : 'text-warning'}`}>
                  {(q.avg_score * 100).toFixed(0)}%
                </span>
                <span className="text-text-muted w-6 text-right">{q.count}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Playbook Rules Section */}
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3 flex items-center gap-2">
          <BookOpen size={14} className="text-info" />
          Playbook Rules ({playbookRules.length})
        </h3>
        {playbookRules.length === 0 ? (
          <p className="text-xs text-text-muted py-3 text-center">No playbook rules accumulated yet</p>
        ) : (
          <div className="space-y-2">
            {playbookRules.map((r, i) => (
              <div
                key={i}
                className="p-3 rounded border border-border bg-bg"
              >
                <p className="text-xs text-text">{r.rule}</p>
                <div className="flex items-center gap-3 mt-1.5 text-[10px] text-text-muted">
                  <span>confidence: {(r.confidence * 100).toFixed(0)}%</span>
                  <span>applied: {r.applied_count}</span>
                  <span>success: {r.success_count}</span>
                  <span className={r.success_count / Math.max(r.applied_count, 1) >= 0.8 ? 'text-success' : 'text-warning'}>
                    rate: {((r.success_count / Math.max(r.applied_count, 1)) * 100).toFixed(0)}%
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/* ── Config Tab ────────────────────────── */

function ConfigTab({ agent }: { agent: ReturnType<typeof useAgentStore.getState>['agents'][0] }) {
  return (
    <div className="space-y-4">
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">模型偏好</h3>
        <p className="text-sm text-text">{agent.model_preference || 'Default (follow routing rules)'}</p>
      </div>
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">Soul Core</h3>
        <pre className="text-xs text-text-secondary font-mono bg-bg rounded p-3 overflow-x-auto">{agent.soul_core}</pre>
      </div>
      <div className="bg-surface border border-border rounded-md p-4">
        <h3 className="text-xs font-medium text-text-muted uppercase tracking-wide mb-2">工具权限</h3>
        <div className="flex flex-wrap gap-1.5">
          {agent.capabilities.map(cap => (
            <span key={cap} className="px-2.5 py-1 bg-success/10 text-success text-xs rounded-full">
              {cap}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}
