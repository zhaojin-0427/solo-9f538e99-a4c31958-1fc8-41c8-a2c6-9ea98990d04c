"""闭幕短片场试排：求解器性质 + 网页/API 流程测试。"""
from __future__ import annotations

import json

from app.db import connect
from app.loader import load_payload
from app.program import ProgramWork, plan_program


def W(code, duration, score, must=False, pos=0, valid=2):
    return ProgramWork(
        code=code, title="", position=pos, duration=duration,
        must_include=must, valid_scores=valid,
        total_score=score if valid == 2 else None,
    )


def codes(result):
    return result["primary"]["codes"] if result["primary"] else None


# ---------------------------------------------------------------------------
# 纯求解器
# ---------------------------------------------------------------------------

def test_primary_uses_highest_score_then_shorter_duration():
    works = [
        W("A", 10, 100), W("B", 20, 100), W("C", 30, 50), W("D", 40, 10),
    ]
    # 区间 20..30：A+B=30分200、A+C=40超限；A+D=50超限；B=20分100、C=30分50
    # 最优应为 A+B（200，30 分钟）
    result = plan_program(works, 20, 30)
    assert result["primary"]["codes"] == ["A", "B"]
    assert result["primary"]["total_score"] == 200
    assert result["primary"]["total_duration"] == 30


def test_tie_on_score_prefers_shorter_total():
    works = [W("A", 10, 100), W("B", 20, 100)]
    # 区间 10..30 允许 A(10/100)、B(20/100)、A+B(30/200)
    result = plan_program(works, 10, 10)
    assert codes(result) == ["A"]
    # 若 A、B 同分且都放得下，首选应取总分更高者；总分相同才比时长
    works2 = [W("A", 10, 100), W("B", 10, 100)]
    result2 = plan_program(works2, 10, 20)
    assert result2["primary"]["total_score"] == 200  # 两部都放 -> 200 更高
    assert result2["primary"]["total_duration"] == 20


def test_must_include_missing_duration_or_score_stops():
    works = [
        W("A", None, 100, must=True),
        W("B", 10, None, must=True, valid=1),
        W("C", 10, 50),
    ]
    result = plan_program(works, 0, 240)
    assert result["stopped"] is True
    assert result["primary"] is None
    issues = {i["code"]: i["reason"] for i in result["issues"]}
    assert "缺片长" in issues["A"]
    assert "评分" in issues["B"]


def test_must_include_honoured():
    works = [W("A", 30, 10, must=True), W("B", 20, 100), W("C", 20, 90)]
    result = plan_program(works, 0, 40)
    assert result["stopped"] is False
    assert "A" in result["primary"]["codes"]
    assert result["primary"]["codes"] == ["A"]  # A+B=50 超限
    # 落选片 B 强制纳入时无解（A+B=50 > 40）
    b = next(f for f in result["forced"] if f["code"] == "B")
    assert b["feasible"] is False


def test_infeasible_when_bounds_unreachable():
    works = [W("A", 10, 100), W("B", 10, 90)]
    result = plan_program(works, 100, 240)
    assert result["infeasible"] is True
    assert result["primary"] is None


def test_empty_program_is_not_a_valid_combo():
    # 允许下限 0，但不能把“一部不放”当成合规片单
    works = [W("A", 30, 100)]
    result = plan_program(works, 0, 20)
    assert result["infeasible"] is True and result["primary"] is None
    result = plan_program(works, 0, 30)
    assert result["primary"]["codes"] == ["A"]
    # 无作品时同样无解
    assert plan_program([], 0, 240)["infeasible"] is True


