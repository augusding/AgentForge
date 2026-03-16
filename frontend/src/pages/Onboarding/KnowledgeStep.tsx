import { useCallback, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { Upload, FileText, CheckCircle2, XCircle, Loader2 } from 'lucide-react'
import { uploadKnowledgeFile } from '../../api/knowledge'

interface Props {
  onBack: () => void
  onNext: () => void
}

interface UploadedFile {
  id: string
  name: string
  status: 'uploading' | 'success' | 'error'
  error?: string
}

let fileIdCounter = 0

export default function KnowledgeStep({ onBack, onNext }: Props) {
  const [files, setFiles] = useState<UploadedFile[]>([])
  const [dragOver, setDragOver] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const processFiles = useCallback(async (incoming: FileList | File[]) => {
    const fileArray = Array.from(incoming)

    for (const file of fileArray) {
      const id = `file-${++fileIdCounter}`

      setFiles(prev => [...prev, { id, name: file.name, status: 'uploading' }])

      try {
        await uploadKnowledgeFile(file)
        setFiles(prev =>
          prev.map(f => (f.id === id ? { ...f, status: 'success' } : f)),
        )
      } catch (err: any) {
        setFiles(prev =>
          prev.map(f =>
            f.id === id
              ? { ...f, status: 'error', error: err?.message || '上传失败' }
              : f,
          ),
        )
      }
    }
  }, [])

  const handleDrop = useCallback(
    (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault()
      setDragOver(false)
      if (e.dataTransfer.files.length) {
        processFiles(e.dataTransfer.files)
      }
    },
    [processFiles],
  )

  const handleDragOver = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragOver(true)
  }, [])

  const handleDragLeave = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragOver(false)
  }, [])

  const handleInputChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      if (e.target.files?.length) {
        processFiles(e.target.files)
        // Reset so the same file can be selected again
        e.target.value = ''
      }
    },
    [processFiles],
  )

  const hasFiles = files.length > 0

  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">
        上传企业知识库
      </h2>
      <p className="text-text-secondary mb-8">
        让 AI 团队基于你的真实数据工作（可跳过，稍后在设置中上传）
      </p>

      {/* Drop zone */}
      <div
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onClick={() => inputRef.current?.click()}
        className={`border-2 border-dashed rounded-xl p-8 text-center transition-colors cursor-pointer mb-6 ${
          dragOver
            ? 'border-accent bg-accent/5'
            : 'border-border hover:border-primary/30'
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,.txt,.docx,.md"
          className="hidden"
          onChange={handleInputChange}
        />
        <Upload
          size={40}
          className={`mx-auto mb-3 ${dragOver ? 'text-accent' : 'text-text-muted'}`}
        />
        <p className="text-sm text-text mb-1">
          拖拽文件到此处，或{' '}
          <span className="text-accent font-medium">点击上传</span>
        </p>
        <p className="text-xs text-text-muted">
          支持 PDF、TXT、DOCX、MD 格式，单个文件不超过 10MB
        </p>
      </div>

      {/* Uploaded files list */}
      {hasFiles && (
        <div className="text-left max-w-lg mx-auto mb-8 space-y-2">
          {files.map((file, idx) => (
            <motion.div
              key={file.id}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25, delay: idx * 0.05 }}
              className="flex items-center gap-3 px-4 py-3 rounded-lg bg-surface border border-border"
            >
              <FileText size={18} className="text-text-muted shrink-0" />
              <span className="text-sm text-text truncate flex-1">
                {file.name}
              </span>
              {file.status === 'uploading' && (
                <Loader2 size={16} className="text-info animate-spin shrink-0" />
              )}
              {file.status === 'success' && (
                <CheckCircle2 size={16} className="text-success shrink-0" />
              )}
              {file.status === 'error' && (
                <div className="flex items-center gap-1.5 shrink-0">
                  <XCircle size={16} className="text-danger" />
                  <span className="text-xs text-danger">{file.error}</span>
                </div>
              )}
            </motion.div>
          ))}
        </div>
      )}

      {/* Navigation */}
      <div className="flex items-center justify-center gap-4">
        <button
          onClick={onBack}
          className="px-6 py-3 text-sm font-medium text-text-secondary border border-border rounded-xl hover:bg-surface-hover transition-colors"
        >
          上一步
        </button>
        <motion.button
          whileHover={{ scale: 1.05 }}
          whileTap={{ scale: 0.95 }}
          onClick={onNext}
          className="px-8 py-3 bg-accent text-white text-base font-semibold rounded-xl hover:bg-accent/90 shadow-glow transition-colors"
        >
          {hasFiles ? '下一步' : '跳过'}
        </motion.button>
      </div>
    </div>
  )
}
