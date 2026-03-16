/**
 * ZONE 3A — 今日日程 + 跟进事项
 */
import { useState } from 'react'
import { Plus, X, Clock, Users, ArrowRight, ArrowLeft, CheckCircle2, Circle } from 'lucide-react'
import { useDailyContextStore } from '../../stores/useDailyContextStore'
import type { ScheduleItem, FollowUp } from '../../api/workstation'

// ── 日程 ──────────────────────────────────────────────────────────────────────

function ScheduleRow({ item }: { item: ScheduleItem }) {
  const { removeSchedule } = useDailyContextStore()
  const TYPE_ICON = { meeting: Clock, deadline: '⚠️', reminder: '🔔' }
  const isNow = (() => {
    const now = new Date()
    const nowStr = now.getHours().toString().padStart(2, '0') + ':' + now.getMinutes().toString().padStart(2, '0')
    return item.time <= nowStr && nowStr <= addMinutes(item.time, item.duration_min)
  })()

  return (
    <div className={`group flex items-start gap-3 py-2 border-b border-border/50 last:border-0 ${isNow ? 'bg-accent/5 -mx-3 px-3 rounded-lg' : ''}`}>
      <span className={`text-xs font-mono shrink-0 mt-0.5 ${isNow ? 'text-accent font-semibold' : 'text-text-muted'}`}>
        {item.time}
      </span>
      <div className="flex-1 min-w-0">
        <p className={`text-sm truncate ${isNow ? 'text-accent font-medium' : 'text-text'}`}>{item.title}</p>
        <p className="text-[11px] text-text-muted">{item.duration_min} 分钟</p>
      </div>
      {isNow && <span className="text-[10px] px-1.5 py-0.5 bg-accent/20 text-accent rounded-full shrink-0">进行中</span>}
      <button
        onClick={() => removeSchedule(item.id)}
        className="opacity-0 group-hover:opacity-100 text-text-muted hover:text-red-400 transition-all shrink-0 mt-0.5"
      >
        <X size={12} />
      </button>
    </div>
  )
}