def test_forced_combos_and_swaps():
    works = [
        W("A", 20, 90, pos=0),
        W("B", 20, 85, pos=1),
        W("C", 15, 70, pos=2),
        W("D", 10, 30, pos=3),
    ]
    # 上限 40：A+B=40 分175 最优；A+C=35 分160；B+C=35 分155；A+D=30 分120...
    result = plan_program(works, 0, 40)
    assert codes(result) == ["A", "B"]
    forced = {f["code"]: f for f in result["forced"]}
    assert set(forced) == {"C", "D"}

    c = forced["C"]
    assert c["feasible"] is True
    assert "C" in c["combo"]["codes"]
    # C 强制入选的最优必须是 A+C（160），换下 B，少 15 分
    assert set(c["combo"]["codes"]) == {"A", "C"}
    assert [x["code"] for x in c["swap_in"]] == ["C"]
    assert [x["code"] for x in c["swap_out"]] == ["B"]
    assert c["score_loss"] == 15


def test_forced_excludes_ineligible():
    works = [W("A", 10, 100), W("B", None, 80, valid=1)]
    result = plan_program(works, 0, 240)
    assert result["forced"] == []  # B 不合格，不是“落选片”
    excluded = {x["code"]: x["reason"] for x in result["excluded"]}
    assert "缺片长" in excluded["B"] and "评分" in excluded["B"]


def test_force_code_ineligible_stops():
    works = [W("A", 10, 100), W("B", None, 80, valid=1)]
    result = plan_program(works, 0, 240, force_code="B")
    assert result["stopped"] is True
    assert result["issues"][0]["code"] == "B"


# ---------------------------------------------------------------------------
# 网页 / API
# ---------------------------------------------------------------------------

def save_settings(client, durations, must=()):
    return client.post("/api/program/settings", data=json.dumps({
        "durations": durations, "must_include": list(must),
    }), content_type="application/json")


def test_settings_validation(client):
    r = save_settings(client, {"W01": "十二"})
    assert r.status_code == 400
    r = save_settings(client, {"W01": 0})
    assert r.status_code == 400
    r = save_settings(client, {"W01": 12.5})
    assert r.status_code == 400
    r = save_settings(client, {"NOPE": 10})
    assert r.status_code == 404
    # 合法保存
    r = save_settings(client, {"W01": 12, "W02": "15"}, must=["W01"])
    assert r.status_code == 200 and r.get_json()["ok"]


def test_bound_validation(client):
    save_settings(client, {"W01": 10, "W02": 10})
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 10, "max_total": 240}), content_type="application/json")
    assert r.status_code == 200
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 10, "max_total": 241}), content_type="application/json")
    assert r.status_code == 400 and r.get_json()["code"] == "bound_out_of_range"
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 30, "max_total": 20}), content_type="application/json")
    assert r.status_code == 400 and r.get_json()["code"] == "bounds_inverted"


def test_api_trial_only_uses_eligible_works(client):
    # W01 两份有效分 88+91=179；W02 只有一份 85，不合格
    save_settings(client, {"W01": 10, "W02": 10, "W03": 10,
                           "W04": 10, "W05": 10, "W06": 10,
                           "W07": 10, "W08": 10})
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 0, "max_total": 20}), content_type="application/json")
    data = r.get_json()
    assert r.status_code == 200 and data["ok"]
    assert data["primary"] is not None
    assert "W02" not in data["primary"]["codes"]
    excluded = {x["code"] for x in data["excluded"]}
    assert "W02" in excluded
    # 落选片只在合格作品中
    assert all(f["code"] not in excluded for f in data["forced"])
    token = data["token"]
    page = client.get(f"/programs/{token}")
    assert page.status_code == 200
    assert "首选组合" in page.get_data(as_text=True)


def test_must_include_stop_reported_on_page(client):
    # 必放 W02 缺第二份有效评分 -> 试排停止并指名
    save_settings(client, {"W01": 10, "W02": 10}, must=["W02"])
    page = client.post("/program", data={
        "duration_W01": "10", "duration_W02": "10",
        "must_include": "W02", "min_total": "0", "max_total": "240",
        "action": "trial",
    })
    assert page.status_code == 302
    trial = client.get(page.headers["Location"])
    text = trial.get_data(as_text=True)
    assert "试排已停止" in text and "W02" in text


