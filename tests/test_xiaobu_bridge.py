import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session, init_db
from app.main import app
from app.models import (
    CommentTask, ContentAsset, ContentVariant, DispatchJob, DouyinAccount,
    SignalItem, SignalPool, WpSystemFlag, WpXiaobuMessage,
)

DESKTOP_VERSION = (Path(__file__).resolve().parents[1] / "desktop-version.txt").read_text(encoding="utf-8").strip()

FAKE_ORCA = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
entry = {
    "args": args,
    "env": {key: value for key, value in os.environ.items()
            if key.startswith("ORCA_") or key in {"GH_TOKEN", "GITHUB_TOKEN", "WANGPO_FAKE_ORCA_LOG"}},
}
for flag, field in (("--text-file", "text"), ("--body-file", "body")):
    if flag in args:
        with open(args[args.index(flag) + 1], encoding="utf-8") as handle:
            entry[field] = handle.read()
log = os.environ.get("WANGPO_FAKE_ORCA_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def out(data):
    print(json.dumps(data, ensure_ascii=False))


if args[:3] == ["bot", "item", "list"]:
    out({"items": [
        {"number": 185, "title": "升级 WangpoHub", "status": "needs_you"},
        {"number": 186, "title": "正在处理的事项", "status": "in_progress"},
        {"number": 187, "title": "等待外部回复的事项", "status": "waiting"},
    ]})
elif args[:3] == ["bot", "item", "show"]:
    out({
        "item": {"number": 185, "title": "升级 WangpoHub", "status": "needs_you",
                 "context": "小布需要你确认发布节奏", "version": 3},
        "events": [{"data": {"ask": {"questions": [{
            "prompt": "是否今天发布？",
            "options": [{"label": "今天发布"}, {"label": "明天再发"}],
            "recommended": 1,
        }]}}}],
    })
elif args[:3] == ["bot", "item", "comment"]:
    out({"ok": True})
elif args[:3] == ["bot", "item", "set"]:
    if "--expected-version" in args:
        sys.stderr.write("version mismatch: item changed\n")
        sys.exit(3)
    out({"ok": True})
elif args[:2] == ["orchestration", "inbox"]:
    out({"messages": [{
        "id": "msg_reply_1", "to_handle": "wangpohub-desktop",
        "body": "已处理完毕", "chat_id": "chat_new_1",
    }]})
elif args[:2] == ["orchestration", "send"]:
    out({"messageId": "msg_sent_1", "chatId": "chat_new_1"})
elif args[:2] == ["bot", "chats"]:
    out({"chats": [{"id": "chat_new_1", "title": "WangpoHub 桌面直连"}]})
else:
    out({"ok": True})
'''


def loopback_client():
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await app(scope, receive, send)
    return TestClient(wrapped, base_url="http://127.0.0.1")


def fake_orca(tmp_path, monkeypatch):
    script = tmp_path / "fake_orca.py"
    script.write_text(FAKE_ORCA, encoding="utf-8")
    script.chmod(0o755)
    log = tmp_path / "orca_calls.jsonl"
    monkeypatch.setenv("WANGPO_ORCA_BIN", str(script))
    monkeypatch.setenv("WANGPO_FAKE_ORCA_LOG", str(log))
    return log


def calls(log):
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def seed(tmp_path, active_chat=True):
    init_db(str(tmp_path / "xiaobu.db"))
    with get_session() as session:
        session.add(DouyinAccount(id=9, platform="twitter", region="cn", nickname="小布测试账号"))
        session.add(CommentTask(platform="twitter", account_id=9, aweme_id="fixture-post",
                                target_text="求一份出海清单", content="可以先看这份清单。", status="draft"))
        pool = SignalPool(pool_key="xiaobu", name="小布测试供料", source_kind="manual")
        session.add(pool)
        session.flush()
        session.add(SignalItem(pool_id=pool.id, dedup_key="xiaobu-a", content_fingerprint="a" * 64,
                               region="cn", title="高分线索 A", status="new", observed_at="2026-12-10T00:00:00Z",
                               heat_score=88, suggested_pillar="audit",
                               suggested_formats_json='["short_text"]'))
        session.add(SignalItem(pool_id=pool.id, dedup_key="xiaobu-b", content_fingerprint="b" * 64,
                               region="en", title="高分线索 B", status="new", observed_at="2026-12-10T01:00:00Z",
                               heat_score=77, suggested_pillar="product",
                               suggested_formats_json='["long_text"]'))
        asset = ContentAsset(region="cn", content_format="short_text", pillar="audit",
                             title="小布测试母稿", slug="xiaobu-test-asset",
                             vault_rel_dir="cn/short_text/xiaobu-test", content_hash="d" * 64)
        session.add(asset)
        session.flush()
        variant = ContentVariant(asset_id=asset.id, region="cn", platform="xhs",
                                 target_format="xhs_cards", title="小布测试派生稿")
        session.add(variant)
        session.flush()
        session.add(DispatchJob(asset_id=asset.id, variant_id=variant.id, account_id=9, region="cn", platform="xhs",
                                execution_channel="hub_browser_publish", content_hash="c" * 64,
                                time_slot="2026-12-10T20", idempotency_key="xiaobu-job-1",
                                state="SCHEDULED", scheduled_at="2026-12-10T20:00:00Z"))
        if active_chat:
            session.add(WpSystemFlag(key="xiaobu_active_chat_id", value="chat_existing"))
        session.commit()


def test_hub_parses_orca_questions_and_local_badge(tmp_path, monkeypatch):
    seed(tmp_path)
    log = fake_orca(tmp_path, monkeypatch)
    response = loopback_client().get("/api/xiaobu/hub?region=all")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["orca"]["connected"] is True
    assert data["orca"]["bot"] == "小布"
    assert data["orca"]["active_chat_id"] == "chat_existing"
    item = data["needs_you_items"][0]
    assert item["number"] == 185
    assert item["version"] == 3
    assert item["context"] == "小布需要你确认发布节奏"
    assert item["questions"][0]["prompt"] == "是否今天发布？"
    assert [option["label"] for option in item["questions"][0]["options"]] == ["今天发布", "明天再发"]
    assert item["questions"][0]["recommended"] == 1
    assert {row["number"] for row in data["active_items"]} == {186, 187}
    assert data["wangpo_decisions"]["kill_switch"] == {"paused": False}
    assert len(data["wangpo_decisions"]["ops_drafts"]) == 1
    assert len(data["wangpo_decisions"]["pending_signals"]) == 2
    assert data["wangpo_decisions"]["scheduled_jobs"][0]["id"] == 1
    assert data["wangpo_decisions"]["rsi"]["ok"] is True
    assert data["badge_count"] == 2

    logged = calls(log)
    assert logged[0]["args"] == ["bot", "item", "list", "--bot", "小布", "--json"]
    assert logged[1]["args"] == ["bot", "item", "show", "185", "--json"]


FAKE_REAL_ORCA = r"""#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
entry = {"args": args}
for flag, field in (("--text-file", "text"), ("--body-file", "body")):
    if flag in args:
        with open(args[args.index(flag) + 1], encoding="utf-8") as handle:
            entry[field] = handle.read()
log = os.environ.get("WANGPO_FAKE_ORCA_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def out(data):
    print(json.dumps(data, ensure_ascii=False))


if args[:3] == ["bot", "item", "list"]:
    out({"items": [
        {"number": 2078, "title": "v0.13.3 验收", "status": "needs-you"},
        {"number": 2079, "title": "已规划的事项", "status": "planned"},
    ]})
elif args[:3] == ["bot", "item", "show"]:
    out({
        "item": {"number": 2078, "title": "v0.13.3 验收", "status": "needs-you", "context": None,
                 "question": {"eventId": "e2078", "text": "请主人验收 v0.13.3 修复"}},
        "events": [
            {"id": "e2076", "kind": "created", "data": {"text": "## 背景\n\n需要主人**拍板**后续处理方式。"}},
            {"id": "e2077", "kind": "commented", "data": {"ask": {"questions": [
                {"prompt": "", "options": [{"label": "   "}]},
            ]}}},
            {"id": "e2078", "kind": "asked", "data": {"ask": {
                "version": 5,
                "context": "### 验收背景\n修复已完成，请确认。\n@\"/Users/zone/Library/Application Support/orca/secret-attachment.png\"\n@\"/Users/zone/Downloads/report.pdf\"\n**下一步**按所选方案执行。",
                "questions": [
                    {"prompt": "验收是否通过？", "recommended": 0, "options": [
                        {"label": "验收通过", "detail": "合并本次修复并进入打包"},
                        {"label": "需调整", "detail": "打回小布继续修改，说明里写清要改的点"},
                    ]},
                    {"prompt": "是否立即发布？", "recommended": 1, "options": [
                        "今天发布",
                        {"text": "明天再发", "description": "等夜间回归跑完再发"},
                    ]},
                ],
            }}},
            {"id": "e2079", "kind": "commented", "data": {"text": "收到，等待主人拍板"}},
        ],
    })
else:
    out({"ok": True})
"""


def fake_real_orca(tmp_path, monkeypatch):
    script = tmp_path / "fake_real_orca.py"
    script.write_text(FAKE_REAL_ORCA, encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("WANGPO_ORCA_BIN", str(script))
    monkeypatch.delenv("WANGPO_FAKE_ORCA_LOG", raising=False)


def test_real_orca_question_event_id_resolves_options_with_detail(tmp_path, monkeypatch):
    seed(tmp_path)
    fake_real_orca(tmp_path, monkeypatch)
    response = loopback_client().get("/api/xiaobu/hub?region=all")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["orca"]["connected"] is True
    assert len(data["needs_you_items"]) == 1
    item = data["needs_you_items"][0]
    assert item["number"] == 2078
    assert "error" not in item
    assert item["version"] == 5
    assert item["context"] == "### 验收背景\n修复已完成，请确认。\n**下一步**按所选方案执行。"
    assert "/Users/" not in item["context"]
    questions = item["questions"]
    assert len(questions) == 2
    assert [question["prompt"] for question in questions] == ["验收是否通过？", "是否立即发布？"]
    assert [question["recommended"] for question in questions] == [0, 1]
    assert questions[0]["options"] == [
        {"label": "验收通过", "detail": "合并本次修复并进入打包"},
        {"label": "需调整", "detail": "打回小布继续修改，说明里写清要改的点"},
    ]
    assert questions[1]["options"] == [
        {"label": "今天发布"},
        {"label": "明天再发", "detail": "等夜间回归跑完再发"},
    ]
    assert all(question["prompt"].strip() for question in questions)
    assert all(option["label"].strip() for question in questions for option in question["options"])


def test_question_summary_without_event_is_never_an_empty_prompt():
    from app.api.xiaobu import _extract_ask, _normalize_questions

    summary = {"item": {"number": 2078, "status": "needs_you",
                        "question": {"eventId": "e404", "text": "仅摘要"}},
               "events": [{"id": "e1", "data": {"text": "无问题事件"}}]}
    assert _normalize_questions(summary["item"]["question"]) == []
    assert _extract_ask(summary) == ([], "仅摘要", None)
    assert _extract_ask({"item": {"question": None}, "events": []}) == ([], None, None)

def test_decide_runs_comment_update_and_handoff(tmp_path, monkeypatch):
    seed(tmp_path)
    log = fake_orca(tmp_path, monkeypatch)
    monkeypatch.setenv("ORCA_SESSION_ID", "secret-session")
    monkeypatch.setenv("GH_TOKEN", "secret-token")
    response = loopback_client().post("/api/xiaobu/items/185/decide", json={
        "answers": [{"prompt": "是否今天发布？", "choice": "明天再发"}],
        "note": "先复核排期",
        "expected_version": 3,
    })
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "item_number": 185}

    logged = calls(log)
    comment = next(row for row in logged if row["args"][:3] == ["bot", "item", "comment"])
    assert comment["args"][3] == "185"
    assert comment["text"] == "是否今天发布？ → 明天再发\n补充说明：先复核排期"
    assert "ORCA_SESSION_ID" not in comment["env"]
    assert "GH_TOKEN" not in comment["env"]

    updates = [row for row in logged if row["args"][:3] == ["bot", "item", "set"]]
    assert updates[0]["args"] == ["bot", "item", "set", "185", "--expected-version", "3",
                                  "--status", "in-progress", "--json"]
    assert updates[1]["args"] == ["bot", "item", "set", "185", "--status", "in-progress", "--json"]

    handoff = next(row for row in logged if row["args"][:2] == ["orchestration", "send"])
    assert "--item" in handoff["args"] and handoff["args"][handoff["args"].index("--item") + 1] == "185"
    assert handoff["args"][handoff["args"].index("--type") + 1] == "handoff"
    assert handoff["args"][handoff["args"].index("--subject") + 1] == "主人已在 WangpoHub 拍板 Item #185"
    assert handoff["body"] == comment["text"]


def test_message_send_then_sync_reply_once(tmp_path, monkeypatch):
    seed(tmp_path, active_chat=False)
    log = fake_orca(tmp_path, monkeypatch)
    client = loopback_client()
    sent = client.post("/api/xiaobu/messages", json={
        "text": "请检查今日双区排期",
        "context": {"tab": "dispatch", "region": "cn", "platform": "xhs"},
    })
    assert sent.status_code == 200, sent.text
    payload = sent.json()
    assert payload["ok"] is True
    assert payload["waiting_reply"] is True
    assert payload["active_chat_id"] == "chat_new_1"
    assert payload["messages"][-1]["content"] == "请检查今日双区排期"
    assert payload["messages"][-1]["status"] == "sent"

    send_call = next(row for row in calls(log) if row["args"][:2] == ["orchestration", "send"])
    assert send_call["args"][send_call["args"].index("--chat") + 1] == "new"
    assert send_call["args"][send_call["args"].index("--to") + 1] == "bot:小布"
    assert f"[WangpoHub v{DESKTOP_VERSION} 桌面直连 | 视图: dispatch | 赛区: cn | 平台: xhs]" in send_call["body"]
    assert "请检查今日双区排期" in send_call["body"]
    assert "orca orchestration reply --id" in send_call["body"]

    synced = client.get("/api/xiaobu/messages?limit=40")
    assert synced.status_code == 200, synced.text
    messages = synced.json()["messages"]
    assert [row["role"] for row in messages] == ["user", "xiaobu"]
    assert messages[0]["status"] == "replied"
    assert messages[1]["content"] == "已处理完毕"
    assert synced.json()["waiting_reply"] is False

    repeated = client.get("/api/xiaobu/messages?limit=40")
    assert len(repeated.json()["messages"]) == 2
    with get_session() as session:
        rows = session.exec(select(WpXiaobuMessage)).all()
        assert len(rows) == 2

    reset = client.post("/api/xiaobu/conversations/reset")
    assert reset.status_code == 200 and reset.json() == {"ok": True}
    with get_session() as session:
        assert session.get(WpSystemFlag, "xiaobu_active_chat_id") is None


def test_missing_orca_degrades_without_crashing(tmp_path, monkeypatch):
    seed(tmp_path)
    monkeypatch.setenv("WANGPO_ORCA_BIN", str(tmp_path / "missing-orca"))
    client = loopback_client()

    hub = client.get("/api/xiaobu/hub")
    assert hub.status_code == 200, hub.text
    data = hub.json()
    assert data["orca"]["connected"] is False
    assert data["orca"]["error"]
    assert data["needs_you_items"] == []
    assert len(data["wangpo_decisions"]["ops_drafts"]) == 1
    assert data["badge_count"] == 1

    messages = client.get("/api/xiaobu/messages")
    assert messages.status_code == 200
    assert messages.json()["messages"] == []
    assert messages.json()["waiting_reply"] is False

    failed = client.post("/api/xiaobu/messages", json={"text": "小布在吗"})
    assert failed.status_code == 502
    with get_session() as session:
        row = session.exec(select(WpXiaobuMessage)).one()
        assert row.status == "failed"


def test_non_loopback_is_rejected(tmp_path):
    seed(tmp_path)
    response = TestClient(app).get("/api/xiaobu/hub")
    assert response.status_code == 403


FAKE_RPC_ORCA = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
entry = {"args": args}
for flag, field in (("--text-file", "text"), ("--body-file", "body")):
    if flag in args:
        with open(args[args.index(flag) + 1], encoding="utf-8") as handle:
            entry[field] = handle.read()
log = os.environ.get("WANGPO_FAKE_ORCA_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def out(data, code=0):
    print(json.dumps(data, ensure_ascii=False))
    sys.exit(code)


if args[:3] == ["bot", "item", "list"]:
    out({"id": "rpc-list-1", "ok": True, "result": {
        "botId": "bot-xb", "botName": "小布",
        "items": [{"number": 185, "title": "升级 WangpoHub", "status": "needs_you", "version": 9}],
    }, "_meta": {"runtimeId": "rt1"}})
elif args[:3] == ["bot", "item", "show"]:
    out({"id": "rpc-show-1", "ok": True, "result": {
        "item": {"number": 185, "title": "升级 WangpoHub", "status": "needs_you",
                 "question": None, "version": 9},
        "events": [{"kind": "commented", "data": {
            "text": "真实长文回执上下文",
            "questions": [{
                "prompt": "验收是否通过？",
                "options": [{"label": "验收通过"}, {"label": "需调整"}],
                "recommended": 0,
            }],
        }}],
    }, "_meta": {"runtimeId": "rt1"}})
elif args[:3] == ["bot", "item", "comment"]:
    out({"id": "rpc-err-1", "ok": False, "error": {
        "code": "invalid_argument",
        "message": "Only a bot writes items, from one of its own chats. Run this from the bot's chat.",
    }, "_meta": {"runtimeId": "rt1"}}, code=1)
elif args[:2] == ["orchestration", "send"]:
    out({"id": "rpc-send-999", "ok": True, "result": {
        "messageId": "msg_real_1", "chatId": "chat_real_1",
    }, "_meta": {"runtimeId": "rt1"}})
elif args[:2] == ["orchestration", "inbox"]:
    out({"id": "rpc-inbox-1", "ok": True, "result": {
        "messages": [{
            "id": "msg_reply_real", "to_handle": "wangpohub-desktop",
            "body": "实机信箱已收到", "chatId": "chat_real_1",
        }],
    }, "_meta": {"runtimeId": "rt1"}})
elif args[:2] == ["bot", "chats"]:
    out({"id": "rpc-chats-1", "ok": True, "result": {
        "chats": [{"id": "chat_real_1", "title": "WangpoHub 桌面直连"}],
    }, "_meta": {"runtimeId": "rt1"}})
else:
    out({"id": "rpc-other", "ok": True, "result": {}, "_meta": {"runtimeId": "rt1"}})
'''


def fake_rpc_orca(tmp_path, monkeypatch):
    script = tmp_path / "fake_rpc_orca.py"
    script.write_text(FAKE_RPC_ORCA, encoding="utf-8")
    script.chmod(0o755)
    log = tmp_path / "orca_rpc_calls.jsonl"
    monkeypatch.setenv("WANGPO_ORCA_BIN", str(script))
    monkeypatch.setenv("WANGPO_FAKE_ORCA_LOG", str(log))
    return log


def test_hub_and_send_unwrap_real_orca_json_rpc_envelope(tmp_path, monkeypatch):
    seed(tmp_path, active_chat=False)
    log = fake_rpc_orca(tmp_path, monkeypatch)
    client = loopback_client()

    hub = client.get("/api/xiaobu/hub?region=all")
    assert hub.status_code == 200, hub.text
    hub_data = hub.json()
    assert hub_data["orca"]["connected"] is True
    assert len(hub_data["needs_you_items"]) == 1
    item = hub_data["needs_you_items"][0]
    assert item["number"] == 185
    assert item["version"] == 9
    assert item["context"] == "真实长文回执上下文"
    assert item["questions"][0]["prompt"] == "验收是否通过？"
    assert [opt["label"] for opt in item["questions"][0]["options"]] == ["验收通过", "需调整"]

    sent = client.post("/api/xiaobu/messages", json={"text": "检查 RPC 信封"})
    assert sent.status_code == 200, sent.text
    sent_payload = sent.json()
    assert sent_payload["active_chat_id"] == "chat_real_1"
    assert sent_payload["messages"][-1]["orca_msg_id"] == "msg_real_1"

    synced = client.get("/api/xiaobu/messages?limit=40")
    assert synced.status_code == 200, synced.text
    assert [row["content"] for row in synced.json()["messages"]] == ["检查 RPC 信封", "实机信箱已收到"]

    inbox_call = next(row for row in calls(log) if row["args"][:2] == ["orchestration", "inbox"])
    assert inbox_call["args"] == ["orchestration", "inbox", "--terminal", "wangpohub-desktop", "--limit", "50", "--full", "--json"]


def test_decide_falls_back_to_handoff_outside_bot_chat(tmp_path, monkeypatch):
    seed(tmp_path)
    log = fake_rpc_orca(tmp_path, monkeypatch)
    response = loopback_client().post("/api/xiaobu/items/185/decide", json={
        "answers": [{"prompt": "验收是否通过？", "choice": "验收通过"}],
        "note": "直接推进",
        "expected_version": 9,
    })
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "item_number": 185}

    logged = calls(log)
    assert any(row["args"][:3] == ["bot", "item", "comment"] for row in logged)
    assert not any(row["args"][:3] == ["bot", "item", "set"] for row in logged)
    handoff = next(row for row in logged if row["args"][:2] == ["orchestration", "send"])
    assert handoff["args"][handoff["args"].index("--type") + 1] == "handoff"
    assert handoff["args"][handoff["args"].index("--item") + 1] == "185"
    assert "验收是否通过？ → 验收通过" in handoff["body"]
    assert "补充说明：直接推进" in handoff["body"]
    assert "expected_version）：9" in handoff["body"]
