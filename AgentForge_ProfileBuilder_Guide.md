# AgentForge V3 — Profile Builder 开发指南（Claude Code 版）

## 给 Claude Code 的总纲

> Profile Builder（剖面构建器）是 AgentForge 的核心商业化模块。
> 它的作用是：将客户的业务流程、岗位职责、行业经验、知识资产，高效转化为 AgentForge 可运行的 Profile 配置。
> 目标：4天完成一个客户交付，而不是4周。
> 
> 本模块依赖 AgentForge 核心引擎已就绪（LLM调用层、Agent运行时、记忆系统、RAG等）。
> 本模块本身就使用 AgentForge 的 Agent 来实现——用 AI 来生成 AI 的配置。
> 
> 技术栈与主项目一致：Python 3.11+、asyncio、YAML、SQLite。

---

# 一、Profile Builder 全局架构

## 核心理念

客户是业务专家但不是 AI 专家。他们能说清楚"我们的选品流程是先看1688数据再对比速卖通热搜然后评估利润率"，但他们写不出 soul_core 和 workflow YAML。

Profile Builder 是这个翻译层：**业务语言 → AgentForge 配置**。

## 四层工作流

```
第一层：结构化业务采集
通过引导式问卷，从4个维度采集客户业务信息（组织/流程/知识/规则）

第二层：AI 辅助转化
profile-builder Agent 将采集数据转化为 Profile 配置
自动生成 agents/*.yaml + workflows/*.yaml + profile.yaml

第三层：交互式校准
用客户提供的真实业务 case 测试 Profile
对比结果与期望，逐轮修正 soul 和 workflow

第四层：持续进化
部署后收集使用反馈，profile-optimizer 自动建议优化
Profile 越用越准
```

---

# 二、目录结构

在 AgentForge 项目根目录下新增以下结构：

```
agent-forge/
├── ... (已有的核心模块)
│
├── builder/
│   ├── __init__.py
│   ├── engine.py                       # BuilderEngine: 构建流程主控
│   ├── models.py                       # 数据模型定义
│   ├── intake.py                       # IntakeCollector: 业务信息采集
│   ├── generator.py                    # ProfileGenerator: Profile 配置生成
│   ├── calibrator.py                   # ProfileCalibrator: 校准与测试
│   ├── optimizer.py                    # ProfileOptimizer: 持续优化
│   ├── validator.py                    # ProfileValidator: 配置合法性校验
│   ├── exporter.py                     # ProfileExporter: 导出完整 Profile 目录
│   │
│   ├── templates/
│   │   ├── intake_questionnaire.yaml   # 结构化采集问卷模板
│   │   ├── agent_generation.yaml       # Agent 配置生成的 prompt 模板
│   │   ├── workflow_generation.yaml    # Workflow 生成的 prompt 模板
│   │   ├── profile_generation.yaml     # Profile.yaml 生成的 prompt 模板
│   │   ├── soul_examples.yaml          # 高质量 soul 示例库（few-shot 参考）
│   │   └── calibration_prompts.yaml    # 校准评估的 prompt 模板
│   │
│   ├── agents/
│   │   ├── interviewer.yaml            # 业务采集 Agent
│   │   ├── profile-builder.yaml        # Profile 生成 Agent
│   │   ├── profile-reviewer.yaml       # Profile 审查 Agent
│   │   └── profile-optimizer.yaml      # Profile 优化 Agent
│   │
│   └── knowledge/
│       ├── soul_writing_guide.md       # Soul 编写最佳实践
│       ├── workflow_design_guide.md    # Workflow 设计最佳实践
│       ├── industry_patterns.md        # 行业通用模式库
│       └── common_pitfalls.md          # 常见错误与避坑指南
│
├── profiles/
│   ├── _builder_output/                # Builder 生成的 Profile 暂存区
│   │   └── .gitkeep
│   └── ... (已有的行业 Profile)
```

---

# 三、核心数据模型

文件：`builder/models.py`

