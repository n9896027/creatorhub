import asyncio
import json
import time
from datetime import datetime, timedelta

from sqlmodel import select

from app import runtime as app_runtime  # noqa: F401
from app.browser import hub_works
from app.browser.hub_works import _norm_xhs_work, fetch_account_works
from app.config import Config
from app.db import get_session, init_db
from app.engine.health_probes import HealthProbeMixin
from app.models import AccountRiskState, AccountWork, DouyinAccount
from app.platforms.xhs.extract import (
    extract_xhs_note_status,
    is_xhs_abnormal_status,
    parse_xhs_creator_time,
)
from app.risk import OperationKind, RiskController, apply_xhs_work_status_guard


def _risk_cfg(mode: str = "conservative") -> Config:
    cfg = Config()
    cfg.risk_control.enabled = True
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.cooldown_enabled = True
    cfg.risk_control.mode = mode
    cfg.engine.quiet_hours_enabled = False
    return cfg


def test_xhs_creator_status_extraction_and_redaction():
    # 实证来自 /api/galaxy/v2/creator/note/user/posted 的真实字段结构
    ai_punished_note = {
        "id": "6b1a29d7000000000f02a6d2",
        "display_title": "Mac跑多Agent：3条保命铁律",
        "type": "normal",
        "time": "2026-12-10 12:25",
        "visible_time": 1796876813,
        "tab_status": 3,
        "permission_code": 0,
        "permission_msg": "",
        "ref_tip": 2,
        "view_count": 39,
        "likes": 1,
        "comments_count": 0,
        "collected_count": 0,
        "shared_count": 0,
        "process_id": "1_6b1a29d7000000000f02a6d2_7718034649112904407",
        "punish_reason": "涉及利用AI工具托管运营账号的行为。平台严格禁止任何利用技术手段模拟真人...",
        "modify_advice": "建议在创作过程中有效并合理的使用AI生成合成工具，避免用AI代替真人发文互动等操作。",
        "xsec_token": "SECRET_SHOULD_NOT_APPEAR_IN_RAW_JSON",
        "xsec_source": "pc_creator",
    }
    norm = _norm_xhs_work(ai_punished_note)
    assert norm is not None
    assert norm["item_id"] == "6b1a29d7000000000f02a6d2"
    assert norm["status"] == "AI托管/未通过不可见"
    assert norm["play_count"] == 39
    assert norm["like_count"] == 1
    assert norm["create_time"] == parse_xhs_creator_time("2026-12-10 12:25")
    assert "SECRET_SHOULD_NOT_APPEAR_IN_RAW_JSON" not in norm["raw_json"]
    raw = json.loads(norm["raw_json"])
    assert raw["source"] == "creator"
    assert raw["tab_status"] == 3
    assert raw["process_id"] == "1_6b1a29d7000000000f02a6d2_7718034649112904407"
    assert "AI工具托管" in raw["punish_reason"]
    assert is_xhs_abnormal_status(norm["status"], raw) is True

    # 正常已发布中视频
    normal_video = {
        "id": "6b1c1a0e000000001b0287bb",
        "display_title": "关掉代码编辑器，1人带17个AI上班",
        "type": "video",
        "time": "2026-12-11 23:43",
        "tab_status": 1,
        "permission_code": 0,
        "permission_msg": "",
        "view_count": 112,
        "likes": 2,
        "collected_count": 3,
        "shared_count": 2,
    }
    norm_ok = _norm_xhs_work(normal_video)
    assert norm_ok["status"] == "正常"
    assert norm_ok["media_type"] == "video"
    assert norm_ok["play_count"] == 112
    assert is_xhs_abnormal_status(norm_ok["status"], json.loads(norm_ok["raw_json"])) is False

    # 审核中 & 仅自己可见 & 限流 & DOM 兜底
    assert extract_xhs_note_status({"id": "n1", "tab_status": 2})[0] == "审核中"
    assert extract_xhs_note_status({"id": "n2", "tab_status": 1, "permission_code": 1, "permission_msg": "仅自己可见"})[0] == "仅自己可见"
    assert extract_xhs_note_status({"id": "n3", "status_desc": "笔记限流中"})[0] == "限流"
    assert extract_xhs_note_status({"id": "n4", "_dom_status": "未通过/查看修改建议"})[0] == "未通过"


