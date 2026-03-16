# AgentForge V3.2 — Agent 自主能力增强设计与开发指南

## 给 Claude Code 的说明

> 本文档为 AgentForge 的增量迭代，在现有架构上增强 Agent 的四项自主能力：
> 1. 主动写入记忆（Agent 能主动记录洞察，而非被动提取）
> 2. 自我进化（Agent 能积累和应用个人最佳实践）
> 3. 操作分级（按操作类型而非关键词判断安全等级）
> 4. 记忆提炼（定期将原始记录提炼为结构化智慧）
>
> 这四项能力不改变现有架构，而是在现有模块上做增量增强。
> 依赖：V3 核心引擎 + V3.1 Soul重设计已完成。

---

# 一、背景：从"被管理的工具"到"有自主性的协作者"

当前 AgentForge 的 Agent 像一个**听话但被动的员工**：

- 记忆是系统从对话中自动提取的 → Agent 不能主动说"这个发现很重要，我要记住"
- Soul 和配置是固定的 → Agent 做了100次选品分析后依然用同一套方法论，不会进化
- 安全判断基于关键词匹配 → 系统不理解"读文件"和"删文件"的风险差异
- 记忆只有存入没有提炼 → 短期记忆堆积，没有"回顾总结"机制，老记忆慢慢被遗忘

我们要让 Agent 变成一个**有自我意识的专业人士**：会主动记笔记、会从经验中学习、理解不同操作的后果、会定期复盘总结。

---

# 二、能力 1：主动写入记忆

## 2.1 设计理念

当前记忆写入流程：
```
Agent执行任务 → 产生输出 → MemoryManager被动提取重要信息 → 写入记忆
```

问题：MemoryManager 的"重要性判断"是事后的、基于规则的（关键词匹配、长度阈值等），经常错过 Agent 在推理过程中产生的隐性洞察。

新增流程：
```
Agent执行任务 → 推理过程中产生洞察 → Agent主动调用 memory_write → 直接写入记忆
                                                                  ↓
                                    同时 MemoryManager 继续被动提取（两条路径并存）
```

## 2.2 实现方案

### 新增内置工具：memory_write

```python
# tools/builtin/memory_write.py

class MemoryWriteTool:
    """
    Agent 主动写入记忆的工具。
    
    与 MemoryManager 被动提取的区别：
    - 被动提取：系统从Agent输出中自动识别重要信息
    - 主动写入：Agent在推理过程中自己决定什么值得记住
    
    主动写入的记忆会带有 source="agent_initiative" 标记，
    在后续检索中优先级高于被动提取的记忆。
    """
    
    name = "memory_write"
    description = """主动记录一条重要信息到记忆系统。
    当你在工作中发现了值得长期记住的洞察、规律、教训或决策依据时，使用此工具记录。
    不要记录琐碎信息（如"用户说了你好"），只记录对未来工作有参考价值的内容。"""
    
    parameters = {
        "content": {
            "type": "string",
            "description": "要记录的内容。简洁明确，一条记忆一个主题。",
            "required": True
        },
        "category": {
            "type": "string",
            "description": "记忆分类",
            "enum": [
                "insight",      # 业务洞察（如"该品类的评价中差评集中在包装"）
                "lesson",       # 经验教训（如"深度分析报告需要用opus模型才能保证质量"）
                "decision",     # 重要决策及理由（如"放弃该产品因为利润率<15%"）
                "preference",   # 用户偏好（如"用户喜欢表格形式的分析报告"）
                "pattern",      # 发现的规律（如"周三的广告CPC通常比周一低20%"）
                "warning",      # 警告/避坑（如"该供应商的交期经常延迟3天"）
            ],
            "required": True
        },
        "scope": {
            "type": "string",
            "description": "记忆可见范围",
            "enum": ["private", "squad", "org"],
            "default": "private"
        },
        "importance": {
            "type": "string",
            "description": "重要程度",
            "enum": ["low", "medium", "high", "critical"],
            "default": "medium"
        },
        "related_to": {
            "type": "string",
            "description": "关联的实体（产品名、客户名、项目名等），可选",
            "required": False
        }
    }
    
    async def execute(self, content: str, category: str,
                      scope: str = "private", importance: str = "medium",
                      related_to: str = None,
                      # 以下由系统自动注入
                      agent_id: str = None, mission_id: str = None) -> dict:
        """
        写入记忆。
        
        流程：
        1. 验证 content 非空且长度合理（10-500字）
        2. 查重：语义检索是否已有高度相似的记忆（余弦相似度>0.9则跳过）
        3. 写入 MemoryStore（带 source="agent_initiative" 标记）
        4. 同时写入向量索引（ChromaDB）用于后续语义检索
        5. 返回写入结果
        """
        from memory.store import MemoryStore
        
        # 查重
        existing = await MemoryStore.semantic_search(
            query=content, agent_id=agent_id, top_k=1
        )
        if existing and existing[0].similarity > 0.9:
            return {
                "success": False,
                "reason": "similar_exists",
                "existing_memory": existing[0].content[:100]
            }
        
        # 写入
        memory_id = await MemoryStore.write(
            agent_id=agent_id,
            content=content,
            category=category,
            scope=scope,
            importance=importance,
            related_to=related_to,
            source="agent_initiative",   # 标记为主动写入
            mission_id=mission_id,
        )
        
        return {"success": True, "memory_id": memory_id}
```

### 在 ForgeSpirit 中添加主动记忆指引

