import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import WelcomeStep from './WelcomeStep'
import IndustrySelect from './IndustrySelect'
import TeamIntro from './TeamIntro'
import WorkflowStep from './WorkflowStep'
import KnowledgeStep from './KnowledgeStep'
import TryItStep from './TryItStep'
import { switchProfile } from '../../api/config'
import { useScenarioStore } from '../../stores/useScenarioStore'
import { useAuthStore } from '../../stores/useAuthStore'

const STEPS = ['欢迎', '选择行业', '认识团队', '工作流', '知识库', '开始体验']

export default function Onboarding() {
  const nav = useNavigate()
  const [step, setStep] = useState(0)
  const [selectedProfile, setSelectedProfile] = useState('')
  const [switchedProfile, setSwitchedProfile] = useState('')
  const [switching, setSwitching] = useState(false)
  const [selectedWorkflow, setSelectedWorkflow] = useState<string | null>(null)

  // 选完行业 → 切换后端 Profile → 进入下一步
  const handleIndustryNext = async () => {
    if (selectedProfile && selectedProfile !== switchedProfile) {
      setSwitching(true)
      try {
        await switchProfile(selectedProfile)
        setSwitchedProfile(selectedProfile)
        // 清除旧 profile 的场景缓存，后续步骤会重新加载
        useScenarioStore.getState().reset()
      } catch {
        // 即使切换失败也继续（用户仍可体验当前 profile）
      } finally {
        setSwitching(false)
      }
    }
    setStep(2)
  }

  const markOnboarded = useAuthStore(s => s.markOnboarded)

  const handleComplete = async () => {
    await markOnboarded()
    nav('/chat', { replace: true })
  }

  // Step 0 (Welcome) has no progress bar
  const showProgress = step > 0

  return (
    <div className="min-h-screen bg-bg flex flex-col">
      {/* Header */}
      <header className="flex items-center justify-between px-8 py-5">
        <div className="flex items-center gap-3">
          <img src="/logo.svg" alt="AgentForge" className="w-8 h-8" />
          <span className="text-lg font-bold text-primary font-heading">AgentForge</span>
        </div>
        <button
          onClick={async () => { await markOnboarded(); nav('/chat', { replace: true }) }}
          className="text-sm text-text-muted hover:text-text transition-colors"
        >
          跳过引导
        </button>
      </header>

      {/* Progress — hidden on Welcome step */}
      {showProgress && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="flex items-center justify-center gap-1.5 sm:gap-2 mb-8 px-4"
        >
          {STEPS.slice(1).map((label, i) => {
            const realStep = i + 1 // offset since we sliced off Welcome
            return (
              <div key={label} className="flex items-center gap-1.5 sm:gap-2">
                <div className="flex items-center gap-1 sm:gap-1.5">
                  <div className={`w-6 h-6 sm:w-7 sm:h-7 rounded-full flex items-center justify-center text-[10px] sm:text-xs font-semibold transition-colors ${
                    realStep < step ? 'bg-accent text-white'
                      : realStep === step ? 'bg-primary text-white'
                      : 'bg-border text-text-muted'
                  }`}>
                    {realStep < step ? '✓' : i + 1}
                  </div>
                  <span className={`text-[10px] sm:text-xs hidden sm:inline ${realStep === step ? 'text-text font-medium' : 'text-text-muted'}`}>
                    {label}
                  </span>
                </div>
                {i < STEPS.length - 2 && (
                  <div className={`w-6 sm:w-10 h-0.5 ${realStep < step ? 'bg-accent' : 'bg-border'}`} />
                )}
              </div>
            )
          })}
        </motion.div>
      )}

      {/* Content */}
      <div className="flex-1 flex items-start justify-center px-6 pb-12">
        <div className="w-full max-w-3xl">
          <AnimatePresence mode="wait">
            {step === 0 && (
              <motion.div
                key="welcome"
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -20 }}
                transition={{ duration: 0.3 }}
              >
                <WelcomeStep onNext={() => setStep(1)} />
              </motion.div>
            )}
            {step === 1 && (
              <motion.div
                key="industry"
                initial={{ opacity: 0, x: 50 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -50 }}
                transition={{ duration: 0.3 }}
              >
                <IndustrySelect
                  selected={selectedProfile}
                  onSelect={setSelectedProfile}
                  onNext={handleIndustryNext}
                  switching={switching}
                />
              </motion.div>
            )}
            {step === 2 && (
              <motion.div
                key="team"
                initial={{ opacity: 0, x: 50 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -50 }}
                transition={{ duration: 0.3 }}
              >
                <TeamIntro
                  profileId={selectedProfile}
                  onBack={() => setStep(1)}
                  onComplete={() => setStep(3)}
                />
              </motion.div>
            )}
            {step === 3 && (
              <motion.div
                key="workflow"
                initial={{ opacity: 0, x: 50 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -50 }}
                transition={{ duration: 0.3 }}
              >
                <WorkflowStep
                  selected={selectedWorkflow}
                  onSelect={setSelectedWorkflow}
                  onBack={() => setStep(2)}
                  onNext={() => setStep(4)}
                />
              </motion.div>
            )}
            {step === 4 && (
              <motion.div
                key="knowledge"
                initial={{ opacity: 0, x: 50 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -50 }}
                transition={{ duration: 0.3 }}
              >
                <KnowledgeStep
                  onBack={() => setStep(3)}
                  onNext={() => setStep(5)}
                />
              </motion.div>
            )}
            {step === 5 && (
              <motion.div
                key="tryit"
                initial={{ opacity: 0, scale: 0.95 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.4 }}
              >
                <TryItStep onComplete={handleComplete} />
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    </div>
  )
}
