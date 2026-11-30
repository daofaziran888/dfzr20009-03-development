"""评级证据看板测试：送审轮次、指定材料、撤回联动、重新受理与定案快照。

核心剧情：同一学员有两张通过的手工雕刻考评（86 分、91 分）。评议席先收到 86 分
材料但未签结论；监考人撤回该考评的同时学员补交 91 分材料。看板必须保证：
- 撤回依据阻止无依据定案，补交新材料并重新受理后才能签结论；
- 服务端拒绝拿已撤回成绩签结论；
- 同名学员的通过考评不得互相用作材料；
- 一次有效送审只产生一个定案，定案冻结实际使用的评分快照。
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_board.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.active.set(None)
    store.__init__()
    yield


def make_apprentice(name: str) -> int:
    resp = client.post("/api/apprentice", json={
        "values": {"学员姓名": name, "入门时间": "2024-09-01", "所学技艺": "手工雕刻",
                    "lineage_id": 4, "technique_id": 1}
    })
    assert resp.json()["ok"] is True
    apprentice_id = resp.json()["entry"]["id"]
    confirmed = client.post(f"/api/apprentice/{apprentice_id}/actions", json={"action": "登记学徒"})
    assert confirmed.json()["ok"] is True
    return apprentice_id


def make_pass_assessment(apprentice_id: int, project: str, score: str) -> int:
    resp = client.post("/api/assessment", json={
        "values": {"考核项目": project, "评分结果": score, "考评日期": "2025-03-01",
                    "apprentice_id": apprentice_id}
    })
    assert resp.json()["ok"] is True
    assessment_id = resp.json()["entry"]["id"]
    with store.edit("assessment"):
        store.find("assessment", assessment_id)["result"] = "pass"
    confirmed = client.post(f"/api/assessment/{assessment_id}/actions", json={"action": "确认考评"})
    assert confirmed.json()["ok"] is True
    return assessment_id


def make_review(apprentice_id: int) -> int:
    resp = client.post("/api/review", json={
        "values": {"申报级别": "省级非遗传承人", "技艺类别": "手工雕刻",
                    "推荐单位": "省文旅厅", "apprentice_id": apprentice_id}
    })
    assert resp.json()["ok"] is True
    return resp.json()["entry"]["id"]


def board_item(review_id: int) -> dict:
    payload = client.get("/api/review-board").json()
    return next(item for item in payload["items"] if item["review"]["id"] == review_id)


def test_board_aggregates_reviews_candidates_and_rounds():
    resp = client.get("/api/review-board")
    assert resp.status_code == 200
    payload = resp.json()
    assert {card["label"] for card in payload["cards"]} >= {"申报总数", "评议中", "已定案", "材料失效"}
    seed_item = board_item(3)
    assert [a["id"] for a in seed_item["candidate_assessments"]] == []
    assert seed_item["rounds"][0]["status"] == "待受理"


def test_same_name_apprentice_assessments_are_isolated():
    apprentice_a = make_apprentice("同名学员")
    apprentice_b = make_apprentice("同名学员")
    b_assessment = make_pass_assessment(apprentice_b, "手工雕刻考评B", "良好(88分)")
    review_id = make_review(apprentice_a)

    item = board_item(review_id)
    # 看板只列本学员名下的考评，同名另一人的通过考评不可见。
    assert all(a["id"] != b_assessment for a in item["candidate_assessments"])

    resp = client.post(
        f"/api/review-board/reviews/{review_id}/submissions",
        json={"assessment_id": b_assessment},
    )
    assert resp.json()["ok"] is False
    assert "其他学员" in resp.json()["message"]


def test_withdrawn_evidence_blocks_decision_until_resubmit_and_reaccept():
    apprentice = make_apprentice("雕刻学员")
    a86 = make_pass_assessment(apprentice, "手工雕刻考评(86)", "良好(86分)")
    a91 = make_pass_assessment(apprentice, "手工雕刻考评(91)", "优秀(91分)")
    review_id = make_review(apprentice)

    sent86 = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a86}
    )
    assert sent86.json()["ok"] is True
    round_id = sent86.json()["entry"]["id"]
    assert client.post(f"/api/review-board/rounds/{round_id}/accept").json()["ok"] is True

    # 监考人撤回 86 分考评：材料失效、轮次退回待受理、申报进入待补材料。
    assert client.post(f"/api/assessment/{a86}/actions", json={"action": "撤回记录"}).json()["ok"] is True
    rnd = store.find("review_round", round_id)
    assert rnd["status"] == "待受理"
    assert rnd["evidence_broken"] is True
    assert rnd["submissions"][0]["state"].startswith("已失效")
    assert store.find("review", review_id)["status"] == "待补材料"

    # 未重新受理不能签结论；材料失效时连受理也被拒绝。
    rejected = client.post(
        f"/api/review-board/rounds/{round_id}/decide", json={"action": "签结论", "remark": "直接定案"}
    )
    assert rejected.json()["ok"] is False
    assert "尚未受理" in rejected.json()["message"]
    accept_broken = client.post(f"/api/review-board/rounds/{round_id}/accept")
    assert accept_broken.json()["ok"] is False
    assert "材料已失效" in accept_broken.json()["message"]

    # 学员补交 91 分材料，进入同一可办轮次，申报恢复送审资格。
    sent91 = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a91}
    )
    assert sent91.json()["ok"] is True
    assert sent91.json()["entry"]["id"] == round_id
    review = store.find("review", review_id)
    assert review["material_broken"] is False
    assert review["status"] == "待送审"

    # 仍须重新受理一轮后才能签结论。
    premature = client.post(
        f"/api/review-board/rounds/{round_id}/decide", json={"action": "签结论", "remark": "抢签定案"}
    )
    assert premature.json()["ok"] is False
    assert "重新受理" in premature.json()["message"]

    assert client.post(f"/api/review-board/rounds/{round_id}/accept").json()["ok"] is True
    decided = client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "评级定案通过"},
    )
    assert decided.json()["ok"] is True
    entry = decided.json()["entry"]
    assert entry["status"] == "已定案"
    assert entry["decided_snapshot"]["assessment_id"] == a91
    assert entry["decided_snapshot"]["评分结果"] == "优秀(91分)"

    review = store.find("review", review_id)
    assert review["status"] == "已定案"
    assert review["decided_round_id"] == round_id
    assert review["decided_assessment_id"] == a91

    # 定案后再撤回 91 分考评，定案与快照不受影响，仍可打开当时实际评分。
    client.post(f"/api/assessment/{a91}/actions", json={"action": "撤回记录"})
    frozen = store.find("review_round", round_id)
    assert frozen["status"] == "已定案"
    assert frozen["decided_snapshot"]["评分结果"] == "优秀(91分)"
    assert store.find("review", review_id)["status"] == "已定案"


def test_server_rejects_decision_based_on_withdrawn_score_even_if_round_accepted():
    apprentice = make_apprentice("撤签学员")
    assessment = make_pass_assessment(apprentice, "手工雕刻考评", "良好(80分)")
    review_id = make_review(apprentice)
    round_id = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    ).json()["entry"]["id"]
    client.post(f"/api/review-board/rounds/{round_id}/accept")

    # 模拟撤回与受理并存的到达顺序：考评实时状态已撤回，但轮次/材料缓存仍是受理态。
    client.post(f"/api/assessment/{assessment}/actions", json={"action": "撤回记录"})
    with store.edit("review_round"):
        rnd = store.find("review_round", round_id)
        rnd["status"] = "已受理"
        rnd["evidence_broken"] = False
        rnd["submissions"][0]["state"] = "有效"
    resp = client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "试图用撤回成绩定案"},
    )
    assert resp.json()["ok"] is False
    assert "已撤回或不再通过" in resp.json()["message"]
    assert store.find("review", review_id)["status"] != "已定案"


def test_one_effective_submission_yields_single_decision():
    apprentice = make_apprentice("单定案学员")
    a86 = make_pass_assessment(apprentice, "手工雕刻考评(86)", "良好(86分)")
    a91 = make_pass_assessment(apprentice, "手工雕刻考评(91)", "优秀(91分)")
    review_id = make_review(apprentice)
    round_id = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a86}
    ).json()["entry"]["id"]
    client.post(f"/api/review-board/rounds/{round_id}/accept")
    first = client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "第一次定案"},
    )
    assert first.json()["ok"] is True

    # 同轮重复签结论被拒。
    second = client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "重复定案"},
    )
    assert second.json()["ok"] is False
    # 定案申报不再接收新材料，第二张考评不能另开一轮再结一次。
    more = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a91}
    )
    assert more.json()["ok"] is False
    rounds = store.cross_ref("review_round", "review_id", review_id)
    assert sum(1 for r in rounds if r["status"] == "已定案") == 1


def test_decided_seed_review_keeps_openable_snapshot_when_assessment_withdrawn():
    item = board_item(1)
    decided = item["decided_round"]
    assert decided is not None
    assert decided["decided_snapshot"]["评分结果"] == "优秀(92分)"

    client.post("/api/assessment/1/actions", json={"action": "撤回记录"})
    item_after = board_item(1)
    assert item_after["review"]["status"] == "已定案"
    assert item_after["decided_round"]["decided_snapshot"]["assessment_id"] == 1
    assert item_after["decided_round"]["decided_snapshot"]["评分结果"] == "优秀(92分)"


def test_failed_or_withdrawn_assessment_cannot_be_submitted():
    apprentice = make_apprentice("无效材料学员")
    assessment = make_pass_assessment(apprentice, "手工雕刻考评", "合格(70分)")
    review_id = make_review(apprentice)
    client.post(f"/api/assessment/{assessment}/actions", json={"action": "撤回记录"})

    resp = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    )
    assert resp.json()["ok"] is False
    assert "未通过或已撤回" in resp.json()["message"]
    assert store.find("review", review_id)["status"] == "草稿"


def test_submit_action_requires_board_submission_first():
    apprentice = make_apprentice("未送审学员")
    review_id = make_review(apprentice)
    resp = client.post(f"/api/review/{review_id}/actions", json={"action": "提交申报"})
    assert resp.json()["ok"] is False
    assert "指定考评材料" in resp.json()["message"]


def test_duplicate_submission_into_open_round_is_rejected():
    apprentice = make_apprentice("重复送审学员")
    assessment = make_pass_assessment(apprentice, "手工雕刻考评", "良好(85分)")
    review_id = make_review(apprentice)
    first = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    )
    assert first.json()["ok"] is True
    second = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    )
    assert second.json()["ok"] is False
    assert "重复送审" in second.json()["message"]


def test_submission_blocked_while_round_is_accepted():
    apprentice = make_apprentice("受理中补交学员")
    a86 = make_pass_assessment(apprentice, "手工雕刻考评(86)", "良好(86分)")
    a91 = make_pass_assessment(apprentice, "手工雕刻考评(91)", "优秀(91分)")
    review_id = make_review(apprentice)
    round_id = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a86}
    ).json()["entry"]["id"]
    client.post(f"/api/review-board/rounds/{round_id}/accept")

    blocked = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": a91}
    )
    assert blocked.json()["ok"] is False
    assert "已受理" in blocked.json()["message"]
    assert store.find("review_round", round_id)["status"] == "已受理"


def test_withdrawn_review_closes_rounds_and_blocks_accept_and_decide():
    apprentice = make_apprentice("撤回申报学员")
    assessment = make_pass_assessment(apprentice, "手工雕刻考评", "良好(84分)")
    review_id = make_review(apprentice)
    round_id = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    ).json()["entry"]["id"]
    client.post(f"/api/review-board/rounds/{round_id}/accept")

    withdrawn = client.post(f"/api/review/{review_id}/actions", json={"action": "撤回记录"})
    assert withdrawn.json()["ok"] is True
    rnd = store.find("review_round", round_id)
    assert rnd["evidence_broken"] is True
    assert rnd["status"] == "待受理"

    accept = client.post(f"/api/review-board/rounds/{round_id}/accept")
    assert accept.json()["ok"] is False
    assert "已撤回" in accept.json()["message"]
    decide = client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "试图给已撤回申报定案"},
    )
    assert decide.json()["ok"] is False
    assert "已撤回" in decide.json()["message"]
    # 已撤回申报不再接收新材料。
    more = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    )
    assert more.json()["ok"] is False


def test_decided_review_cannot_be_withdrawn_or_resubmitted():
    apprentice = make_apprentice("定案冻结学员")
    assessment = make_pass_assessment(apprentice, "手工雕刻考评", "优秀(90分)")
    review_id = make_review(apprentice)
    round_id = client.post(
        f"/api/review-board/reviews/{review_id}/submissions", json={"assessment_id": assessment}
    ).json()["entry"]["id"]
    client.post(f"/api/review-board/rounds/{round_id}/accept")
    client.post(
        f"/api/review-board/rounds/{round_id}/decide",
        json={"action": "签结论", "remark": "评级定案通过"},
    )
    withdraw = client.post(f"/api/review/{review_id}/actions", json={"action": "撤回记录"})
    assert withdraw.json()["ok"] is False
    assert "已定案" in withdraw.json()["message"]
    assert store.find("review", review_id)["status"] == "已定案"
