import { useState } from 'react'
import { Eye, EyeOff, CheckCircle, XCircle, Loader2 } from 'lucide-react'

interface Props {
  keys: Record<string, string>
  onChange: (keys: Record<string, string>) => void
  onBack: () => void
  onNext: () => void
}

type VerifyStatus = 'idle' | 'checking' | 'valid' | 'invalid'

function StatusIcon({ status }: { status: VerifyStatus }) {
  if (status === 'checking') return <Loader2 size={16} className="text-info animate-spin" />
  if (status === 'valid') return <CheckCircle size={16} className="text-success" />
  if (status === 'invalid') return <XCircle size={16} className="text-danger" />
  return null
}

function KeyInput({
  label, placeholder, value, status, onValueChange, onVerify,
}: {
  label: string; placeholder: string; value: string; status: VerifyStatus;
  onValueChange: (v: string) => void; onVerify: () => void
}) {
  const [show, setShow] = useState(false)
  return (
    <div>
      <label className="block text-sm font-medium text-text mb-1.5">{label}</label>
      <div className="relative flex gap-2">
        <div className="relative flex-1">
          <input
            type={show ? 'text' : 'password'}
            value={value}
            onChange={e => onValueChange(e.target.value)}
            placeholder={placeholder}
            className="w-full px-3 py-2.5 pr-10 border border-border rounded-lg text-sm bg-bg focus:outline-none focus:ring-2 focus:ring-accent/40"
          />
          <button
            type="button"
            onClick={() => setShow(!show)}
            className="absolute right-3 top-1/2 -translate-y-1/2 text-text-muted hover:text-text"
          >
            {show ? <EyeOff size={16} /> : <Eye size={16} />}
          </button>
        </div>
        <button
          onClick={onVerify}
          disabled={!value || status === 'checking'}
          className="px-4 py-2 text-sm font-medium text-primary border border-primary/30 rounded-lg hover:bg-primary/5 transition-colors disabled:opacity-40"
        >
          验证
        </button>
        <div className="flex items-center w-6">
          <StatusIcon status={status} />
        </div>
      </div>
    </div>
  )
}

export default function APIKeySetup({ keys, onChange, onBack, onNext }: Props) {
  const [mode, setMode] = useState<'quick' | 'advanced'>('quick')
  const [statuses, setStatuses] = useState<Record<string, VerifyStatus>>({})

  const updateKey = (key: string, value: string) => {
    onChange({ ...keys, [key]: value })
    setStatuses(prev => ({ ...prev, [key]: 'idle' }))
  }

  const verifyKey = (key: string) => {
    if (!keys[key]) return
    setStatuses(prev => ({ ...prev, [key]: 'checking' }))
    setTimeout(() => {
      setStatuses(prev => ({
        ...prev,
        [key]: keys[key].startsWith('sk-') ? 'valid' : 'invalid',
      }))
    }, 1000)
  }

  const hasAnyKey = Object.values(keys).some(v => v && v.length > 0)

  const keyConfigs = mode === 'quick'
    ? [{ id: 'anthropic', label: 'Anthropic API Key', placeholder: 'sk-ant-...' }]
    : [
      { id: 'anthropic', label: 'Anthropic API Key', placeholder: 'sk-ant-...' },
      { id: 'deepseek', label: 'DeepSeek API Key（可选）', placeholder: 'sk-...' },
      { id: 'qwen', label: 'Qwen API Key（可选）', placeholder: 'sk-...' },
    ]

  return (
    <div className="text-center">
      <h2 className="text-3xl font-bold text-text font-heading mb-2">配置 AI 模型</h2>
      <p className="text-text-secondary mb-8">填入 API Key，AgentForge 会自动为你的团队分配最优模型</p>

      {/* Mode toggle */}
      <div className="flex justify-center gap-3 mb-8">
        <button
          onClick={() => setMode('quick')}
          className={`px-5 py-2.5 rounded-xl text-sm font-medium transition-all ${
            mode === 'quick'
              ? 'bg-accent text-white shadow-sm'
              : 'bg-surface text-text-muted border border-border hover:border-primary/30'
          }`}
        >
          🟢 快速模式
        </button>
        <button
          onClick={() => setMode('advanced')}
          className={`px-5 py-2.5 rounded-xl text-sm font-medium transition-all ${
            mode === 'advanced'
              ? 'bg-accent text-white shadow-sm'
              : 'bg-surface text-text-muted border border-border hover:border-primary/30'
          }`}
        >
          🔧 高级模式
        </button>
      </div>

      {/* Key inputs */}
      <div className="text-left space-y-5 mb-8 max-w-lg mx-auto">
        {keyConfigs.map(cfg => (
          <KeyInput
            key={cfg.id}
            label={cfg.label}
            placeholder={cfg.placeholder}
            value={keys[cfg.id] || ''}
            status={statuses[cfg.id] || 'idle'}
            onValueChange={v => updateKey(cfg.id, v)}
            onVerify={() => verifyKey(cfg.id)}
          />
        ))}
        {mode === 'quick' && (
          <p className="text-xs text-text-muted">快速模式下，系统自动配置三级模型路由 (Haiku → Sonnet → Opus)</p>
        )}
      </div>

      {/* Navigation */}
      <div className="flex items-center justify-center gap-4">
        <button
          onClick={onBack}
          className="px-6 py-3 text-sm font-medium text-text-secondary border border-border rounded-xl hover:bg-surface-hover transition-colors"
        >
          上一步
        </button>
        <button
          onClick={onNext}
          disabled={!hasAnyKey}
          className="px-8 py-3 bg-primary text-white text-base font-medium rounded-xl hover:bg-primary-light transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
        >
          下一步
        </button>
      </div>
    </div>
  )
}