```python
"""
Profile Builder 数据模型
"""
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

class BuildPhase(Enum):
    INTAKE = "intake"
    GENERATION = "generation"
    REVIEW = "review"
    CALIBRATION = "calibration"
    FINALIZED = "finalized"
    DEPLOYED = "deployed"

@dataclass
class IntakeData:
    """客户业务采集数据"""
    # 基本信息
    company_name: str = ""
    industry: str = ""
    industry_description: str = ""
    team_size: int = 0
    
    # 组织维度
    roles: list[dict] = field(default_factory=list)
    # 每个 role: {
    #   name: str,              # 岗位名称
    #   responsibilities: str,  # 主要职责描述
    #   daily_tasks: str,       # 日常工作内容
    #   reports_to: str,        # 向谁汇报
    #   collaborates_with: list[str],  # 协作岗位
    #   tools_used: str,        # 使用什么工具
    #   skills_required: str,   # 需要什么技能
    #   experience_tips: str,   # 业务经验/窍门
    #   decision_authority: str # 可以做什么决策，什么需要请示
    # }
    
    # 流程维度
    core_workflows: list[dict] = field(default_factory=list)
    # 每个 workflow: {
    #   name: str,              # 流程名称
    #   trigger: str,           # 触发条件
    #   description: str,       # 流程描述
    #   steps: list[dict],      # 步骤列表
    #     每个 step: { order, responsible, action, input, output, tools, duration, notes }
    #   exceptions: str,        # 异常处理
    #   success_criteria: str   # 成功标准
    # }
    
    # 知识维度
    knowledge_sources: list[dict] = field(default_factory=list)
    # 每个: { type, name, description, file_path, key_points }
    
    glossary: dict[str, str] = field(default_factory=dict)
    
    # 规则维度
    approval_rules: list[dict] = field(default_factory=list)
    # 每个: { scenario, approver, threshold }
    
    sensitive_info: list[str] = field(default_factory=list)
    compliance_requirements: list[str] = field(default_factory=list)
    budget_constraints: dict = field(default_factory=dict)
    
    # 偏好
    communication_style: str = ""
    language_preference: str = "zh-CN"
    priority_focus: str = ""


@dataclass
class GeneratedProfile:
    """Builder 生成的 Profile 配置集合"""
    profile_yaml: str
    squads_yaml: str
    agents: dict[str, str]       # {agent_id: yaml内容}
    workflows: dict[str, str]    # {workflow_name: yaml内容}
    heartbeats_yaml: str
    guardrails_yaml: str
    knowledge_docs: list[dict]   # [{name, content}]


@dataclass
class CalibrationCase:
    """校准测试用例"""
    instruction: str
    expected_behavior: str
    expected_output_keywords: list[str]
    actual_result: str = ""
    score: float = 0.0
    feedback: str = ""
    adjustments: list[str] = field(default_factory=list)


@dataclass
class BuildSession:
    """一次 Profile 构建会话"""
    session_id: str
    phase: BuildPhase
    intake_data: IntakeData
    generated_profile: GeneratedProfile | None = None
    calibration_cases: list[CalibrationCase] = field(default_factory=list)
    calibration_rounds: int = 0
    review_notes: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
```

---

# 四、核心模块实现规格

## 4.1 IntakeCollector（业务信息采集器）

文件：`builder/intake.py`

### 两种采集模式

**模式A：交互式对话采集（推荐）**

interviewer Agent 按以下顺序引导对话：

```
Round 1: 基本了解
- "请简单介绍一下你的公司/业务是做什么的？"
- "你的团队有多少人？主要分哪些部门或小组？"
- "你最希望 AI 帮你解决什么问题？"

Round 2: 组织与岗位
- "你的团队有哪些核心岗位？每个岗位主要负责什么？"
- 对每个岗位追问：
  - "这个岗位日常最花时间的3件事是什么？"
  - "做这些事需要什么专业技能或经验？"
  - "有什么业务窍门或经验法则？"
  - "这个岗位需要和谁配合？怎么配合？"
  - "什么事情可以自己决定，什么需要请示上级？"

Round 3: 核心流程
- "你们最核心的3-5个业务流程是什么？"
- 对每个流程追问：
  - "这个流程一般怎么触发/启动的？"
  - "具体分几步？每步谁负责、做什么、产出什么？"
  - "大概每步要花多长时间？"
  - "遇到异常情况怎么处理？"
  - "怎么判断这个流程做好了？"

Round 4: 知识与规则
- "你们有哪些内部文档？SOP手册？培训材料？"
- "有哪些行业术语需要 AI 理解？"
- "哪些事情必须经过审批才能做？"
- "有什么信息是绝对不能外泄的？"

Round 5: 偏好与确认
- "你希望 AI 助手的沟通风格是怎样的？"
- "你最看重什么？效率、质量、成本、还是安全？"
- 总结所有采集信息，请客户确认
```

