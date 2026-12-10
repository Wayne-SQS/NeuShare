"""教务系统「方案内表现课程信息」xlsx 解析。

这份导出比截图干净得多：一个专业一份，包含

    大类 / 模块 / 性质 / 方向  →  要求学分、已修学分
    课程名[课程号]、是否通过、成绩、学分、替代课程、选课/成绩/计划学年学期、性质、重修重考

所以它对项目有双重价值：
  1) 培养方案（课程树 + 学分要求）—— 规划的输入
  2) 学生进度（已修/成绩/计划学期）—— 画像的输入

行类型靠内容判断，不靠固定行号（教务系统换模板时行号必变）：
  - 含「要求学分」→ 模块标题行，可以是 2~4 级，用 "/" 分隔
  - 以「课程名[」开头 → 表头行，跳过
  - 有「名称[课程号]」→ 课程行
"""
from __future__ import annotations

import re
from pathlib import Path

TERM_RE = re.compile(r"(\d{4})-(\d{4})学年(秋季|春季)学期")
MOD_RE = re.compile(r"^(.*?)\s*（要求学分：([\d.]+)\s*已修学分：([\d.]+)）")
COURSE_RE = re.compile(r"^(.*?)\s*\[([A-Za-z0-9]+)\]")
ALT_RE = re.compile(r"^(.*?)\s*\[([A-Za-z0-9]+)\]\[([\d.]+)分\]")
SCORE_NUM = re.compile(r"^\d+(\.\d+)?$")

# 等级制成绩，用于折算（不参与 GPA，只用于判断是否通过）
GRADE_WORDS = {"优", "良", "中", "及格", "不及格", "合格", "不合格", "通过", "不通过", "A", "B", "C", "D"}

STATUS_PASSED = "通过"
STATUS_UNTAKEN = "未修读"
STATUS_TAKING = "已选课"


def term_index(text: str, base_grade: int) -> int | None:
    """'2026-2027学年秋季学期' + 2024 级 → 5（大三上）。认不出返回 None。"""
    m = TERM_RE.search(text or "")
    if not m:
        return None
    start = int(m.group(1))
    return (start - base_grade) * 2 + (1 if m.group(3) == "秋季" else 2)


def term_label(idx: int | None) -> str:
    if not idx or idx < 1:
        return "未安排"
    names = ["大一上", "大一下", "大二上", "大二下", "大三上", "大三下", "大四上", "大四下"]
    return names[idx - 1] if idx <= 8 else f"第{idx}学期"


def _num(s: str) -> float:
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return 0.0


def _parse_modules(cell: str, base_grade: int) -> list[dict]:
    """把 '通识类（要求学分：79.0 已修学分：74.0） / 数学与自然科学类（…）' 拆成层级。"""
    out = []
    for seg in (cell or "").split("/"):
        seg = seg.strip()
        if not seg:
            continue
        m = MOD_RE.match(seg)
        if m:
            out.append({"name": m.group(1).strip(), "need": _num(m.group(2)), "done": _num(m.group(3))})
        else:
            out.append({"name": seg, "need": None, "done": None})
    return out


def _parse_course(row: list[str], modules: list[dict], base_grade: int) -> dict | None:
    first = (row[0] or "").strip()
    if not first or "课程名[" in first:
        return None
    m = COURSE_RE.match(first)
    if not m:
        return None

    alt = (row[4] or "").strip()
    am = ALT_RE.match(alt)
    score = (row[2] or "").strip()
    alt_score = am.group(3) if am else ""
    # 替代课程行：成绩与学分记在替代课程上
    if not score and alt_score:
        score = alt_score

    plan_raw = (row[8] or "").strip()
    actual_raw = (row[7] or "").strip()
    credits = _num(row[3]) or _num(row[5])

    return {
        "name": m.group(1).strip(),
        "code": m.group(2).strip(),
        "status": (row[1] or "").strip(),
        "score": score,
        "score_num": float(score) if SCORE_NUM.match(score) else None,
        "credits": credits,
        "alt_name": am.group(1).strip() if am else "",
        "alt_code": am.group(2).strip() if am else "",
        "plan_term_raw": plan_raw,
        "plan_term": term_index(plan_raw, base_grade),
        "actual_term_raw": actual_raw,
        "actual_term": term_index(actual_raw, base_grade),
        "kind": (row[9] or "").strip(),
        "retake": (row[10] or "").strip(),
        "module_path": [x["name"] for x in modules],
        "module_name": modules[-1]["name"] if modules else "",
    }


