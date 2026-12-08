"""每日计数校准 —— 原 Java 后端 `@Scheduled(cron = "0 0 3 * * ?")` 的等价物。

为什么需要它
------------
冗余计数列（`like_count` / `favorite_count` / `comment_count` / `follower_count` …）
平时靠业务操作里的原子自增维护，正常情况下不会漂移。但以下情况会：

  - 并发异常、进程被 kill 时只完成了主流程没完成计数；
  - 代码里刻意的容错分支（例如「删评论时计数递减失败不阻断删除」）；
  - 手工改库 / 批量导入脚本 / 直接从 SQL 插数据；
  - 级联删除只走了一部分。

Java 版用每天凌晨 3 点的定时任务兜底，迁移到 Python 时漏掉了这一块，
于是计数错误只能靠人肉发现。本模块把它补回来。

设计取舍
--------
  - **只重算能由明细表推导的列**：`view_count` 没有明细表，无法重算，不参与校准。
  - **每条 UPDATE 单独提交**：一条失败不牵连其它条（MySQL 是语句级容错）。
  - **不立刻执行**：启动后先睡到下一个整点（默认 03:00），避免启动瞬间的写压力。
  - **可关可调**：`COUNTER_CALIBRATION_ENABLED=false` 关闭，
    `COUNTER_CALIBRATION_HOUR` 调整执行时点。

手动跑一次（运维 / 验证）：

    .venv\\Scripts\\python.exe -m app.tasks.counter_calibration --once
"""
from __future__ import annotations

import asyncio
import logging
import random
import socket
import sys
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.config import settings
from app.db import redis as redis_db
from app.db.session import AsyncSessionLocal

log = logging.getLogger("counter_calibration")

# 多实例抢锁用的 Redis 键（TTL 1 小时，足够跑完一轮校准）
_LOCK_KEY = "task:counter_calibration"

# (可读名字, SQL)。顺序：先子表相关的资源/帖子计数，再用户维度汇总 ——
# 因为 user.total_likes_received 依赖 resource.like_count 已经校准过。
_STATEMENTS: tuple[tuple[str, str], ...] = (
    (
        "resource.like_count",
        "UPDATE resource r SET r.like_count = "
        "(SELECT COUNT(*) FROM resource_like rl WHERE rl.resource_id = r.id)",
    ),
    (
        "resource.favorite_count",
        "UPDATE resource r SET r.favorite_count = "
        "(SELECT COUNT(*) FROM favorite f WHERE f.resource_id = r.id)",
    ),
    (
        "comment.like_count",
        "UPDATE comment c SET c.like_count = "
        "(SELECT COUNT(*) FROM comment_like cl WHERE cl.comment_id = c.id)",
    ),
    (
        "post.like_count",
        "UPDATE post p SET p.like_count = "
        "(SELECT COUNT(*) FROM post_like pl WHERE pl.post_id = p.id)",
    ),
    (
        "post.favorite_count",
        "UPDATE post p SET p.favorite_count = "
        "(SELECT COUNT(*) FROM post_favorite pf WHERE pf.post_id = p.id)",
    ),
    (
        "post.comment_count",
        "UPDATE post p SET p.comment_count = "
        "(SELECT COUNT(*) FROM post_comment pc WHERE pc.post_id = p.id AND pc.deleted = 0)",
    ),
    (
        "post_comment.like_count",
        "UPDATE post_comment pc SET pc.like_count = "
        "(SELECT COUNT(*) FROM post_comment_like pcl WHERE pcl.comment_id = pc.id)",
    ),
    (
        "user.resource_count",
        "UPDATE `user` u SET u.resource_count = "
        "(SELECT COUNT(*) FROM resource r WHERE r.upload_user_id = u.id AND r.status = 1)",
    ),
    (
        "user.follower_count",
        "UPDATE `user` u SET u.follower_count = "
        "(SELECT COUNT(*) FROM follow f WHERE f.followed_id = u.id)",
    ),
    (
        "user.following_count",
        "UPDATE `user` u SET u.following_count = "
        "(SELECT COUNT(*) FROM follow f WHERE f.follower_id = u.id)",
    ),
    (
        "user.total_likes_received",
        "UPDATE `user` u SET u.total_likes_received = COALESCE("
        "(SELECT SUM(r.like_count) FROM resource r "
        "WHERE r.upload_user_id = u.id AND r.status = 1), 0)",
    ),
)


async def recalibrate() -> dict[str, int]:
    """执行一轮校准，返回 {列名: 影响行数}；值为 -1 表示该条失败（已记日志，不影响其它条）。"""
    summary: dict[str, int] = {}
    async with AsyncSessionLocal() as db:
        for name, sql in _STATEMENTS:
            try:
                result = await db.execute(text(sql))
                await db.commit()
                summary[name] = result.rowcount or 0
            except Exception as e:  # noqa: BLE001
                await db.rollback()
                summary[name] = -1
                log.warning("计数校准失败 %s: %s", name, e)
    return summary


def seconds_until(hour: int, now: datetime | None = None) -> float:
    """距离下一个 ``hour``:00 的秒数（跨天时算到明天）。"""
    now = now or datetime.now()
    target = now.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def daily_loop(hour: int | None = None) -> None:
    """每天固定时点校准一次，直到任务被 cancel（应用退出）。

    多 worker / 多实例部署时每个进程都会起这个循环，靠 Redis 的 SET NX 抢锁
    保证同一时刻只有一个进程真正执行（Redis 不可用时退化为「都执行」，
    结果幂等，只是白跑几遍）。
    """
    hour = settings.counter_calibration_hour if hour is None else hour
    log.info("计数校准已启用：每天 %02d:00 执行", hour)
    while True:
        wait = seconds_until(hour) + random.uniform(0, 60)  # 抖动，避免多实例整点齐发
        log.info("距离下次计数校准约 %.0f 分钟", wait / 60)
        await asyncio.sleep(wait)

        acquired = await redis_db.raw_set_nx(_LOCK_KEY, socket.gethostname(), 3600)
        if acquired is False:
            log.info("计数校准已由其它实例执行，本进程跳过")
            continue
        try:
            log.info("计数校准完成：%s", await recalibrate())
        except Exception as e:  # noqa: BLE001 - 单次失败不能让后台循环退出
            log.exception("计数校准异常：%s", e)
        finally:
            if acquired:
                await redis_db.raw_delete(_LOCK_KEY)


async def _cli(argv: list[str]) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    if "--once" not in argv:
        print("用法: python -m app.tasks.counter_calibration --once")
        return 2
    summary = await recalibrate()
    log.info("一次性校准结果：%s", summary)
    failed = [k for k, v in summary.items() if v < 0]
    if failed:
        log.error("以下计数项校准失败：%s", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli(sys.argv[1:])))