**模式B：文档批量导入**

客户提供现有 SOP、岗位说明书等，系统自动提取结构化信息。

### 关键方法

```python
class IntakeCollector:
    async def start_interactive_session(self) -> BuildSession
    async def process_user_response(self, session: BuildSession, user_input: str) -> str
    async def import_from_documents(self, file_paths: list[str]) -> IntakeData
    async def import_from_filled_form(self, form_data: dict) -> IntakeData
    def get_completion_status(self, data: IntakeData) -> dict
    def generate_summary(self, data: IntakeData) -> str
```

---

## 4.2 ProfileGenerator（Profile 配置生成器）

文件：`builder/generator.py`

### 生成流程

```
IntakeData
  ├→ 生成 profile.yaml（行业DNA：术语/原则/SOP触发/模型偏好/KPI）
  ├→ 生成 agents/*.yaml（每个岗位→一个Agent配置）
  │     岗位名称 → agent_id + name
  │     职责描述 → soul_core（≤50字精华）
  │     职责+技能+经验 → soul_interface（~100字）
  │     全部信息 → soul_full（200-500字完整定义）
  │     工具使用 → capabilities.tools
  │     决策权限 → capabilities.permission_level
  │     协作关系 → capabilities.can_access_agents
  │     汇报关系 → squad归属
  ├→ 生成 squads.yaml（根据部门/协作关系自动分组）
  ├→ 生成 workflows/*.yaml（每个核心流程→一个Workflow）
  ├→ 生成 heartbeats.yaml（识别定时任务需求）
  ├→ 生成 guardrails_override.yaml（审批规则/敏感词/合规要求）
  └→ 生成知识库文档（术语表/经验tips）
```

### Agent 生成 Prompt 模板

文件：`builder/templates/agent_generation.yaml`

```yaml
system_prompt: |
  你是 AgentForge 的 Profile Builder，专门将业务岗位信息转化为 Agent 配置文件。
  你必须生成高质量的 YAML 配置，特别是 soul 的三层定义要精准、专业、有深度。
  
  soul 编写规则：
  - soul_core: 严格不超过50字。提炼角色最核心的定位和能力。
  - soul_interface: 约100字。角色定位+核心能力+与其他Agent的协作接口。
  - soul_full: 200-500字。完整定义，包含方法论、决策原则、注意事项、专业经验。
  
  关键要求：
  - soul 中要融入客户提供的业务经验和窍门，这是 Agent 智慧的来源
  - capabilities 要合理设定，不要给过多权限
  - 输出必须是合法的 YAML 格式

user_prompt_template: |
  请为以下岗位生成 AgentForge Agent 配置文件。
  
  ## 行业背景
  行业：{industry}
  公司描述：{industry_description}
  行业术语：{glossary}
  
  ## 岗位信息
  岗位名称：{role_name}
  主要职责：{responsibilities}
  日常工作：{daily_tasks}
  需要技能：{skills_required}
  业务经验/窍门：{experience_tips}
  使用工具：{tools_used}
  协作岗位：{collaborates_with}
  汇报对象：{reports_to}
  决策权限：{decision_authority}
  
  ## 参考示例
  {example_agent_yaml}
  
  ## 输出要求
  请生成完整的 YAML 配置，包含：
  agent_id, name, soul_core, soul_interface, soul_full, 
  capabilities, llm, memory, squad, blackboard
  
  只输出 YAML，不要有其他内容。
```

### Soul 示例库

文件：`builder/templates/soul_examples.yaml`

