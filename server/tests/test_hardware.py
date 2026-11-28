# -*- coding: utf-8 -*-
"""硬件端接口（/api/hardware/dashboard）的单元测试。

不依赖 MySQL：用依赖覆盖把 ``get_db`` 换成一个按调用顺序返回结果的假会话，
只验证「令牌校验」与「返回结构」这两件真正容易出错的事。
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _FakeSession:
    """按 execute 调用顺序依次返回 pre-canned 结果。"""

    def __init__(self, values: list[Any]) -> None:
        self._values = list(values)
        self.calls = 0

    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        index = min(self.calls, len(self._values) - 1)
        self.calls += 1
        return _FakeResult(self._values[index])


@pytest.fixture()
def client() -> TestClient:
    # 顺序：总数、最新一篇的文件名、今日新增
    session = _FakeSession([128, "2312.10997v5.pdf", 5])

    async def _override_db():
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_route_is_registered() -> None:
    paths = app.openapi()["paths"]
    assert "/api/hardware/dashboard" in paths, "hardware 路由未注册，设备端会 404"


def test_query_token_returns_dashboard(client: TestClient) -> None:
    response = client.get("/api/hardware/dashboard?token=netstudy_esp32_2026")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "online",
        "latest_paper": "2312.10997v5",  # 扩展名被去掉
        "today_added": 5,
        "total_papers": 128,
    }


def test_header_token_also_works(client: TestClient) -> None:
    response = client.get(
        "/api/hardware/dashboard", headers={"X-Hardware-Token": "netstudy_esp32_2026"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_missing_token_is_rejected(client: TestClient) -> None:
    response = client.get("/api/hardware/dashboard")
    assert response.status_code == 401
    assert "令牌" in response.json()["message"]


def test_wrong_token_is_rejected(client: TestClient) -> None:
    response = client.get("/api/hardware/dashboard?token=wrong-token")
    assert response.status_code == 403


def test_long_title_is_truncated(client: TestClient) -> None:
    from app.api import hardware

    long_name = "A Very Long Survey Title About Retrieval Augmented Generation " * 3 + ".pdf"
    assert len(hardware._short_name(long_name)) == 48
    assert hardware._short_name("note.md") == "note"