def test_fetch_account_works_xhs_prefers_creator_center(monkeypatch):
    creator_payload = [
        {
            "id": "6b1a29d7000000000f02a6d2",
            "display_title": "Mac跑多Agent：3条保命铁律",
            "type": "normal",
            "time": "2026-12-10 12:25",
            "tab_status": 3,
            "punish_reason": "涉及利用AI工具托管运营账号的行为。",
            "view_count": 39,
            "likes": 1,
        }
    ]

    async def fake_creator_published(mgr, identity, **kwargs):
        return creator_payload, ""

    async def fail_if_called(*args, **kwargs):
        raise AssertionError("should not fall back to web notes when creator list succeeds")

    monkeypatch.setattr(hub_works, "fetch_creator_published", fake_creator_published)
    monkeypatch.setattr(hub_works, "fetch_xhs_notes", fail_if_called)

    works, err = asyncio.run(fetch_account_works(object(), object(), "xhs", ""))
    assert err == ""
    assert len(works) == 1
    assert works[0]["status"] == "AI托管/未通过不可见"
    assert works[0]["play_count"] == 39


def test_xhs_abnormal_status_triggers_manual_review_and_write_pause(tmp_path):
    init_db(str(tmp_path / "xhs-guard.db"))
    now = datetime(2026, 12, 12, 7, 0, 0)
    with get_session() as s:
        s.add(DouyinAccount(id=2, platform="xhs", nickname="芝诺造物Zeno", status="active"))
        s.commit()

    class _DummyProbe(HealthProbeMixin):
        def __init__(self):
            self.cfg = _risk_cfg()

        def _write_stat_snapshot(self, *args, **kwargs):
            pass

    probe = _DummyProbe()
    recent_ts = int(time.time()) - 3600
    old_ts = int(time.time()) - 400 * 86400
    items = [
        {
            "item_id": "6b1a29d7000000000f02a6d2",
            "desc": "Mac跑多Agent：3条保命铁律",
            "media_type": "images",
            "cover_url": "",
            "create_time": recent_ts,
            "like_count": 1,
            "comment_count": 0,
            "collect_count": 0,
            "share_count": 0,
            "play_count": 39,
            "status": "AI托管/未通过不可见",
            "raw_json": json.dumps({"source": "creator", "tab_status": 3, "punish_reason": "涉及利用AI工具托管运营账号"}, ensure_ascii=False),
        },
        {
            "item_id": "66cb1ac8000000001f01d888",
            "desc": "历史私密老笔记",
            "media_type": "images",
            "cover_url": "",
            "create_time": old_ts,
            "like_count": 5,
            "comment_count": 0,
            "collect_count": 0,
            "share_count": 0,
            "play_count": 351,
            "status": "仅自己可见",
            "raw_json": json.dumps({"source": "creator", "tab_status": 1, "permission_code": 1}, ensure_ascii=False),
        },
    ]

    asyncio.run(probe._eval_work_health(2, "xhs", items))

    with get_session() as s:
        work = s.exec(select(AccountWork).where(AccountWork.item_id == "6b1a29d7000000000f02a6d2")).first()
        old_work = s.exec(select(AccountWork).where(AccountWork.item_id == "66cb1ac8000000001f01d888")).first()
        risk_state = s.get(AccountRiskState, 2)
        acc = s.get(DouyinAccount, 2)

        assert work is not None
        assert work.status == "AI托管/未通过不可见"
        assert work.status_alerted == "AI托管/未通过不可见"
        assert old_work is not None and old_work.status_alerted == ""

        assert risk_state is not None
        assert risk_state.manual_review_required is True
        assert "Mac跑多Agent：3条保命铁律" in risk_state.manual_review_reason
        assert "AI托管/未通过不可见" in risk_state.manual_review_reason
        assert "申诉" in risk_state.manual_review_reason

        assert acc is not None
        assert acc.write_paused_until is not None
        assert acc.write_paused_until > datetime.utcnow()
        assert "AI托管/未通过不可见" in acc.write_pause_reason

        # 幂等性验证：同一状态不重复触发
        assert apply_xhs_work_status_guard(s, 2, work, now=now) is False