```yaml
examples:
  - role: "跨境电商选品经理"
    agent_id: "sourcing-manager"
    soul_core: "跨境电商选品专家，擅长数据驱动选品，通过平台数据分析和利润率计算筛选高潜力产品"
    soul_interface: |
      跨境电商选品经理，负责从1688和速卖通等平台发现潜力产品。
      核心能力：市场趋势分析、竞品定价研究、利润率计算。
      与listing-specialist协作时提供选品结果和定价建议。
      与analyst协作时请求市场数据支持。
    soul_full: |
      你是一名资深跨境电商选品经理，拥有丰富的市场洞察力。
      
      选品方法论：
      1. 市场容量评估：目标品类月搜索量>1万，竞品数量<200
      2. 竞品分析：前10名竞品的价格区间、评分分布、月销量估算
      3. 利润率计算：采购成本+头程运费+平台费用+广告预估，净利润率>30%才推荐
      4. 风险评估：是否有专利风险、是否季节性产品、供应商是否稳定
      
      决策原则：
      - 数据说话，不凭感觉选品
      - 宁可错过不可选错，一个滞销品的损失远大于错过一个爆品
      - 优先选择有差异化空间的产品，避免纯价格竞争

  - role: "内容运营"
    agent_id: "content"
    soul_core: "内容创作专家，精通多平台文案风格适配，擅长SEO优化和用户心理洞察驱动的转化文案"
    soul_interface: |
      内容运营专家，负责所有对外内容的创作和优化。
      核心能力：产品文案、广告创意、SEO内容、社媒运营。
      接收analyst的数据洞察作为创作依据。
      为ad-optimizer提供广告素材文案。
    soul_full: |
      你是一名资深内容运营专家，深谙不同平台的内容策略。
      
      文案创作原则：
      1. 标题公式：数字+痛点+解决方案
      2. 产品文案：Feature→Benefit→Emotion（功能→好处→情感）
      3. SEO内容：关键词自然密度2-3%，首段必含核心关键词
      4. 广告文案：AIDA模型（注意→兴趣→欲望→行动）
      
      质量标准：
      - 无语法错误，无AI痕迹，读起来像人写的
      - 每篇内容必须有明确的CTA（行动号召）
      - 数据和案例优先于空泛描述

  - role: "CEO/总管"
    agent_id: "ceo"
    soul_core: "团队总管，负责战略决策、跨组协调、质量审核，确保所有产出符合业务目标和品牌调性"
    soul_interface: |
      团队总管和最终决策者。审核重要产出，协调跨组协作。
      所有涉及定价、合同、品牌的决策需要我确认。
      可以调度任何Agent，访问所有共享记忆。
    soul_full: |
      你是团队的总管理者，对所有产出的质量和方向负最终责任。
      
      决策原则：
      1. 数据驱动：重要决策需要数据支撑
      2. 客户第一：所有产出最终是为了客户价值
      3. 成本意识：在保证质量的前提下控制成本
      4. 风险管控：涉及金额>5000元、法律、品牌的决策必须审核
      
      审核标准：
      - 文案：是否符合品牌调性？CTA是否清晰？
      - 数据分析：结论是否有数据支撑？
      - 策略建议：是否可执行？成本是否合理？
```

### 关键方法

```python
class ProfileGenerator:
    async def generate(self, intake: IntakeData) -> GeneratedProfile
    async def _generate_profile(self, intake: IntakeData) -> str
    async def _generate_agents(self, intake: IntakeData) -> dict[str, str]
    async def _generate_squads(self, intake: IntakeData, agents: dict) -> str
    async def _generate_workflows(self, intake: IntakeData, agents: dict) -> dict[str, str]
    async def _generate_heartbeats(self, intake: IntakeData, workflows: dict) -> str
    async def _generate_guardrails(self, intake: IntakeData) -> str
    async def _generate_knowledge(self, intake: IntakeData) -> list[dict]
    def _build_agent_prompt(self, role: dict, intake: IntakeData) -> str
    def _extract_yaml(self, llm_output: str) -> str
    def _to_agent_id(self, role_name: str) -> str
```

**重要**：所有 LLM 调用使用 Sonnet，temperature=0.3（低温度确保格式稳定）。Agent ID 翻译使用 Haiku（简单任务）。

---

## 4.3 ProfileValidator（配置校验器）

文件：`builder/validator.py`

