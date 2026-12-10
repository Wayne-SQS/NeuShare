"""标签 / 图片列表规范化：写进 MySQL JSON 列前必须是合法 JSON 字符串。

真实联调发现：教师上传资源时前端传 ``tags="操作系统,进程,线程"``，
后端原样写进 ``resource.tags``（JSON 列）→ MySQL 3140 Invalid JSON text → HTTP 500。
这里锁死「逗号串 / JSON 串 / list 三种形态都能写成合法 JSON 数组」。
"""
from __future__ import annotations

import json

from app.services.resource_service import _norm_tags
from app.utils.common import to_json_list


def test_comma_separated_string_becomes_json_array():
    assert json.loads(to_json_list("操作系统,进程,线程")) == ["操作系统", "进程", "线程"]


def test_json_string_is_parsed_and_deduped():
    assert json.loads(to_json_list('["a", "a", "b"]')) == ["a", "b"]


def test_python_list_is_dumped():
    assert json.loads(to_json_list(["考研", "408"])) == ["考研", "408"]


def test_empty_values_become_none():
    assert to_json_list(None) is None
    assert to_json_list("") is None
    assert to_json_list("   ") is None
    assert to_json_list([]) is None


def test_mixed_separators():
    assert json.loads(to_json_list("a，b、c;d e")) == ["a", "b", "c", "d", "e"]


def test_resource_tags_helper_always_returns_valid_json():
    # 这是 3140 的直接复现点：只要返回值能被 json.loads，就不会再 500
    assert json.loads(_norm_tags("操作系统,进程")) == ["操作系统", "进程"]
    assert json.loads(_norm_tags('["操作系统"]')) == ["操作系统"]
    assert _norm_tags(None) is None