在 `profiles/_base_spirit.md` 的"关于记忆"部分**追加**：

```markdown
## 关于主动记忆

你有一个 memory_write 工具。当你在工作中发现了值得长期记住的信息时，主动使用它。

什么值得记：
- 你发现的规律（"该品类的退货率与产品重量正相关"）
- 你犯过的错误和教训（"上次用haiku生成的深度分析质量不够"）
- 用户的偏好和习惯（"用户喜欢先看结论再看过程"）
- 重要的决策依据（"放弃A方案因为成本超出预算40%"）
- 其他Agent给你的有价值的反馈

什么不值得记：
- 任务本身的过程记录（系统会自动保存Mission Trace）
- 显而易见的事实（"天空是蓝色的"）
- 一次性的上下文信息（"今天天气不错"）

一条好的记忆是：具体的、有上下文的、对未来工作有参考价值的。
"广告效果不好"是坏记忆。
"该产品在Facebook的25-35岁女性受众中CTR仅0.3%，远低于品类均值1.2%，怀疑是素材风格不匹配"是好记忆。
```

### 记忆检索权重调整

修改 `memory/retriever.py`，主动写入的记忆在检索排序中获得加权：

```python
# memory/retriever.py 修改

def _score_memory(self, memory, query_embedding, now):
    """
    计算记忆的综合得分
    
    得分 = 语义相关性 × 时间衰减 × 重要性权重 × 来源权重
    """
    semantic_score = cosine_similarity(query_embedding, memory.embedding)
    time_decay = self._time_decay(memory.created_at, now)
    
    importance_weight = {
        "low": 0.8, "medium": 1.0, "high": 1.3, "critical": 1.5
    }.get(memory.importance, 1.0)
    
    # 新增：主动写入的记忆权重更高
    source_weight = 1.3 if memory.source == "agent_initiative" else 1.0
    
    return semantic_score * time_decay * importance_weight * source_weight
```

### MemoryStore 数据模型扩展

在 `memory/store.py` 中扩展记忆条目的字段：

```python
# 现有字段基础上新增：

class MemoryEntry:
    id: str
    agent_id: str
    content: str
    embedding: list[float]
    created_at: datetime
    
    # === 新增字段 ===
    category: str          # insight/lesson/decision/preference/pattern/warning
    source: str            # "auto_extract"（被动提取）| "agent_initiative"（主动写入）
    importance: str        # low/medium/high/critical
    scope: str             # private/squad/org
    related_to: str        # 关联实体（可选）
    mission_id: str        # 产生这条记忆的任务ID
    
    # 记忆提炼相关（能力4中使用）
    is_distilled: bool = False        # 是否已被提炼到长期记忆
    distilled_into: str = None        # 提炼后的长期记忆ID
    access_count: int = 0             # 被检索引用的次数
    last_accessed_at: datetime = None # 最近一次被引用的时间
```

SQLite 表结构扩展：
```sql
-- 在现有 memories 表上 ALTER 或重建
ALTER TABLE memories ADD COLUMN category TEXT DEFAULT 'insight';
ALTER TABLE memories ADD COLUMN source TEXT DEFAULT 'auto_extract';
ALTER TABLE memories ADD COLUMN importance TEXT DEFAULT 'medium';
ALTER TABLE memories ADD COLUMN scope TEXT DEFAULT 'private';
ALTER TABLE memories ADD COLUMN related_to TEXT;
ALTER TABLE memories ADD COLUMN mission_id TEXT;
ALTER TABLE memories ADD COLUMN is_distilled INTEGER DEFAULT 0;
ALTER TABLE memories ADD COLUMN distilled_into TEXT;
ALTER TABLE memories ADD COLUMN access_count INTEGER DEFAULT 0;
ALTER TABLE memories ADD COLUMN last_accessed_at TEXT;
```

---

# 三、能力 2：自我进化

## 3.1 设计理念

当前 Agent 的 Soul 是静态的——写好后不会变。一个选品分析师做了100次选品分析后，它的方法论和第1次完全一样。

但真实的专业人士会**从经验中学习**：发现某个方法特别有效，就把它纳入自己的工作习惯；发现某个误区反复出现，就在方法论中加入警告。

我们不直接修改 Soul（那是核心身份，不应频繁变动），而是引入一个新的层：**Personal Playbook（个人经验手册）**。

```
上下文构建：
Level 0: ForgeSpirit精华 + soul_core + 任务指令
Level 1: soul_interface + 相关记忆 + Blackboard + RAG
Level 2: ForgeSpirit完整 + soul_full + 决策链 + 术语表
                                       ↓
                          新增: + Personal Playbook（如果存在）
```

Playbook 是 Agent 在工作中自己积累的经验规则，自动附加在 Level 2 上下文中。它是 Soul 的"实战补丁"——Soul 定义"我是谁"，Playbook 记录"我在实战中学到了什么"。

## 3.2 实现方案

### Personal Playbook 数据模型

