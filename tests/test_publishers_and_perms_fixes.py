"""针对 Item 193 发布器修复、双轨封堵、TMPDIR 自愈与抖音回流的单元测试。"""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import runtime as app_runtime
from app.api.account_works import _record_work_metrics
from app.browser.manager import ensure_writable_tmpdir as browser_ensure_tmpdir
from app.db import get_session, init_db
from app.main import app
from app.models import (
    AccountWork,
    ContentAsset,
    ContentVariant,
    DispatchJob,
    DouyinAccount,
    WorkMetricsSnapshot,
)
from app.platforms.channels import publish as channels_publish
from app.platforms.douyin.open_cli import resolve_douyin_cli_data_dir
from app.platforms.tiktok import publish as tiktok_publish
from app.platforms.youtube import publish as youtube_publish
from desktop.launcher import (
    ensure_writable_tmpdir as desktop_ensure_tmpdir,
    utf8_child_environment,
)


def _with_loopback(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50001)}
        await application(scope, receive, send)

    return wrapped


@pytest.fixture
def client():
    return TestClient(_with_loopback(app), base_url="http://127.0.0.1")


def test_twitter_web_publish_blocked_by_default_and_allowed_with_env(client, monkeypatch, tmp_path):
    init_db(str(tmp_path / "tw_block.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    monkeypatch.delenv("WANGPOHUB_ALLOW_TWITTER_WEB_PUBLISH", raising=False)
    with get_session() as s:
        acc = DouyinAccount(
            platform="twitter",
            nickname="X Test",
            region="en",
            oauth_slot="x-en",
            storage_state='{"cookies":[]}',
        )
        s.add(acc)
        s.commit()
        s.refresh(acc)
        aid = acc.id

    resp = client.post(
        "/api/publish",
        json={"account_id": aid, "media_type": "images", "title": "hello", "desc": "world"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "TWITTER_USE_L3_OAUTH_API"

    monkeypatch.setenv("WANGPOHUB_ALLOW_TWITTER_WEB_PUBLISH", "1")
    resp_ok = client.post(
        "/api/publish",
        json={"account_id": aid, "media_type": "images", "title": "hello", "desc": "world"},
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["platform"] == "twitter"


def test_channels_dismiss_onboarding_masks_clicks_got_it_not_switch(monkeypatch):
    clicked: list[str] = []

    class FakeBtn:
        def __init__(self, label: str, visible: bool = True):
            self.label = label
            self._visible = visible

        async def is_visible(self):
            return self._visible

        async def inner_text(self):
            return self.label

    class FakeLoc:
        def __init__(self, items):
            self._items = items

        @property
        def first(self):
            return self._items[0] if self._items else FakeBtn("", False)

        async def count(self):
            return len(self._items)

        def nth(self, idx):
            return self._items[idx]

    got_it = FakeBtn("我知道了", True)
    switch_btn = FakeBtn("切换", True)

    class FakeFrame:
        def locator(self, sel: str):
            if "我知道了" in sel and got_it._visible:
                return FakeLoc([got_it])
            if "切换" in sel:
                return FakeLoc([switch_btn])
            return FakeLoc([])

    class FakePage:
        frames = [FakeFrame()]

        async def wait_for_timeout(self, ms):
            return None

    async def fake_click(loc, **kwargs):
        clicked.append(loc.label)
        loc._visible = False

    monkeypatch.setattr(channels_publish.DEFAULT_HUMAN_ENGINE, "click_locator", fake_click)
    monkeypatch.setattr(channels_publish, "human_wait", lambda page, ms: asyncio.sleep(0))

    cnt = asyncio.run(channels_publish._dismiss_channels_onboarding_masks(FakePage()))
    assert cnt == 1
    assert clicked == ["我知道了"]


def test_tiktok_cover_graceful_fallback_and_post_scroll_confirm(monkeypatch, tmp_path):
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"mp4-bytes")
    cover = tmp_path / "cover.png"
    cover.write_bytes(b"png-bytes")

    events: list[str] = []

    class FakeBtn:
        async def scroll_into_view_if_needed(self, **kwargs):
            events.append("scroll_post")

        async def is_visible(self):
            return True

        async def inner_text(self):
            return "Post"

    class FakeUpload:
        async def set_input_files(self, path, **kwargs):
            events.append("upload_video")

    class FakeKeyboard:
        async def press(self, key):
            events.append(f"key:{key}")

    class FakePage:
        def __init__(self):
            self.url = "https://www.tiktok.com/tiktokstudio/upload?from=webapp"
            self.keyboard = FakeKeyboard()

        def on(self, *args, **kwargs):
            return None

        def remove_listener(self, *args, **kwargs):
            return None

    class FakeCtx:
        def __init__(self, page):
            self._page = page

        async def new_page(self):
            return self._page

        async def close(self):
            events.append("ctx_close")

    page = FakePage()
    post_btn = FakeBtn()

    class FakeMgr:
        async def open_headed(self, identity):
            return FakeCtx(page)

    async def fake_open_upload_page(p, t):
        return FakeUpload(), "ready", ""

    async def fake_first_visible(p, sels, **kwargs):
        return object()

    async def fake_wait_publish_button(p, **kwargs):
        return post_btn, "ready", ""

    async def fake_apply_cover(p, cp, on_stage=None):
        events.append("cover_called")
        raise TimeoutError("cover modal timeout")

    async def fake_click(loc, **kwargs):
        events.append("click_post")

    async def fake_confirm_modal(p):
        events.append("confirm_modal")
        p.url = "https://www.tiktok.com/tiktokstudio/content"
        return True

    async def fake_noop(*args, **kwargs):
        return 0

    monkeypatch.setattr(tiktok_publish, "_open_upload_page", fake_open_upload_page)
    monkeypatch.setattr(tiktok_publish, "_first_visible", fake_first_visible)
    monkeypatch.setattr(tiktok_publish, "_dismiss_upload_dialogs", fake_noop)
    monkeypatch.setattr(tiktok_publish, "_dismiss_blocking_non_cover_modals", fake_noop)
    monkeypatch.setattr(tiktok_publish, "_set_caption", lambda p, text: asyncio.sleep(0, result=True))
    monkeypatch.setattr(tiktok_publish, "_set_visibility", lambda p, v: asyncio.sleep(0, result=True))
    monkeypatch.setattr(tiktok_publish, "_apply_interactions", lambda *a, **kw: asyncio.sleep(0, result=[]))
    monkeypatch.setattr(tiktok_publish, "_wait_publish_button", fake_wait_publish_button)
    monkeypatch.setattr(tiktok_publish, "_apply_tiktok_cover", fake_apply_cover)
    monkeypatch.setattr(tiktok_publish, "_publish_button", lambda p, **kw: asyncio.sleep(0, result=post_btn))
    monkeypatch.setattr(tiktok_publish, "_confirm_post_submit_modal", fake_confirm_modal)
    monkeypatch.setattr(tiktok_publish.DEFAULT_HUMAN_ENGINE, "click_locator", fake_click)
    monkeypatch.setattr(tiktok_publish, "human_wait", lambda p, ms: asyncio.sleep(0))

    ok, url, err = asyncio.run(
        tiktok_publish.publish_tiktok(
            FakeMgr(),
            SimpleNamespace(),
            "",
            "video",
            "Title",
            "Desc",
            [str(video)],
            cover_path=str(cover),
        )
    )
    assert ok is True, err
    assert "/tiktokstudio/content" in url
    assert "cover_called" in events
    assert "scroll_post" in events
    assert "click_post" in events
    assert events.index("scroll_post") < events.index("click_post")


def test_youtube_set_contenteditable_clears_prefilled_filename_on_macos(monkeypatch):
    state = {"text": "en-9x16.mp4", "selected": False, "keys": [], "filled_empty": False}

    class FakeKeyboard:
        async def press(self, key: str):
            state["keys"].append(key)
            if key == "Meta+A":
                state["selected"] = True
            elif key == "Backspace" and state["selected"]:
                state["text"] = ""
                state["selected"] = False

        async def insert_text(self, value: str):
            state["text"] = value + state["text"]

    class FakeLocator:
        async def scroll_into_view_if_needed(self, **kwargs):
            return None

        async def fill(self, val: str):
            if val == "":
                state["filled_empty"] = True
                state["text"] = ""

        async def evaluate(self, script: str, arg=None):
            if "innerText || el.textContent" in script:
                return state["text"]
            if arg is not None:
                state["text"] = arg
            return None

    class FakePage:
        keyboard = FakeKeyboard()

    monkeypatch.setattr(youtube_publish.DEFAULT_HUMAN_ENGINE, "click_locator", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(youtube_publish, "human_wait", lambda *a, **kw: asyncio.sleep(0))

    asyncio.run(
        youtube_publish._set_contenteditable_text(FakePage(), FakeLocator(), "Clean Title")
    )
    assert "Meta+A" in state["keys"]
    assert "Backspace" in state["keys"]
    assert state["filled_empty"] is True
    assert state["text"] == "Clean Title"


def test_tmpdir_self_healing_in_browser_and_desktop(monkeypatch, tmp_path):
    gone = str(tmp_path / "oacp-501" / "deleted-session")
    monkeypatch.setenv("TMPDIR", gone)
    monkeypatch.setattr(tempfile, "tempdir", gone)

    healed = browser_ensure_tmpdir()
    assert healed != gone
    assert Path(healed).is_dir()
    assert os.environ["TMPDIR"] == healed
    assert tempfile.tempdir == healed

    monkeypatch.setenv("TMPDIR", gone)
    monkeypatch.setattr(tempfile, "tempdir", gone)
    healed_desktop = desktop_ensure_tmpdir()
    assert healed_desktop != gone
    assert Path(healed_desktop).is_dir()
    assert os.environ["TMPDIR"] == healed_desktop
    assert tempfile.tempdir == healed_desktop

    monkeypatch.setenv("TMPDIR", gone)
    child_env = utf8_child_environment()
    assert Path(child_env["TMPDIR"]).is_dir()
    assert child_env["TMPDIR"] != gone


def test_douyin_cli_symlink_data_dir_and_watch_metrics_writeback(tmp_path):
    logical_data = tmp_path / "creatorhub" / "data"
    real_hub_db = tmp_path / "hub-db"
    (logical_data / "douyin_open_cli").mkdir(parents=True)
    real_hub_db.mkdir(parents=True)
    real_db = real_hub_db / "creatorhub.db"
    real_db.write_bytes(b"")
    link_db = logical_data / "creatorhub.db"
    link_db.symlink_to(real_db)

    resolved_dir = resolve_douyin_cli_data_dir(link_db)
    assert resolved_dir == logical_data

    db_file = tmp_path / "metrics.db"
    init_db(str(db_file))
    with get_session() as s:
        s.exec(
            text(
                """CREATE TABLE IF NOT EXISTS wp_post_watch (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dispatch_job_id INTEGER,
                    asset_id INTEGER,
                    variant_id INTEGER,
                    account_id TEXT,
                    account_pk INTEGER,
                    platform TEXT,
                    region TEXT,
                    remote_post_id TEXT,
                    x_oauth_slot TEXT,
                    pillar TEXT,
                    content_format TEXT,
                    published_at TEXT,
                    current_wave INTEGER,
                    next_check_at TEXT,
                    last_checked_at TEXT,
                    watch_state TEXT,
                    latest_impressions INTEGER,
                    latest_engagements INTEGER,
                    latest_clicks INTEGER,
                    updated_at TEXT
                )"""
            )
        )
        acc = DouyinAccount(id=1, platform="douyin", region="cn", nickname="Zeno")
        asset = ContentAsset(
            asset_uid="uid-dy-1",
            region="cn",
            content_format="short_video",
            pillar="build_in_public",
            title="抖音回流测试",
            slug="dy-test",
            vault_rel_dir="cn/short_video/dy-test",
            content_hash="h" * 64,
        )
        s.add(acc)
        s.add(asset)
        s.flush()
        variant = ContentVariant(
            asset_id=asset.id,
            region="cn",
            platform="douyin",
            target_format="douyin_video",
            title="抖音回流测试",
            body="测试正文",
        )
        s.add(variant)
        s.flush()
        job = DispatchJob(
            asset_id=asset.id,
            variant_id=variant.id,
            account_id=1,
            region="cn",
            platform="douyin",
            execution_channel="hub_browser_publish",
            x_oauth_slot="",
            content_hash="h" * 64,
            time_slot="2026-12-10T10",
            idempotency_key="k" * 64,
            scheduled_at="2026-12-10T10:00:00Z",
            state="SUCCEEDED",
            remote_post_id="7717473144281271595",
            published_at="2026-12-10T10:00:00Z",
        )
        s.add(job)
        s.flush()
        s.exec(
            text(
                """INSERT INTO wp_post_watch (
                    dispatch_job_id, account_pk, platform, region, remote_post_id,
                    watch_state, latest_impressions, latest_engagements, latest_clicks
                ) VALUES (:jid, 1, 'douyin', 'cn', '7717473144281271595', 'ACTIVE', 0, 0, 0)"""
            ).bindparams(jid=job.id)
        )
        work = AccountWork(
            platform="douyin",
            account_id=1,
            item_id="7717473144281271595",
            desc="实测",
            play_count=57,
            like_count=2,
            comment_count=1,
            share_count=0,
            collect_count=2,
        )
        s.add(work)
        s.flush()
        _record_work_metrics(s, work, datetime(2026, 12, 10, 18, 0, 0))
        s.commit()

        snap = s.exec(
            text("SELECT impressions, likes, comments, saves FROM work_metrics_snapshot WHERE remote_post_id='7717473144281271595'")
        ).first()
        assert tuple(snap) == (57, 2, 1, 2)

        watch = s.exec(
            text("SELECT latest_impressions, latest_engagements, last_checked_at FROM wp_post_watch WHERE remote_post_id='7717473144281271595'")
        ).first()
        assert tuple(watch) == (57, 5, "2026-12-10T18:00:00Z")
