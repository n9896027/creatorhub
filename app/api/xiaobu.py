"""小布决策与交流直连：本机桌面面板到 Orca CLI 的受控桥接。

所有路由只接受本机回环请求；Orca 子进程只继承最小环境变量，绝不带会话、
终端或 GitHub 令牌，也不使用 shell。消息与决策结果只落在本地 SQLite。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import select

from app.api.ops_inbox import list_inbox
from app.db import get_session
from app.local_access import local_request
from app.models import DispatchJob, SignalItem, WpSystemFlag, WpXiaobuMessage
from app.services.rsi_policy import rsi_state
from app.version import version as app_version

router = APIRouter()

ORCA_APP_BIN = "/Applications/Orca.app/Contents/Resources/bin/orca"
ACTIVE_CHAT_FLAG = "xiaobu_active_chat_id"
_ATTACHMENT_PATH_RE = re.compile(r'@(?:"[^"\n]*"|\S+)')
SAFE_ENV_KEYS = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR")


class AnswerIn(BaseModel):
    prompt: str = ""
    choice: str = ""


class DecideIn(BaseModel):
    answers: list[AnswerIn] = Field(default_factory=list)
    note: str = ""
    expected_version: Optional[int] = None


class MessageIn(BaseModel):
    text: str = Field(default="", max_length=4000)
    new_chat: bool = False
    context: Optional[dict] = None


def _clean_env() -> dict[str, str]:
    env = {key: os.environ[key] for key in SAFE_ENV_KEYS if key in os.environ}
    env.update({key: value for key, value in os.environ.items() if key.startswith("WANGPO_")})
    return env


def _orca_binary() -> str | None:
    override = os.environ.get("WANGPO_ORCA_BIN")
    if override:
        return override
    if os.path.isfile(ORCA_APP_BIN):
        return ORCA_APP_BIN
    return shutil.which("orca")


def _parse_json(text: str) -> Optional[dict | list]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for line in reversed(text.splitlines()):
            candidate = line.strip()
            if not candidate.startswith(("{", "[")):
                continue
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
    return None


def _run_orca(args: list[str], timeout: float = 15.0) -> dict:
    """Run the Orca CLI with an allowlisted environment and no shell."""
    binary = _orca_binary()
    if not binary:
        return {"ok": False, "error": "未找到 Orca CLI，请确认 Orca 已安装", "returncode": None,
                "stdout": "", "stderr": ""}
    try:
        completed = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_clean_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Orca CLI 超过 {timeout:g} 秒未响应", "returncode": None,
                "stdout": "", "stderr": ""}
    except OSError as exc:
        return {"ok": False, "error": f"无法启动 Orca CLI：{exc}", "returncode": None,
                "stdout": "", "stderr": ""}
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    raw_data = _parse_json(stdout)
    if raw_data is None and stderr:
        raw_data = _parse_json(stderr)
    data = raw_data
    rpc_failed = False
    rpc_error = ""
    if isinstance(raw_data, dict):
        if raw_data.get("ok") is False:
            rpc_failed = True
            raw_err = raw_data.get("error")
            if isinstance(raw_err, dict):
                rpc_error = str(raw_err.get("message") or "").strip()
            elif isinstance(raw_err, str):
                rpc_error = raw_err.strip()
        if "result" in raw_data and ("ok" in raw_data or "_meta" in raw_data):
            data = raw_data["result"]
    if completed.returncode != 0 or rpc_failed:
        message = (rpc_error or stderr or stdout or f"Orca CLI 退出码 {completed.returncode}").strip()
        return {"ok": False, "error": message[:2000], "returncode": completed.returncode,
                "stdout": stdout, "stderr": stderr, "data": data}
    return {"ok": True, "error": None, "returncode": 0,
            "stdout": stdout, "stderr": stderr, "data": data}


@contextmanager
def _text_file(text: str):
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False)
    try:
        handle.write(text)
        handle.close()
        yield handle.name
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass


def _flag_value(session, key: str) -> Optional[str]:
    flag = session.get(WpSystemFlag, key)
    value = (flag.value if flag else "") or ""
    return value or None


def _set_flag(session, key: str, value: str) -> None:
    flag = session.get(WpSystemFlag, key) or WpSystemFlag(key=key, value="")
    flag.value = value
    session.add(flag)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _message_dict(row: WpXiaobuMessage) -> dict:
    return {
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "status": row.status,
        "orca_msg_id": row.orca_msg_id,
        "orca_chat_id": row.orca_chat_id,
        "context": _loads(row.context_json, {}),
        "created_at": _iso(row.created_at),
        "replied_at": _iso(row.replied_at),
    }


def _loads(text: str, default):
    try:
        return json.loads(text or "")
    except (TypeError, json.JSONDecodeError):
        return default


def _message_payload(session, limit: int) -> dict:
    limit = max(1, min(100, int(limit or 40)))
    rows = session.exec(select(WpXiaobuMessage).order_by(WpXiaobuMessage.id.desc()).limit(limit)).all()
    rows.reverse()
    pending = session.exec(
        select(WpXiaobuMessage).where(WpXiaobuMessage.role == "user", WpXiaobuMessage.status == "sent")
    ).first()
    return {
        "messages": [_message_dict(row) for row in rows],
        "active_chat_id": _flag_value(session, ACTIVE_CHAT_FLAG),
        "waiting_reply": pending is not None,
    }


def _normalize_option(item) -> Optional[dict]:
    if isinstance(item, dict):
        label = str(item.get("label") or item.get("text") or item.get("value") or item.get("title") or "").strip()
        detail = str(item.get("detail") or item.get("description") or "").strip()
    elif isinstance(item, str):
        label, detail = item.strip(), ""
    else:
        return None
    if not label:
        return None
    return {"label": label, **({"detail": detail} if detail else {})}


def _normalize_questions(raw) -> list[dict]:
    if isinstance(raw, dict):
        if isinstance(raw.get("questions"), list):
            return _normalize_questions(raw["questions"])
        if not any(raw.get(key) for key in ("prompt", "question", "ask", "title")):
            return []
        raw = [raw]
    if isinstance(raw, str):
        return [{"prompt": raw, "options": [], "recommended": None}] if raw.strip() else []
    questions = []
    for question in raw if isinstance(raw, list) else []:
        if isinstance(question, str):
            if question.strip():
                questions.append({"prompt": question, "options": [], "recommended": None})
            continue
        if not isinstance(question, dict):
            continue
        prompt = question.get("prompt") or question.get("question") or question.get("ask") or question.get("title") or ""
        if isinstance(prompt, (dict, list)):
            questions.extend(_normalize_questions(prompt))
            continue
        options = [option for option in (_normalize_option(item) for item in (question.get("options") or [])) if option]
        if not str(prompt).strip() and not options:
            continue
        questions.append({
            "prompt": str(prompt).strip(),
            "options": options,
            "recommended": question.get("recommended"),
        })
    return questions


def _ask_from_event(event: dict) -> tuple[list[dict], object, object]:
    data = event.get("data")
    if not isinstance(data, dict):
        return [], None, None
    for source in (data.get("ask"), data):
        if not isinstance(source, dict):
            continue
        questions = _normalize_questions(source)
        if questions:
            return questions, source.get("context") or data.get("text"), source.get("version", data.get("version"))
    return [], None, None


def _clean_context(context) -> object:
    if not isinstance(context, str):
        return context
    lines = []
    for line in context.splitlines():
        cleaned = _ATTACHMENT_PATH_RE.sub("", line).rstrip()
        if cleaned.strip():
            lines.append(cleaned)
    return "\n".join(lines).strip() or None


def _extract_ask(payload) -> tuple[list[dict], object, object]:
    if not isinstance(payload, dict):
        return [], None, None
    item = payload.get("item") if isinstance(payload.get("item"), dict) else payload
    events = [event for event in payload.get("events") or [] if isinstance(event, dict)]
    questions, event_context, event_version = [], None, None
    item_question = item.get("question")
    fallback_text = None
    if isinstance(item_question, dict):
        target_event_id = item_question.get("eventId")
        fallback_text = item_question.get("text")
        if target_event_id:
            for event in events:
                if event.get("id") == target_event_id:
                    questions, event_context, event_version = _ask_from_event(event)
                    break
    if not questions:
        questions = _normalize_questions(item.get("questions") or item_question)
    if not questions:
        for event in reversed(events):
            found, found_context, found_version = _ask_from_event(event)
            if found:
                questions = found
                event_context, event_version = found_context, found_version
                break
    context = item.get("context", payload.get("context"))
    if context in (None, ""):
        context = event_context
    if context in (None, ""):
        context = fallback_text
    version = item.get("version", payload.get("version"))
    if version is None:
        version = event_version
    return questions, _clean_context(context), version


def _item_number(item) -> Optional[int]:
    if not isinstance(item, dict):
        return None
    for key in ("number", "item_number", "id"):
        value = item.get(key)
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _item_status(item) -> str:
    return str((item or {}).get("status") or "").strip() if isinstance(item, dict) else ""


def _hub_orca(session) -> tuple[dict, list[dict], list[dict]]:
    info = {
        "connected": False,
        "bot": "小布",
        "active_chat_id": _flag_value(session, ACTIVE_CHAT_FLAG),
        "error": None,
    }
    listed = _run_orca(["bot", "item", "list", "--bot", "小布", "--json"])
    if not listed["ok"]:
        info["error"] = listed["error"]
        return info, [], []
    data = listed.get("data")
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = []
    info["connected"] = True

    needs_you, active = [], []
    for item in items:
        if not isinstance(item, dict):
            continue
        number = _item_number(item)
        if number is None:
            continue
        normalized = _item_status(item).lower().replace("-", "_").replace(" ", "_")
        summary = {
            "number": number,
            "title": str(item.get("title") or item.get("name") or f"Item #{number}"),
            "status": _item_status(item),
        }
        if normalized in {"needs_you", "needsyou"}:
            if len(needs_you) < 5:
                detail = {
                    **summary,
                    "context": item.get("context"),
                    "version": item.get("version"),
                    "questions": [],
                }
                shown = _run_orca(["bot", "item", "show", str(number), "--json"])
                if shown["ok"] and shown.get("data") is not None:
                    questions, context, version = _extract_ask(shown["data"])
                    detail["questions"] = questions
                    if context is not None:
                        detail["context"] = context
                    if version is not None:
                        detail["version"] = version
                elif not shown["ok"]:
                    detail["error"] = shown["error"]
                needs_you.append(detail)
        elif normalized in {"in_progress", "waiting"}:
            active.append(summary)
    return info, needs_you, active[:10]


def _local_decisions(session, region: str) -> dict:
    flag = session.get(WpSystemFlag, "kill_switch")
    inbox = list_inbox(region=region, status="draft", limit=10)
    signals = session.exec(
        select(SignalItem).where(SignalItem.status == "new").order_by(SignalItem.id.desc()).limit(5)
    ).all()
    jobs = session.exec(
        select(DispatchJob).where(DispatchJob.state == "SCHEDULED")
        .order_by(DispatchJob.scheduled_at, DispatchJob.id).limit(5)
    ).all()
    state = rsi_state(session)
    policy = state.get("policy") or {}
    return {
        "kill_switch": {"paused": bool(flag and flag.value == "1")},
        "ops_drafts": inbox.get("items") or [],
        "pending_signals": [{
            "id": item.id,
            "title": item.title,
            "region": item.region,
            "heat_score": item.heat_score,
            "status": item.status,
            "suggested_pillar": item.suggested_pillar,
            "suggested_formats": _loads(item.suggested_formats_json, []),
        } for item in signals],
        "scheduled_jobs": [{
            "id": job.id,
            "asset_id": job.asset_id,
            "account_id": job.account_id,
            "region": job.region,
            "platform": job.platform,
            "scheduled_at": job.scheduled_at,
            "state": job.state,
        } for job in jobs],
        "rsi": {
            "ok": bool(state.get("ok", True)),
            "policy": {key: policy.get(key) for key in (
                "policy_key", "name", "revision", "active", "roi_threshold",
                "loser_streak", "cooling_days", "winner_share", "dispatch_boost",
            )},
            "schedule": state.get("schedule"),
            "has_tomorrow_strategy": bool(state.get("tomorrow_strategy")),
            "latest_cycle": (state.get("recent_cycles") or [None])[0],
        },
    }


@router.get("/api/xiaobu/hub")
def get_hub(request: Request, region: str = "all"):
    if not local_request(request):
        raise HTTPException(403, "小布直连仅限本机回环访问")
    with get_session() as session:
        orca, needs_you, active = _hub_orca(session)
        decisions = _local_decisions(session, region)
        return {
            "orca": orca,
            "needs_you_items": needs_you,
            "active_items": active,
            "wangpo_decisions": decisions,
            "badge_count": len(needs_you) + len(decisions["ops_drafts"]),
        }


@router.post("/api/xiaobu/items/{item_number}/decide")
def decide_item(item_number: int, body: DecideIn, request: Request):
    if not local_request(request):
        raise HTTPException(403, "小布直连仅限本机回环访问")
    lines = [f"{answer.prompt} → {answer.choice}" for answer in body.answers if answer.prompt or answer.choice]
    note = body.note.strip()
    if note:
        lines.append(f"补充说明：{note}")
    text = "\n".join(lines)
    with _text_file(text) as path:
        comment = _run_orca(["bot", "item", "comment", str(item_number), "--text-file", path, "--json"])
        if not comment["ok"]:
            if _bot_chat_only_error(comment):
                handoff_lines = [
                    f"主人已在 WangpoHub v{app_version()} 桌面决策中心拍板 Item #{item_number}：",
                    text,
                ]
                if body.expected_version is not None:
                    handoff_lines.append(f"期望事项版本（expected_version）：{body.expected_version}")
                handoff_lines.append(
                    "（本请求由独立桌面进程发起，无权直接写 bot item；请小布核对版本后将拍板内容写入该 Item 评论并推进状态）"
                )
                with _text_file("\n\n".join(handoff_lines)) as handoff_path:
                    sent = _run_orca([
                        "orchestration", "send", "--from", "wangpohub-desktop", "--to", "bot:小布",
                        "--item", str(item_number), "--type", "handoff",
                        "--subject", f"主人已在 WangpoHub 拍板 Item #{item_number}",
                        "--body-file", handoff_path, "--json",
                    ])
                if not sent["ok"]:
                    raise HTTPException(502, f"通知小布失败：{sent['error']}")
                return {"ok": True, "item_number": item_number}
            raise HTTPException(502, f"写入拍板评论失败：{comment['error']}")
        args = ["bot", "item", "set", str(item_number)]
        if body.expected_version is not None:
            args += ["--expected-version", str(body.expected_version)]
        args += ["--status", "in-progress", "--json"]
        updated = _run_orca(args)
        if (not updated["ok"] and body.expected_version is not None
                and _version_conflict(updated)):
            updated = _run_orca(["bot", "item", "set", str(item_number), "--status", "in-progress", "--json"])
        if not updated["ok"]:
            raise HTTPException(502, f"更新事项状态失败：{updated['error']}")
        sent = _run_orca([
            "orchestration", "send", "--from", "wangpohub-desktop", "--to", "bot:小布",
            "--item", str(item_number), "--type", "handoff",
            "--subject", f"主人已在 WangpoHub 拍板 Item #{item_number}",
            "--body-file", path, "--json",
        ])
        if not sent["ok"]:
            raise HTTPException(502, f"通知小布失败：{sent['error']}")
    return {"ok": True, "item_number": item_number}


def _bot_chat_only_error(result: dict) -> bool:
    text = f"{result.get('error') or ''}\n{result.get('stdout') or ''}\n{result.get('stderr') or ''}".lower()
    return "only a bot writes items" in text or "run this from the bot's chat" in text


def _version_conflict(result: dict) -> bool:
    text = f"{result.get('stdout') or ''}\n{result.get('stderr') or ''}".lower()
    return "version" in text and ("mismatch" in text or "conflict" in text or "版本" in text or "冲突" in text)


def _pick_id(data, *keys) -> Optional[str]:
    if not isinstance(data, dict):
        return None
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return str(value)
    for container in ("message", "data", "result"):
        inner = data.get(container)
        if isinstance(inner, dict):
            for key in keys:
                value = inner.get(key)
                if value not in (None, ""):
                    return str(value)
    return None


def _sync_orca_replies(session) -> None:
    pending = session.exec(
        select(WpXiaobuMessage).where(WpXiaobuMessage.role == "user", WpXiaobuMessage.status == "sent")
    ).first()
    if pending is None:
        return
    result = _run_orca(["orchestration", "inbox", "--terminal", "wangpohub-desktop", "--limit", "50", "--full", "--json"])
    if not result["ok"]:
        return
    data = result.get("data")
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list):
        return
    changed = False
    for message in messages:
        if not isinstance(message, dict):
            continue
        if (message.get("to_handle") or message.get("toHandle")) != "wangpohub-desktop":
            continue
        message_id = message.get("id") or message.get("message_id")
        if not message_id:
            continue
        known = session.exec(
            select(WpXiaobuMessage).where(WpXiaobuMessage.orca_msg_id == str(message_id))
        ).first()
        if known is not None:
            continue
        body = message.get("body") or message.get("text") or message.get("content") or ""
        reply = WpXiaobuMessage(
            role="xiaobu",
            content=str(body),
            orca_msg_id=str(message_id),
            orca_chat_id=_pick_id(message, "chatId", "chat_id"),
            status="replied",
            replied_at=datetime.utcnow(),
        )
        session.add(reply)
        session.flush()
        for row in session.exec(
            select(WpXiaobuMessage).where(
                WpXiaobuMessage.role == "user",
                WpXiaobuMessage.status == "sent",
                WpXiaobuMessage.id < reply.id,
            )
        ).all():
            row.status = "replied"
            row.replied_at = datetime.utcnow()
            session.add(row)
        changed = True
    if changed:
        session.commit()


@router.get("/api/xiaobu/messages")
def get_messages(request: Request, limit: int = 40):
    if not local_request(request):
        raise HTTPException(403, "小布直连仅限本机回环访问")
    with get_session() as session:
        _sync_orca_replies(session)
        return _message_payload(session, limit)


def _compose_text(text: str, context: Optional[dict]) -> str:
    context = context or {}
    tab = str(context.get("tab") or "workbench")
    region = str(context.get("region") or "all")
    platform = str(context.get("platform") or "all")
    return (
        f"[WangpoHub v{app_version()} 桌面直连 | 视图: {tab} | 赛区: {region} | 平台: {platform}]\n\n"
        f"{text}\n\n"
        "（来自 WangpoHub 桌面直连面板；请直接执行所需运维操作，"
        "并用 orca orchestration reply --id <本消息ID> 将简明结论回传至 wangpohub-desktop）"
    )


def _send_to_xiaobu(chat_arg: str, path: str) -> dict:
    return _run_orca([
        "orchestration", "send", "--from", "wangpohub-desktop", "--to", "bot:小布",
        "--type", "question", "--chat", chat_arg, "--subject", "WangpoHub 桌面直连",
        "--body-file", path, "--json",
    ])


def _find_new_chat_id() -> Optional[str]:
    result = _run_orca(["bot", "chats", "--bot", "小布", "--json"])
    if not result["ok"]:
        return None
    data = result.get("data")
    rows = data.get("chats") if isinstance(data, dict) else data
    if rows is None and isinstance(data, dict):
        rows = data.get("items")
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if "WangpoHub 桌面直连" in str(row.get("title") or ""):
            value = row.get("id") or row.get("chat_id") or row.get("chatId")
            if value not in (None, ""):
                return str(value)
    return None


@router.post("/api/xiaobu/messages")
def post_message(body: MessageIn, request: Request):
    if not local_request(request):
        raise HTTPException(403, "小布直连仅限本机回环访问")
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "消息内容不能为空")
    composed = _compose_text(text, body.context)
    with get_session() as session:
        saved_chat_id = _flag_value(session, ACTIVE_CHAT_FLAG)
        chat_arg = "new" if (body.new_chat or not saved_chat_id) else saved_chat_id
        with _text_file(composed) as path:
            sent = _send_to_xiaobu(chat_arg, path)
            if not sent["ok"] and chat_arg != "new":
                chat_arg = "new"
                sent = _send_to_xiaobu(chat_arg, path)
        if not sent["ok"]:
            failed = WpXiaobuMessage(
                role="user",
                content=text,
                status="failed",
                context_json=json.dumps(body.context or {}, ensure_ascii=False),
            )
            session.add(failed)
            session.commit()
            raise HTTPException(502, f"发送给小布失败：{sent['error']}")
        sent_data = sent.get("data")
        sent_msg_id = _pick_id(sent_data, "messageId", "message_id", "id")
        chat_id = _pick_id(sent_data, "chatId", "chat_id")
        if chat_arg == "new" and not chat_id:
            chat_id = _find_new_chat_id()
        if chat_id:
            _set_flag(session, ACTIVE_CHAT_FLAG, chat_id)
        row = WpXiaobuMessage(
            role="user",
            content=text,
            status="sent",
            orca_msg_id=sent_msg_id,
            orca_chat_id=chat_id or (saved_chat_id if chat_arg != "new" else None),
            context_json=json.dumps(body.context or {}, ensure_ascii=False),
        )
        session.add(row)
        session.commit()
        payload = _message_payload(session, 40)
    payload["ok"] = True
    payload["message_id"] = row.id
    return payload


@router.post("/api/xiaobu/conversations/reset")
def reset_conversation(request: Request):
    if not local_request(request):
        raise HTTPException(403, "小布直连仅限本机回环访问")
    with get_session() as session:
        flag = session.get(WpSystemFlag, ACTIVE_CHAT_FLAG)
        if flag is not None:
            session.delete(flag)
            session.commit()
    return {"ok": True}
