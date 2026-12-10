"""辅助学习能力内核（app/agent/study.py）的纯逻辑单测。

不依赖 API key、数据库、向量库、网络；跑法：pytest -q tests/test_study.py
重点守住三条红线：不编造资料、计划天数精确、题目答案必须来自原文。
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from app.agent import study  # noqa: E402


NOTES = [
    {
        "ref": 1,
        "title": "操作系统笔记",
        "file_name": "os.md",
        "snippet": "进程调度算法包括 FCFS、SJF 和 RR。时间片轮转 RR 的核心是每个进程只运行一个时间片。",
    },
    {
        "ref": 2,
        "title": "线性代数笔记",
        "file_name": "la.md",
        "snippet": "伴随矩阵是矩阵 A 的代数余子式矩阵的转置。矩阵的秩 rank(A) 等于其非零子式的最高阶数。",
    },
]


# ---------------- 出题 ----------------

def test_quiz_without_notes_never_invents_questions():
    out = study.build_quiz("进程调度", [])
    assert out["mode"] == "empty"
    assert out["count"] == 0 and out["items"] == []
    assert "不出题" in out["notice"] and "站内" in out["notice"]


def test_quiz_answers_come_from_original_snippets():
    out = study.build_quiz("进程调度", NOTES, count=4)
    assert out["mode"] in ("local", "recall")
    assert out["count"] == len(out["items"]) >= 1
    all_text = " ".join(n["snippet"] for n in NOTES)
    for item in out["items"]:
        assert item["answer"] in all_text, "答案必须是站内原句里真实出现过的子串"
        assert item["question"]
        assert item["source_title"]
        assert item["explanation"] in all_text


def test_quiz_respects_count_and_reference_numbers():
    out = study.build_quiz("复习", NOTES, count=2)
    assert len(out["items"]) == 2
    assert [i["id"] for i in out["items"]] == [1, 2]
    assert all(i["ref"] in (1, 2) for i in out["items"])


def test_quiz_deduplicates_same_answer():
    same = [{"ref": 1, "title": "a.md", "snippet": "死锁是指两个进程互相等待对方资源。死锁是指两个进程互相等待对方资源。"}]
    out = study.build_quiz("死锁", same, count=5)
    answers = [i["answer"] for i in out["items"]]
    assert len(answers) == len(set(a.lower() for a in answers))


def test_quiz_recall_fallback_still_uses_real_text():
    plain = [{"ref": 3, "title": "笔记", "snippet": "本段罗列普通描述文字与若干概念条目内容哦"}]
    out = study.build_quiz("概念", plain)
    assert out["mode"] == "recall"
    assert out["items"][0]["answer"] in plain[0]["snippet"]


def test_quiz_definition_sentence_is_cloze():
    out = study.build_quiz("死锁", [{
        "ref": 1, "title": "os.md",
        "snippet": "死锁是指多个进程因争夺资源而互相等待的现象。",
    }])
    item = out["items"][0]
    assert item["type"] in ("definition", "cloze")
    assert "____" in item["question"]
    assert item["answer"] in "死锁是指多个进程因争夺资源而互相等待的现象。"


def test_quiz_shi_zhi_definition_keeps_answer_clean():
    """回归：'A 是指 B' 不能把连接词里的「指」留在答案里。"""
    sentence = "死锁是指多个进程因争夺资源而互相等待的现象。"
    out = study.build_quiz("死锁", [{"ref": 1, "title": "os.md", "snippet": sentence}])
    item = out["items"][0]
    assert item["answer"] == "多个进程因争夺资源而互相等待的现象"
    assert not item["answer"].startswith(("指", "是", "即"))
    assert "____" in item["question"]


def test_quiz_ignores_stopwords_as_answers():
    out = study.build_quiz("英语", [{
        "ref": 1, "title": "en.md", "snippet": "the and for with from this that are not you your",
    }])
    for item in out["items"]:
        assert item["answer"].lower() not in study._STOPWORDS
    # 全是虚词时，宁可少出题也不出「the 是什么」这种废题
    assert out["mode"] in ("empty", "recall")


# ---------------- 学习计划 ----------------

def test_plan_day_counts_are_exact_for_many_lengths():
    for days in (1, 2, 3, 4, 7, 14, 30, 60):
        plan = study.build_study_plan("考研 408", days=days)["study_plan"]
        schedule = plan["schedule"]
        assert len(schedule) == days
        assert [d["day"] for d in schedule] == list(range(1, days + 1))
        assert all(d["tasks"] and d["checkpoint"] for d in schedule)


def test_plan_clamps_absurd_day_counts():
    assert study.build_study_plan("x", days=0)["study_plan"]["days"] == 1
    assert study.build_study_plan("x", days=999)["study_plan"]["days"] == 60


def test_plan_review_days_follow_spaced_repetition():
    schedule = study.build_study_plan("数学", days=9)["study_plan"]["schedule"]
    assert schedule[0]["review_days"] == []
    assert schedule[1]["review_days"] == [1]
    assert schedule[2]["review_days"] == [2]
    assert schedule[3]["review_days"] == [3, 1]
    assert schedule[7]["review_days"] == [7, 5, 1]
    assert schedule[8]["review_days"] == [8, 6, 2]


def test_plan_only_references_real_resources():
    resources = [
        {"resource_id": 42, "title": "线代期末笔记"},
        {"resource_id": 7, "title": "408 真题"},
    ]
    plan = study.build_study_plan("考研", days=5, resources=resources)["study_plan"]
    assert plan["mode"] == "local"
    assert [r["resource_id"] for r in plan["resources"]] == [42, 7]
    assert plan["schedule"][0]["resource_ids"] == [42, 7]
    assert plan["schedule"][2]["resource_ids"] == []  # 只在前两天挂资料


def test_plan_with_no_resources_says_so():
    plan = study.build_study_plan("考研", days=3)["study_plan"]
    assert plan["mode"] == "no_resources"
    assert plan["resources"] == []
    assert "不要补写" in plan["note"]


# ---------------- 知识大纲 ----------------

def test_outline_groups_by_source_and_keeps_refs():
    out = study.build_outline("复习", NOTES)["outline"]
    assert out["mode"] == "local"
    assert len(out["sections"]) == 2
    assert out["sections"][0]["title"] == "操作系统笔记"
    assert all(p["ref"] in (1, 2) for s in out["sections"] for p in s["points"])


def test_outline_empty_is_honest():
    out = study.build_outline("复习", [])["outline"]
    assert out["mode"] == "empty" and out["sections"] == []
    assert "无法生成" in out["notice"]


# ---------------- 追问建议 ----------------

def test_suggestions_are_deduped_limited_and_clickable():
    items = study.build_suggestions("讲讲进程调度", NOTES, [{"resource_id": 1}], limit=3)
    assert 0 < len(items) <= 3
    assert len(items) == len(set(items))
    assert any("出题" in x for x in items) or any("梳理" in x for x in items)


def test_suggestions_change_after_quiz():
    base = study.build_suggestions("讲讲死锁", NOTES, has_quiz=False)
    after = study.build_suggestions("讲讲死锁", NOTES, has_quiz=True)
    assert any("再出" in x for x in after)
    assert base != after


def test_suggestions_empty_question_returns_nothing():
    assert study.build_suggestions("  ") == []


def test_command_prefix_is_stripped_from_suggestion_topic():
    items = study.build_suggestions("/出题 进程调度", NOTES)
    # 建议里可以出现「用 /出题 测一下」这种按钮提示，
    # 但不能把用户原样输入的「/出题 进程调度」整串塞回追问里。
    assert all("/出题 进程调度" not in x for x in items)
    assert any("进程调度" in x for x in items)


# ---------------- 自评 → 长期记忆 ----------------

def test_progress_memory_records_both_states():
    mastered = study.format_progress_memory("进程调度", True, 2)
    failed = study.format_progress_memory("进程调度", False, 2)
    assert "已掌握" in mastered and "第 2 题" in mastered
    assert "未掌握" in failed and "1 / 3 / 7" in failed
    assert len(failed) <= 500


def test_progress_memory_survives_missing_fields():
    assert "[自测]" in study.format_progress_memory("", False)
    assert study.format_progress_memory("A" * 300, True).startswith("[自测]")


# ---------------- 相关度闸门（2026-12 真实联调发现的问题） ----------------

DSA_NOTE = {
    "ref": 2,
    "title": "数据结构笔记",
    "file_name": "dsa.md",
    "snippet": "希尔排序的平均时间复杂度是 O(n^1.3)。",
    "score": 0.96,
}
OS_NOTE = {
    "ref": 1,
    "title": "进程调度笔记",
    "file_name": "os.md",
    "snippet": "进程调度算法包括 FCFS、SJF 和 RR。",
    "score": 0.42,
}


def test_quiz_drops_notes_far_less_relevant_than_topic():
    out = study.build_quiz("进程调度", [OS_NOTE, DSA_NOTE], count=4, max_distance=0.85)
    assert out["mode"] == "local"
    assert out["items"], "应当还能从相关笔记出题"
    assert {i["source_title"] for i in out["items"]} == {"进程调度笔记"}


def test_quiz_all_notes_irrelevant_returns_empty_with_reason():
    out = study.build_quiz("进程调度", [DSA_NOTE], max_distance=0.85)
    assert out["mode"] == "empty"
    assert out["count"] == 0 and out["items"] == []
    assert "相关度太低" in out["notice"]


def test_quiz_keeps_notes_without_score():
    # 单测 / 旧数据结构没有 score 字段时不能因为「拿不到距离」就把资料全丢掉
    out = study.build_quiz("进程调度", NOTES, max_distance=0.85)
    assert out["count"] >= 1


# ---------------- 真实 PDF 笔记暴露的挖空瑕疵 ----------------

def test_quiz_never_uses_section_number_as_answer():
    # 真实 PDF 里的「1.1 函数的概念与性质」曾被挖成「____ 函数的概念与性质 → 1.1」
    notes = [{"ref": 1, "title": "高数笔记", "snippet": "1.1 函数的概念与性质"}]
    out = study.build_quiz("高数", notes)
    assert all(i["answer"] != "1.1" for i in out["items"])


def test_quiz_skips_sentences_with_unbalanced_brackets():
    # 「2. 基本求导公式18条（必背！」是切句切坏的碎片，挖出来答案里会缺半个括号
    notes = [{"ref": 1, "title": "高数笔记", "snippet": "2. 基本求导公式18条（必背！"}]
    out = study.build_quiz("高数", notes)
    # 挖不了空可以退化成「复述题」，但绝不能产出半边括号的填空题
    assert all(i["type"] != "cloze" for i in out["items"])
    assert all("____" not in i["question"] for i in out["items"])
