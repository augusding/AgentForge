import AgentCard from './AgentCard'
import type { Squad } from '../../types/agent'

interface Props {
  squad: Squad
}

export default function SquadGroup({ squad }: Props) {
  return (
    <section className="bg-surface border border-border rounded-lg p-5">
      {/* Squad header */}
      <div className="mb-4">
        <h2 className="text-base font-semibold text-text">{squad.name}</h2>
        {squad.description && (
          <p className="text-xs text-text-muted mt-0.5">{squad.description}</p>
        )}
      </div>

      {/* Agent grid */}
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
        {squad.members.map(agent => (
          <AgentCard key={agent.id} agent={agent} />
        ))}
      </div>
    </section>
  )
}