```python
# memory/playbook.py

from dataclasses import dataclass, field
from datetime import datetime

@dataclass
class PlaybookEntry:
    """一条经验规则"""
    id: str
    agent_id: str
    
    # 规则内容
    rule: str                       # 经验规则，一句话描述
    context: str                    # 什么场景下适用
    evidence: list[str]             # 支撑这条规则的具体案例（mission_id列表）
    
    # 元数据
    created_at: datetime
    updated_at: datetime
    confidence: float               # 置信度 0-1（基于成功应用次数）
    applied_count: int = 0          # 被应用的次数
    success_count: int = 0          # 应用后结果为正面的次数
    
    # 状态
    status: str = "active"          # active / deprecated / merged


class PersonalPlaybook:
    """Agent 个人经验手册"""
    
    MAX_ENTRIES = 20                # 每个Agent最多20条规则（控制Token）
    CONFIDENCE_THRESHOLD = 0.6      # 低于此置信度的规则不注入上下文
    
    def __init__(self, agent_id: str, db_path: str):
        self.agent_id = agent_id
        # SQLite 存储
    
    async def get_active_rules(self) -> list[PlaybookEntry]:
        """获取所有活跃且置信度达标的规则，按置信度降序"""
        # SELECT * FROM playbook 
        # WHERE agent_id=? AND status='active' AND confidence >= ?
        # ORDER BY confidence DESC
        pass
    
    async def add_rule(self, rule: str, context: str, 
                       evidence_mission_id: str) -> PlaybookEntry:
        """
        新增一条经验规则。
        
        流程：
        1. 查重：语义相似度>0.85的已有规则 → 合并而非新增
        2. 如果已达MAX_ENTRIES上限 → 替换置信度最低的规则
        3. 初始置信度 = 0.5（需要更多证据验证）
        """
        pass
    
    async def record_application(self, entry_id: str, was_successful: bool):
        """
        记录一条规则被应用的结果。
        
        更新：
        - applied_count += 1
        - success_count += 1 (如果成功)
        - confidence = success_count / applied_count
        - 如果 applied_count >= 5 且 confidence < 0.3 → 标记为 deprecated
        """
        pass
    
    async def merge_similar(self):
        """
        合并语义相似的规则。
        两条规则相似度>0.85 → 调用LLM合并为一条 → 保留较高置信度。
        定期在记忆提炼任务中执行（能力4）。
        """
        pass
    
    def format_for_context(self, rules: list[PlaybookEntry]) -> str:
        """
        将规则列表格式化为上下文注入文本。
        
        输出格式：
        ---
        ## 我的实战经验（从工作中积累）
        
        - [高置信] 在分析竞品时，重点看差评而非好评——差评中的高频抱怨点就是差异化机会
          (验证5次，成功4次)
        - [中置信] Facebook广告在周三投放的CPC通常低于周一20%左右
          (验证3次，成功2次)
        ---
        """
        if not rules:
            return ""
        
        lines = ["\n## 我的实战经验（从工作中积累）\n"]
        for r in rules:
            confidence_label = "高置信" if r.confidence >= 0.8 else "中置信"
            lines.append(
                f"- [{confidence_label}] {r.rule}\n"
                f"  (验证{r.applied_count}次，成功{r.success_count}次)"
            )
        return "\n".join(lines)
```

### 经验规则的生成时机

Agent 不需要每次任务都生成规则。在以下时机触发：

```python
# core/quality.py 中的 Quality Gate 扩展

class QualityGate:
    async def evaluate(self, step_result, ...):
        # ... 现有评估逻辑 ...
        
        # === 新增：经验规则提取 ===
        # 条件：Quality Gate 评分 >= 8（高质量）或 < 4（明显失败）
        if score >= 8:
            await self._try_extract_positive_rule(step_result, agent_id)
        elif score < 4:
            await self._try_extract_negative_rule(step_result, agent_id, feedback)
    
    async def _try_extract_positive_rule(self, result, agent_id):
        """
        从高质量输出中提取正面规则。
        
        调用 LLM（Haiku，低成本）：
        "以下任务获得了高评分。分析其中是否有值得记录的方法论或技巧。
         如果有，用一句话总结为一条可复用的规则。
         如果只是常规完成没有特别之处，回复 NONE。
         
         任务：{instruction}
         输出：{output_summary}
         评分：{score}"
        
        如果回复不是NONE → 调用 playbook.add_rule()
        """
        pass
    
    async def _try_extract_negative_rule(self, result, agent_id, feedback):
        """
        从失败中提取避坑规则。
        
        调用 LLM（Haiku）：
        "以下任务失败了。分析失败原因，提炼一条简短的避坑规则。
         
         任务：{instruction}
         输出：{output_summary}
         失败原因/反馈：{feedback}"
        
        → 调用 playbook.add_rule(category="warning")
        """
        pass
```

### ContextBuilder 集成

修改 `core/context.py`，在 Level 2 中注入 Playbook：

```python
# core/context.py 修改

async def build_level2(self, agent, mission, context):
    """Level 2 深度层"""
    spirit_full = self._load_spirit_full()
    
    # 新增：加载 Personal Playbook
    from memory.playbook import PersonalPlaybook
    playbook = PersonalPlaybook(agent.agent_id, self.db_path)
    active_rules = await playbook.get_active_rules()
    playbook_text = playbook.format_for_context(active_rules) if active_rules else ""
    
    return (
        f"{spirit_full}\n\n"
        f"{agent.soul_full}\n\n"
        f"{playbook_text}\n\n"          # 新增
        f"{context.decision_history}\n\n"
        f"{context.glossary}"
    )
```

### 配置调整

```yaml
# config/forge.yaml

context:
  level2_max_tokens: 4000     # 从3500再调整为4000，容纳Playbook（~200-400 tokens）

playbook:
  enabled: true
  max_entries_per_agent: 20   # 每Agent最多20条规则
  confidence_threshold: 0.6   # 注入上下文的最低置信度
  extraction_enabled: true    # 是否从Quality Gate自动提取规则
  extraction_model: "haiku"   # 提取规则用的模型（低成本）
```

