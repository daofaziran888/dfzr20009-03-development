"""评级申报领域服务：申报人证据看板、送审轮次、指定材料与评议定案。

业务约束：
- 申报人在证据看板把「指定材料」（本学员已通过且未撤回的考评）送交评议席，一次送审开一轮；
- 同名学员的通过考评按 apprentice_id 隔离，不能互相用作申报材料；
- 轮次须先受理（待受理→已受理）才能签结论；关联材料被撤回时已受理轮次退回待受理，
  必须重新受理一轮后才能签结论；
- 签结论瞬间在服务端复检材料考评仍为「已确认 + 通过」，撤回成绩一律拒签；
- 一张申报只能有一个已定案轮次，定案时冻结实际使用的评分快照，之后仍可打开核对。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

ROUND_MODULE = "review_round"
REVIEW_STATUSES = ["草稿", "待送审", "评议中", "待补材料", "已定案", "已撤回"]
SUBMISSION_VALID = "有效"
SUBMISSION_WITHDRAWN = "已失效（考评撤回）"


def _today() -> str:
    return date.today().isoformat()


def _is_passed_confirmed(assessment: dict[str, Any] | None) -> bool:
    return (
        assessment is not None
        and assessment.get("status") == "已确认"
        and assessment.get("result") == "pass"
    )


def _snapshot(assessment: dict[str, Any]) -> dict[str, Any]:
    """定案瞬间冻结实际使用的评分结果，后续考评撤回不影响已定案记录。"""
    return {
        "assessment_id": assessment["id"],
        "考核项目": assessment.get("考核项目", ""),
        "评分结果": assessment.get("评分结果", ""),
        "考评日期": assessment.get("考评日期", ""),
        "登记编号": assessment.get("登记编号", ""),
    }


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "申报材料"
    OPERATION_TERM = "提交申报"
    ACTION_HOLD = None
    LIST_FIELDS = ["申报级别", "技艺类别", "推荐单位", "材料提交日", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["申报级别", "技艺类别", "推荐单位"]
    STATUS_ORDER = REVIEW_STATUSES
    ACTION_RULES = {"提交申报": "评议中", "提交确认": "待送审", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 申报须挂在已确认学员名下，证据看板按 apprentice_id 隔离同名学员的考评。
        apprentice_id = values.get("apprentice_id")
        if apprentice_id is not None:
            aid = int(apprentice_id) if not isinstance(apprentice_id, int) else apprentice_id
            apprentice = store.find("apprentice", aid)
            if apprentice is None:
                return None, [f"关联学员ID {apprentice_id} 不存在"]
            if apprentice.get("status") != "已确认":
                return None, [f"学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认授徒记录"]
            values = dict(values)
            values["apprentice_id"] = aid
        entry, missing = super()._create_entry(values)
        if entry is not None and apprentice_id is not None:
            entry["apprentice_id"] = aid
            entry.setdefault("material_broken", False)
            entry.setdefault("decided_round_id", None)
            entry.setdefault("decided_assessment_id", None)
        return entry, missing

    # ----------------------------- 通用动作 -----------------------------

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            result = self._run_action(entry_id, action)
            if result[0] is None:
                return result
        # 撤回申报时终止其全部未定案轮次，防止评议席继续受理或签结论。
        if action == "撤回记录":
            self.close_for_review_withdrawal(entry_id)
        return result

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "提交申报":
            # 提交申报须有一轮有效送审材料，且不能对已定案/已撤回申报重复提交。
            if entry.get("status") in ("已定案", "已撤回"):
                return None, f"申报当前为{entry.get('status')}，不可重复提交申报"
            if entry.get("material_broken"):
                return None, "指定材料已失效，请先在证据看板补送新的考评材料"
            rounds = store.cross_ref(ROUND_MODULE, "review_id", entry_id)
            if not any(self._open_round(r) and self._has_effective_submission(r) for r in rounds):
                return None, "尚未送交有效的指定考评材料，无法提交申报，请先在证据看板送审"
        elif action == "撤回记录" and entry.get("status") == "已定案":
            return None, "评级已定案，结论与评分快照已冻结，不可撤回"

        entry["status"] = target
        entry["pending"] = target not in ("已定案", "已撤回")
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    # ----------------------------- 证据看板 -----------------------------

    def board(self) -> dict[str, Any]:
        """汇总申报、学员、可用考评、轮次与送审材料，供申报人证据看板展示。"""
        cards = [
            {"label": "申报总数", "value": 0},
            {"label": "待送审/待补材料", "value": 0},
            {"label": "评议中", "value": 0},
            {"label": "已定案", "value": 0},
            {"label": "材料失效", "value": 0},
        ]
        items: list[dict[str, Any]] = []
        rows = store.rows(self.MODULE)
        for review in rows:
            apprentice_id = review.get("apprentice_id")
            apprentice = store.find("apprentice", apprentice_id) if apprentice_id else None
            rounds = sorted(
                store.cross_ref(ROUND_MODULE, "review_id", review["id"]),
                key=lambda r: r["id"],
            )
            candidates = self._candidate_assessments(review, rounds)
            decided_round = next((r for r in rounds if r["status"] == "已定案"), None)
            item = {
                "review": review,
                "apprentice": apprentice,
                "candidate_assessments": candidates,
                "rounds": rounds,
                "decided_round": decided_round,
                "can_submit": self._can_submit(review, rounds),
            }
            items.append(item)
            cards[0]["value"] += 1
            if review.get("status") in ("待送审", "待补材料"):
                cards[1]["value"] += 1
            if review.get("status") == "评议中":
                cards[2]["value"] += 1
            if review.get("status") == "已定案":
                cards[3]["value"] += 1
            if review.get("material_broken"):
                cards[4]["value"] += 1
        return {"cards": cards, "items": items}

    def _candidate_assessments(
        self, review: dict[str, Any], rounds: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """本学员名下通过、未撤回、未在进行中轮次送过的考评，才可作为指定材料。"""
        apprentice_id = review.get("apprentice_id")
        if not apprentice_id:
            return []
        used_ids = {
            sub.get("assessment_id")
            for rnd in rounds
            for sub in rnd.get("submissions", [])
        }
        candidates: list[dict[str, Any]] = []
        for assessment in store.cross_ref("assessment", "apprentice_id", apprentice_id):
            if not _is_passed_confirmed(assessment):
                continue
            if assessment["id"] in used_ids:
                continue
            candidates.append(assessment)
        return candidates

    def _can_submit(self, review: dict[str, Any], rounds: list[dict[str, Any]]) -> bool:
        if review.get("status") in ("已定案", "已撤回"):
            return False
        if review.get("material_broken"):
            return False
        return any(self._open_round(r) and self._has_effective_submission(r) for r in rounds)

    @staticmethod
    def _open_round(rnd: dict[str, Any]) -> bool:
        return rnd.get("status") in ("待受理", "已受理")

    @staticmethod
    def _has_effective_submission(rnd: dict[str, Any]) -> bool:
        return any(
            sub.get("state") == SUBMISSION_VALID for sub in rnd.get("submissions", [])
        )

    # ----------------------------- 送审材料 -----------------------------

    def submit_material(
        self, review_id: int, assessment_id: int
    ) -> tuple[dict[str, Any] | None, str]:
        # 先在事务外完成跨模块只读校验，错误信息直接面向看板操作。
        review = store.find(self.MODULE, review_id)
        if review is None:
            return None, f"{self.ENTITY} {review_id} 不存在或已归档"
        if review.get("status") in ("已定案", "已撤回"):
            return None, f"申报当前为{review.get('status')}，不再接收送审材料"
        apprentice_id = review.get("apprentice_id")
        if not apprentice_id:
            return None, "申报未关联学员，无法核对考评材料"
        assessment = store.find("assessment", assessment_id)
        if assessment is None:
            return None, f"考评 {assessment_id} 不存在或已归档"
        # 同名学员的通过考评不能互相用作申报材料：必须是本学员名下考评。
        if assessment.get("apprentice_id") != apprentice_id:
            return None, "该考评属于其他学员，不能作为本申报的指定材料"
        if not _is_passed_confirmed(assessment):
            return None, "该考评未通过或已撤回，不能作为指定送审材料"

        with store.edit(ROUND_MODULE):
            rounds = store.cross_ref(ROUND_MODULE, "review_id", review_id)
            if any(rnd.get("status") == "已定案" for rnd in rounds):
                return None, "本申报已有定案轮次，一次有效送审只能得到一个定案"
            if any(rnd.get("status") == "已受理" for rnd in rounds):
                return None, "评议席已受理当前轮次，暂不接收补交；若依据撤回轮次会退回待受理"
            for rnd in rounds:
                if self._open_round(rnd):
                    for sub in rnd.get("submissions", []):
                        if sub.get("assessment_id") == assessment_id:
                            return None, "该考评已在进行中轮次送交，请勿重复送审"

            round_rows = store.rows(ROUND_MODULE)
            next_round_id = max((int(r.get("id", 0)) for r in round_rows), default=0) + 1
            next_sub_id = max(
                (int(s.get("id", 0)) for r in round_rows for s in r.get("submissions", [])),
                default=0,
            ) + 1
            now = _today()

            # 可办轮次：待受理轮次（含被撤回退回的轮次）接收补交；没有则新开一轮。
            target_round = next(
                (rnd for rnd in rounds if rnd.get("status") == "待受理"), None
            )
            if target_round is None:
                sequence = len(rounds) + 1
                target_round = {
                    "id": next_round_id,
                    "review_id": review_id,
                    "apprentice_id": apprentice_id,
                    "sequence_no": sequence,
                    "status": "待受理",
                    "evidence_broken": False,
                    "effective_submission_id": None,
                    "conclusion": None,
                    "created_at": now,
                    "accepted_at": None,
                    "decided_at": None,
                    "decided_snapshot": None,
                    "submissions": [],
                }
                round_rows.append(target_round)
                next_round_id += 1

            submission = {
                "id": next_sub_id,
                "assessment_id": assessment_id,
                "考核项目": assessment.get("考核项目", ""),
                "评分结果": assessment.get("评分结果", ""),
                "考评日期": assessment.get("考评日期", ""),
                "submitted_at": now,
                "state": SUBMISSION_VALID,
                "effective": False,
                "invalidate_reason": None,
            }
            target_round.setdefault("submissions", []).append(submission)
            # 退回待受理的轮次收到有效补交后恢复受理资格。
            target_round["evidence_broken"] = False
            round_payload = dict(target_round)

        with store.edit(self.MODULE):
            review = store.find(self.MODULE, review_id)
            review["material_broken"] = False
            review["assessment_id"] = assessment_id
            if review.get("status") in ("草稿", "待补材料", "待送审"):
                review["status"] = "待送审"
            review["pending"] = review.get("status") not in ("已定案", "已撤回")
        return round_payload, "指定考评材料已送交评议席"

    # ----------------------------- 受理 / 定案 -----------------------------

    def accept_round(self, round_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.edit(ROUND_MODULE):
            rnd = self._find_round(round_id)
            if rnd is None:
                return None, f"评议轮次 {round_id} 不存在或已归档"
            review = store.find(self.MODULE, rnd["review_id"])
            if review is not None and review.get("status") == "已撤回":
                return None, "所属申报已撤回，该轮次不再受理"
            if rnd["status"] == "已定案":
                return None, "该轮次已定案，无需重复受理"
            if rnd.get("evidence_broken"):
                return None, "该轮次指定材料已失效，须由申请人补送新材料后重新受理"
            if not self._has_effective_submission(rnd):
                return None, "该轮次没有有效送审材料，不能受理"
            rnd["status"] = "已受理"
            rnd["accepted_at"] = rnd.get("accepted_at") or _today()
            payload = dict(rnd)
        self._sync_review_status(rnd["review_id"])
        return payload, "评议轮次已受理，评议人可核对材料后签结论"

    def decide_round(
        self, round_id: int, conclusion: str
    ) -> tuple[dict[str, Any] | None, str]:
        conclusion = (conclusion or "").strip()
        if not conclusion:
            return None, "签结论须填写评议结论"
        with store.edit(ROUND_MODULE):
            rnd = self._find_round(round_id)
            if rnd is None:
                return None, f"评议轮次 {round_id} 不存在或已归档"
            review_id = rnd["review_id"]
            review = store.find(self.MODULE, review_id)
            if review is None:
                return None, f"{self.ENTITY} {review_id} 不存在或已归档"
            if review.get("status") == "已撤回":
                return None, "所属申报已撤回，不得签结论"
            # 同一申报一次有效送审只能得到一个定案，不得由两张考评各结一次。
            if any(other.get("status") == "已定案" for other in self._rounds_of(review_id)):
                return None, "本申报已存在定案轮次，不得重复定案"
            if rnd["status"] == "已定案":
                return None, "该轮次已定案，不能重复签结论"
            if rnd["status"] != "已受理":
                return None, "轮次尚未受理，须重新受理一轮后才能签结论"

            # 服务端权威复检优先于缓存标记：对仍有效的材料逐张核对考评实时状态，
            # 撤回成绩一律拒绝（覆盖撤回与受理状态并存的到达顺序）。
            effective = [
                sub for sub in rnd.get("submissions", [])
                if sub.get("state") == SUBMISSION_VALID
            ]
            if not effective:
                return None, "轮次缺少有效送审材料，无依据的评议定案已阻止"
            for sub in effective:
                assessment = store.find("assessment", sub["assessment_id"])
                if not _is_passed_confirmed(assessment):
                    return None, "送审考评已撤回或不再通过，服务端拒绝据此签结论"
            if rnd.get("evidence_broken"):
                return None, "该轮次材料已失效，须重新受理并补送有效材料后才能签结论"
            chosen = effective[-1]
            assessment = store.find("assessment", chosen["assessment_id"])
            for sub in rnd["submissions"]:
                sub["effective"] = sub is chosen
            rnd["effective_submission_id"] = chosen["id"]
            rnd["status"] = "已定案"
            rnd["decided_at"] = _today()
            rnd["conclusion"] = conclusion
            # 冻结当时实际使用的评分结果，定案后仍可打开核对。
            rnd["decided_snapshot"] = _snapshot(assessment)
            payload = dict(rnd)

        with store.edit(self.MODULE):
            review = store.find(self.MODULE, review_id)
            review["status"] = "已定案"
            review["pending"] = False
            review["material_broken"] = False
            review["decided_round_id"] = round_id
            review["decided_assessment_id"] = assessment["id"]
        return payload, "评议结论已签，评级定案并冻结评分快照"

    # ----------------------------- 考评撤回联动 -----------------------------

    def invalidate_for_assessment(self, assessment_id: int) -> None:
        """考核评估撤回与指定材料关联的考评时，阻止无依据的评议定案。"""
        with store.edit(ROUND_MODULE):
            touched_reviews: set[int] = set()
            for rnd in store.rows(ROUND_MODULE):
                if rnd.get("status") == "已定案":
                    # 已定案轮次只保留快照，不被后续撤回影响。
                    continue
                hit = False
                for sub in rnd.get("submissions", []):
                    if sub.get("assessment_id") == assessment_id and sub.get("state") == SUBMISSION_VALID:
                        sub["state"] = SUBMISSION_WITHDRAWN
                        sub["effective"] = False
                        sub["invalidate_reason"] = "关联考评已被监考人撤回"
                        hit = True
                if hit:
                    rnd["effective_submission_id"] = None
                    rnd["evidence_broken"] = True
                    # 评议席先看过材料但未签结论：撤回到达后退回待受理，须重新受理。
                    if rnd.get("status") == "已受理":
                        rnd["status"] = "待受理"
                        rnd["accepted_at"] = None
                    touched_reviews.add(rnd["review_id"])
        for review_id in touched_reviews:
            self._mark_material_broken(review_id)

    def close_for_review_withdrawal(self, review_id: int) -> None:
        """撤回申报时终止其全部未定案轮次。"""
        with store.edit(ROUND_MODULE):
            for rnd in store.cross_ref(ROUND_MODULE, "review_id", review_id):
                if rnd.get("status") != "已定案":
                    rnd["status"] = "待受理"
                    rnd["evidence_broken"] = True
                    rnd["effective_submission_id"] = None

    def _mark_material_broken(self, review_id: int) -> None:
        with store.edit(self.MODULE):
            review = store.find(self.MODULE, review_id)
            if review is None or review.get("status") in ("已定案", "已撤回"):
                return
            review["material_broken"] = True
            review["status"] = "待补材料"
            review["pending"] = True

    def _sync_review_status(self, review_id: int) -> None:
        with store.edit(self.MODULE):
            review = store.find(self.MODULE, review_id)
            if review is None or review.get("status") in ("已定案", "已撤回"):
                return
            rounds = self._rounds_of(review_id)
            if any(rnd.get("status") == "已受理" for rnd in rounds):
                review["status"] = "评议中"
                review["pending"] = True

    # ----------------------------- 查询辅助 -----------------------------

    def _find_round(self, round_id: int) -> dict[str, Any] | None:
        return next(
            (rnd for rnd in store.rows(ROUND_MODULE) if rnd.get("id") == round_id), None
        )

    def _rounds_of(self, review_id: int) -> list[dict[str, Any]]:
        return store.cross_ref(ROUND_MODULE, "review_id", review_id)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["with_assessment"] = sum(1 for r in rows if r.get("assessment_id"))
        base["with_apprentice"] = sum(1 for r in rows if r.get("apprentice_id"))
        base["material_broken"] = sum(1 for r in rows if r.get("material_broken"))
        base["decided"] = sum(1 for r in rows if r.get("status") == "已定案")
        base["rounds"] = len(store.rows(ROUND_MODULE))
        return base
