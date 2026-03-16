import { motion } from 'framer-motion'
import { MessageSquare, ArrowRight } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import type { RecentChat } from '../../types/workstation'

function timeAgo(dateStr: string): string {
  const now = Date.now()
  const then = new Date(dateStr).getTime()
  const diff = now - then
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes}分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}小时前`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days}天前`
  return new Date(dateStr).toLocaleDateString('zh-CN')
}

interface Props {
  chats: RecentChat[]
}

export default function RecentChats({ chats }: Props) {
  const navigate = useNavigate()

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: 0.2 }}
      className="bg-surface border border-border rounded-xl p-5"
    >
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <MessageSquare size={16} className="text-accent" />
          <h3 className="text-sm font-semibold text-text">最近对话</h3>
        </div>
        <button
          onClick={() => navigate('/chat')}
          className="text-[11px] text-text-muted hover:text-accent flex items-center gap-0.5 transition-colors"
        >
          查看全部 <ArrowRight size={12} />
        </button>
      </div>

      {chats.length === 0 ? (
        <p className="text-xs text-text-muted py-4 text-center">
          暂无对话记录，开始和AI助手聊天吧
        </p>
      ) : (
        <div className="space-y-1">
          {chats.map((chat) => (
            <button
              key={chat.session_id}
              onClick={() => navigate(`/chat?session=${chat.session_id}`)}
              className="w-full text-left px-3 py-2.5 rounded-lg hover:bg-surface-hover transition-colors group"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-xs text-text-secondary group-hover:text-text truncate flex-1">
                  {chat.title}
                </p>
                <span className="text-[10px] text-text-muted whitespace-nowrap mt-0.5">
                  {timeAgo(chat.last_message_at)}
                </span>
              </div>
              <span className="text-[10px] text-text-muted mt-0.5 block">
                {chat.message_count} 条消息
              </span>
            </button>
          ))}
        </div>
      )}
    </motion.div>
  )
}
