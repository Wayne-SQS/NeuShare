"""培养方案导入：解析器 + 校验规则单测。

不依赖 MySQL，也不依赖真实学生数据——用 openpyxl 现场造一份结构相同的 xlsx。
真实数据（含成绩）只在本地跑，不入库、不进测试。
"""
import os

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("DEEPSEEK_API_KEY", "sk-test")

import pytest

from app.ingestion.plan_xlsx import (
    infer_kind,
    is_alternative,
    parse_workbook,
    summarize,
    term_index,
    term_label,
)
from app.services.plan_validate import validate

HEADER = ["课程名[课程号]", "是否通过", "成绩", "学分", "替代课程名[课程号]",
          "学分[替代课程]", "选课学年学期", "成绩学年学期", "计划学年学期", "课程性质", "重修重考"]


def _row(name_code, status="通过", score="", credit="", alt="", alt_credit="",
         sel="", res="", plan="", kind="必修", retake=""):
    return [name_code, status, score, credit, alt, alt_credit, sel, res, plan, kind, retake]


def _make_xlsx(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "sheet1"
    ws.append(["通识类  （要求学分：20.0 已修学分：12.0）  /必修  （要求学分：20.0 已修学分：12.0）"])
    ws.append(HEADER)
    ws.append(_row("高等数学[A001]", score="85", credit="4.0",
                   plan="2024-2025学年秋季学期", res="2024-2025学年秋季学期"))
    # 替代课程：成绩与学分记在替代课上
    ws.append(_row("大学英语[A002]", score="", credit="3.0",
                   alt="大学英语[A102][81.0分]", alt_credit="3.0",
                   plan="2024-2025学年春季学期", res="2024-2025学年春季学期"))
    ws.append(["学科基础类  （要求学分：10.0 已修学分：0.0）  /必修  （要求学分：10.0 已修学分：0.0）"])
    ws.append(HEADER)
    ws.append(_row("数据结构[A003]", status="未修读", credit="4.0",
                   plan="2025-2026学年秋季学期"))
    ws.append(["专业方向类  （要求学分：8.0 已修学分：6.0）  /选修  （要求学分：8.0 已修学分：6.0）"
               "  /限选  （要求学分：8.0 已修学分：6.0）  /人工智能方向  （要求学分：8.0 已修学分：6.0）"])
    ws.append(HEADER)
    ws.append(_row("机器学习[A004]", score="90", credit="3.0", kind="选修",
                   plan="2025-2026学年春季学期", res="2025-2026学年春季学期"))
    ws.append(["专业方向类  （要求学分：8.0 已修学分：6.0）  /选修  （要求学分：8.0 已修学分：6.0）"
               "  /限选  （要求学分：8.0 已修学分：6.0）  /云计算与服务工程方向  （要求学分：8.0 已修学分：6.0）"])
    ws.append(HEADER)
    ws.append(_row("数据挖掘[A005]", score="88", credit="3.0", kind="选修",
                   plan="2025-2026学年春季学期", res="2025-2026学年春季学期"))
    path = tmp_path / "plan.xlsx"
    wb.save(path)
    return path


@pytest.fixture()
def parsed(tmp_path):
    return parse_workbook(_make_xlsx(tmp_path), major="软件工程", grade=2024)


# ---------------- 学期换算 ----------------

def test_term_index_maps_grade_year():
    assert term_index("2024-2025学年秋季学期", 2024) == 1
    assert term_index("2024-2025学年春季学期", 2024) == 2
    assert term_index("2026-2027学年秋季学期", 2024) == 5
    assert term_index("2027-2028学年春季学期", 2024) == 8


def test_term_index_rejects_unknown():
    assert term_index("", 2024) is None
    assert term_index("从来没有的学期", 2024) is None


def test_term_label_covers_eight_terms():
    assert term_label(1) == "大一上"
    assert term_label(8) == "大四下"
    assert term_label(None) == "未安排"


# ---------------- 解析 ----------------

def test_parse_counts_and_modules(parsed):
    assert len(parsed["courses"]) == 5
    assert parsed["grade"] == 2024
    assert parsed["major"] == "软件工程"
    # 三个一级模块都出现，且 need 取到
    roots = summarize(parsed)["roots"]
    assert roots == {"通识类": 20.0, "学科基础类": 10.0, "专业方向类": 8.0}


def test_parse_alternative_course_score(parsed):
    eng = next(c for c in parsed["courses"] if c["code"] == "A002")
    assert eng["score"] == "81.0"      # 取替代课程的分
    assert eng["score_num"] == 81.0
    assert eng["alt_code"] == "A102"
    assert eng["credits"] == 3.0


def test_parse_plan_term(parsed):
    ds = next(c for c in parsed["courses"] if c["name"] == "数据结构")
    assert ds["status"] == "未修读"
    assert ds["plan_term"] == 3
    assert ds["actual_term"] is None


def test_summary_splits_alternative_credits(parsed):
    s = summarize(parsed)
    # 方向课不该混进普通计划学分
    assert s["planned"] == 4.0                      # 只有数据结构
    assert s["planned_alternative"] == 0.0          # 方向课已修完，没有待修
    assert s["earned"] == 13.0                      # 4 + 3 + 3 + 3
    assert s["graded_count"] == 0


def test_is_alternative_flags_direction_courses(parsed):
    ml = next(c for c in parsed["courses"] if c["name"] == "机器学习")
    ds = next(c for c in parsed["courses"] if c["name"] == "数据结构")
    assert is_alternative(ml) is True
    assert is_alternative(ds) is False


def test_infer_kind_from_module_path():
    assert infer_kind({"kind": "必修", "module_path": ["通识类", "选修"]}) == "必修"
    assert infer_kind({"kind": "", "module_path": ["通识类", "通识选修类", "科学素养类"]}) == "选修"
    assert infer_kind({"kind": "", "module_path": ["实践类"]}) == ""


# ---------------- 校验规则 ----------------

def test_r1_total_matches(parsed):
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    r1 = next(f for f in rep["findings"] if f["code"] == "R1")
    assert r1["level"] == "ok"


def test_r1_total_mismatch_is_conflict(parsed):
    rep = validate(parsed, expected_total=40.0, profile_grade=2024)
    r1 = next(f for f in rep["findings"] if f["code"] == "R1")
    assert r1["level"] == "conflict"
    assert r1["detail"]["gap"] == -2.0


def test_r6_multiple_directions_conflict(parsed):
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    r6 = next(f for f in rep["findings"] if f["code"] == "R6")
    assert r6["level"] == "conflict"
    assert "人工智能方向" in r6["detail"]["directions"]


def test_r7_grade_mismatch(parsed):
    rep = validate(parsed, expected_total=38.0, profile_grade=2025)
    r7 = next(f for f in rep["findings"] if f["code"] == "R7")
    assert r7["level"] == "conflict"


def test_r4_term_out_of_range(parsed):
    parsed["courses"][0]["plan_term"] = 9
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    r4 = next(f for f in rep["findings"] if f["code"] == "R4")
    assert r4["level"] == "conflict"


def test_r5_duplicate_code(parsed):
    parsed["courses"][1]["code"] = parsed["courses"][0]["code"]
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    r5 = next(f for f in rep["findings"] if f["code"] == "R5")
    assert r5["level"] == "conflict"


def test_r9_graded_courses_reported(parsed):
    parsed["courses"][0]["score"] = "优"
    parsed["courses"][0]["score_num"] = None
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    r9 = next(f for f in rep["findings"] if f["code"] == "R9")
    assert r9["level"] == "info"
    assert "高等数学" in "".join(r9["detail"]["courses"])


def test_need_confirm_only_holds_conflict_and_pending(parsed):
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    assert all(f["level"] in ("conflict", "pending") for f in rep["need_confirm"])
    assert rep["counts"]["ok"] >= 1


def test_progress_ratio(parsed):
    rep = validate(parsed, expected_total=38.0, profile_grade=2024)
    assert rep["progress"]["earned"] == 13.0
    assert 0 < rep["progress"]["ratio"] < 1