---

# 四、能力 3：操作分级

## 4.1 设计理念

当前 Guardrails 的审批触发主要基于**关键词匹配**：

```yaml
# 现有方式
approval_triggers:
  - "定价"
  - "合同"
  - "退款"
```

问题：只看输出内容有没有触发词，不看 Agent **正在做什么操作**。同样是调用 shell_executor，`ls /tmp` 和 `rm -rf /tmp/*` 的风险天壤之别。

新增一层：**操作风险分级（Operation Risk Grading）**。对每个工具调用进行实时风险评估，根据风险等级决定是直接执行、记录日志、还是需要审批。

## 4.2 风险等级定义

```
Level 0 — 安全（自由执行，无需记录）
  ├ 读取文件内容
  ├ 搜索知识库
  ├ 查询记忆
  ├ 读取Blackboard
  └ 语义检索

Level 1 — 低风险（自由执行，记录日志）
  ├ 写入记忆（memory_write）
  ├ 写入Blackboard
  ├ 调用LLM生成文本
  ├ 执行只读shell命令（ls, cat, grep, find, git status, npm list等）
  └ 创建新文件

Level 2 — 中风险（执行前后记录，按规则可能需审批）
  ├ 修改已有文件
  ├ 执行写入型shell命令（git add, git commit, npm install等）
  ├ 调用外部API（非破坏性，如查询接口）
  ├ 发送内部通知（飞书群消息）
  └ 调用claude_code工具

Level 3 — 高风险（必须审批）
  ├ 删除文件
  ├ 执行破坏型shell命令（rm, drop, truncate等）
  ├ 发送外部通信（邮件、社媒发布、客户回复）
  ├ 修改系统配置
  ├ 调用支付/财务相关API
  └ 执行数据库写操作

Level 4 — 禁止（直接拒绝）
  ├ 访问/修改AgentForge自身代码
  ├ 执行已知危险命令（rm -rf /, fork bomb等）
  ├ 访问白名单外的文件路径
  └ 尝试提升自身权限
```

## 4.3 实现方案

### 操作风险评估器

```python
# guardrails/risk_grader.py

import re
from typing import Optional
from dataclasses import dataclass

@dataclass
class RiskAssessment:
    """风险评估结果"""
    level: int              # 0-4
    label: str              # "safe" / "low" / "medium" / "high" / "forbidden"
    reason: str             # 评估理由
    requires_approval: bool
    requires_logging: bool

class OperationRiskGrader:
    """操作风险分级评估器"""
    
    # === Level 4: 禁止的操作模式 ===
    FORBIDDEN_PATTERNS = [
        r"rm\s+-rf\s+/",
        r"rm\s+-rf\s+~",
        r"mkfs\.",
        r"dd\s+if=",
        r":\(\)\{.*\|.*&\}\;",      # fork bomb
        r"chmod\s+-R\s+777\s+/",
        r"curl.*\|\s*sh",
        r"wget.*\|\s*sh",
        r"eval\s*\(",
        r"__import__\(",
    ]
    
    # === Level 3: 高风险操作模式 ===
    HIGH_RISK_PATTERNS = {
        "shell_executor": [
            r"\brm\b",
            r"\bdrop\b",
            r"\btruncate\b",
            r"\bdelete\b.*\bfrom\b",
            r"\bgit\s+push\b",
            r"\bgit\s+force\b",
            r"\bnpm\s+publish\b",
            r"\bpip\s+uninstall\b",
        ],
        "file_ops": [
            r"delete",
            r"remove",
        ],
    }
    
    # === Level 2: 中风险操作 ===
    MEDIUM_RISK_TOOLS = {
        "claude_code",          # 代码修改
        "shell_executor",       # 非只读shell（默认，可被降级为Level 1）
        "http_request",         # 外部API调用
        "file_ops:write",       # 文件写入
        "file_ops:modify",      # 文件修改
    }
    
    # === Level 1: 低风险只读shell命令 ===
    READONLY_SHELL_PATTERNS = [
        r"^ls\b", r"^cat\b", r"^head\b", r"^tail\b",
        r"^grep\b", r"^find\b", r"^wc\b", r"^echo\b",
        r"^pwd\b", r"^whoami\b", r"^date\b", r"^which\b",
        r"^git\s+status\b", r"^git\s+log\b", r"^git\s+diff\b",
        r"^npm\s+list\b", r"^pip\s+list\b", r"^pip\s+show\b",
        r"^python\s+-c\s+['\"]import", # 简单python查询
    ]
    
    # === Level 0: 安全工具 ===
    SAFE_TOOLS = {
        "memory_read", "memory_search",
        "knowledge_search",
        "blackboard_read",
        "file_ops:read",
    }
    
    def assess(self, tool_name: str, parameters: dict, 
               agent_permission_level: int = 1) -> RiskAssessment:
        """
        评估一次工具调用的风险等级。
        
        Args:
            tool_name: 工具名称
            parameters: 工具参数
            agent_permission_level: Agent的权限等级 (1=基础, 2=负责人, 3=CEO)
        """
        
        # 提取用于模式匹配的文本
        match_text = self._extract_match_text(tool_name, parameters)
        
        # Level 4: 禁止
        for pattern in self.FORBIDDEN_PATTERNS:
            if re.search(pattern, match_text, re.IGNORECASE):
                return RiskAssessment(
                    level=4, label="forbidden",
                    reason=f"匹配禁止操作模式: {pattern}",
                    requires_approval=False,  # 直接拒绝，不进入审批
                    requires_logging=True
                )
        
        # Level 3: 高风险
        if tool_name in self.HIGH_RISK_PATTERNS:
            for pattern in self.HIGH_RISK_PATTERNS[tool_name]:
                if re.search(pattern, match_text, re.IGNORECASE):
                    # permission_level 3 (CEO) 可以降级为 Level 2
                    if agent_permission_level >= 3:
                        return RiskAssessment(
                            level=2, label="medium",
                            reason=f"高风险操作，CEO权限自动降级为中风险",
                            requires_approval=False,
                            requires_logging=True
                        )
                    return RiskAssessment(
                        level=3, label="high",
                        reason=f"匹配高风险操作模式: {pattern}",
                        requires_approval=True,
                        requires_logging=True
                    )
        
        # Level 3: 外部通信类工具
        if tool_name in ("email_send", "feishu_send_external", 
                         "social_publish", "customer_reply"):
            return RiskAssessment(
                level=3, label="high",
                reason="外部通信操作需要审批",
                requires_approval=True,
                requires_logging=True
            )
        
        # Level 0: 安全工具
        if tool_name in self.SAFE_TOOLS:
            return RiskAssessment(
                level=0, label="safe",
                reason="只读操作",
                requires_approval=False,
                requires_logging=False
            )
        
        # Level 1: 只读shell命令
        if tool_name == "shell_executor":
            command = parameters.get("command", "")
            for pattern in self.READONLY_SHELL_PATTERNS:
                if re.match(pattern, command.strip()):
                    return RiskAssessment(
                        level=1, label="low",
                        reason="只读shell命令",
                        requires_approval=False,
                        requires_logging=True
                    )
        
        # Level 2: 中风险工具
        if tool_name in self.MEDIUM_RISK_TOOLS:
            return RiskAssessment(
                level=2, label="medium",
                reason=f"中风险工具: {tool_name}",
                requires_approval=False,
                requires_logging=True
            )
        
        # 默认: Level 1
        return RiskAssessment(
            level=1, label="low",
            reason="默认低风险",
            requires_approval=False,
            requires_logging=True
        )
    
    def _extract_match_text(self, tool_name: str, parameters: dict) -> str:
        """提取用于模式匹配的文本"""
        texts = [tool_name]
        for key, value in parameters.items():
            if isinstance(value, str):
                texts.append(value)
        return " ".join(texts)
```

