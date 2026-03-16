/**
 * ZONE 2B — 岗位核心看板（工作项健康度矩阵）
 */
import { useState } from 'react'
import { Plus, X, ChevronRight, AlertTriangle, Ban, CheckCircle2 } from 'lucide-react'
import { useDailyContextStore } from '../../stores/useDailyContextStore'
import type { WorkItem } from '../../api/workstation'

const STATUS_META = {
  active:   { label: '进行中', color: 'text-blue-400',   dot: 'bg-blue-400',   bar: 'bg-blue-400' },
  at_risk:  { label: '有风险', color: 'text-orange-400', dot: 'bg-orange-400', bar: 'bg-orange-400' },
  blocked:  { label: '阻塞',   color: 'text-red-400',   dot: 'bg-red-400',   bar: 'bg-red-400' },
  done:     { label: '已完成', color: 'text-green-400',  dot: 'bg-green-400',  bar: 'bg-green-400' },
}

function WorkItemRow({ item }: { item: WorkItem }) {
  const { updateWorkItem, removeWorkItem } = useDailyContextStore()
  const meta = STATUS_META[item.status] ?? STATUS_META.active

  const cycleStatus = () => {
    const order: WorkItem['status'][] = ['active', 'at_risk', 'blocked', 'done']
    const next = order[(order.indexOf(item.status) + 1) % order.length]
    updateWorkItem(item.id, { status: next })
  }

  return (
    <div className="group flex items-center gap-3 py-2.5 border-b border-border/50 last:border-0">
      {/* 状态点 + 标题 */}
      <button onClick={cycleStatus} className="shrink-0" title="点击切换状态">
        <span className={`w-2 h-2 rounded-full block ${meta.dot}`} />
      </button>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className={`text-sm truncate ${item.status === 'done' ? 'line-through text-text-muted' : 'text-text'}`}>
            {item.title}
          </span>
          <span className={`text-[10px] shrink-0 ${meta.color}`}>{meta.label}</span>
        </div>
        {/* 进度条 */}
        {item.status !== 'done' && (
          <div className="mt-1 flex items-center gap-2">
            <div className="flex-1 h-1 bg-border rounded-full overflow-hidden">
              <div
                className={`h-full rounded-full transition-all ${meta.bar}`}
                style={{ width: `${item.progress_pct}%` }}
              />
            </div>
            <span className="text-[10px] text-text-muted w-7 text-right">{item.progress_pct}%</span>
          </div>
        )}
        {item.due_date && item.status !== 'done' && (
          <p className="text-[10px] text-text-muted mt-0.5">{item.milestone || `截止 ${item.due_date}`}</p>
        )}
      </div>
      {/* 进度调节 */}
      {item.status !== 'done' && (
        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
          <button
            onClick={() => updateWorkItem(item.id, { progress_pct: Math.max(0, item.progress_pct - 10) })}
            className="text-[10px] text-text-muted hover:text-text w-4 text-center"
          >-</button>
          <button
            onClick={() => updateWorkItem(item.id, { progress_pct: Math.min(100, item.progress_pct + 10) })}
            className="text-[10px] text-text-muted hover:text-text w-4 text-center"
          >+</button>
        </div>
      )}
      <button
        onClick={() => removeWorkItem(item.id)}
        className="opacity-0 group-hover:opacity-100 text-text-muted hover:text-red-400 transition-all shrink-0"
      >
        <X size={12} />
      </button>
    </div>
  )
}

export default function WorkItemsPanel() {
  const { context, addWorkItem } = useDailyContextStore()
  const [showInput, setShowInput] = useState(false)
  const [title, setTitle] = useState('')
  const [dueDate, setDueDate] = useState('')

  const items = context?.work_items ?? []
  const active = items.filter(i => i.status !== 'done')
  const atRisk = items.filter(i => i.status === 'at_risk' || i.status === 'blocked')

  const handleAdd = async () => {
    if (!title.trim()) return
    await addWorkItem({ title: title.trim(), due_date: dueDate })
    setTitle('')
    setDueDate('')
    setShowInput(false)
  }

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col gap-3 h-full">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-text">工作项看板</h3>
        <div className="flex items-center gap-2 text-[11px]">
          {atRisk.length > 0 && (
            <span className="flex items-center gap-1 text-orange-400">
              <AlertTriangle size={11} /> {atRisk.length} 需关注
            </span>
          )}
          <span className="text-text-muted">{active.length} 进行中</span>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {items.length === 0 && !showInput && (
          <div className="flex flex-col items-center justify-center py-6 text-text-muted">
            <span className="text-xs text-center">暂无工作项<br/>添加你正在负责的项目或任务</span>
          </div>
        )}
        {items.map(item => <WorkItemRow key={item.id} item={item} />)}
      </div>

      {showInput ? (
        <div className="flex flex-col gap-2 pt-2 border-t border-border">
          <input
            autoFocus
            value={title}
            onChange={e => setTitle(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') handleAdd(); if (e.key === 'Escape') setShowInput(false) }}
            placeholder="项目/任务名称…"
            className="w-full text-sm bg-bg border border-border rounded-lg px-3 py-2 focus:outline-none focus:border-accent placeholder:text-text-muted"
          />
          <div className="flex items-center gap-2">
            <input
              type="date"
              value={dueDate}
              onChange={e => setDueDate(e.target.value)}
              className="text-xs bg-bg border border-border rounded-lg px-2 py-1 focus:outline-none focus:border-accent text-text-secondary"
            />
            <button onClick={handleAdd} className="ml-auto text-xs px-3 py-1 bg-accent text-white rounded-lg hover:opacity-90">
              添加
            </button>
            <button onClick={() => setShowInput(false)} className="text-xs text-text-muted hover:text-text">取消</button>
          </div>
        </div>
      ) : (
        <button
          onClick={() => setShowInput(true)}
          className="flex items-center gap-1.5 text-xs text-text-muted hover:text-accent transition-colors pt-1"
        >
          <Plus size={13} />
          添加工作项
        </button>
      )}
    </div>
  )
}
