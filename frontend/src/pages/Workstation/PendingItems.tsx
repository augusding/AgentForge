import { motion } from 'framer-motion'
import { Clock, CheckCircle2, ArrowRight } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import type { PendingItem } from '../../types/workstation'

function timeAgo(dateStr?: string): string {
  if (!dateStr) return ''
  const now = Date.now()
  const then = new Date(dateStr).getTime()
  const diff = now - then
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes}分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}小时前`
  const days = Math.floor(hours / 24)
  return `${days}天前`
}

interface Props {
  items: PendingItem[]
  onResolve?: (itemId: string) => void
}

export default function PendingItems({ items, onResolve }: Props) {
  const navigate = useNavigate()

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: 0.25 }}
      className="bg-surface border border-border rounded-xl p-5"
    >
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Clock size={16} className="text-warning" />
          <h3 className="text-sm font-semibold text-text">待处理事项</h3>
          {items.length > 0 && (
            <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-warning/15 text-warning font-medium">
              {items.length}
            </span>
          )}
        </div>
        {items.length > 0 && (
          <button
            onClick={() => navigate('/approvals')}
            className="text-[11px] text-text-muted hover:text-accent flex items-center gap-0.5 transition-colors"
          >
            查看全部 <ArrowRight size={12} />
          </button>
        )}
      </div>

      {items.length === 0 ? (
        <div className="flex flex-col items-center py-4 gap-1.5">
          <CheckCircle2 size={20} className="text-success/40" />
          <p className="text-xs text-text-muted">暂无待处理事项</p>
        </div>
      ) : (
        <div className="space-y-1">
          {items.map((item) => (
            <div
              key={item.id}
              className="flex items-center justify-between px-3 py-2.5 rounded-lg hover:bg-surface-hover transition-colors cursor-pointer"
              onClick={() => {
                if (onResolve) onResolve(item.id)
                else if (item.mission_id) navigate(`/workflows/run/${item.mission_id}`)
                else navigate('/approvals')
              }}
            >
              <div className="flex-1 min-w-0">
                <p className="text-xs text-text-secondary truncate">
                  {item.title || item.description || '审批请求'}
                </p>
                {item.created_at && (
                  <span className="text-[10px] text-text-muted">
                    {timeAgo(item.created_at)}
                  </span>
                )}
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-warning/10 text-warning whitespace-nowrap ml-2">
                待处理
              </span>
            </div>
          ))}
        </div>
      )}
    </motion.div>
  )
}