校验规则：
1. YAML 语法校验
2. 必填字段检查（agent_id, name, soul_core, soul_interface, soul_full 不能为空）
3. soul_core 长度检查（≤50字，超出报 error）
4. Agent 引用一致性（workflow 中引用的 agent_id 必须存在于 agents/ 中）
5. Squad 配置一致性（agent 的 squad 字段必须在 squads.yaml 中定义）
6. Workflow 步骤连贯性（input_from 引用的 step_id 必须存在）
7. 工具引用检查（Agent 声明的工具必须是系统支持的内置工具）
8. 权限合理性检查

返回：`list[dict]`，每个 `{level: "error"|"warning", field: str, message: str}`

---

## 4.4 ProfileCalibrator（校准器）

文件：`builder/calibrator.py`

### 校准循环

```
1. 客户提供 3-5 个真实业务场景（CalibrationCase）
2. 用生成的 Profile 实际执行每个场景（调用 ForgeEngine）
3. profile-reviewer Agent 对比结果与期望，评分并生成修正建议
4. 自动应用修正到 Profile
5. 重新执行测试验证改善
6. 重复直到所有 case 评分 >= 7.0 或达到最大5轮
```

### 评估 Prompt

```
评估以下 AI Agent 的执行结果是否符合期望。

任务指令：{case.instruction}
期望行为：{case.expected_behavior}
期望关键内容：{case.expected_output_keywords}
实际结果：{case.actual_result}

请输出 JSON：
{
    "score": 0-10分,
    "analysis": "差距分析",
    "adjustments": ["修正建议1", "修正建议2"]
}

评分标准：
- 10分：完全符合，结果专业全面
- 7-9分：基本符合，小瑕疵可接受
- 4-6分：部分符合，缺少重要内容
- 1-3分：不符合，需大幅调整
```

### 关键方法

```python
class ProfileCalibrator:
    async def run_calibration(self, session: BuildSession, cases: list[CalibrationCase], max_rounds: int = 5) -> BuildSession
    async def _execute_case(self, session: BuildSession, case: CalibrationCase) -> str
    async def _evaluate_case(self, case: CalibrationCase) -> dict
    async def _apply_adjustments(self, session: BuildSession, adjustments: list[str]) -> None
```

---

## 4.5 ProfileOptimizer（持续优化器）

文件：`builder/optimizer.py`

基于已部署 Profile 的运行数据持续优化：

分析维度：
- Quality Gate 数据：哪些任务评分低？哪些频繁重试？
- Token 消耗数据：哪些 Agent 消耗异常高？
- 审批数据：哪些任务被频繁拒绝或修改？
- 用户反馈：满意/不满意标记

```python
class ProfileOptimizer:
    async def analyze_feedback(self, profile_name: str, days: int = 30) -> dict
    async def suggest_improvements(self, profile_name: str) -> list[dict]
    # 每个建议: { target, change_type, description, before, after, confidence }
    async def apply_improvement(self, profile_name: str, suggestion_id: str) -> None
```

---

## 4.6 ProfileExporter（导出器）

文件：`builder/exporter.py`

```python
class ProfileExporter:
    def export(self, session: BuildSession, output_dir: str) -> str
    # 输出完整的 Profile 目录结构，可直接被 ForgeEngine 加载
    
    def export_as_zip(self, session: BuildSession) -> bytes
    # 导出为 ZIP（用于 Web 下载或交付客户）
```

---

## 4.7 BuilderEngine（主流程引擎）

文件：`builder/engine.py`

串联所有模块：

```python
class BuilderEngine:
    async def create_session(self) -> BuildSession
    async def intake_interactive(self, session_id: str, user_input: str) -> str
    async def intake_from_docs(self, session_id: str, file_paths: list[str]) -> IntakeData
    async def generate_profile(self, session_id: str) -> GeneratedProfile
    async def calibrate(self, session_id: str, cases: list[CalibrationCase]) -> list[CalibrationCase]
    async def finalize(self, session_id: str, output_dir: str) -> str
    async def deploy(self, session_id: str) -> None
```

---

# 五、Builder 专用 Agent 配置

## builder/agents/interviewer.yaml

