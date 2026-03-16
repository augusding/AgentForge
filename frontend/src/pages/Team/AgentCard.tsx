import { useNavigate } from 'react-router-dom'
import AgentAvatar from '../../components/AgentAvatar'
import StatusBadge from '../../components/StatusBadge'
import { formatTokenCount } from '../../utils/formatToken'
import type { Agent } from '../../types/agent'

interface Props {
  agent: Agent
}

export default function AgentCard({ agent }: Props) {
  const navigate = useNavigate()

  return (
    <button
      onClick={() => navigate(`/team/${agent.id}`)}
      className="bg-surface border border-border rounded-md p-4 text-left
                 hover:shadow-md hover:bg-surface-hover transition-all cursor-pointer w-full"
    >
      {/* Avatar + Name + Role */}
      <div className="flex flex-col items-center text-center mb-3">
        <AgentAvatar agentId={agent.id} name={agent.name} size="lg" status={agent.status} />
        <h3 className="text-sm font-semibold text-text mt-2">{agent.name}</h3>
        <p className="text-xs text-text-secondary">{agent.role}</p>
      </div>

      {/* Status */}
      <div className="flex justify-center mb-3">
        <StatusBadge status={agent.status} />
      </div>

      {/* Stats */}
      <div className="border-t border-border pt-3 space-y-1">
        <div className="flex justify-between text-xs">
          <span className="text-text-muted">今日任务</span>
          <span className="text-text-secondary font-medium">{agent.today_tasks}</span>
        </div>
        <div className="flex justify-between text-xs">
          <span className="text-text-muted">Token</span>
          <span className="text-text-secondary font-mono">{formatTokenCount(agent.today_tokens)}</span>
        </div>
        {agent.quality_score != null && (
          <div className="flex justify-between text-xs">
            <span className="text-text-muted">质量</span>
            <span className={`font-medium ${agent.quality_score >= 0.85 ? 'text-success' : 'text-warning'}`}>
              {(agent.quality_score * 100).toFixed(0)}%
            </span>
          </div>
        )}
      </div>
    </button>
  )
}