### 集成到工具执行流程

修改 `tools/provider.py`（或工具执行入口）：

```python
# tools/provider.py 修改

from guardrails.risk_grader import OperationRiskGrader, RiskAssessment

class ToolProvider:
    def __init__(self):
        self.risk_grader = OperationRiskGrader()
    
    async def execute_tool(self, tool_name: str, parameters: dict,
                           agent_id: str, agent_permission_level: int,
                           mission_id: str) -> dict:
        """
        执行工具调用（带风险评估）
        """
        # Step 1: 风险评估
        assessment = self.risk_grader.assess(
            tool_name, parameters, agent_permission_level
        )
        
        # Step 2: 根据风险等级处理
        if assessment.level == 4:
            # 禁止：直接拒绝
            await self._log_operation(agent_id, tool_name, parameters, 
                                      assessment, "BLOCKED")
            return {"error": f"操作被禁止: {assessment.reason}"}
        
        if assessment.requires_approval:
            # 高风险：进入审批流程
            await self._log_operation(agent_id, tool_name, parameters,
                                      assessment, "AWAITING_APPROVAL")
            approval_result = await self._request_approval(
                agent_id=agent_id,
                operation=f"{tool_name}({parameters})",
                reason=assessment.reason,
                mission_id=mission_id,
            )
            if not approval_result.approved:
                return {"error": "操作被拒绝", "reason": approval_result.comment}
        
        # Step 3: 执行
        if assessment.requires_logging:
            await self._log_operation(agent_id, tool_name, parameters,
                                      assessment, "EXECUTING")
        
        result = await self._do_execute(tool_name, parameters)
        
        if assessment.requires_logging:
            await self._log_operation(agent_id, tool_name, parameters,
                                      assessment, "COMPLETED", result)
        
        return result
    
    async def _log_operation(self, agent_id, tool_name, parameters,
                              assessment, status, result=None):
        """记录操作日志到SQLite"""
        # INSERT INTO operation_logs 
        # (agent_id, tool_name, parameters, risk_level, risk_label, 
        #  risk_reason, status, result, timestamp)
        pass
    
    async def _request_approval(self, agent_id, operation, reason, mission_id):
        """发起审批请求"""
        # 复用现有的审批机制
        pass
```

### 操作日志表

```sql
CREATE TABLE IF NOT EXISTS operation_logs (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    mission_id TEXT,
    tool_name TEXT NOT NULL,
    parameters TEXT,          -- JSON
    risk_level INTEGER,       -- 0-4
    risk_label TEXT,          -- safe/low/medium/high/forbidden
    risk_reason TEXT,
    status TEXT,              -- EXECUTING/COMPLETED/BLOCKED/AWAITING_APPROVAL
    result TEXT,              -- JSON（仅记录摘要，不记录完整输出）
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX idx_op_logs_agent ON operation_logs(agent_id);
CREATE INDEX idx_op_logs_risk ON operation_logs(risk_level);
CREATE INDEX idx_op_logs_time ON operation_logs(created_at);
```

### Profile 级别覆盖

在 `guardrails_override.yaml` 中支持自定义风险规则：

