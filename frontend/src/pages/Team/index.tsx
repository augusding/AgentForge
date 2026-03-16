import { useEffect, useState, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { Users, Settings, ArrowRight, Lock } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import SearchInput from '../../components/SearchInput'
import SquadGroup from './SquadGroup'
import { useAgentStore } from '../../stores/useAgentStore'
import { useAuthStore } from '../../stores/useAuthStore'
import type { Squad } from '../../types/agent'

export default function Team() {
  const squads = useAgentStore(s => s.squads)
  const agents = useAgentStore(s => s.agents)
  const loading = useAgentStore(s => s.loading)
  const load = useAgentStore(s => s.load)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<string | null>(null)
  const nav = useNavigate()
  const user = useAuthStore(s => s.user)
  const orgRole = user?.org_role
  const canConfigure = orgRole === 'owner' || orgRole === 'admin' || user?.role === 'superadmin' || user?.role === 'admin'

  useEffect(() => { load() }, [load])

  const filteredSquads = useMemo(() => {
    return squads
      .map(squad => {
        let members = squad.members
        if (search) {
          const q = search.toLowerCase()
          members = members.filter(a =>
            a.name.toLowerCase().includes(q) || a.role.toLowerCase().includes(q)
          )
        }
        if (statusFilter) {
          members = members.filter(a => a.status === statusFilter)
        }
        return { ...squad, members } as Squad
      })
      .filter(squad => squad.members.length > 0)
  }, [squads, search, statusFilter])

  const statuses = ['idle', 'executing', 'waiting'] as const
  const statusLabels: Record<string, string> = { idle: '空闲', executing: '执行中', waiting: '等待中' }

  // Count by status
  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const a of agents) counts[a.status] = (counts[a.status] || 0) + 1
    return counts
  }, [agents])

  // Empty state: no agents configured
  if (!loading && agents.length === 0) {
    return (
      <div>
        <PageHeader
          title="Agent 团队"
          description="管理你的 AI 团队"
        />
        <div className="flex flex-col items-center justify-center py-20 px-6">
          <div className="w-20 h-20 mx-auto mb-5 rounded-2xl bg-gradient-to-br from-primary/15 to-accent/15 flex items-center justify-center shadow-lg">
            <Users size={36} className="text-primary" />
          </div>
          <h2 className="text-xl font-bold text-text mb-2">
            还没有配置 AI 团队
          </h2>
          <p className="text-sm text-text-muted max-w-md text-center leading-relaxed mb-6">
            {canConfigure ? (
              <>
                前往 Profile Builder 描述您的业务场景，<br />
                AgentForge 将为您量身打造专属 AI 团队
              </>
            ) : (
              <>
                你的团队尚未配置 AI 团队，<br />
                请联系管理员在 Profile Builder 中完成配置
              </>
            )}
          </p>
          {canConfigure ? (
            <button
              onClick={() => nav('/builder')}
              className="inline-flex items-center gap-2 px-6 py-3 bg-accent text-white
                         font-medium rounded-xl hover:bg-accent/90 transition-all shadow-glow
                         hover:shadow-lg hover:scale-[1.02] active:scale-[0.98]"
            >
              <Settings size={18} />
              配置我的 AI 团队
              <ArrowRight size={16} />
            </button>
          ) : (
            <button
              disabled
              className="inline-flex items-center gap-2 px-6 py-3 bg-surface-hover text-text-muted
                         font-medium rounded-xl cursor-not-allowed opacity-60"
            >
              <Lock size={18} />
              请联系管理员配置
            </button>
          )}
        </div>
      </div>
    )
  }

  return (
    <div>
      <PageHeader
        title="Agent 团队"
        description={`共 ${agents.length} 个 Agent，${squads.length} 个小队`}
      />

      {/* Filters */}
      <div className="flex items-center gap-3 mb-5 flex-wrap">
        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="搜索 Agent..."
          className="w-64"
        />
        <div className="flex gap-1.5">
          <button
            onClick={() => setStatusFilter(null)}
            className={`px-3 py-1.5 text-xs font-medium rounded-full transition-colors ${
              !statusFilter ? 'bg-primary text-white' : 'bg-surface-hover text-text-secondary hover:text-text'
            }`}
          >
            全部 ({agents.length})
          </button>
          {statuses.map(s => (
            <button
              key={s}
              onClick={() => setStatusFilter(statusFilter === s ? null : s)}
              className={`px-3 py-1.5 text-xs font-medium rounded-full transition-colors ${
                statusFilter === s ? 'bg-primary text-white' : 'bg-surface-hover text-text-secondary hover:text-text'
              }`}
            >
              {statusLabels[s]} ({statusCounts[s] || 0})
            </button>
          ))}
        </div>
      </div>

      {/* Squad groups */}
      <div className="space-y-5">
        {filteredSquads.map(squad => (
          <SquadGroup key={squad.id} squad={squad} />
        ))}
        {filteredSquads.length === 0 && (
          <div className="text-center py-16 text-text-muted">
            无匹配 Agent
          </div>
        )}
      </div>
    </div>
  )
}
