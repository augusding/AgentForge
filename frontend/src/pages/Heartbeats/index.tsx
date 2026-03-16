import { useEffect, useState } from 'react'
import { Play, Clock, Trash2, Loader2 } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import LoadingSpinner from '../../components/LoadingSpinner'
import EmptyState from '../../components/EmptyState'
import AgentAvatar from '../../components/AgentAvatar'
import ConfirmDialog from '../../components/ConfirmDialog'
import { useConfigStore } from '../../stores/useConfigStore'
import { deleteHeartbeat, runHeartbeat, toggleHeartbeat } from '../../api/heartbeats'
import type { Heartbeat } from '../../types/config'
import dayjs from 'dayjs'
import toast from 'react-hot-toast'

export default function Heartbeats() {
  const { heartbeats, loading, loadHeartbeats } = useConfigStore()
  const [deleteTarget, setDeleteTarget] = useState<Heartbeat | null>(null)
  const [runningId, setRunningId] = useState<string | null>(null)
  const [togglingId, setTogglingId] = useState<string | null>(null)

  useEffect(() => {
    if (heartbeats.length === 0) loadHeartbeats()
  }, [heartbeats.length, loadHeartbeats])

  const handleRunNow = async (hb: Heartbeat) => {
    setRunningId(hb.id)
    try {
      await runHeartbeat(hb.id)
      toast.success(`已触发「${hb.name}」执行`)
    } catch {
      toast.error('触发执行失败')
    } finally {
      setRunningId(null)
    }
  }

  const handleToggle = async (hb: Heartbeat) => {
    setTogglingId(hb.id)
    try {
      await toggleHeartbeat(hb.id, !hb.enabled)
      toast.success(`${hb.name} 已${hb.enabled ? '禁用' : '启用'}`)
      loadHeartbeats()
    } catch {
      toast.error('操作失败')
    } finally {
      setTogglingId(null)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    try {
      await deleteHeartbeat(deleteTarget.id)
      toast.success(`已删除「${deleteTarget.name}」`)
      loadHeartbeats()
    } catch {
      toast.error('删除失败')
    }
    setDeleteTarget(null)
  }

  if (loading) {
    return (
      <div>
        <PageHeader title="定时任务" description="管理 Cron 定时调度任务" />
        <LoadingSpinner fullPage />
      </div>
    )
  }

  return (
    <div>
      <PageHeader title="定时任务" description="管理 Cron 定时调度任务" />

      {heartbeats.length === 0 ? (
        <EmptyState title="暂无定时任务" />
      ) : (
        <div className="bg-surface border border-border rounded-lg overflow-hidden">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border bg-bg">
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">任务名称</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">Cron</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">执行 Agent</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">任务模板</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">状态</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">上次执行</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-text-muted">下次执行</th>
                <th className="text-right px-4 py-3 text-xs font-medium text-text-muted">操作</th>
              </tr>
            </thead>
            <tbody>
              {heartbeats.map(hb => (
                <tr key={hb.id} className="border-b border-border last:border-0 hover:bg-bg/50">
                  <td className="px-4 py-3 font-medium text-text">{hb.name}</td>
                  <td className="px-4 py-3">
                    <code className="text-xs bg-bg px-1.5 py-0.5 rounded text-text-secondary">{hb.cron}</code>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      <AgentAvatar agentId={hb.agent_id} name={hb.agent_name} size="sm" />
                      <span className="text-text-secondary">{hb.agent_name}</span>
                    </div>
                  </td>
                  <td className="px-4 py-3 text-text-muted max-w-[200px] truncate">{hb.task_template}</td>
                  <td className="px-4 py-3">
                    <div
                      onClick={() => !togglingId && handleToggle(hb)}
                      className="inline-flex items-center gap-1.5 cursor-pointer"
                      title={`点击${hb.enabled ? '禁用' : '启用'}`}
                    >
                      <div className={`w-8 h-4 rounded-full relative transition-colors ${hb.enabled ? 'bg-success' : 'bg-border'} ${togglingId === hb.id ? 'opacity-50' : ''}`}>
                        <div className={`absolute top-0.5 w-3 h-3 rounded-full bg-white shadow transition-transform ${hb.enabled ? 'left-4' : 'left-0.5'}`} />
                      </div>
                      <span className={`text-xs font-medium ${hb.enabled ? 'text-success' : 'text-text-muted'}`}>
                        {hb.enabled ? '启用' : '禁用'}
                      </span>
                    </div>
                  </td>
                  <td className="px-4 py-3 text-text-muted">
                    {hb.last_run ? (
                      <span className="flex items-center gap-1">
                        <Clock size={12} />
                        {dayjs(hb.last_run).format('MM-DD HH:mm')}
                      </span>
                    ) : '—'}
                  </td>
                  <td className="px-4 py-3 text-text-muted">
                    {hb.next_run ? dayjs(hb.next_run).format('MM-DD HH:mm') : '—'}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1">
                      <button
                        onClick={() => handleRunNow(hb)}
                        disabled={runningId === hb.id}
                        className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-accent bg-accent/10 rounded hover:bg-accent/20 transition-colors disabled:opacity-50"
                      >
                        {runningId === hb.id ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />}
                        立即执行
                      </button>
                      <button
                        onClick={() => setDeleteTarget(hb)}
                        className="p-1.5 text-text-muted hover:text-danger rounded transition-colors"
                        title="删除"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        title="确认删除"
        message={`确定要删除定时任务「${deleteTarget?.name}」吗？此操作不可撤销。`}
        confirmLabel="删除"
        destructive
        onConfirm={handleDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  )
}
