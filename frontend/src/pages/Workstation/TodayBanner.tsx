/**
 * ZONE 1 — 今日驾驶台
 * 显示日期、今日工作强度信号、最近一条日程倒计时
 */
import { useMemo } from 'react'
import { Calendar, Clock, AlertCircle } from 'lucide-react'
import type { ScheduleItem } from '../../api/workstation'

interface Props {
  schedule: ScheduleItem[]
  pendingCount: number   // 待处理总数（priorities未完成）
  positionName: string
}

function todayLabel() {
  return new Date().toLocaleDateString('zh-CN', {
    year: 'numeric', month: 'long', day: 'numeric', weekday: 'long',
  })
}

function nextScheduleItem(schedule: ScheduleItem[]): ScheduleItem | null {
  const now = new Date()
  const nowStr = now.getHours().toString().padStart(2, '0') + ':' + now.getMinutes().toString().padStart(2, '0')
  return schedule.find(s => !s.done && s.time >= nowStr) ?? null
}

function countdown(timeStr: string): string {
  const [h, m] = timeStr.split(':').map(Number)
  const now = new Date()
  const target = new Date(now)
  target.setHours(h, m, 0, 0)
  const diff = Math.round((target.getTime() - now.getTime()) / 60000)
  if (diff <= 0) return '即将开始'
  if (diff < 60) return `${diff} 分钟后`
  return `${Math.floor(diff / 60)} 小时 ${diff % 60} 分钟后`
}

export default function TodayBanner({ schedule, pendingCount, positionName }: Props) {
  const next = useMemo(() => nextScheduleItem(schedule), [schedule])
  const meetingCount = schedule.filter(s => !s.done).length
  const todayDeadlines = schedule.filter(s => s.type === 'deadline' && !s.done).length

  return (
    <div className="bg-surface border border-border rounded-xl px-5 py-4 flex flex-wrap items-center gap-x-6 gap-y-2">
      {/* 日期 */}
      <div className="flex items-center gap-2 text-text-secondary text-sm">
        <Calendar size={14} className="text-accent shrink-0" />
        <span>{todayLabel()}</span>
      </div>

      {/* 强度信号 */}
      <div className="flex items-center gap-3 text-xs">
        {meetingCount > 0 && (
          <span className="flex items-center gap-1 px-2 py-1 rounded-full bg-blue-500/10 text-blue-400">
            <Clock size={11} />
            今日 {meetingCount} 个日程
          </span>
        )}
        {todayDeadlines > 0 && (
          <span className="flex items-center gap-1 px-2 py-1 rounded-full bg-orange-500/10 text-orange-400">
            <AlertCircle size={11} />
            {todayDeadlines} 个截止
          </span>
        )}
        {pendingCount > 0 && (
          <span className="flex items-center gap-1 px-2 py-1 rounded-full bg-accent/10 text-accent">
            {pendingCount} 项待完成
          </span>
        )}
      </div>

      {/* 下一条日程倒计时 */}
      {next && (
        <div className="ml-auto flex items-center gap-2 text-xs text-text-muted">
          <span className="text-text-secondary font-medium">{next.title}</span>
          <span className="px-2 py-0.5 rounded-full bg-surface-hover text-text-muted">
            {next.time} · {countdown(next.time)}
          </span>
        </div>
      )}

      {!next && meetingCount === 0 && (
        <div className="ml-auto text-xs text-text-muted">
          今日暂无日程，专注深度工作
        </div>
      )}
    </div>
  )
}