def test_recusal_voids_score_then_excluded_until_rescored(client, db):
    save_settings(client, {"W01": 10, "W02": 10})
    # W01 两份分，可以入选
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 0, "max_total": 10}), content_type="application/json")
    assert "W01" in r.get_json()["primary"]["codes"]

    # 补报回避作废 W01 的一份评分
    client.post("/api/recusals", data=json.dumps(
        {"judge_code": "J01", "work_code": "W01"}),
        content_type="application/json")

    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 0, "max_total": 10}), content_type="application/json")
    data = r.get_json()
    excluded = {x["code"]: x["reason"] for x in data["excluded"]}
    assert "W01" in excluded and "评分" in excluded["W01"]
    assert data["primary"] is None or "W01" not in data["primary"]["codes"]


def test_old_snapshot_does_not_change_after_new_score(client):
    save_settings(client, {"W01": 10, "W02": 10})
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 0, "max_total": 10}), content_type="application/json")
    token = r.get_json()["token"]
    before = client.get(f"/api/programs/{token}").get_json()
    # 事后再交分不应改变已生成试排的输入/结果
    client.post("/api/assignments/4/score", data=json.dumps({"score": 99}),
                content_type="application/json")
    after = client.get(f"/api/programs/{token}").get_json()
    assert before["settings"] == after["settings"]
    assert before["primary"] == after["primary"]


def test_forced_api_and_page(client, db):
    # 给 W03 的待评单交分，使 W03 也成为合格作品（78 + 60 = 138）
    aid = db.execute("SELECT id FROM assignments WHERE work_code='W03' "
                     "AND status='active' AND score IS NULL").fetchone()["id"]
    client.post(f"/api/assignments/{aid}/score",
                data=json.dumps({"score": 60}),
                content_type="application/json")
    save_settings(client, {"W01": 10, "W02": 10, "W05": 10, "W03": 10})
    r = client.post("/api/programs", data=json.dumps(
        {"min_total": 0, "max_total": 20}), content_type="application/json")
    data = r.get_json()
    token = data["token"]
    assert data["primary"]["codes"] == ["W01", "W05"]
    # W03 合格但落选，应出现在“强制纳入”列表中
    assert [f["code"] for f in data["forced"]] == ["W03"]
    target = "W03"
    f = client.get(f"/api/programs/{token}/trial?force={target}").get_json()
    assert f["ok"] and f["force_code"] == target
    assert f["stopped"] is False
    assert target in f["primary"]["codes"]
    # 强制 W03 后换下一部，且分数不高于首选
    assert f["primary"]["total_score"] <= data["primary"]["total_score"]

    page = client.get(f"/programs/{token}/trial?force={target}")
    assert page.status_code == 200
    assert "强制入选试算" in page.get_data(as_text=True)


def test_program_page_renders(client):
    r = client.get("/program")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert "闭幕短片场" in text and "W01" in text
    # 首页/导航有入口
    assert "闭幕短片场" in client.get("/").get_data(as_text=True)


def test_loader_accepts_duration_and_must(app):
    db = connect(app.config["DATABASE"])
    payload = {
        "works": [
            {"code": "X1", "title": "甲", "duration": 12, "must_include": True},
            {"code": "X2", "title": "乙", "片长": 20},
        ],
        "judges": [{"code": "J1", "capacity": 2}],
        "assignments": [],
    }
    load_payload(db, payload, replace=True)
    row = db.execute("SELECT duration_minutes, must_include FROM works "
                     "WHERE code='X1'").fetchone()
    assert row["duration_minutes"] == 12 and row["must_include"] == 1
    row2 = db.execute("SELECT duration_minutes FROM works WHERE code='X2'"
                      ).fetchone()
    assert row2["duration_minutes"] == 20
    db.close()
