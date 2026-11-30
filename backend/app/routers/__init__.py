"""业务路由汇总：固定看板路由先注册，避免被通用 /api/{module} 动态路由抢先匹配。"""
from __future__ import annotations

from app.routers import resource, review_board

ROUTERS = [review_board, resource]
