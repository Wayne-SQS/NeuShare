"""培养方案校验器：把「解析结果」变成「能签字的数据 + 待确认清单」。

设计原则（对应 docs/12 §6）：
  - 加减乘除只信代码，不信模型；
  - 矛盾不裁决，只上报，交给人；
  - 每条 finding 都带 code，方便前端按 code 出不同的确认交互。

finding 的 level：
  ok        算对了，可以静默
  info      不算错，但值得记一笔（如超额修读、等级制成绩）
  warn      可疑，建议看一眼
  conflict  数据打架，必须人工处理
  pending   缺数据，暂时算不出来
"""
from __future__ import annotations

from app.ingestion.plan_xlsx import (
    STATUS_PASSED,
    STATUS_TAKING,
    STATUS_UNTAKEN,
    infer_kind,
    is_alternative,
    summarize,
    term_label,
)

TERM_MAX = 8
CREDIT_EPS = 0.01
TOTAL_EPS = 0.5
# 方向类「三选一」，算保底时按一个方向的最低要求计
DIRECTION_MIN = 8.0


def _add(out, code, level, msg, detail=None):
    out.append({"code": code, "level": level, "msg": msg, "detail": detail or {}})


def validate(parsed: dict, *, expected_total=None, profile_grade=None) -> dict:
    s = summarize(parsed)
    out: list[dict] = []
    courses = parsed["courses"]

    # ---- R1 学分守恒：一级模块要求之和 == 方案声明总学分 ----
    if expected_total is None:
        _add(out, "R1", "pending", "未提供方案声明的总学分，跳过守恒校验", {"sum": s["total_need"]})
    else:
        diff = round(s["total_need"] - expected_total, 2)
        if abs(diff) <= TOTAL_EPS:
            _add(out, "R1", "ok",
                 f"一级模块要求合计 {s['total_need']} == 方案总学分 {expected_total}", {"roots": s["roots"]})
        else:
            _add(out, "R1", "conflict",
                 f"一级模块要求合计 {s['total_need']} 与方案总学分 {expected_total} 相差 {diff:+}",
                 {"roots": s["roots"], "gap": diff})

    # ---- R2 模块进度（不是错误，只是事实） ----
    done_roots = s["roots_done"]
    for name, need in s["roots"].items():
        done = done_roots.get(name)
        if done is None:
            continue
        gap = round(need - done, 2)
        if gap > CREDIT_EPS:
            _add(out, "R2", "info", f"{name} 已修 {done}/{need}，差 {gap}", {"module": name, "need": need, "done": done})
        elif done > need + CREDIT_EPS:
            level = "info" if need == 0 else "warn"
            _add(out, "R2", level, f"{name} 超出要求 {round(done - need, 2)} 学分（{done}/{need}）",
                 {"module": name, "need": need, "done": done})

    # ---- R10 按计划修完够不够毕业 ----
    if expected_total:
        non_alt_left = sum(c["credits"] for c in courses
                           if c["status"] == STATUS_UNTAKEN and not is_alternative(c))
        alt_left = sum(c["credits"] for c in courses
                       if c["status"] == STATUS_UNTAKEN and is_alternative(c))
        reachable = s["earned"] + s["taking"] + non_alt_left + DIRECTION_MIN
        msg = (f"按计划修完可达 {round(reachable, 2)} 学分（已修 {s['earned']} + 在修 {s['taking']}"
               f" + 计划 {round(non_alt_left, 2)} + 方向 {DIRECTION_MIN}），要求 {expected_total}")
        if reachable + TOTAL_EPS >= expected_total:
            _add(out, "R10", "ok", msg, {"reachable": round(reachable, 2), "alternative_left": round(alt_left, 2)})
        else:
            _add(out, "R10", "conflict",
                 f"计划内还差 {round(expected_total - reachable, 2)} 学分才够毕业，方向课之外需要补选修"
                 or msg,
                 {"reachable": round(reachable, 2), "non_alt_left": round(non_alt_left, 2),
                  "alternative_left": round(alt_left, 2)})
    else:
        _add(out, "R10", "pending", "没有总学分，算不出毕业缺口")

    # ---- R3 字段完整性（能推断的就不打扰用户） ----
    fixed, still = [], []
    for c in courses:
        if c["kind"]:
            continue
        guess = infer_kind(c)
        if guess:
            fixed.append(f"{c['name']}→{guess}")
        else:
            still.append(c["name"])
    if fixed:
        _add(out, "R3", "info", f"{len(fixed)} 门课缺少「课程性质」，已按模块路径推断",
             {"inferred": fixed[:20]})
    if still:
        _add(out, "R3", "pending", f"{len(still)} 门课的性质无法推断，需要人工补", {"courses": still})

    no_term = [c["name"] for c in courses if not c["plan_term"] and c["status"] == STATUS_UNTAKEN]
    if no_term:
        _add(out, "R3", "pending", f"{len(no_term)} 门未修读的课没有计划学期，无法排进时间轴",
             {"courses": no_term})

    # ---- R4 学期范围 ----
    bad = [c for c in courses
           if (c["plan_term"] and not 1 <= c["plan_term"] <= TERM_MAX)
           or (c["actual_term"] and not 1 <= c["actual_term"] <= TERM_MAX)]
    if bad:
        _add(out, "R4", "conflict", f"{len(bad)} 门课的学期超出 1~{TERM_MAX}",
             {"courses": [f"{c['name']}→{c['plan_term_raw'] or c['actual_term_raw']}" for c in bad]})
    else:
        spans = sorted({c["plan_term"] for c in courses if c["plan_term"]})
        if spans:
            _add(out, "R4", "ok", f"学期范围合法：{term_label(spans[0])} ~ {term_label(spans[-1])}")
        else:
            _add(out, "R4", "ok", "学期范围合法")

    # ---- R5 重复课程 ----
    seen: dict[str, list[str]] = {}
    for c in courses:
        seen.setdefault(c["code"], []).append(c["name"])
    dups = {k: v for k, v in seen.items() if len(v) > 1}
    if dups:
        _add(out, "R5", "conflict", f"{len(dups)} 个课程号重复出现", {"duplicates": dups})
    else:
        _add(out, "R5", "ok", f"{len(seen)} 个课程号，无重复")

    # ---- R6 方向选择：方向类只该选一个 ----
    directions: dict[str, float] = {}
    for c in courses:
        for seg in c["module_path"]:
            if seg.endswith("方向"):
                directions.setdefault(seg, 0.0)
                if c["status"] == STATUS_PASSED:
                    directions[seg] = round(directions[seg] + c["credits"], 2)
    chosen = {k: v for k, v in directions.items() if v > 0}
    if len(chosen) > 1:
        _add(out, "R6", "conflict", f"已修读多个专业方向（{len(chosen)} 个），方案要求只选一个",
             {"directions": directions})
    elif not chosen:
        _add(out, "R6", "pending", "还没开始修专业方向课，选方向前需要提醒一次",
             {"options": list(directions), "per_direction": DIRECTION_MIN})
    else:
        _add(out, "R6", "ok", f"已锁定方向：{next(iter(chosen))}", {"directions": directions})

    # ---- R7 年级一致 ----
    if profile_grade is None:
        _add(out, "R7", "pending", "画像里没有年级，无法确认方案版本")
    elif int(profile_grade) == int(parsed["grade"]):
        _add(out, "R7", "ok", f"方案年级与画像一致：{parsed['grade']} 级")
    else:
        _add(out, "R7", "conflict",
             f"方案是 {parsed['grade']} 级，画像是 {profile_grade} 级，入库前必须确认",
             {"plan_grade": parsed["grade"], "profile_grade": profile_grade})

    # ---- R8 状态与成绩自相矛盾 ----
    passed_no_score = [c["name"] for c in courses if c["status"] == STATUS_PASSED and not c["score"]]
    taking_with_score = [c["name"] for c in courses if c["status"] == STATUS_TAKING and c["score"]]
    if passed_no_score or taking_with_score:
        _add(out, "R8", "conflict", "「是否通过」与成绩不一致",
             {"passed_no_score": passed_no_score, "taking_with_score": taking_with_score})

    # ---- R9 等级制成绩（算 GPA 前必须先定折算规则） ----
    if s["graded_count"]:
        _add(out, "R9", "info",
             f"{s['graded_count']} 门课是等级制成绩（优/良/合格等），算 GPA 前要先定折算规则",
             {"courses": s["graded_courses"][:20]})

    counts = {lv: sum(1 for f in out if f["level"] == lv)
              for lv in ("ok", "info", "warn", "conflict", "pending")}

    return {
        "stats": s,
        "findings": out,
        "counts": counts,
        "need_confirm": [f for f in out if f["level"] in ("conflict", "pending")],
        "progress": {
            "earned": s["earned"],
            "total": s["total_need"],
            "ratio": round(s["earned"] / s["total_need"], 3) if s["total_need"] else None,
            "taking": s["taking"],
            "remaining": round(s["total_need"] - s["earned"] - s["taking"], 2),
        },
    }