```yaml
# guardrails_override.yaml 新增

operation_risk_overrides:
  # 将特定工具升级或降级风险等级
  upgrades:                           # 升级为更高风险
    - tool: "shell_executor"
      pattern: "npm install"          # npm install 在生产环境是中风险
      target_level: 2
  
  downgrades:                         # 降级为更低风险
    - tool: "claude_code"
      condition: "permission_level >= 2"   # Tech Lead 使用 claude_code 降为 Level 1
      target_level: 1
  
  # 完全禁止的工具
  forbidden_tools:
    - "database_write"                # 该行业禁止直接写数据库
```

---

# 五、能力 4：记忆提炼

## 5.1 设计理念

当前记忆系统的问题：
- 短期记忆不断堆积，旧的记忆被摘要压缩后信息丢失
- 没有"定期回顾"机制，有价值的洞察可能被压缩掉
- 长期记忆和短期记忆之间没有"提炼"过程

新增的提炼机制：

```
日常任务产生的记忆（短期记忆，大量、琐碎、原始）
    │
    │  定期（每天/每周由 Heartbeat 触发）
    ▼
记忆提炼任务（LLM 分析）
    │
    ├─→ 重要洞察 → 提升为长期记忆（高权重）
    ├─→ 重复模式 → 合并为经验规则（写入 Playbook）
    ├─→ 过时信息 → 标记为已过期（降低检索权重）
    └─→ 矛盾信息 → 标记冲突 → 上报人工判断
```

## 5.2 实现方案

### 记忆提炼器

```python
# memory/distiller.py

from datetime import datetime, timedelta

class MemoryDistiller:
    """
    记忆提炼器
    
    定期回顾短期记忆，提炼有价值的内容到长期记忆，
    合并重复模式到Playbook，标记过时和矛盾信息。
    """
    
    def __init__(self, llm_client, memory_store, playbook_manager):
        self.llm = llm_client
        self.store = memory_store
        self.playbook = playbook_manager
    
    async def distill_agent_memories(self, agent_id: str, 
                                      days: int = 7) -> dict:
        """
        对一个Agent的最近N天记忆进行提炼。
        
        Returns:
            {
                "promoted": int,        # 提升为长期记忆的数量
                "merged_to_playbook": int,  # 合并为经验规则的数量
                "marked_expired": int,  # 标记过期的数量
                "conflicts_found": int, # 发现的矛盾数量
                "report": str,          # 提炼报告（Markdown）
            }
        """
        # Step 1: 获取待提炼的记忆
        cutoff = datetime.utcnow() - timedelta(days=days)
        recent_memories = await self.store.get_memories(
            agent_id=agent_id,
            since=cutoff,
            is_distilled=False,   # 只看未提炼过的
            limit=100
        )
        
        if not recent_memories:
            return {"promoted": 0, "merged_to_playbook": 0, 
                    "marked_expired": 0, "conflicts_found": 0,
                    "report": "没有需要提炼的记忆。"}
        
        # Step 2: 分批发给 LLM 分析
        results = await self._analyze_memories(agent_id, recent_memories)
        
        # Step 3: 执行提炼操作
        stats = {
            "promoted": 0, "merged_to_playbook": 0,
            "marked_expired": 0, "conflicts_found": 0
        }
        
        for action in results:
            if action["type"] == "promote":
                await self._promote_to_longterm(action)
                stats["promoted"] += 1
                
            elif action["type"] == "merge_to_playbook":
                await self._merge_to_playbook(agent_id, action)
                stats["merged_to_playbook"] += 1
                
            elif action["type"] == "expire":
                await self._mark_expired(action)
                stats["marked_expired"] += 1
                
            elif action["type"] == "conflict":
                await self._flag_conflict(action)
                stats["conflicts_found"] += 1
        
        # Step 4: 生成报告
        stats["report"] = self._generate_report(agent_id, stats, results)
        
        return stats
    
    async def _analyze_memories(self, agent_id: str, 
                                 memories: list) -> list[dict]:
        """
        调用 LLM 分析记忆列表。
        
        使用 Haiku（低成本），分批处理（每批最多20条）。
        """
        # 格式化记忆为文本
        memory_text = "\n".join([
            f"[{m.id}] ({m.category}, {m.created_at.strftime('%m-%d')}) {m.content}"
            for m in memories
        ])
        
        prompt = f"""你是一个记忆管理专家。请分析以下Agent的近期记忆条目，对每一条做出判断。

## 记忆条目
{memory_text}

## 判断规则
对每条记忆，选择一个操作：

1. **promote** — 有长期参考价值的洞察或决策依据。提炼为一句精简的长期记忆。
2. **merge_to_playbook** — 是可复用的经验规则或工作方法。提炼为一条规则。
3. **expire** — 已过时、一次性的上下文信息、或无参考价值的内容。
4. **conflict** — 与其他记忆矛盾，需要人工判断。
5. **keep** — 保持原样，暂不处理（信息还太新，需要更多数据验证）。

## 输出格式（严格JSON数组）
[
  {{"memory_id": "xxx", "type": "promote", "distilled": "提炼后的精简表述"}},
  {{"memory_id": "yyy", "type": "merge_to_playbook", "rule": "经验规则表述", "context": "适用场景"}},
  {{"memory_id": "zzz", "type": "expire", "reason": "过期原因"}},
  {{"memory_id": "aaa", "type": "conflict", "conflicts_with": "bbb", "description": "矛盾描述"}},
  {{"memory_id": "ccc", "type": "keep"}}
]

只输出JSON，不要其他文字。"""
        
        response = await self.llm.generate(
            prompt=prompt,
            model="haiku",
            temperature=0.2
        )
        
        # 解析JSON
        import json
        try:
            actions = json.loads(response)
            return [a for a in actions if a.get("type") != "keep"]
        except json.JSONDecodeError:
            # 解析失败，返回空（下次再尝试）
            return []
    
    async def _promote_to_longterm(self, action: dict):
        """提升为长期记忆"""
        memory_id = action["memory_id"]
        distilled_content = action["distilled"]
        
        # 创建长期记忆条目
        lt_id = await self.store.write(
            content=distilled_content,
            category="distilled",
            source="distillation",
            importance="high",
            # 继承原记忆的其他属性
        )
        
        # 标记原记忆为已提炼
        await self.store.update(memory_id, {
            "is_distilled": True,
            "distilled_into": lt_id
        })
    
    async def _merge_to_playbook(self, agent_id: str, action: dict):
        """合并为经验规则"""
        await self.playbook.add_rule(
            agent_id=agent_id,
            rule=action["rule"],
            context=action.get("context", ""),
            evidence_mission_id=None  # 从记忆提炼的，无直接mission_id
        )
        
        # 标记原记忆
        await self.store.update(action["memory_id"], {
            "is_distilled": True
        })
    
    async def _mark_expired(self, action: dict):
        """标记过期"""
        await self.store.update(action["memory_id"], {
            "importance": "low",  # 降低重要性而非删除
            "is_distilled": True
        })
    
    async def _flag_conflict(self, action: dict):
        """标记矛盾"""
        # 记录冲突到专门的冲突表，等待人工裁决
        # 或推送到审批队列
        pass
    
    def _generate_report(self, agent_id, stats, results) -> str:
        """生成提炼报告"""
        return (
            f"## {agent_id} 记忆提炼报告\n\n"
            f"- 提升为长期记忆: {stats['promoted']} 条\n"
            f"- 合并为经验规则: {stats['merged_to_playbook']} 条\n"
            f"- 标记过期: {stats['marked_expired']} 条\n"
            f"- 发现矛盾: {stats['conflicts_found']} 条\n"
        )
```

