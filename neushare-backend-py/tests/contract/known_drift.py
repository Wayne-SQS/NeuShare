"""已知的契约演进差异：golden 是 Java 时代的历史快照，Python 仍在继续演进。

只豁免两类，其余任何差异都必须保持红色 —— 这才是这套基准的价值所在：

1. ``V5_EXTRA_FIELDS``：V5 起 Python 在资源类响应上**多返回**的检索/课程元数据字段
   （Java 时代 VO 里没有）。属于有意的功能演进，不是回归。
2. ``TIME_DEPENDENT_PATHS``：golden 里带"当前时间"语义的字段。例如
   ``stats.overview.recentUploads`` 统计"最近 7 天上传数"，基准采集于 2026-11-17，
   隔天重放必然为 0 —— 这是基准自身的时间依赖，与代码无关。

判定严格到"字段名 + 差异类型"：只忽略"多出来的这些字段"，
值不一致、字段缺失、多出别的字段，仍然报红。
"""
from __future__ import annotations

# V5 起新增的资源元数据字段（golden 的 Java VO 里不存在）
# allowAiParse：V10（2026-12）新增的「发布者授权 AI 解析」标记，同属有意演进
V5_EXTRA_FIELDS = frozenset(
    {"courseName", "teacher", "schoolYear", "term", "relevance", "allowAiParse"}
)

# 带时间语义、跨天必然漂移的响应字段（末级字段名）
TIME_DEPENDENT_PATHS = frozenset({"recentUploads"})


def is_allowed_extra(diff: dict) -> bool:
    """响应里"多出来的 V5 字段"：差异类型必须是 extra，且末级字段名在清单内。"""
    path = str(diff.get("path") or "")
    return diff.get("kind") == "extra" and path.split(".")[-1] in V5_EXTRA_FIELDS


def is_time_dependent(diff: dict) -> bool:
    """仅限明确标注为时间依赖的字段（值不同也算，因为它天然随时间变化）。"""
    path = str(diff.get("path") or "")
    return path.split(".")[-1] in TIME_DEPENDENT_PATHS
