"""跨模块共用的小工具（目前只有时间格式化）。

时间格式为什么必须统一
----------------------
主后端 ``neushare-backend-py`` 的 ``app/utils/common.fmt_dt`` 用
``%Y-%m-%dT%H:%M:%S``（ISO 风格），Web 前端与鸿蒙/安卓客户端都按这个形状做
展示和解析。AI 服务曾经用 ``%Y-%m-%d %H:%M:%S``（空格分隔），同一份前端要
兼容两种形状 —— 一旦某个调用方用 ``new Date(str)`` 解析，空格版在部分浏览器
上就会解析失败。因此这里统一成与主后端一致的 ISO 形态，不要再各写一份。
"""
from __future__ import annotations

from datetime import datetime

# 与 neushare-backend-py/app/utils/common.py 保持一致：秒级、不带时区后缀
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def fmt_dt(dt: datetime | None) -> str:
    """把 datetime 格式化成接口里的标准时间字符串；None 返回空串。"""
    return dt.strftime(TIME_FORMAT) if dt else ""
