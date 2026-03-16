import { useEffect } from 'react'
import { useLearningStore } from '../../stores/useLearningStore'
import { useAgentStore } from '../../stores/useAgentStore'
import PageHeader from '../../components/PageHeader'
import OverviewCards from './OverviewCards'
import SkillRadar from './SkillRadar'
import QualityTrend from './QualityTrend'
import PlaybookRanking from './PlaybookRanking'
import SoulSuggestions from './SoulSuggestions'
import SkillSuggestions from './SkillSuggestions'
import { GraduationCap } from 'lucide-react'

export default function Learning() {
  const { overview, agentGrowth, selectedAgentId, loading, loadOverview, setSelectedAgent } = useLearningStore()
  const { agents, load: loadAgents } = useAgentStore()

  useEffect(() => {
    loadOverview()
    if (!agents.length) loadAgents()
  }, [])

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <PageHeader
        title="Learning & Growth"
        description="Agent 技能成长、经验积累、Soul 演化追踪"
      />

      {/* Overview Cards */}
      <OverviewCards overview={overview} loading={loading} />

      {/* Agent Selector */}
      <div className="mt-6 mb-4">
        <label className="text-sm font-medium text-text-secondary mr-3">
          Agent:
        </label>
        <select
          value={selectedAgentId || ''}
          onChange={(e) => setSelectedAgent(e.target.value || null)}
          className="px-3 py-1.5 text-sm bg-surface border border-border rounded-md text-text"
        >
          <option value="">-- Select Agent --</option>
          {agents.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} ({a.id})
            </option>
          ))}
        </select>
      </div>

      {/* Agent Growth Details */}
      {selectedAgentId && agentGrowth && (
        <div className="space-y-6">
          {/* Skills + Quality Row */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <SkillRadar skills={agentGrowth.skills} />
            <QualityTrend history={agentGrowth.quality_history} />
          </div>

          {/* Playbook + Suggestions Row */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <PlaybookRanking rules={agentGrowth.playbook_rules} />
            <SoulSuggestions
              suggestions={agentGrowth.soul_suggestions}
              agentId={selectedAgentId}
            />
          </div>
        </div>
      )}

      {/* No agent selected */}
      {!selectedAgentId && (
        <div className="mt-8">
          <SkillSuggestions />
        </div>
      )}

      {/* Empty state */}
      {selectedAgentId && !agentGrowth && !loading && (
        <div className="text-center py-16 text-text-muted">
          <GraduationCap size={48} className="mx-auto mb-3 opacity-30" />
          <p className="text-sm">No learning data yet for this agent</p>
        </div>
      )}
    </div>
  )
}
