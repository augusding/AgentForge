/**
 * ZONE 2A — 今日工作重心
 * 增删改、优先级标色、快速勾选完成
 */
import { useState } from 'react'
import { Plus, X, CheckCircle2, Circle, ChevronDown } from 'lucide-react'
import { useDailyContextStore } from '../../stores/useDailyContextStore'
import type { Priority } from '../../api/workstation'

const PRIORITY_META = {
  high: { label: '高', color: 'text-red-400', bg: 'bg-red-400/10 border-red-400/30' },
  mid:  { label: '中', color: 'text-yellow-400', bg: 'bg-yellow-400/10 border-yellow-400/30' },
  low:  { label: '低', color: 'text-text-muted', bg: 'bg-border/40 border-border' },
}

function PriorityItem({ item }: { item: Priority }) {
  const { togglePriority, removePriority } = useDailyContextStore()
  const meta = PRIORITY_META[item.priority] ?? PRIORITY_META.mid

  return (
    <div className={`group flex items-start gap-2.5 px-3 py-2 rounded-lg border transition-colors ${
      item.done ? 'border-border/50 opacity-50' : meta.bg
    }`}>
      <button
        onClick={() => togglePriority(item.id, !item.done)}
        className="mt-0.5 shrink-0 transition-colors"
      >
        {item.done
          ? <CheckCircle2 size={15} className="text-accent" />
          : <Circle size={15} className={meta.color} />
        }
      </button>
      <span className={`flex-1 text-sm leading-relaxed ${item.done ? 'line-through text-text-muted' : 'text-text'}`}>
        {item.text}
      </span>
      <div className="flex items-center gap-1.5 shrink-0">
        <span className={`text-[10px] font-medium ${meta.color}`}>{meta.label}</span>
        <button
          onClick={() => removePriority(item.id)}
          className="opacity-0 group-hover:opacity-100 text-text-muted hover:text-red-400 transition-all"
        >
          <X size={12} />
        </button>
      </div>
    </div>
  )
}

export default function TodayPriorities() {
  const { context, addPriority } = useDailyContextStore()
  const [inputText, setInputText] = useState('')
  const [inputPriority, setInputPriority] = useState<'high' | 'mid' | 'low'>('mid')
  const [showInput, setShowInput] = useState(false)

  const priorities = context?.priorities ?? []
  const done = priorities.filter(p => p.done).length

  const handleAdd = async () => {
    const text = inputText.trim()
    if (!text) return
    await addPriority(text, inputPriority)
    setInputText('')
    setShowInput(false)
  }

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col gap-3 h-full">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-text">今日工作重心</h3>
        {priorities.length > 0 && (
          <span className="text-[11px] text-text-muted">{done}/{priorities.length} 完成</span>
        )}
      </div>

      {/* 列表 */}
      <div className="flex flex-col gap-1.5 flex-1">
        {priorities.length === 0 && !showInput && (
          <div className="flex flex-col items-center justify-center py-6 gap-2 text-text-muted">
            <span className="text-xs text-center">今日重心还是空的<br/>添加 3 件最重要的事</span>
          </div>
        )}
        {priorities.map(p => <PriorityItem key={p.id} item={p} />)}
      </div>

      {/* 快速输入 */}
      {showInput ? (
        <div className="flex flex-col gap-2 pt-1 border-t border-border">
          <input
            autoFocus
            value={inputText}
            onChange={e => setInputText(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') handleAdd(); if (e.key === 'Escape') setShowInput(false) }}
            placeholder="输入今日重要事项…"
            className="w-full text-sm bg-bg border border-border rounded-lg px-3 py-2 focus:outline-none focus:border-accent placeholder:text-text-muted"
          />
          <div className="flex items-center gap-2">
            <span className="text-xs text-text-muted">优先级：</span>
            {(['high', 'mid', 'low'] as const).map(p => (
              <button
                key={p}
                onClick={() => setInputPriority(p)}
                className={`text-xs px-2 py-0.5 rounded-full border transition-colors ${
                  inputPriority === p
                    ? PRIORITY_META[p].bg + ' ' + PRIORITY_META[p].color
                    : 'border-border text-text-muted hover:border-accent/40'
                }`}
              >
                {PRIORITY_META[p].label}
              </button>
            ))}
            <button onClick={handleAdd} className="ml-auto text-xs px-3 py-1 bg-accent text-white rounded-lg hover:opacity-90">
              添加
            </button>
            <button onClick={() => setShowInput(false)} className="text-xs text-text-muted hover:text-text">
              取消
            </button>
          </div>
        </div>
      ) : (
        <button
          onClick={() => setShowInput(true)}
          className="flex items-center gap-1.5 text-xs text-text-muted hover:text-accent transition-colors pt-1"
        >
          <Plus size={13} />
          添加重心事项
        </button>
      )}
    </div>
  )
}