### Heartbeat 集成

在每个行业 Profile 的 `heartbeats.yaml` 中添加记忆提炼定时任务：

```yaml
# heartbeats.yaml 新增

heartbeats:
  # ... 现有定时任务 ...
  
  - name: "memory_distillation"
    display_name: "记忆提炼"
    cron: "0 2 * * *"           # 每天凌晨2点执行（低峰期）
    agent: "ceo"                # 由CEO Agent执行（有全局视角）
    instruction: |
      执行今天的记忆提炼任务：
      1. 对每个Agent的最近7天记忆进行分析
      2. 提炼有价值的洞察到长期记忆
      3. 合并发现的规律到各Agent的个人经验手册
      4. 标记过时信息
      5. 如果发现矛盾记忆，记录到审批队列
      6. 生成提炼报告
    enabled: true
    
  - name: "playbook_review"
    display_name: "经验手册审查"
    cron: "0 3 * * 0"           # 每周日凌晨3点
    agent: "ceo"
    instruction: |
      审查所有Agent的个人经验手册：
      1. 检查置信度<0.3的规则，考虑移除
      2. 检查语义相似的规则，合并重复
      3. 检查长期未被引用的规则（>30天），降低优先级
      4. 生成审查报告
    enabled: true
```

### 记忆提炼的触发集成

在 ForgeEngine 中注册提炼任务的执行器：

```python
# core/engine.py 中添加

class ForgeEngine:
    async def run_memory_distillation(self):
        """执行记忆提炼（由Heartbeat触发）"""
        from memory.distiller import MemoryDistiller
        distiller = MemoryDistiller(self.llm_client, self.memory_store, 
                                     self.playbook_manager)
        
        all_reports = []
        for agent in self.get_all_agents():
            result = await distiller.distill_agent_memories(agent.agent_id)
            all_reports.append(result["report"])
        
        # 汇总报告推送（通过WebSocket和飞书）
        full_report = "\n\n".join(all_reports)
        await self._emit("memory_distillation_complete", {
            "report": full_report
        })
        
        return full_report
```

---

# 六、开发顺序

## Step 1: 数据模型扩展 [0.5天]

```
1. 扩展 memory/store.py 的 MemoryEntry 模型（新增字段）
2. 执行 SQLite ALTER TABLE（或重建表）
3. 创建 operation_logs 表
4. 创建 playbook 表
5. 验证：所有表可正常读写
```

## Step 2: 主动写入记忆 [0.5天]

```
1. 创建 tools/builtin/memory_write.py — MemoryWriteTool
2. 在工具注册表中注册
3. 修改 memory/retriever.py — 加入 source_weight 加权
4. 在 _base_spirit.md 中追加主动记忆指引
5. 验证：Agent 在执行任务时能调用 memory_write，记忆可被后续检索命中
```

## Step 3: 操作分级 [1天]

```
1. 创建 guardrails/risk_grader.py — OperationRiskGrader
2. 修改 tools/provider.py — 在 execute_tool 中集成风险评估
3. 在 guardrails_override.yaml 中支持 operation_risk_overrides
4. 创建操作日志记录逻辑
5. 验证：
   - Level 0 操作直接执行无日志
   - Level 1 操作执行并记录日志
   - Level 3 操作触发审批
   - Level 4 操作直接拒绝
   - Profile级别覆盖生效
```