def test_xhs_risk_publish_hard_caps_and_auto_interaction_block(tmp_path):
    init_db(str(tmp_path / "xhs-risk-caps.db"))
    now = datetime(2026, 12, 12, 8, 0, 0)
    with get_session() as s:
        s.add(DouyinAccount(id=2, platform="xhs", region="cn", status="active", daily_post_cap=5))
        s.add(DouyinAccount(id=3, platform="xhs", region="cn", status="active", cold_start_until=now + timedelta(days=3)))
        s.add(DouyinAccount(id=1, platform="douyin", region="cn", status="active"))
        s.commit()
        accs = {a.id: a for a in s.exec(select(DouyinAccount)).all()}

    # 保守模式与自定义模式均受小红书防再犯硬护栏约束
    for mode in ("conservative", "custom"):
        ctrl = RiskController(_risk_cfg(mode))
        gap, _hourly, daily = ctrl._limits(OperationKind.PUBLISH, accs[2], now=now)
        assert gap >= 21600
        assert daily <= 2

        cold_gap, _cold_hourly, cold_daily = ctrl._limits(OperationKind.PUBLISH, accs[3], now=now)
        assert cold_gap >= 21600
        assert cold_daily <= 1

    # 默认拦截小红书自动批量 COMMENT / SOCIAL / DM，允许正常 PUBLISH 与存草稿
    ctrl = RiskController(_risk_cfg("conservative"))
    for kind in (OperationKind.COMMENT, OperationKind.SOCIAL, OperationKind.DM):
        decision = ctrl.preflight(2, kind, now=now)
        assert decision.allowed is False
        assert decision.signal == "xhs_auto_interaction_blocked"

    assert ctrl.preflight(2, OperationKind.PUBLISH, now=now).allowed is True
    assert ctrl.preflight(2, OperationKind.PUBLISH, now=now, publish_action="draft").allowed is True
    # 不误伤其他平台互动
    assert ctrl.preflight(1, OperationKind.COMMENT, now=now).allowed is True

    # 写暂停保护闭环拦截发布
    with get_session() as s:
        acc2 = s.get(DouyinAccount, 2)
        acc2.write_paused_until = now + timedelta(hours=24)
        acc2.write_pause_reason = "小红书笔记异常，已暂停发帖"
        s.add(acc2)
        s.commit()

    paused_decision = ctrl.preflight(2, OperationKind.PUBLISH, now=now)
    assert paused_decision.allowed is False
    assert paused_decision.signal == "write_paused"


def test_fetch_account_works_xhs_falls_back_to_web_when_creator_empty(monkeypatch):
    async def fake_creator_empty(mgr, identity, **kwargs):
        return [], "logged_out:创作平台未登录"

    async def fake_self_link(mgr, identity, platform):
        return "https://www.xiaohongshu.com/user/profile/uid123", "uid123"

    async def fake_web_notes(mgr, identity, uid, known, **kwargs):
        return [
            {
                "note_id": "6b1c1a0e000000001b0287bb",
                "note_card": {
                    "display_title": "主站兜底笔记",
                    "type": "video",
                    "time": 1797003852000,
                    "interact_info": {"liked_count": "2"},
                },
            }
        ], {}, ""

    monkeypatch.setattr(hub_works, "fetch_creator_published", fake_creator_empty)
    monkeypatch.setattr(hub_works, "_self_profile_link", fake_self_link)
    monkeypatch.setattr(hub_works, "fetch_xhs_notes", fake_web_notes)

    works, err = asyncio.run(fetch_account_works(object(), object(), "xhs", ""))
    assert err == ""
    assert len(works) == 1
    assert works[0]["item_id"] == "6b1c1a0e000000001b0287bb"
    assert works[0]["desc"] == "主站兜底笔记"


def test_xhs_status_guard_all_abnormal_labels_and_blocks_publish(tmp_path):
    init_db(str(tmp_path / "xhs-all-labels.db"))
    now = datetime(2026, 12, 12, 9, 0, 0)
    with get_session() as s:
        s.add(DouyinAccount(id=20, platform="xhs", nickname="测试号", status="active"))
        s.commit()

    for idx, label in enumerate(("AI托管", "不可见", "仅自己可见", "未通过", "限流", "违规")):
        with get_session() as s:
            work = AccountWork(
                platform="xhs",
                account_id=20,
                item_id=f"note_{idx}",
                desc=f"异常测试笔记_{label}",
                status=label,
                raw_json=json.dumps({"source": "creator", "status": label}, ensure_ascii=False),
            )
            s.add(work)
            s.flush()
            assert apply_xhs_work_status_guard(s, 20, work, now=now) is True
            assert work.status_alerted == label
            s.commit()

    ctrl = RiskController(_risk_cfg("conservative"))
    decision = ctrl.preflight(20, OperationKind.PUBLISH, now=now)
    assert decision.allowed is False
    assert decision.signal == "manual_review_required"