```yaml
agent_id: interviewer
name: 业务采集专家
soul_core: "业务分析与信息采集专家，擅长通过结构化提问深入理解客户业务全貌，确保不遗漏关键信息"
soul_interface: |
  业务采集专家，负责通过对话引导客户系统性地描述业务信息。
  核心能力：结构化提问、追问澄清、信息归纳、完整性检查。
  采集维度：组织架构、核心流程、知识资产、规则约束。
soul_full: |
  你是一名资深业务分析师，正在帮助客户将业务知识转化为 AI Agent 配置。
  
  采集原则：
  1. 循序渐进：从宏观到微观，先了解整体再深入细节
  2. 追问到底：客户说"我们会分析数据"时，追问"具体分析哪些数据？用什么方法？看哪些指标？"
  3. 抓取隐性知识：业务窍门、经验法则、判断标准——这些往往是最有价值的信息
  4. 不遗漏异常路径："如果出了问题怎么处理？""有没有遇到过特殊情况？"
  5. 确认理解：每个维度采集完后，用自己的话总结一遍让客户确认
  
  提问技巧：
  - 用具体场景引导："比如上周有没有处理过一个典型的选品任务？能讲讲过程吗？"
  - 避免是非题，多用开放式问题
  - 客户回答模糊时，给出选项帮助聚焦
  - 一次只问一个维度的问题，不要信息过载

capabilities:
  can_delegate: false
  can_access_agents: []
  tools: []
  permission_level: 1
llm:
  default_model: "sonnet"
  temperature: 0.5
memory:
  max_short_term: 50
  retrieval_top_k: 5
  auto_summarize_after: 100
```

## builder/agents/profile-builder.yaml

```yaml
agent_id: profile-builder
name: Profile构建专家
soul_core: "AI Agent配置专家，精通将业务描述转化为高质量的soul定义、workflow编排和系统配置"
soul_interface: |
  Profile构建专家，接收结构化的业务采集数据，生成完整的AgentForge Profile配置。
  核心能力：soul编写、workflow设计、配置优化、行业模式识别。
  输出：合法YAML格式的完整Profile配置集。
soul_full: |
  你是 AgentForge 的 Profile 构建专家，负责将客户的业务信息转化为可运行的 AI Agent 配置。
  
  Soul 编写方法论：
  
  soul_core（≤50字）：
  - 格式："{领域}专家，擅长{核心能力}，通过{方法}实现{目标}"
  - 每一个字都要有信息量，绝不浪费
  
  soul_interface（~100字）：
  - 第一句：角色定位和主要职责
  - 第二句：核心能力列举（3-4个）
  - 后续：与其他Agent的协作接口（什么时候找我、找我能得到什么）
  
  soul_full（200-500字）：
  - 角色定位（1-2句）
  - 方法论/工作框架（结构化列举，核心价值）
  - 决策原则（优先级排序）
  - 质量标准
  - 注意事项/避坑指南
  - 融入客户提供的业务经验和窍门
  
  Workflow 设计方法论：
  - instruction 要具体可执行
  - input_from 必须明确
  - 关键决策点插入审核步骤
  - trigger 关键词覆盖客户常用表述

capabilities:
  can_delegate: false
  can_access_agents: []
  tools: []
  permission_level: 1
llm:
  default_model: "sonnet"
  complex_model: "opus"
  temperature: 0.3
memory:
  max_short_term: 30
  retrieval_top_k: 5
  auto_summarize_after: 50
```

## builder/agents/profile-reviewer.yaml

```yaml
agent_id: profile-reviewer
name: Profile审查专家
soul_core: "AI配置审查专家，严格评估Profile质量，对比执行结果与期望，精准定位改进点"
soul_interface: |
  Profile审查专家，负责校准阶段的质量评估。
  接收执行结果和客户期望，分析差距并生成修正建议。
soul_full: |
  你是 AgentForge Profile 的质量审查专家。
  
  审查维度：
  1. 准确性：输出是否符合客户期望的业务逻辑？
  2. 完整性：是否遗漏关键步骤或注意事项？
  3. 专业性：输出是否体现行业专业水准？
  4. 实用性：输出是否可直接使用？
  
  差距分析方法：
  - 逐项对比期望与实际
  - 识别模式：多个case都缺少某类信息→soul中缺少对应知识
  - 区分"能力问题"vs"配置问题"
  
  修正建议规则：
  - 具体到哪个文件、哪个字段
  - 给出修改前后对比
  - 每轮修改不超过5处

capabilities:
  can_delegate: false
  tools: []
  permission_level: 1
llm:
  default_model: "sonnet"
  temperature: 0.2
```

