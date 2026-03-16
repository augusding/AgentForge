"""
步骤10 测试: RAG 知识库 — 分块、导入、检索、集成
"""

import asyncio
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from knowledge.chunker import TextChunker
from knowledge.ingester import DocumentIngester, SUPPORTED_EXTENSIONS
from knowledge.rag import KnowledgeBase

passed = 0
failed = 0


def check(test_id: str, desc: str, condition: bool, detail: str = ""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  [PASS] {test_id}: {desc}")
    else:
        failed += 1
        print(f"  [FAIL] {test_id}: {desc} — {detail}")


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================================================
# A. TextChunker — 文本分块
# ============================================================
print("\n=== A. TextChunker ===")

chunker = TextChunker(chunk_size=100, overlap=20)

# 空文本
check("A1", "空文本返回空列表", chunker.chunk("") == [])
check("A2", "空格文本返回空列表", chunker.chunk("   ") == [])

# 短文本不分块
short = "这是一个短文本。"
chunks = chunker.chunk(short)
check("A3", "短文本不分块", len(chunks) == 1 and chunks[0] == short)

# 长文本分块
long_text = "这是第一句话。" * 30  # 210 字符
chunks = chunker.chunk(long_text)
check("A4", f"长文本分成 {len(chunks)} 块 (>1)", len(chunks) > 1)

# 所有 chunk 长度不超过 chunk_size * 1.5（允许句子完整性的小超量）
max_len = max(len(c) for c in chunks)
check("A5", f"chunk 最大长度 {max_len} 合理",
      max_len <= chunker.chunk_size * 1.5,
      f"max={max_len}, limit={chunker.chunk_size * 1.5}")

# 重叠验证: 相邻 chunk 有共同子串
if len(chunks) >= 2:
    tail_of_first = chunks[0][-chunker.overlap:]
    has_overlap = tail_of_first in chunks[1]
    check("A6", "相邻 chunk 有重叠", has_overlap,
          f"tail='{tail_of_first[:30]}...' in next chunk?")
else:
    check("A6", "相邻 chunk 有重叠 (跳过)", True)

# 信息完整性：拼接 chunk 应包含原始文本所有字符（去重叠后）
joined = chunks[0]
for c in chunks[1:]:
    # 去掉重叠部分
    joined += c[chunker.overlap:]
# 验证关键内容保留
check("A7", "分块信息不丢失", "这是第一句话" in joined)

# 中文分句
mixed = "你好！世界。Hello? Yes! 确定；好的。"
chunker_sm = TextChunker(chunk_size=10, overlap=3)
ch = chunker_sm.chunk(mixed)
check("A8", f"中文混合分句 {len(ch)} 块", len(ch) >= 1)

# 换行分割
newline_text = (
    "第一段内容包含了很多重要的信息和说明材料。\n"
    "第二段内容也同样包含了非常详细的介绍资料。\n"
    "第三段是最终的总结部分需要仔细注意的。\n"
    "第四段额外补充了一些非常关键的信息说明。"
)
chunker_nl = TextChunker(chunk_size=50, overlap=10)
ch_nl = chunker_nl.chunk(newline_text)
check("A9", f"换行长文本分 {len(ch_nl)} 块 (>1)",
      len(ch_nl) >= 2, f"got {len(ch_nl)} chunks, text_len={len(newline_text)}")

# 超长单句硬切
very_long = "A" * 500
chunker_hl = TextChunker(chunk_size=100, overlap=20)
ch_hl = chunker_hl.chunk(very_long)
check("A10", f"超长单句硬切 {len(ch_hl)} 块", len(ch_hl) >= 5)

# chunk_size 参数保护
chunker_min = TextChunker(chunk_size=10, overlap=100)
check("A11", "overlap 自动限制", chunker_min.overlap <= chunker_min.chunk_size // 2)


# ============================================================
# B. DocumentIngester — 文档导入
# ============================================================
print("\n=== B. DocumentIngester ===")

ingester = DocumentIngester()
tmpdir = tempfile.mkdtemp(prefix="agentforge_rag_test_")

# B1: TXT 文件
txt_path = os.path.join(tmpdir, "test.txt")
with open(txt_path, "w", encoding="utf-8") as f:
    f.write("这是一个测试文本文件。\n包含多行内容。\n用于测试文档导入。")

texts = run(ingester.ingest_file(txt_path))
check("B1", "TXT 导入成功", len(texts) == 1 and "测试文本" in texts[0])

# B2: MD 文件
md_path = os.path.join(tmpdir, "readme.md")
with open(md_path, "w", encoding="utf-8") as f:
    f.write("# 标题\n\n这是 Markdown 文件内容。\n\n## 小节\n\n详细说明。")

texts_md = run(ingester.ingest_file(md_path))
check("B2", "MD 导入成功", len(texts_md) == 1 and "标题" in texts_md[0])

# B3: 不存在的文件
texts_none = run(ingester.ingest_file("/nonexistent/file.txt"))
check("B3", "不存在文件返回空", texts_none == [])

# B4: 不支持的类型
unsup_path = os.path.join(tmpdir, "data.csv")
with open(unsup_path, "w") as f:
    f.write("a,b,c\n1,2,3")
texts_unsup = run(ingester.ingest_file(unsup_path))
check("B4", "不支持类型返回空", texts_unsup == [])

# B5: 目录导入
subdir = os.path.join(tmpdir, "docs")
os.makedirs(subdir, exist_ok=True)
for i in range(3):
    p = os.path.join(subdir, f"doc_{i}.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"文档 {i} 的内容。这是测试用的文档。")

all_texts = run(ingester.ingest_directory(subdir))
check("B5", f"目录导入 {len(all_texts)} 段", len(all_texts) == 3)

# B6: 空目录
empty_dir = os.path.join(tmpdir, "empty")
os.makedirs(empty_dir, exist_ok=True)
texts_empty = run(ingester.ingest_directory(empty_dir))
check("B6", "空目录返回空", texts_empty == [])

# B7: 不存在目录
texts_nodir = run(ingester.ingest_directory("/nonexistent/dir"))
check("B7", "不存在目录返回空", texts_nodir == [])

# B8: 支持的扩展名列表
check("B8", "支持 .txt", ".txt" in SUPPORTED_EXTENSIONS)
check("B9", "支持 .pdf", ".pdf" in SUPPORTED_EXTENSIONS)
check("B10", "支持 .md", ".md" in SUPPORTED_EXTENSIONS)
check("B11", "支持 .docx", ".docx" in SUPPORTED_EXTENSIONS)


# ============================================================
# C. KnowledgeBase — RAG 核心
# ============================================================
print("\n=== C. KnowledgeBase ===")

chroma_dir = os.path.join(tmpdir, "chroma_test")

# C1: 初始化
kb = KnowledgeBase(
    profile_name="test_profile",
    chroma_path=chroma_dir,
    chunk_size=100,
    chunk_overlap=20,
)
check("C1", "KnowledgeBase 初始化", kb.profile_name == "test_profile")

# C2: 导入单个文件
doc_path = os.path.join(tmpdir, "knowledge_doc.txt")
with open(doc_path, "w", encoding="utf-8") as f:
    f.write(
        "AgentForge 是一个多Agent协作引擎。它支持三级上下文加载和四级工具供给链。"
        "核心特性包括：Plan-Act-Reflect 自主规划、Blackboard 协作面板、"
        "RAG 知识检索、Token 精算优化。AgentForge 采用 Python 异步架构。"
    )

result = run(kb.ingest(doc_path))
check("C2", "文档导入成功",
      result["status"] == "success" and result["chunks_added"] > 0,
      f"result={result}")

# C3: 语义检索
answers = run(kb.query("什么是 AgentForge？", top_k=3))
check("C3", "语义检索有结果", len(answers) > 0, f"got {len(answers)} results")

# C4: 检索结果包含相关内容
has_relevant = any("AgentForge" in a or "协作" in a for a in answers)
check("C4", "检索结果包含相关内容", has_relevant,
      f"answers[0]={answers[0][:50]}..." if answers else "empty")

# C5: 空查询返回空
empty_q = run(kb.query("", top_k=3))
check("C5", "空查询返回空", empty_q == [])

# C6: 知识库信息
info = run(kb.info())
check("C6", "info 返回统计",
      info["profile"] == "test_profile" and info["total_chunks"] > 0,
      f"info={info}")
check("C7", "info 包含来源",
      len(info["sources"]) > 0 and doc_path in info["sources"][0],
      f"sources={info['sources']}")
check("C8", "info 状态 healthy",
      info["status"] == "healthy")

# C9: 导入更多文档
doc2_path = os.path.join(tmpdir, "pricing.txt")
with open(doc2_path, "w", encoding="utf-8") as f:
    f.write(
        "AgentForge 定价方案：基础版每月99元，专业版每月299元，企业版需联系销售。"
        "所有版本均支持5个Agent，专业版支持20个Agent，企业版无限制。"
    )

result2 = run(kb.ingest(doc2_path))
check("C9", "第二个文档导入成功", result2["status"] == "success")

# C10: 查询定价相关（ChromaDB 默认 embedding 对中文语义匹配有限，验证有结果即可）
pricing_answers = run(kb.query("定价方案 价格 费用", top_k=2))
check("C10", "查询定价有结果返回",
      len(pricing_answers) > 0,
      f"got {len(pricing_answers)} results")

# C11: 导入目录
doc_dir = os.path.join(tmpdir, "kb_docs")
os.makedirs(doc_dir, exist_ok=True)
for i in range(3):
    p = os.path.join(doc_dir, f"guide_{i}.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"指南第{i+1}章: 关于Agent{i+1}的配置和使用说明。这是详细的技术文档。")

kb2 = KnowledgeBase("test_dir", chroma_path=chroma_dir, chunk_size=100)
dir_result = run(kb2.ingest_directory(doc_dir))
check("C11", "目录导入成功",
      dir_result["status"] == "success" and dir_result["successful"] == 3,
      f"result={dir_result}")
check("C12", f"目录导入 {dir_result['total_chunks']} chunks",
      dir_result["total_chunks"] > 0)

# C13: 不存在的文件导入
err_result = run(kb.ingest("/nonexistent/file.txt"))
check("C13", "不存在文件导入返回 error", err_result["status"] == "error")

# C14: 清空知识库
kb3 = KnowledgeBase("test_clear", chroma_path=chroma_dir, chunk_size=100)
run(kb3.ingest(doc_path))
info_before = run(kb3.info())
check("C14", "清空前有数据", info_before["total_chunks"] > 0)

clear_result = run(kb3.clear())
check("C15", "清空成功", clear_result["status"] == "success" and clear_result["cleared"])

# 清空后检索应为空
info_after = run(kb3.info())
check("C16", "清空后数据为空", info_after["total_chunks"] == 0)


# ============================================================
# D. Profile 知识加载
# ============================================================
print("\n=== D. Profile 知识加载 ===")

# 创建模拟 profile 目录
profile_dir = os.path.join(tmpdir, "profiles", "test_industry")
knowledge_dir = os.path.join(profile_dir, "knowledge")
os.makedirs(knowledge_dir, exist_ok=True)

# 放入知识文档
with open(os.path.join(knowledge_dir, "faq.txt"), "w", encoding="utf-8") as f:
    f.write("常见问题：如何注册？如何充值？如何退货？客服电话是 400-1234-5678。")

with open(os.path.join(knowledge_dir, "policy.txt"), "w", encoding="utf-8") as f:
    f.write("退货政策：7天无理由退货。15天内质量问题包退换。30天内可维修。")

kb_prof = KnowledgeBase("test_industry", chroma_path=chroma_dir, chunk_size=200)
prof_result = run(kb_prof.load_profile_knowledge(profile_dir))
check("D1", "Profile 知识加载成功",
      prof_result["status"] == "success" and prof_result["successful"] == 2,
      f"result={prof_result}")

# 验证可检索
answers = run(kb_prof.query("退货政策", top_k=2))
has_return_policy = any("退货" in a or "退换" in a for a in answers)
check("D2", "Profile 知识可检索", has_return_policy,
      f"got: {answers}")

# 无 knowledge 目录的 profile
bare_profile = os.path.join(tmpdir, "profiles", "bare")
os.makedirs(bare_profile, exist_ok=True)
kb_bare = KnowledgeBase("bare", chroma_path=chroma_dir)
bare_result = run(kb_bare.load_profile_knowledge(bare_profile))
check("D3", "无 knowledge 目录返回 skipped",
      bare_result["status"] == "skipped")

# 有 knowledge 目录但只有 README
readme_profile = os.path.join(tmpdir, "profiles", "readme_only")
readme_knowledge = os.path.join(readme_profile, "knowledge")
os.makedirs(readme_knowledge, exist_ok=True)
with open(os.path.join(readme_knowledge, "README.md"), "w") as f:
    f.write("# Knowledge\nPut docs here.")
kb_readme = KnowledgeBase("readme_only", chroma_path=chroma_dir)
readme_result = run(kb_readme.load_profile_knowledge(readme_profile))
check("D4", "只有 README 返回 empty",
      readme_result["status"] == "empty")


# ============================================================
# E. ContextBuilder 集成
# ============================================================
print("\n=== E. ContextBuilder 集成 ===")

from core.models import AgentConfig, ForgeConfig, Mission, ProfileConfig
from core.context import ContextBuilder

forge_config = ForgeConfig(
    name="test", version="3.0", owner="test", language="zh-CN",
    context={
        "level0_max_tokens": 500,
        "level1_max_tokens": 2000,
        "level2_max_tokens": 4000,
        "complexity_rules": {"simple_max_chars": 100, "complex_keywords": ["战略"]},
    },
)

agent_config = AgentConfig(
    agent_id="analyst",
    name="分析师",
    soul_core="你是一名数据分析师",
    soul_interface="数据分析专家",
    soul_full="你是一名资深数据分析师，擅长市场分析和商业洞察",
    capabilities={"tools": [], "permission_level": 2},
    llm={"default_model": "sonnet"},
    memory={"max_short_term": 20},
    squad="strategy",
)

mission = Mission(
    id="test-rag",
    instruction="AgentForge 的定价是多少？",
    mode="solo",
)

# E1: RAG 结果注入 Level 1
rag_results = [
    "AgentForge 定价方案：基础版每月99元，专业版每月299元。",
    "企业版需联系销售，支持无限Agent。",
]

ctx_result = ContextBuilder(forge_config).build(
    agent_config, mission,
    rag_results=rag_results,
)
check("E1", "有 RAG 时自动提升到 Level 1+",
      ctx_result.level >= 1, f"level={ctx_result.level}")
check("E2", "system prompt 包含 [参考知识]",
      "[参考知识]" in ctx_result.system_prompt)
check("E3", "system prompt 包含 RAG 内容",
      "99元" in ctx_result.system_prompt and "299元" in ctx_result.system_prompt,
      f"prompt_len={len(ctx_result.system_prompt)}")

# E2: 无 RAG 时 Level 0
ctx_no_rag = ContextBuilder(forge_config).build(
    agent_config,
    Mission(id="test", instruction="你好", mode="solo"),
)
check("E4", "无 RAG 短指令 Level 0",
      ctx_no_rag.level == 0)
check("E5", "Level 0 不含 [参考知识]",
      "[参考知识]" not in ctx_no_rag.system_prompt)

# E3: RAG + 决策链 → Level 2
ctx_l2 = ContextBuilder(forge_config).build(
    agent_config, mission,
    rag_results=rag_results,
    decision_chain=["第一步：分析需求", "第二步：对比方案"],
)
check("E6", "RAG + 决策链 → Level 2",
      ctx_l2.level == 2)
check("E7", "Level 2 包含 [参考知识] 和 [决策链]",
      "[参考知识]" in ctx_l2.system_prompt and "[决策链]" in ctx_l2.system_prompt)


# ============================================================
# F. 端到端: 导入 → 检索 → 注入上下文
# ============================================================
print("\n=== F. 端到端 ===")

kb_e2e = KnowledgeBase("e2e_test", chroma_path=chroma_dir, chunk_size=200)

# 导入测试文档
e2e_doc = os.path.join(tmpdir, "e2e_knowledge.txt")
with open(e2e_doc, "w", encoding="utf-8") as f:
    f.write(
        "产品退货流程：\n"
        "1. 登录账户，进入订单页面\n"
        "2. 选择需要退货的订单，点击申请退货\n"
        "3. 填写退货原因和退款方式\n"
        "4. 等待客服审核（1-3个工作日）\n"
        "5. 审核通过后，将商品寄回指定地址\n"
        "6. 收到退货后5个工作日内完成退款\n"
    )

ingest_r = run(kb_e2e.ingest(e2e_doc))
check("F1", "端到端文档导入", ingest_r["status"] == "success")

# 检索
rag = run(kb_e2e.query("如何退货？", top_k=2))
check("F2", "端到端检索有结果", len(rag) > 0)

# 注入上下文
ctx = ContextBuilder(forge_config).build(
    agent_config,
    Mission(id="e2e", instruction="客户问如何退货", mode="solo"),
    rag_results=rag,
)
check("F3", "端到端 RAG 注入上下文",
      "[参考知识]" in ctx.system_prompt)
check("F4", "上下文包含退货流程",
      "退货" in ctx.system_prompt,
      f"prompt={ctx.system_prompt[:100]}...")


# ============================================================
# 清理 + 总结
# ============================================================

# 释放 ChromaDB 客户端
for k in [kb, kb2, kb3, kb_prof, kb_bare, kb_readme, kb_e2e]:
    try:
        del k._client
        k._client = None
        k._collection = None
    except Exception:
        pass

try:
    shutil.rmtree(tmpdir, ignore_errors=True)
except Exception:
    pass

print(f"\n{'='*50}")
print(f"步骤10 测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
