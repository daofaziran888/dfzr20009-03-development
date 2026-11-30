"""评级证据看板路由：申报人送审指定材料、评议席受理轮次与签结论。

与通用资源路由分离，固定路径先于 /api/{module} 动态路由注册。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.schemas import ActionPayload, ActionResult, SubmissionPayload
from app.services.review import ReviewService

router = APIRouter(prefix="/api/review-board", tags=["评级证据看板"])


def _service() -> ReviewService:
    return ReviewService()


@router.get("")
def board() -> dict:
    """证据看板：申报、学员、可用考评、轮次与材料、定案快照一站式数据。"""
    return _service().board()


@router.post("/reviews/{review_id}/submissions", response_model=ActionResult)
def submit_material(review_id: int, payload: SubmissionPayload) -> ActionResult:
    """申报人把指定考评材料送交评议席（补交进入可办轮次）。"""
    entry, message = _service().submit_material(review_id, payload.assessment_id)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/rounds/{round_id}/accept", response_model=ActionResult)
def accept_round(round_id: int) -> ActionResult:
    """评议席受理一轮送审；被撤回退回的轮次须重新受理。"""
    entry, message = _service().accept_round(round_id)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/rounds/{round_id}/decide", response_model=ActionResult)
def decide_round(round_id: int, payload: ActionPayload) -> ActionResult:
    """评议席签结论；服务端复检材料考评未撤回，定案冻结评分快照。"""
    entry, message = _service().decide_round(round_id, payload.remark or "")
    return ActionResult(ok=entry is not None, message=message, entry=entry)
