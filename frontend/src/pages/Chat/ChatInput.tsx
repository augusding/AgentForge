import { useState, useRef, useCallback, useEffect } from 'react'
import { Paperclip, SendHorizontal, Mic, MicOff, Globe, Zap } from 'lucide-react'
import SmartToolBar from './SmartToolBar'
import ToolInputPanel from './ToolInputPanel'
import AttachmentChip from './AttachmentChip'
import WorkflowGeneratorModal from './WorkflowGeneratorModal'
import toast from 'react-hot-toast'
import { uploadFile } from '../../api/chat'
import type { FileAttachment } from '../../types/chat'

const MAX_FILES = 5
const MAX_FILE_SIZE = 10 * 1024 * 1024 // 10MB
const ACCEPT = 'image/*,.pdf,.docx,.xlsx,.xls,.md,.txt,.text,.csv,.json,.yaml,.yml,.mp3,.wav,.m4a,.ogg,.webm'

interface Props {
  /** @deprecated agents prop is no longer used in V7 workstation mode */
  agents?: unknown[]
  onSend: (content: string, targetAgent?: string, attachments?: FileAttachment[], webSearch?: boolean) => void
  disabled?: boolean
  /** Placeholder text override (position-aware) */
  placeholder?: string
  /** Pre-fill the textarea (from workstation AI quick actions) */
  prefillPrompt?: string | null
  onPrefillConsumed?: () => void
}