def parse_workbook(path: str | Path, *, major: str = "", grade: int) -> dict:
    """解析一份教务导出。grade 必须显式传（教务文件里没有可靠的年级字段）。"""
    try:
        import openpyxl
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("需要 openpyxl 才能解析 xlsx（pip install openpyxl）") from e

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    rows = [["" if c is None else str(c).strip() for c in r] for r in ws.iter_rows(values_only=True)]

    modules: list[dict] = []
    courses: list[dict] = []
    for row in rows:
        head = row[0] or ""
        if "要求学分" in head:
            modules.append({"path": _parse_modules(head, grade), "raw": head})
            continue
        c = _parse_course(row, modules[-1]["path"] if modules else [], grade)
        if c:
            courses.append(c)

    return {
        "source": "jiaowu_xlsx",
        "major": major,
        "grade": grade,
        "modules": modules,
        "courses": courses,
    }


ALT_HINTS = ("方向", "至少选修", "推荐", "二选一", "限选")


def is_alternative(course: dict) -> bool:
    """方向课、限选组、「至少选一门」这类课不能简单相加，否则总分会翻倍。"""
    path = course.get("module_path") or []
    return any(any(h in seg for h in ALT_HINTS) for seg in path)


def infer_kind(course: dict) -> str:
    """导出里偶尔不给「课程性质」，从模块路径反推，别让用户手填。"""
    if course.get("kind"):
        return course["kind"]
    path = " ".join(course.get("module_path") or [])
    if "必修" in path or "必选" in path:
        return "必修"
    if "选" in path:
        return "选修"
    return ""


def summarize(parsed: dict) -> dict:
    """按「选一」语义折算学分：方向类只算一个方向，其余取一级模块的 need。"""
    roots: dict[str, float] = {}
    roots_done: dict[str, float] = {}
    for m in parsed["modules"]:
        p = m["path"]
        if not p:
            continue
        root = p[0]
        if root["need"] is not None:
            roots[root["name"]] = max(roots.get(root["name"], 0.0), root["need"])
        if root["done"] is not None:
            roots_done[root["name"]] = max(roots_done.get(root["name"], 0.0), root["done"])

    earned = sum(c["credits"] for c in parsed["courses"] if c["status"] == STATUS_PASSED)
    taking = sum(c["credits"] for c in parsed["courses"] if c["status"] == STATUS_TAKING)
    planned = sum(c["credits"] for c in parsed["courses"] if c["status"] == STATUS_UNTAKEN)
    alt_planned = sum(
        c["credits"] for c in parsed["courses"]
        if c["status"] == STATUS_UNTAKEN and is_alternative(c)
    )

    # 方向/限选课是「几选一」，直接加会翻倍，所以单独拎出来
    by_term: dict[int, float] = {}
    alt_by_term: dict[int, float] = {}
    for c in parsed["courses"]:
        if not c["plan_term"] or c["status"] == STATUS_PASSED:
            continue
        bucket = alt_by_term if is_alternative(c) else by_term
        bucket[c["plan_term"]] = round(bucket.get(c["plan_term"], 0.0) + c["credits"], 2)

    graded = [c for c in parsed["courses"] if c["status"] == STATUS_PASSED and c["score_num"] is None]

    return {
        "total_need": round(sum(roots.values()), 2),
        "roots": roots,
        "roots_done": roots_done,
        "earned": round(earned, 2),
        "taking": round(taking, 2),
        "planned": round(planned, 2),
        "planned_alternative": round(alt_planned, 2),
        "course_count": len(parsed["courses"]),
        "module_count": len(parsed["modules"]),
        "remaining_by_term": dict(sorted(by_term.items())),
        "alternative_by_term": dict(sorted(alt_by_term.items())),
        "graded_count": len(graded),
        "graded_courses": [c["name"] for c in graded],
    }
