"""硬件端（ESP32）对接接口。

面向物联网展示屏：ESP32 定时拉取一个极简的 JSON，用来显示「最新一篇论文 /
今日新增 / 文献总数」。因此这里的约定与业务接口不同：

- **不要求登录态**（设备没有 JWT 能力），改用固定 token 校验；
- **返回体保持极小**（ESP32 内存有限，避免解析大 JSON）；
- **字段名固定**：``status / latest_paper / today_added / total_papers``。

安全说明
--------
token 走查询参数会被 Nginx 的 access_log 以明文记录（``?token=...``）。
所以这里同时支持两种传法，推荐硬件端改用请求头：

    GET /api/hardware/dashboard
    X-Hardware-Token: netstudy_esp32_2026

查询参数（``?token=``）保留是为了兼容已经烧录好的固件。
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, status
from sqlalchemy import func, select

from app.api.deps import DbSession
from app.models import Document

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/hardware", tags=["hardware"])

# 设备令牌：优先读环境变量，方便换设备时只改 .env 不改代码。
# 生产环境建议写成随机串，不要把默认值留在服务器上。
DEFAULT_TOKEN = "netstudy_esp32_2026"
TOKEN = os.environ.get("HARDWARE_TOKEN", DEFAULT_TOKEN)

# 「今日」按东八区算（服务器 TZ 已设为 Asia/Shanghai，但数据库存的是 UTC，
# 所以这里显式换算，避免凌晨 0~8 点统计到前一天的数据）
CST = timezone(timedelta(hours=8))


def _verify(token: str | None, header_token: str | None) -> None:
    """校验设备令牌：请求头优先，其次查询参数。"""
    provided = (header_token or token or "").strip()
    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少设备令牌：请用 X-Hardware-Token 请求头或 ?token= 传入",
        )
    # 用 compare_digest 做常量时间比较，避免按字符逐位试探
    if not secrets.compare_digest(provided, TOKEN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="设备令牌无效",
        )


def _today_start_utc() -> datetime:
    """东八区今天 00:00 对应的 UTC 时刻（数据库里时间都是 UTC 存的）。"""
    now_cst = datetime.now(CST)
    start_cst = now_cst.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_cst.astimezone(timezone.utc).replace(tzinfo=None)


@router.get("/dashboard")
async def dashboard(
    db: DbSession,
    token: str | None = Query(default=None, description="设备令牌（不推荐，会进访问日志）"),
    x_hardware_token: str | None = Header(default=None, description="设备令牌（推荐）"),
) -> dict[str, Any]:
    """ESP32 仪表盘数据。

    返回：

    ```json
    {"status": "online", "latest_paper": "...", "today_added": 5, "total_papers": 128}
    ```
    """
    _verify(token, x_hardware_token)

    # 总数：只统计已解析成功的文档，失败/处理中不算「文献」
    total = 0
    latest_paper = ""
    today_added = 0
    try:
        total = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Document)
                    .where(Document.status == "ready")
                )
            ).scalar_one()
            or 0
        )

        # 最新一篇：按上传时间倒序取一条，去掉扩展名让显示更干净
        row = (
            await db.execute(
                select(Document.name)
                .where(Document.status == "ready")
                .order_by(Document.uploaded_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_paper = _short_name(row or "")

        today_added = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Document)
                    .where(
                        Document.status == "ready",
                        Document.uploaded_at >= _today_start_utc(),
                    )
                )
            ).scalar_one()
            or 0
        )
    except Exception as exc:  # noqa: BLE001
        # 数据库抖动时不要让设备端拿到 500 后白屏，返回 online=false 让屏幕显示「离线」
        logger.exception("硬件接口查询失败")
        return {
            "status": "offline",
            "latest_paper": "",
            "today_added": 0,
            "total_papers": 0,
            "error": str(exc)[:120],
        }

    return {
        "status": "online",
        "latest_paper": latest_paper,
        "today_added": today_added,
        "total_papers": total,
    }


def _short_name(name: str, limit: int = 48) -> str:
    """去掉扩展名并截断，ESP32 屏幕一行放不下长标题。"""
    text = (name or "").strip()
    for suffix in (".pdf", ".docx", ".doc", ".md", ".markdown", ".txt", ".pptx", ".xlsx"):
        if text.lower().endswith(suffix):
            text = text[: -len(suffix)]
            break
    return text[:limit]