## Step 4: 自我进化 [1天]

```
1. 创建 memory/playbook.py — PersonalPlaybook
2. 修改 core/quality.py — Quality Gate 中添加规则提取逻辑
3. 修改 core/context.py — Level 2 注入 Playbook
4. 更新 config/forge.yaml — playbook 配置项
5. 验证：
   - Quality Gate 高评分任务后自动提取正面规则
   - Quality Gate 低评分任务后自动提取避坑规则
   - Playbook 规则出现在 Level 2 上下文中
   - 置信度低于阈值的规则不注入
```

## Step 5: 记忆提炼 [1天]

```
1. 创建 memory/distiller.py — MemoryDistiller
2. 在所有行业 heartbeats.yaml 中添加 memory_distillation 和 playbook_review 任务
3. 在 ForgeEngine 中注册提炼任务执行器
4. 验证：
   - 手动触发提炼任务，确认记忆被正确分类
   - promote 的记忆出现在长期记忆中
   - merge_to_playbook 的记忆出现在 Playbook 中
   - 过期记忆的检索权重降低
   - 提炼报告格式正确
```

## Step 6: 集成测试 [0.5天]

```
端到端场景验证：
1. Agent 执行3个选品分析任务
2. 过程中 Agent 主动写入2条记忆（使用memory_write）
3. Quality Gate 从高分任务中自动提取1条经验规则到Playbook
4. 第4个任务的 Level 2 上下文中出现了 Playbook 规则
5. 触发记忆提炼，确认短期记忆被正确提炼
6. 在任务中 Agent 尝试执行 rm 命令 → 触发 Level 3 审批
7. Agent 尝试执行 rm -rf / → Level 4 直接拒绝
```

---

# 七、验收标准

## 主动写入记忆
- [ ] memory_write 工具已注册且可被 Agent 调用
- [ ] Agent 在执行复杂任务时至少主动写入 1 条记忆
- [ ] 主动写入的记忆在后续检索中优先级高于被动提取
- [ ] 语义查重生效（相似度>0.9 的记忆不重复写入）
- [ ] ForgeSpirit 中的主动记忆指引已生效

## 自我进化
- [ ] Playbook 表已创建，CRUD 正常
- [ ] Quality Gate 在高分/低分时自动提取经验规则
- [ ] Level 2 上下文中包含 Playbook 规则（置信度达标时）
- [ ] Playbook 规则数不超过 MAX_ENTRIES
- [ ] 低置信度规则（applied>=5, confidence<0.3）自动标记 deprecated

## 操作分级
- [ ] OperationRiskGrader 可正确评估所有内置工具的风险等级
- [ ] Level 4 操作被直接拒绝
- [ ] Level 3 操作进入审批流程
- [ ] Level 1/2 操作被记录到 operation_logs
- [ ] Level 0 操作无日志无阻碍
- [ ] Profile 级别的 operation_risk_overrides 生效
- [ ] CEO 权限 Agent 的高风险操作自动降级

## 记忆提炼
- [ ] MemoryDistiller 可正确分析和分类记忆
- [ ] Heartbeat 定时触发提炼任务
- [ ] promote 操作正确提升长期记忆
- [ ] merge_to_playbook 操作正确写入 Playbook
- [ ] expire 操作正确降低记忆权重
- [ ] conflict 操作正确标记矛盾
- [ ] 提炼报告格式正确且可推送

---

# 八、配置汇总

以下是本次迭代涉及的所有配置变更：

```yaml
# config/forge.yaml 新增/修改

context:
  level2_max_tokens: 4000             # 从3500调整，容纳Playbook

playbook:
  enabled: true
  max_entries_per_agent: 20
  confidence_threshold: 0.6
  extraction_enabled: true
  extraction_model: "haiku"

memory:
  distillation:
    enabled: true
    cron: "0 2 * * *"                # 每天凌晨2点
    days_to_analyze: 7               # 分析最近7天
    model: "haiku"                   # 低成本模型
  
  active_write:
    enabled: true
    max_per_mission: 5               # 每个任务最多主动写入5条
    dedup_threshold: 0.9             # 语义查重阈值

operation_risk:
  enabled: true
  log_level1: true                   # 是否记录 Level 1 操作日志
  log_level0: false                  # 不记录 Level 0
```

---

# 九、文件变更总表

## 新增文件
```
tools/builtin/memory_write.py         # 主动写入记忆工具
memory/playbook.py                    # Personal Playbook
memory/distiller.py                   # 记忆提炼器
guardrails/risk_grader.py             # 操作风险分级
```

## 修改文件
```
memory/store.py                       # MemoryEntry 模型扩展 + 新字段
memory/retriever.py                   # 检索权重加入 source_weight
core/context.py                       # Level 2 注入 Playbook
core/quality.py                       # Quality Gate 添加规则提取
tools/provider.py                     # 工具执行加入风险评估
tools/registry.py                     # 注册 memory_write 工具
profiles/_base_spirit.md              # 追加主动记忆指引
profiles/*/heartbeats.yaml            # 添加记忆提炼定时任务
profiles/*/guardrails_override.yaml   # 添加 operation_risk_overrides
config/forge.yaml                     # 新增 playbook/distillation/risk 配置
```

---

*本文档为 AgentForge 的 Agent 自主能力增强设计。*
*四项能力让 Agent 从"被管理的工具"升级为"有自我意识的专业人士"。*
*预估开发工作量：4-5 个工作日。*