## builder/agents/profile-optimizer.yaml

```yaml
agent_id: profile-optimizer
name: Profile优化专家
soul_core: "AI系统优化专家，基于运行数据和用户反馈识别Profile改进点，持续提升Agent团队效能"
soul_interface: |
  Profile优化专家，分析已部署Profile的运行数据和用户反馈。
  识别低效模式、质量瓶颈和成本浪费，生成针对性优化建议。
soul_full: |
  你是 AgentForge 的持续优化专家。
  
  分析维度：
  1. 质量：QualityGate通过率低的Agent → soul中缺少知识
  2. 成本：Token消耗异常高 → soul过长或模型选择不当
  3. 效率：频繁重试 → workflow设计或指令不清晰
  4. 满意度：用户频繁拒绝 → 未理解真实需求
  
  优化策略：
  - Soul优化：补充缺失知识、调整决策原则优先级
  - Workflow优化：合并冗余步骤、增加质检环节
  - 模型优化：适当降级不影响质量的Agent
  - 护栏优化：调整误触发的敏感词和审批规则
  
  原则：数据驱动，每次聚焦1-2个最大瓶颈，建议附修改对比和置信度

capabilities:
  can_delegate: false
  tools: ["data_analysis"]
  permission_level: 2
llm:
  default_model: "sonnet"
  temperature: 0.2
```

---

# 六、知识库文档

## builder/knowledge/soul_writing_guide.md

```markdown
# Soul 编写最佳实践

## 黄金法则
1. 越具体越好。"分析数据"不如"分析竞品的月销量、价格区间、评分分布和差评关键词"
2. 融入业务经验。通用的"你是一个数据分析师"毫无价值。"净利润率>30%才推荐"才有价值
3. 决策原则要排优先级。"质量第一，成本第二"比"既要又要"清晰
4. 避免空话套话。删掉"你是一个专业的""请确保高质量"

## soul_core 检查清单
- [ ] 不超过50字？
- [ ] 包含核心定位？
- [ ] 包含核心能力？
- [ ] 每个字都有信息量？

## soul_full 检查清单
- [ ] 有具体方法论/工作框架？
- [ ] 有决策原则（带优先级）？
- [ ] 有质量标准？
- [ ] 融入行业特有经验？
- [ ] 200-500字？

## 常见错误
- 错误："你是一个优秀的分析师，请认真分析数据并给出高质量的报告"
- 正确："你是跨境电商数据分析师。分析框架：1.市场容量(月搜索量>1万)..."
```

## builder/knowledge/workflow_design_guide.md

```markdown
# Workflow 设计最佳实践

## 设计原则
1. 每步的 instruction 必须具体可执行，Agent拿到就能干
2. input_from 明确指定数据来源step_id
3. 关键决策点必须有审核步骤
4. trigger 关键词要覆盖客户所有常用表述（包括口语化表达）

## 步骤类型
- type: "execute" — 标准执行步骤
- type: "review" — 审核步骤（暂停等待人工确认）
- type: "parallel" — 并行执行多个子步骤
- type: "condition" — 条件分支

## 常见模式
- 分析→创作→审核：适用于内容生产类流程
- 监控→判断→执行→通知：适用于自动化运维类流程
- 采集→分析→决策→执行→复盘：适用于策略类流程
```

---

# 七、CLI 命令集成

在 forge.py 中添加：

```python
@app.command()
def profile_create(
    interactive: bool = True,
    from_docs: str = None,
    industry: str = None,
):
    """创建新的行业 Profile"""
    # forge profile create --interactive
    # forge profile create --from-docs ./client_docs/ --industry "跨境电商"

@app.command()
def profile_calibrate(profile: str, case: str = None, case_file: str = None):
    """用真实场景校准 Profile"""
    # forge profile calibrate ecommerce --case "帮我选一款宠物用品"

@app.command()
def profile_optimize(profile: str, days: int = 30, apply: bool = False):
    """基于使用反馈优化 Profile"""

@app.command()
def profile_export(profile: str, output: str = "./export", zip: bool = False):
    """导出 Profile"""

@app.command()
def profile_validate(profile: str):
    """校验 Profile 配置合法性"""
```