function addMinutes(time: string, mins: number): string {
  const [h, m] = time.split(':').map(Number)
  const total = h * 60 + m + mins
  return `${String(Math.floor(total / 60) % 24).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

function AddScheduleForm({ onDone }: { onDone: () => void }) {
  const { addSchedule } = useDailyContextStore()
  const [time, setTime] = useState('')
  const [title, setTitle] = useState('')
  const [duration, setDuration] = useState('60')

  const handleAdd = async () => {
    if (!time || !title.trim()) return
    await addSchedule({ time, title: title.trim(), duration_min: Number(duration) || 60 })
    onDone()
  }

  return (
    <div className="flex flex-col gap-2 pt-2 border-t border-border">
      <div className="flex gap-2">
        <input type="time" value={time} onChange={e => setTime(e.target.value)}
          className="text-xs bg-bg border border-border rounded-lg px-2 py-1.5 focus:outline-none focus:border-accent text-text w-24" />
        <input value={title} onChange={e => setTitle(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') handleAdd(); if (e.key === 'Escape') onDone() }}
          placeholder="日程标题…" autoFocus
          className="flex-1 text-sm bg-bg border border-border rounded-lg px-3 py-1.5 focus:outline-none focus:border-accent placeholder:text-text-muted" />
      </div>
      <div className="flex items-center gap-2">
        <select value={duration} onChange={e => setDuration(e.target.value)}
          className="text-xs bg-bg border border-border rounded-lg px-2 py-1 focus:outline-none text-text-secondary">
          {['15','30','45','60','90','120'].map(d => (
            <option key={d} value={d}>{d} 分钟</option>
          ))}
        </select>
        <button onClick={handleAdd} className="ml-auto text-xs px-3 py-1 bg-accent text-white rounded-lg hover:opacity-90">添加</button>
        <button onClick={onDone} className="text-xs text-text-muted hover:text-text">取消</button>
      </div>
    </div>
  )
}

// ── 跟进事项 ──────────────────────────────────────────────────────────────────

function FollowUpRow({ item }: { item: FollowUp }) {
  const { toggleFollowUp, removeFollowUp } = useDailyContextStore()
  return (
    <div className={`group flex items-start gap-2.5 py-2 border-b border-border/50 last:border-0 ${item.done ? 'opacity-50' : ''}`}>
      <button onClick={() => toggleFollowUp(item.id, !item.done)} className="mt-0.5 shrink-0">
        {item.done
          ? <CheckCircle2 size={14} className="text-accent" />
          : <Circle size={14} className={item.direction === 'waiting_them' ? 'text-blue-400' : 'text-orange-400'} />
        }
      </button>
      <div className="flex-1 min-w-0">
        <p className={`text-sm ${item.done ? 'line-through text-text-muted' : 'text-text'}`}>{item.text}</p>
        <div className="flex items-center gap-2 mt-0.5">
          <span className={`text-[10px] flex items-center gap-1 ${item.direction === 'waiting_them' ? 'text-blue-400' : 'text-orange-400'}`}>
            {item.direction === 'waiting_them'
              ? <><ArrowRight size={10} />等待对方</>
              : <><ArrowLeft size={10} />等我处理</>
            }
          </span>
          {item.person && <span className="text-[10px] text-text-muted">· {item.person}</span>}
          {item.due_date && <span className="text-[10px] text-text-muted">· {item.due_date}</span>}
        </div>
      </div>
      <button
        onClick={() => removeFollowUp(item.id)}
        className="opacity-0 group-hover:opacity-100 text-text-muted hover:text-red-400 transition-all shrink-0 mt-0.5"
      >
        <X size={12} />
      </button>
    </div>
  )
}

function AddFollowUpForm({ onDone }: { onDone: () => void }) {
  const { addFollowUp } = useDailyContextStore()
  const [text, setText] = useState('')
  const [direction, setDirection] = useState<'waiting_them' | 'waiting_me'>('waiting_them')
  const [person, setPerson] = useState('')

  const handleAdd = async () => {
    if (!text.trim()) return
    await addFollowUp({ text: text.trim(), direction, person })
    onDone()
  }

  return (
    <div className="flex flex-col gap-2 pt-2 border-t border-border">
      <input value={text} onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') handleAdd(); if (e.key === 'Escape') onDone() }}
        placeholder="跟进事项描述…" autoFocus
        className="w-full text-sm bg-bg border border-border rounded-lg px-3 py-2 focus:outline-none focus:border-accent placeholder:text-text-muted" />
      <div className="flex items-center gap-2">
        <button onClick={() => setDirection('waiting_them')}
          className={`text-xs px-2 py-0.5 rounded-full border transition-colors ${direction === 'waiting_them' ? 'border-blue-400/50 bg-blue-400/10 text-blue-400' : 'border-border text-text-muted'}`}>
          等待对方
        </button>
        <button onClick={() => setDirection('waiting_me')}
          className={`text-xs px-2 py-0.5 rounded-full border transition-colors ${direction === 'waiting_me' ? 'border-orange-400/50 bg-orange-400/10 text-orange-400' : 'border-border text-text-muted'}`}>
          等我处理
        </button>
        <input value={person} onChange={e => setPerson(e.target.value)} placeholder="相关人员（选填）"
          className="flex-1 text-xs bg-bg border border-border rounded-lg px-2 py-1 focus:outline-none focus:border-accent placeholder:text-text-muted" />
        <button onClick={handleAdd} className="text-xs px-3 py-1 bg-accent text-white rounded-lg hover:opacity-90">添加</button>
        <button onClick={onDone} className="text-xs text-text-muted hover:text-text">取消</button>
      </div>
    </div>
  )
}

// ── 主组件 ────────────────────────────────────────────────────────────────────

export default function ScheduleAndFollowups() {
  const { context } = useDailyContextStore()
  const [tab, setTab] = useState<'schedule' | 'followups'>('schedule')
  const [showAdd, setShowAdd] = useState(false)

  const schedule = context?.schedule ?? []
  const followups = context?.followups ?? []
  const pendingFollowups = followups.filter(f => !f.done)
  const waitingMe = pendingFollowups.filter(f => f.direction === 'waiting_me').length

  return (
    <div className="bg-surface border border-border rounded-xl p-4 flex flex-col gap-3 h-full">
      {/* Tabs */}
      <div className="flex items-center gap-1">
        <button
          onClick={() => { setTab('schedule'); setShowAdd(false) }}
          className={`text-xs px-3 py-1 rounded-lg transition-colors ${tab === 'schedule' ? 'bg-accent/10 text-accent font-medium' : 'text-text-muted hover:text-text'}`}
        >
          今日日程 {schedule.length > 0 && <span className="ml-1 text-[10px]">({schedule.filter(s => !s.done).length})</span>}
        </button>
        <button
          onClick={() => { setTab('followups'); setShowAdd(false) }}
          className={`text-xs px-3 py-1 rounded-lg transition-colors relative ${tab === 'followups' ? 'bg-accent/10 text-accent font-medium' : 'text-text-muted hover:text-text'}`}
        >
          跟进事项
          {waitingMe > 0 && (
            <span className="ml-1 text-[10px] text-orange-400">({waitingMe} 等我)</span>
          )}
        </button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto">
        {tab === 'schedule' && (
          <>
            {schedule.length === 0 && !showAdd && (
              <div className="flex flex-col items-center justify-center py-6 text-text-muted">
                <span className="text-xs text-center">今日暂无日程<br/>添加会议或截止时间</span>
              </div>
            )}
            {schedule.map(s => <ScheduleRow key={s.id} item={s} />)}
          </>
        )}
        {tab === 'followups' && (
          <>
            {followups.length === 0 && !showAdd && (
              <div className="flex flex-col items-center justify-center py-6 text-text-muted">
                <span className="text-xs text-center">暂无跟进事项<br/>记录需要跟进的等待事项</span>
              </div>
            )}
            {followups.map(f => <FollowUpRow key={f.id} item={f} />)}
          </>
        )}
      </div>

      {/* Add form / button */}
      {showAdd ? (
        tab === 'schedule'
          ? <AddScheduleForm onDone={() => setShowAdd(false)} />
          : <AddFollowUpForm onDone={() => setShowAdd(false)} />
      ) : (
        <button
          onClick={() => setShowAdd(true)}
          className="flex items-center gap-1.5 text-xs text-text-muted hover:text-accent transition-colors pt-1"
        >
          <Plus size={13} />
          {tab === 'schedule' ? '添加日程' : '添加跟进'}
        </button>
      )}
    </div>
  )
}
