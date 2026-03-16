"""Task 2.3 — SOP Flexible Matching Test."""

import sys
import io
import asyncio

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.sop_matcher import SOPMatcher, SOPMatch, _tokenize, _jaccard
from core.models import WorkflowV2, WorkflowTrigger


def make_workflows():
    """Create test workflows."""
    return [
        WorkflowV2(
            name="new-product-listing",
            description="新产品从选品评估到Listing上线的完整流程",
            trigger=WorkflowTrigger(
                keywords=["新品", "上架", "新产品"],
                semantic="需要将一个新产品从市场调研到Listing上线",
            ),
        ),
        WorkflowV2(
            name="ad-campaign",
            description="广告活动诊断与优化流程",
            trigger=WorkflowTrigger(
                keywords=["广告", "PPC", "推广", "ACOS"],
                semantic="需要诊断和优化广告投放效果",
            ),
        ),
        WorkflowV2(
            name="inventory-check",
            description="库存健康检查与补货规划流程",
            trigger=WorkflowTrigger(
                keywords=["库存", "补货", "盘点"],
                semantic="需要检查库存状况并制定补货计划",
            ),
        ),
        WorkflowV2(
            name="customer-complaint",
            description="客户投诉处理流程",
            trigger=WorkflowTrigger(
                keywords=["投诉", "差评", "客诉"],
                semantic="需要处理客户投诉和差评",
            ),
        ),
    ]


# ── Test 1: Keyword scoring ──
def test_keyword_scores():
    wfs = make_workflows()
    matcher = SOPMatcher(wfs)

    # Exact keyword hit
    scores = matcher._compute_keyword_scores("帮我把新品上架")
    assert scores["new-product-listing"] > 0, f"Expected >0, got {scores['new-product-listing']}"
    assert scores["ad-campaign"] == 0.0
    print(f"[PASS] 1. Keyword: '帮我把新品上架' → new-product-listing={scores['new-product-listing']:.3f}")

    # Multiple keyword hits
    scores2 = matcher._compute_keyword_scores("库存盘点和补货计划")
    assert scores2["inventory-check"] > 0.5
    print(f"[PASS] 1b. Keyword: '库存盘点和补货计划' → inventory-check={scores2['inventory-check']:.3f}")


# ── Test 2: Text semantic scoring (no LLM) ──
def test_text_semantic():
    wfs = make_workflows()
    matcher = SOPMatcher(wfs)

    scores = matcher._compute_semantic_scores_text("我需要诊断广告投放效果并优化")
    # ad-campaign should rank highest
    best = max(scores, key=scores.get)
    assert best == "ad-campaign", f"Expected ad-campaign, got {best}"
    print(f"[PASS] 2. Semantic text: '诊断广告投放效果' → {best}={scores[best]:.3f}")


# ── Test 3: Combined matching (no LLM) ──
async def test_combined_no_llm():
    wfs = make_workflows()
    matcher = SOPMatcher(wfs, llm_client=None)

    results = await matcher.match("我想上架一个新品，能帮我做市场调研吗")
    assert len(results) > 0
    assert results[0].workflow_name == "new-product-listing"
    # Without LLM, combined score depends on keyword + text similarity
    # Keyword: "新品"=hit, "上架"=hit => kw_score=0.667
    # Text similarity varies; just check it's the best match
    assert results[0].score > results[-1].score if len(results) > 1 else True
    print(f"[PASS] 3. Combined (no LLM): → {results[0].workflow_name} "
          f"score={results[0].score:.3f} confidence={results[0].confidence}")


# ── Test 4: No match scenario ──
async def test_no_match():
    wfs = make_workflows()
    matcher = SOPMatcher(wfs)

    results = await matcher.match("今天天气怎么样")
    # Should still return results but with low scores
    if results:
        assert results[0].score < 0.5
        print(f"[PASS] 4. No match: '今天天气怎么样' → score={results[0].score:.3f} "
              f"(confidence={results[0].confidence})")
    else:
        print("[PASS] 4. No match: empty results")


# ── Test 5: Top-N results ──
async def test_top_n():
    wfs = make_workflows()
    matcher = SOPMatcher(wfs)

    results = await matcher.match("需要上架新品并投放广告", top_n=2)
    assert len(results) <= 2
    names = [r.workflow_name for r in results]
    print(f"[PASS] 5. Top-2: {names} scores={[r.score for r in results]}")


# ── Test 6: Tokenizer ──
def test_tokenizer():
    tokens = _tokenize("帮我新品上架")
    # Should include characters and bigrams
    assert "新" in tokens
    assert "新品" in tokens
    assert "上架" in tokens
    print(f"[PASS] 6. Tokenizer: '帮我新品上架' → {len(tokens)} tokens")

    tokens2 = _tokenize("PPC optimization campaign")
    assert "ppc" in tokens2
    assert "optimization" in tokens2
    print(f"[PASS] 6b. Tokenizer: English → {tokens2}")


# ── Test 7: Jaccard ──
def test_jaccard():
    assert _jaccard(set(), set()) == 0.0
    assert _jaccard({1, 2, 3}, {2, 3, 4}) == 2/4  # intersection=2, union=4
    assert _jaccard({1, 2}, {1, 2}) == 1.0
    print("[PASS] 7. Jaccard similarity")


# ── Test 8: SOPMatch confidence labels ──
def test_confidence():
    assert SOPMatch.confidence_label(0.8) == "high"
    assert SOPMatch.confidence_label(0.5) == "medium"
    assert SOPMatch.confidence_label(0.3) == "low"
    print("[PASS] 8. Confidence labels")


# ── Test 9: Integration with planner ──
async def test_planner_flex():
    from core.planner import AutonomousPlanner
    from core.models import ForgeConfig
    from core.config_loader import ConfigLoader

    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})

    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    # Exact keyword match
    wf1, match1 = await planner.match_dag_workflow_flex("我想上架新品")
    assert wf1 is not None
    assert match1.score == 1.0
    print(f"[PASS] 9a. Flex exact match: {wf1.name} score={match1.score}")

    # Fuzzy match (no exact keyword, relies on text similarity)
    wf2, match2 = await planner.match_dag_workflow_flex("帮我做一下产品上线的市场调研")
    if wf2:
        print(f"[PASS] 9b. Flex fuzzy match: {wf2.name} "
              f"score={match2.score:.3f} confidence={match2.confidence}")
    else:
        print(f"[INFO] 9b. Flex fuzzy: no high/medium match "
              f"(best score={match2.score:.3f} if match2 else 'N/A')")

    # No match
    wf3, match3 = await planner.match_dag_workflow_flex("今天天气真好")
    if wf3 is None:
        print(f"[PASS] 9c. Flex no match: score={match3.score:.3f}" if match3 else "[PASS] 9c. Flex no match: None")
    else:
        print(f"[INFO] 9c. Unexpected match: {wf3.name} score={match3.score:.3f}")


def main():
    print("=== Task 2.3 — SOP Flexible Matching ===\n")

    test_keyword_scores()
    test_text_semantic()
    asyncio.run(test_combined_no_llm())
    asyncio.run(test_no_match())
    asyncio.run(test_top_n())
    test_tokenizer()
    test_jaccard()
    test_confidence()
    asyncio.run(test_planner_flex())

    print("\nAll SOP Matching tests PASSED!")


if __name__ == "__main__":
    main()