export default function ChatInput({ onSend, disabled, placeholder, prefillPrompt, onPrefillConsumed }: Props) {
  const [text, setText] = useState('')
  const [attachments, setAttachments] = useState<FileAttachment[]>([])
  const [isListening, setIsListening] = useState(false)
  const [activeSmartTool, setActiveSmartTool] = useState<string | null>(null)
  const [webSearch, setWebSearch] = useState(false)
  const [showWfGenerator, setShowWfGenerator] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const recognitionRef = useRef<any>(null)

  // ── Web Speech API ──
  const SpeechRecognition = typeof window !== 'undefined'
    ? (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
    : null

  const toggleVoice = useCallback(() => {
    if (!SpeechRecognition) {
      toast.error('当前浏览器不支持语音输入')
      return
    }

    if (isListening) {
      recognitionRef.current?.stop()
      setIsListening(false)
      return
    }

    const recognition = new SpeechRecognition()
    recognition.lang = 'zh-CN'
    recognition.interimResults = true
    recognition.continuous = true
    recognition.maxAlternatives = 1
    recognitionRef.current = recognition

    let finalTranscript = ''

    recognition.onresult = (event: any) => {
      let interim = ''
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const transcript = event.results[i][0].transcript
        if (event.results[i].isFinal) {
          finalTranscript += transcript
        } else {
          interim = transcript
        }
      }
      setText(prev => {
        const base = prev.replace(/\u200B.*$/, '')
        return finalTranscript ? base + finalTranscript : base + (interim ? '\u200B' + interim : '')
      })
    }

    recognition.onerror = (event: any) => {
      if (event.error !== 'aborted') {
        toast.error(`语音识别错误: ${event.error === 'not-allowed' ? '请允许麦克风权限' : event.error}`)
      }
      setIsListening(false)
    }

    recognition.onend = () => {
      setIsListening(false)
      setText(prev => prev.replace(/\u200B/g, ''))
    }

    recognition.start()
    setIsListening(true)
  }, [isListening, SpeechRecognition])

  useEffect(() => {
    return () => { recognitionRef.current?.stop() }
  }, [])

  // Prefill from workstation AI quick actions
  useEffect(() => {
    if (!prefillPrompt) return
    setText(prefillPrompt)
    textareaRef.current?.focus()
    onPrefillConsumed?.()
  }, [prefillPrompt])

  const readyAttachments = attachments.filter(a => !a.uploading && !a.error)
  const canSend = (text.trim() || readyAttachments.length > 0) && !disabled

  const handleSend = useCallback((content?: string, extraAttachments?: FileAttachment[]) => {
    const finalContent = content ?? text.trim()
    const finalAttachments = extraAttachments ?? (readyAttachments.length > 0 ? readyAttachments : undefined)
    if (!finalContent && !finalAttachments) return
    onSend(finalContent, undefined, finalAttachments, webSearch)
    if (!content) {
      setText('')
      setAttachments([])
      textareaRef.current?.focus()
    }
  }, [text, readyAttachments, onSend, webSearch])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (canSend) handleSend()
    }
  }

  // Smart tool buttons: toggle structured panel
  const handleSmartToolSelect = (toolId: string) => {
    setActiveSmartTool(prev => (prev === toolId ? null : toolId))
  }

  const handleInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setText(e.target.value)
    const el = e.target
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 120) + 'px'
  }

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (!files || files.length === 0) return

    const remaining = MAX_FILES - attachments.length
    const toUpload = Array.from(files).slice(0, remaining)

    for (const file of toUpload) {
      if (file.size > MAX_FILE_SIZE) {
        toast.error(`文件 "${file.name}" 超过 ${MAX_FILE_SIZE / (1024 * 1024)}MB 限制`)
        continue
      }

      const tempId = `uploading-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`
      const placeholder: FileAttachment = {
        file_id: tempId,
        filename: file.name,
        file_type: file.type.startsWith('image/') ? 'image' : file.type.startsWith('audio/') ? 'audio' : 'document',
        mime_type: file.type || 'application/octet-stream',
        size_bytes: file.size,
        parsed_text_preview: '',
        uploading: true,
      }

      setAttachments(prev => [...prev, placeholder])

      try {
        const result = await uploadFile(file)
        setAttachments(prev =>
          prev.map(a => a.file_id === tempId ? { ...result, uploading: false } : a)
        )
      } catch (err) {
        const message = err instanceof Error ? err.message : '上传失败'
        setAttachments(prev =>
          prev.map(a => a.file_id === tempId ? { ...a, uploading: false, error: message } : a)
        )
      }
    }

    e.target.value = ''
  }

  const removeAttachment = (fileId: string) => {
    setAttachments(prev => prev.filter(a => a.file_id !== fileId))
  }

  return (
    <div className="border-t border-border bg-surface py-3">
      {/* Smart tools: structured panel */}
      <SmartToolBar activeTool={activeSmartTool} onSelect={handleSmartToolSelect} />

      {/* Tool input panel (slides in above input when a smart tool is active) */}
      <ToolInputPanel
        toolId={activeSmartTool}
        onClose={() => setActiveSmartTool(null)}
        onSend={(content, attachments) => handleSend(content, attachments)}
      />

      {/* Attachment chips */}
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-2 px-4">
          {attachments.map(att => (
            <AttachmentChip
              key={att.file_id}
              attachment={att}
              onRemove={() => removeAttachment(att.file_id)}
            />
          ))}
        </div>
      )}

      <div className="flex items-end gap-2 relative px-4">
        {/* Text input */}
        <textarea
          ref={textareaRef}
          value={text}
          onChange={handleInput}
          onKeyDown={handleKeyDown}
          placeholder={placeholder || '和AI助手对话... (Shift+Enter 换行)'}
          rows={1}
          className="flex-1 min-h-[40px] max-h-[120px] px-3 py-2.5 text-sm border border-border rounded-sm
                     bg-surface resize-none focus:outline-none focus:border-primary transition-colors
                     placeholder:text-text-muted"
        />

        {/* Hidden file input */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={ACCEPT}
          onChange={handleFileSelect}
          className="hidden"
        />

        {/* Workflow generator */}
        <button
          onClick={() => setShowWfGenerator(true)}
          className="flex items-center gap-1.5 px-2.5 h-10 rounded-sm transition-colors shrink-0 text-xs font-medium text-text-muted hover:text-accent hover:bg-accent/10 border border-transparent"
          title="AI 生成工作流"
        >
          <Zap size={14} />
          <span>工作流</span>
        </button>

        {/* Web search toggle */}
        <button
          onClick={() => setWebSearch(v => !v)}
          className={`flex items-center gap-1.5 px-2.5 h-10 rounded-sm transition-colors shrink-0 text-xs font-medium ${
            webSearch
              ? 'text-accent bg-accent/15 border border-accent/40'
              : 'text-text-muted hover:text-text hover:bg-surface-hover border border-transparent'
          }`}
          title={webSearch ? '网络搜索已开启（点击关闭）' : '开启网络搜索'}
        >
          <Globe size={14} />
          <span>{webSearch ? '联网' : '联网'}</span>
        </button>

        {/* Attach button */}
        <button
          onClick={() => fileInputRef.current?.click()}
          disabled={attachments.length >= MAX_FILES}
          className={`h-10 w-10 flex items-center justify-center rounded-sm transition-colors shrink-0 ${
            attachments.length >= MAX_FILES
              ? 'text-text-muted/40 cursor-not-allowed'
              : 'text-text-muted hover:text-text hover:bg-surface-hover'
          }`}
          title={attachments.length >= MAX_FILES ? `最多 ${MAX_FILES} 个文件` : '附加文件'}
        >
          <Paperclip size={18} />
        </button>

        {/* Voice input */}
        {SpeechRecognition && (
          <button
            onClick={toggleVoice}
            className={`h-10 w-10 flex items-center justify-center rounded-sm transition-colors shrink-0 ${
              isListening
                ? 'text-red-500 bg-red-500/10 animate-pulse'
                : 'text-text-muted hover:text-text hover:bg-surface-hover'
            }`}
            title={isListening ? '停止语音输入' : '语音输入'}
          >
            {isListening ? <MicOff size={18} /> : <Mic size={18} />}
          </button>
        )}

        {/* Send */}
        <button
          onClick={() => handleSend()}
          disabled={!canSend}
          className={`h-10 w-10 flex items-center justify-center rounded-sm transition-all shrink-0 ${
            canSend
              ? 'bg-accent text-white hover:opacity-90'
              : 'bg-border text-text-muted cursor-not-allowed'
          }`}
          title={disabled ? '等待回复中...' : '发送 (Enter)'}
        >
          {disabled ? (
            <span className="w-4 h-4 border-2 border-text-muted border-t-transparent rounded-full animate-spin" />
          ) : (
            <SendHorizontal size={18} />
          )}
        </button>
      </div>

      {/* AI Workflow Generator Modal */}
      <WorkflowGeneratorModal
        open={showWfGenerator}
        onClose={() => setShowWfGenerator(false)}
      />
    </div>
  )
}
