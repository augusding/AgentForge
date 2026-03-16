import { useState, useEffect, useCallback } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Plus, Sparkles, Globe, FileText, Database, Zap, X, Trash2, ChevronRight, Wrench, Pencil } from 'lucide-react'
import { getToolTemplates, getCustomTools, createCustomTool, updateCustomTool, deleteCustomTool } from '../../api/customTools'
import type { CustomTool, ToolTemplate } from '../../api/customTools'
import toast from 'react-hot-toast'

const TEMPLATE_ICONS: Record<string, any> = {
  api_call: Globe,
  text_template: FileText,
  data_lookup: Database,
  prompt_tool: Sparkles,
  workflow_shortcut: Zap,
}

interface Props {
  positionId: string
  positionName: string
}

export default function CustomToolsPanel({ positionId, positionName }: Props) {
  const [tools, setTools] = useState<CustomTool[]>([])
  const [templates, setTemplates] = useState<Record<string, ToolTemplate>>({})
  const [showCreate, setShowCreate] = useState(false)
  const [selectedTemplate, setSelectedTemplate] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [editingTool, setEditingTool] = useState<CustomTool | null>(null)

  // Form state
  const [formName, setFormName] = useState('')
  const [formDesc, setFormDesc] = useState('')
  const [formConfig, setFormConfig] = useState<Record<string, string>>({})
  const [formScope, setFormScope] = useState<'position' | 'global'>('position')
  const [formEnabled, setFormEnabled] = useState(true)

  const loadData = useCallback(async () => {
    try {
      const [t, tpl] = await Promise.all([
        getCustomTools(positionId),
        getToolTemplates(),
      ])
      setTools(t)
      setTemplates(tpl)
    } catch {
      // silent
    }
  }, [positionId])

  useEffect(() => { loadData() }, [loadData])

  const handleSelectTemplate = (key: string) => {
    setSelectedTemplate(key)
    setFormName('')
    setFormDesc(templates[key]?.description || '')
    setFormConfig({})
  }

  const handleCreate = async () => {
    if (!formName.trim() || !selectedTemplate) return
    setLoading(true)
    try {
      await createCustomTool({
        name: formName.trim(),
        description: formDesc.trim(),
        template_type: selectedTemplate,
        config: formConfig,
        position_id: formScope === 'position' ? positionId : '',
      })
      toast.success('工具创建成功')
      closeModal()
      await loadData()
    } catch (err) {
      toast.error('创建失败')
    } finally {
      setLoading(false)
    }
  }

  const handleEdit = (tool: CustomTool) => {
    setEditingTool(tool)
    setSelectedTemplate(tool.template_type)
    setFormName(tool.name)
    setFormDesc(tool.description)
    setFormConfig(Object.fromEntries(
      Object.entries(tool.config || {}).map(([k, v]) => [k, String(v)])
    ))
    setFormScope(tool.position_id ? 'position' : 'global')
    setFormEnabled(tool.enabled)
    setShowCreate(true)
  }

  const handleUpdate = async () => {
    if (!editingTool || !formName.trim()) return
    setLoading(true)
    try {
      await updateCustomTool(editingTool.id, {
        name: formName.trim(),
        description: formDesc.trim(),
        config: formConfig,
        position_id: formScope === 'position' ? positionId : '',
        enabled: formEnabled,
      })
      toast.success('工具已更新')
      closeModal()
      await loadData()
    } catch {
      toast.error('更新失败')
    } finally {
      setLoading(false)
    }
  }

  const closeModal = () => {
    setShowCreate(false)
    setSelectedTemplate(null)
    setEditingTool(null)
    setFormName('')
    setFormDesc('')
    setFormConfig({})
    setFormEnabled(true)
  }

  const handleDelete = async (id: string, name: string) => {
    if (!confirm(`确定删除工具「${name}」？`)) return
    try {
      await deleteCustomTool(id)
      toast.success('已删除')
      await loadData()
    } catch {
      toast.error('删除失败')
    }
  }

  return (
    <div>
      {/* Header */}
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Wrench size={16} className="text-accent" />
          <h3 className="text-sm font-semibold text-text">岗位专属工具</h3>
          <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-surface-hover text-text-muted">
            {tools.length}
          </span>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="flex items-center gap-1 px-2.5 py-1.5 text-xs text-accent
                     hover:bg-accent/10 rounded-md transition-colors"
        >
          <Plus size={14} />
          创建工具
        </button>
      </div>

      {/* Tool list */}
      {tools.length === 0 ? (
        <p className="text-xs text-text-muted py-4 text-center">
          暂无自定义工具，点击「创建工具」开始
        </p>
      ) : (
        <div className="space-y-2">
          {tools.map(tool => {
            const Icon = TEMPLATE_ICONS[tool.template_type] || Wrench
            return (
              <div
                key={tool.id}
                className="flex items-center gap-3 px-3 py-2.5 rounded-lg border border-border
                           bg-bg hover:bg-surface-hover transition-colors group"
              >
                <div className="w-8 h-8 rounded-lg bg-accent/10 flex items-center justify-center shrink-0">
                  <Icon size={16} className="text-accent" />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-text truncate">{tool.name}</span>
                    {tool.position_id ? (
                      <span className="text-[9px] px-1 py-0.5 rounded bg-accent/10 text-accent">岗位</span>
                    ) : (
                      <span className="text-[9px] px-1 py-0.5 rounded bg-info/10 text-info">全局</span>
                    )}
                  </div>
                  <p className="text-[11px] text-text-muted truncate">{tool.description}</p>
                </div>
                <span className="text-[10px] text-text-muted">{tool.usage_count}次</span>
                {!tool.enabled && (
                  <span className="text-[9px] px-1 py-0.5 rounded bg-warning/10 text-warning">已停用</span>
                )}
                <button
                  onClick={() => handleEdit(tool)}
                  className="opacity-0 group-hover:opacity-100 p-1 text-text-muted hover:text-accent transition-all"
                >
                  <Pencil size={14} />
                </button>
                <button
                  onClick={() => handleDelete(tool.id, tool.name)}
                  className="opacity-0 group-hover:opacity-100 p-1 text-text-muted hover:text-danger transition-all"
                >
                  <Trash2 size={14} />
                </button>
              </div>
            )
          })}
        </div>
      )}

      {/* Create modal */}
      <AnimatePresence>
        {showCreate && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
            onClick={() => setShowCreate(false)}
          >
            <motion.div
              initial={{ scale: 0.95, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              exit={{ scale: 0.95, opacity: 0 }}
              onClick={e => e.stopPropagation()}
              className="bg-surface border border-border rounded-xl shadow-xl w-full max-w-lg max-h-[80vh] overflow-y-auto"
            >
              <div className="flex items-center justify-between px-5 py-4 border-b border-border">
                <h3 className="text-sm font-semibold text-text">
                  {editingTool ? '编辑工具' : selectedTemplate ? '配置工具' : '选择工具类型'}
                </h3>
                <button onClick={closeModal}
                  className="text-text-muted hover:text-text">
                  <X size={18} />
                </button>
              </div>

              <div className="p-5">
                {!selectedTemplate ? (
                  /* Template selection */
                  <div className="space-y-2">
                    {Object.entries(templates).map(([key, tpl]) => {
                      const Icon = TEMPLATE_ICONS[key] || Wrench
                      return (
                        <button
                          key={key}
                          onClick={() => handleSelectTemplate(key)}
                          className="w-full flex items-center gap-3 px-4 py-3 rounded-lg border border-border
                                     hover:border-accent/30 hover:bg-surface-hover text-left transition-all group"
                        >
                          <div className="w-10 h-10 rounded-lg bg-accent/10 flex items-center justify-center shrink-0
                                          group-hover:bg-accent/20 transition-colors">
                            <Icon size={20} className="text-accent" />
                          </div>
                          <div className="flex-1 min-w-0">
                            <p className="text-sm font-medium text-text">{tpl.name}</p>
                            <p className="text-xs text-text-muted mt-0.5">{tpl.description}</p>
                          </div>
                          <ChevronRight size={16} className="text-text-muted group-hover:text-accent shrink-0" />
                        </button>
                      )
                    })}
                  </div>
                ) : (
                  /* Template config form */
                  <div className="space-y-4">
                    {/* Name */}
                    <div>
                      <label className="block text-xs font-medium text-text-secondary mb-1">工具名称</label>
                      <input
                        type="text"
                        value={formName}
                        onChange={e => setFormName(e.target.value)}
                        placeholder="如：广告文案生成器"
                        className="w-full px-3 py-2 text-sm border border-border rounded-lg bg-bg
                                   focus:border-accent focus:outline-none"
                      />
                    </div>

                    {/* Description */}
                    <div>
                      <label className="block text-xs font-medium text-text-secondary mb-1">工具描述</label>
                      <textarea
                        value={formDesc}
                        onChange={e => setFormDesc(e.target.value)}
                        rows={2}
                        className="w-full px-3 py-2 text-sm border border-border rounded-lg bg-bg
                                   focus:border-accent focus:outline-none resize-none"
                      />
                    </div>

                    {/* Template-specific fields */}
                    {templates[selectedTemplate]?.fields.map(field => (
                      <div key={field.key}>
                        <label className="block text-xs font-medium text-text-secondary mb-1">
                          {field.label}
                          {field.required && <span className="text-danger ml-0.5">*</span>}
                        </label>
                        {field.type === 'textarea' ? (
                          <textarea
                            value={formConfig[field.key] || ''}
                            onChange={e => setFormConfig(prev => ({ ...prev, [field.key]: e.target.value }))}
                            placeholder={field.placeholder}
                            rows={3}
                            className="w-full px-3 py-2 text-sm border border-border rounded-lg bg-bg
                                       focus:border-accent focus:outline-none resize-none font-mono"
                          />
                        ) : field.type === 'select' ? (
                          <select
                            value={formConfig[field.key] || field.default || ''}
                            onChange={e => setFormConfig(prev => ({ ...prev, [field.key]: e.target.value }))}
                            className="w-full px-3 py-2 text-sm border border-border rounded-lg bg-bg
                                       focus:border-accent focus:outline-none"
                          >
                            {field.options?.map(opt => (
                              <option key={opt} value={opt}>{opt}</option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type="text"
                            value={formConfig[field.key] || ''}
                            onChange={e => setFormConfig(prev => ({ ...prev, [field.key]: e.target.value }))}
                            placeholder={field.placeholder}
                            className="w-full px-3 py-2 text-sm border border-border rounded-lg bg-bg
                                       focus:border-accent focus:outline-none"
                          />
                        )}
                      </div>
                    ))}

                    {/* Scope */}
                    <div>
                      <label className="block text-xs font-medium text-text-secondary mb-1">作用范围</label>
                      <div className="flex gap-2">
                        <button
                          onClick={() => setFormScope('position')}
                          className={`px-3 py-1.5 text-xs rounded-md border transition-colors ${
                            formScope === 'position'
                              ? 'border-accent bg-accent/10 text-accent'
                              : 'border-border text-text-muted hover:border-accent/30'
                          }`}
                        >
                          仅{positionName}
                        </button>
                        <button
                          onClick={() => setFormScope('global')}
                          className={`px-3 py-1.5 text-xs rounded-md border transition-colors ${
                            formScope === 'global'
                              ? 'border-accent bg-accent/10 text-accent'
                              : 'border-border text-text-muted hover:border-accent/30'
                          }`}
                        >
                          全局可用
                        </button>
                      </div>
                    </div>

                    {/* Enabled toggle (edit mode only) */}
                    {editingTool && (
                      <div className="flex items-center justify-between">
                        <label className="text-xs font-medium text-text-secondary">启用状态</label>
                        <button
                          onClick={() => setFormEnabled(!formEnabled)}
                          className={`relative w-9 h-5 rounded-full transition-colors ${
                            formEnabled ? 'bg-accent' : 'bg-border'
                          }`}
                        >
                          <span className={`absolute top-0.5 w-4 h-4 rounded-full bg-white shadow transition-transform ${
                            formEnabled ? 'left-[18px]' : 'left-0.5'
                          }`} />
                        </button>
                      </div>
                    )}

                    {/* Actions */}
                    <div className="flex justify-end gap-2 pt-2">
                      <button
                        onClick={editingTool ? closeModal : () => setSelectedTemplate(null)}
                        className="px-4 py-2 text-xs text-text-muted hover:text-text rounded-lg transition-colors"
                      >
                        {editingTool ? '取消' : '返回'}
                      </button>
                      <button
                        onClick={editingTool ? handleUpdate : handleCreate}
                        disabled={!formName.trim() || loading}
                        className="px-4 py-2 text-xs text-white bg-accent rounded-lg
                                   hover:bg-accent/90 disabled:opacity-50 transition-colors"
                      >
                        {loading ? (editingTool ? '保存中...' : '创建中...') : (editingTool ? '保存修改' : '创建工具')}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