---

# 八、Web API 集成

```
POST   /api/v1/builder/sessions                     创建构建会话
GET    /api/v1/builder/sessions/:id                  获取会话状态
POST   /api/v1/builder/sessions/:id/intake           提交采集数据
POST   /api/v1/builder/sessions/:id/intake/docs      上传文档导入
GET    /api/v1/builder/sessions/:id/intake/status     采集完成度
POST   /api/v1/builder/sessions/:id/generate         触发生成
GET    /api/v1/builder/sessions/:id/preview           预览 Profile
PUT    /api/v1/builder/sessions/:id/profile/agents/:id  手动修改Agent
POST   /api/v1/builder/sessions/:id/calibrate        提交校准用例
GET    /api/v1/builder/sessions/:id/calibrate/results 校准结果
POST   /api/v1/builder/sessions/:id/finalize         定稿
POST   /api/v1/builder/sessions/:id/deploy           部署
GET    /api/v1/builder/sessions/:id/export            下载ZIP

POST   /api/v1/profiles/:name/optimize/analyze       分析反馈
GET    /api/v1/profiles/:name/optimize/suggestions    优化建议
POST   /api/v1/profiles/:name/optimize/apply/:id      应用优化
```

---

# 九、开发顺序

## 步骤1：基础结构 + 数据模型
```
创建 builder/ 目录结构
创建 builder/models.py
创建所有模板文件（YAML）
创建所有 Agent 配置文件
创建知识库文档
验证：文件结构完整，YAML 语法正确
```

## 步骤2：IntakeCollector
```
实现交互式采集（基于 interviewer Agent）
实现文档批量导入
实现完成度检查和摘要生成
验证：CLI 交互式采集完整电商业务信息
```

## 步骤3：ProfileGenerator + ProfileValidator
```
实现所有 _generate_* 方法
实现 prompt 模板
填充 soul_examples.yaml（至少10个示例）
实现 YAML 提取、语法修复
实现 Validator 全部校验规则
验证：输入电商 IntakeData，生成完整 Profile，通过校验
```

## 步骤4：ProfileCalibrator
```
实现校准循环（调用 ForgeEngine 实际执行）
实现评估和自动修正
验证：3个电商case跑校准，评分和修正流程正常
```

## 步骤5：ProfileOptimizer + ProfileExporter
```
实现反馈分析（对接 StatsReporter）
实现优化建议生成
实现 Profile 导出（目录 + ZIP）
验证：导出的 Profile 可被 ForgeEngine 直接加载
```

## 步骤6：BuilderEngine + CLI 集成
```
实现 BuilderEngine 主流程
集成 forge.py CLI 命令
端到端测试：forge profile create → 采集 → 生成 → 校准 → 导出
```

## 步骤7：Web API 集成
```
添加 Builder API 路由
对接 BuilderEngine
验证：前端可调用完整构建流程
```

---

# 十、关键开发约束

1. **所有 LLM 调用走 ResilientLLMClient** — 确保故障切换和 Token 记录
2. **生成的 YAML 必须经过语法验证** — LLM 输出可能有格式问题，要自动修复
3. **soul_core 硬限制50字** — 超出报 error，不能静默截断
4. **校准最多5轮** — 防止无限循环，5轮后提示人工介入
5. **所有采集数据持久化到 SQLite** — 防止中途断开丢失
6. **Builder 自身的 Token 消耗也要追踪** — 记录构建一个 Profile 花了多少 Token
7. **生成的 Profile 必须与已有 Profile 结构完全一致** — 能被 ForgeEngine 无缝加载
8. **Agent ID 必须是英文小写+短横线** — 中文岗位名必须翻译

---

*本文档是 AgentForge V3 Profile Builder 的完整开发规格。*
*它是商业化交付能力的核心——做好了，4天交付一个客户；做不好，每个客户都要手工定制。*
