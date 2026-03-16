import { useEffect, useState } from 'react'
import PageHeader from '../../components/PageHeader'
import SkillSuggestions from '../Learning/SkillSuggestions'
import { fetchLearningOverview } from '../../api/learning'
import type { LearningOverview } from '../../types/learning'
import { Target, BarChart3, Users, Lightbulb, GraduationCap, AlertCircle } from 'lucide-react'
import { Link } from 'react-router-dom'

export default function Skills() {
  const [overview, setOverview] = useState<LearningOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    fetchLearningOverview()
      .then(setOverview)
      .catch(() => setError(true))
      .finally(() => setLoading(false))
  }, [])

  const st = overview?.skill_tracking
  const ss = overview?.skill_suggestions

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <PageHeader
        title="技能管理"
        description="Agent 技能追踪、已发现技能模式管理"
      />

      {/* Error state */}
      {error && !overview && (
        <div className="flex items-center gap-2 p-3 mb-6 bg-danger/10 border border-danger/20 rounded-md text-xs text-danger">
          <AlertCircle size={14} />
          <span>加载技能数据失败，请刷新重试</span>
        </div>
      )}

      {/* Overview Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
        {loading ? (
          [...Array(4)].map((_, i) => (
            <div key={i} className="bg-surface border border-border rounded-lg p-4 animate-pulse">
              <div className="h-4 bg-border rounded w-20 mb-2" />
              <div className="h-8 bg-border rounded w-16" />
            </div>
          ))
        ) : (
          <>
            <StatCard
              icon={<BarChart3 size={18} className="text-accent" />}
              label="技能记录"
              value={st?.total_records ?? 0}
              sub="累计执行追踪"
            />
            <StatCard
              icon={<Target size={18} className="text-primary" />}
              label="技能种类"
              value={st?.skills ?? 0}
              sub="已识别技能类型"
            />
            <StatCard
              icon={<Users size={18} className="text-success" />}
              label="追踪 Agent"
              value={st?.agents ?? 0}
              sub="拥有技能数据"
            />
            <StatCard
              icon={<Lightbulb size={18} className="text-info" />}
              label="待处理发现"
              value={ss?.pending ?? 0}
              sub={`${ss?.accepted ?? 0} 已采纳，${ss?.ignored ?? 0} 已忽略`}
            />
          </>
        )}
      </div>

      {/* Skill Suggestions — main management panel */}
      <div className="mb-6">
        <SkillSuggestions />
      </div>

      {/* Link to per-agent view */}
      <div className="bg-surface border border-border rounded-lg p-5 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <GraduationCap size={20} className="text-accent" />
          <div>
            <h3 className="text-sm font-medium text-text">单 Agent 技能详情</h3>
            <p className="text-xs text-text-muted mt-0.5">
              查看各 Agent 的技能雷达、质量趋势和 Playbook 规则
            </p>
          </div>
        </div>
        <Link
          to="/learning"
          className="px-3 py-1.5 text-xs font-medium bg-accent/10 text-accent rounded-md hover:bg-accent/20 transition-colors"
        >
          前往成长页 &rarr;
        </Link>
      </div>
    </div>
  )
}

function StatCard({
  icon,
  label,
  value,
  sub,
}: {
  icon: React.ReactNode
  label: string
  value: number
  sub: string
}) {
  return (
    <div className="bg-surface border border-border rounded-lg p-4">
      <div className="flex items-center gap-2 mb-2">
        {icon}
        <span className="text-xs text-text-muted">{label}</span>
      </div>
      <div className="text-2xl font-bold text-text">{value.toLocaleString()}</div>
      <div className="text-xs text-text-muted mt-1">{sub}</div>
    </div>
  )
}
