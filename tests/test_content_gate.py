"""Hard-gate and timezone regressions for item 209."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import runtime as app_runtime
from app.config import Config
from app.content_gate import (
    DUPLICATE_WINDOW_DAYS,
    REASON_DUPLICATE_MEDIA_SHA256,
    REASON_IMAGE_SET_MIN_5_REQUIRED,
    REASON_SMOKE_TEST_PUBLISH_FORBIDDEN,
    canonical_genre,
    check_publish_payload_gates,
    check_variant_gates_for_account,
    duplicate_media_for_account,
    duplicate_media_gate,
    existing_media_hashes_for_account,
    image_set_gate,
    match_smoke_test_term,
    parse_utc_naive,
    smoke_test_gate,
)
from app.db import get_session, init_db
from app.main import app
from app.models import (
    ContentAsset,
    ContentMediaFile,
    ContentVariant,
    DispatchJob,
    DouyinAccount,
)
from app.risk import RiskController


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def _now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def tmp_path_for_vault():
    import os
    from pathlib import Path

    return Path(os.environ["WANGPO_VAULT_ROOT"])


def _iso(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _seed_xhs_asset(
    session,
    *,
    media_hashes,
    title="公开测试图文",
    body="这是一篇公开测试中文图文正文。",
    vault_root=None,
):
    import os
    from pathlib import Path

    root = Path(vault_root or os.environ.get(
        "WANGPO_VAULT_ROOT", str(Path.home() / "wangpo-vault")
    )).expanduser()
    account = DouyinAccount(
        id=21, platform="xhs", region="cn", nickname="公开测试小红书",
        creator_storage_state='{"cookies":[]}',
    )
    asset = ContentAsset(
        asset_uid="44444444-4444-4444-8444-444444444444",
        region="cn", content_format="image_set", pillar="audit",
        title=title, slug="public-image-set",
        vault_rel_dir="cn/image_set/public-image-set",
        raw_markdown=body, content_hash="f" * 64,
    )
    session.add_all([account, asset])
    session.flush()
    media_ids = []
    rel_dir = "cn/image_set/public-image-set"
    (root / rel_dir).mkdir(parents=True, exist_ok=True)
    for index, digest in enumerate(media_hashes):
        rel_path = f"{rel_dir}/slide-{index}.png"
        (root / rel_path).write_bytes(f"public-image-{index}".encode())
        media = ContentMediaFile(
            asset_id=asset.id, role="slide", sort_order=index,
            rel_path=rel_path,
            sha256=digest, mime_type="image/png",
        )
        session.add(media)
        session.flush()
        media_ids.append(media.id)
    variant = ContentVariant(
        asset_id=asset.id, region="cn", platform="xhs", target_format="xhs_cards",
        title=title, body=body, media_file_ids_json=json.dumps(media_ids),
    )
    session.add(variant)
    session.commit()
    return account, asset, variant, media_ids


# ── Gate 1 ──────────────────────────────────────────────────────────────────

def test_image_set_gate_four_rejected_five_allowed():
    rejected = image_set_gate("xhs_cards", "publish", 4)
    assert rejected is not None
    assert rejected.reason == REASON_IMAGE_SET_MIN_5_REQUIRED
    assert "4" in rejected.message
    assert image_set_gate("xhs_cards", "publish", 5) is None
    assert image_set_gate("wechat_mp_images", "publish", 5) is None
    assert image_set_gate("wechat_mp_images", "publish", 0).reason == REASON_IMAGE_SET_MIN_5_REQUIRED
    # draft / dry-run never trip the publish-only image gate
    assert image_set_gate("xhs_cards", "draft", 4) is None
    assert image_set_gate("xhs_cards", "dry-run", 1) is None
    # aliases resolve to the same canonical genre
    assert canonical_genre("xhs-images") == "xhs_cards"
    assert canonical_genre("rednote_images") == "xhs_cards"
    assert canonical_genre("wechat_mp_pictures") == "wechat_mp_images"
    assert canonical_genre("x_post") == ""


# ── Gate 2 ──────────────────────────────────────────────────────────────────

def test_duplicate_media_gate_window_and_account_scope(tmp_path):
    init_db(str(tmp_path / "gate-duplicate.db"))
    now = _now_naive()
    hashes = [chr(ord("a") + index) * 64 for index in range(5)]
    vault_root = tmp_path / "vault"
    with get_session() as session:
        account, asset, variant, _ = _seed_xhs_asset(
            session, media_hashes=hashes, vault_root=vault_root
        )
        session.add(DispatchJob(
            asset_id=asset.id, variant_id=variant.id, account_id=account.id,
            region="cn", platform="xhs", execution_channel="hub_browser_publish",
            content_hash=asset.content_hash, time_slot="2026-12-11T03",
            idempotency_key="gate-duplicate-job-1",
            scheduled_at=_iso(now), state="SCHEDULED",
            created_at=_iso(now), updated_at=_iso(now),
        ))
        session.commit()

        path = session.get_bind().url.database
        stored = existing_media_hashes_for_account(str(path), account.id, now=now)
        assert stored == set(hashes)

        hit = duplicate_media_for_account(session, account.id, hashes, now=now)
        assert hit is not None
        assert hit.reason == REASON_DUPLICATE_MEDIA_SHA256

        # Same media, different account: not a duplicate.
        assert duplicate_media_for_account(session, 999, hashes, now=now) is None

        # Same account but the task is older than 30 days: not a duplicate.
        assert duplicate_media_for_account(
            session, account.id, hashes,
            now=now + timedelta(days=DUPLICATE_WINDOW_DAYS + 1),
            vault_root=vault_root,
        ) is None

        # A completely different media set never matches.
        assert duplicate_media_for_account(
            session, account.id, ["9" * 64], now=now
        ) is None

    # Pure helper: only an exact sha256 match trips the gate.
    assert duplicate_media_gate(["a" * 64], ["a" * 64]).reason == REASON_DUPLICATE_MEDIA_SHA256
    assert duplicate_media_gate(["a" * 64], ["b" * 64]) is None


# ── Gate 3 ──────────────────────────────────────────────────────────────────

def test_smoke_test_gate_publish_rejected_draft_and_dry_run_allowed():
    for text in (
        "实发压测", "全平台实发压测", "live publish test", "冒烟测试",
        "smoke test", "SMOKE TEST",
    ):
        rejected = smoke_test_gate("publish", f"标题 {text}", "正文")
        assert rejected is not None
        assert rejected.reason == REASON_SMOKE_TEST_PUBLISH_FORBIDDEN
        assert smoke_test_gate("draft", f"标题 {text}", "正文") is None
        assert smoke_test_gate("dry-run", f"标题 {text}", "正文") is None
        assert smoke_test_gate("dry_run", f"标题 {text}", "正文") is None

    assert match_smoke_test_term("普通正文", "正常内容") == ""
    # The reference normalisation keeps underscores; only the flag marks these.
    assert match_smoke_test_term("live_publish_test") == ""
    assert smoke_test_gate("publish", "普通标题", "普通正文", is_smoke_test=True).reason == (
        REASON_SMOKE_TEST_PUBLISH_FORBIDDEN
    )
    assert smoke_test_gate("draft", "普通标题", "普通正文", is_smoke_test=True) is None


def test_variant_gates_use_catalogue_hashes_and_explicit_smoke_flag(tmp_path):
    init_db(str(tmp_path / "gate-variant.db"))
    now = _now_naive()
    hashes = [chr(ord("a") + index) * 64 for index in range(5)]
    vault_root = tmp_path / "vault"
    with get_session() as session:
        account, asset, variant, _ = _seed_xhs_asset(
            session, media_hashes=hashes, vault_root=vault_root
        )
        assert check_variant_gates_for_account(
            session, asset, variant, account, publish_action="publish", now=now,
            vault_root=vault_root,
        ) == []

        variant.platform_options_json = json.dumps({"is_smoke_test": True})
        session.add(variant)
        session.commit()
        reasons = [
            violation.reason for violation in check_variant_gates_for_account(
                session, asset, variant, account, publish_action="publish", now=now,
                vault_root=vault_root,
            )
        ]
        assert reasons == [REASON_SMOKE_TEST_PUBLISH_FORBIDDEN]
        assert check_variant_gates_for_account(
            session, asset, variant, account, publish_action="draft", now=now,
            vault_root=vault_root,
        ) == []


def test_publish_payload_gate_counts_paths_and_duplicates(tmp_path):
    init_db(str(tmp_path / "gate-payload.db"))
    now = _now_naive()
    with get_session() as session:
        session.add(DouyinAccount(id=21, platform="xhs", region="cn"))
        session.commit()
        paths = []
        for index in range(5):
            path = tmp_path / f"slide-{index}.png"
            path.write_bytes(f"public-image-{index}".encode())
            paths.append(str(path))

        violations = check_publish_payload_gates(
            session, account_id=21, platform="xhs", media_type="images",
            publish_action="publish", title="公开测试标题", body="公开测试正文",
            media_paths=paths[:4], now=now,
        )
        assert [violation.reason for violation in violations] == [REASON_IMAGE_SET_MIN_5_REQUIRED]

        assert check_publish_payload_gates(
            session, account_id=21, platform="xhs", media_type="images",
            publish_action="publish", title="公开测试标题", body="公开测试正文",
            media_paths=paths, now=now,
        ) == []


# ── Task B: _cold_active timezone ───────────────────────────────────────────

def test_cold_active_mixed_aware_and_naive_utc_matches_same_instant():
    controller = RiskController(Config())
    now_naive = datetime(2026, 12, 10, 12, 0, 0)
    now_aware = now_naive.replace(tzinfo=timezone.utc)
    until_naive = datetime(2026, 12, 11, 12, 0, 0)
    until_aware = until_naive.replace(tzinfo=timezone.utc)

    until_values = [
        until_naive,
        until_aware,
        "2026-12-11T12:00:00Z",
        "2026-12-11T12:00:00+00:00",
        "2026-12-11T12:00:00.123456+00:00",
        "2026-12-11 12:00:00.123456",
        "2026-12-11 12:00:00",
    ]
    for until in until_values:
        account = DouyinAccount(platform="twitter", cold_start_until=until)
        assert controller._cold_active(account, now_naive) is True
        assert controller._cold_active(account, now_aware) is True
        assert controller._cold_active(account, now_naive + timedelta(days=2)) is False

    # Exactly at the boundary the cold-start window has expired.
    boundary = DouyinAccount(platform="twitter", cold_start_until=now_aware)
    assert controller._cold_active(boundary, now_naive) is False
    assert controller._cold_active(
        DouyinAccount(platform="twitter", cold_start_until=None), now_naive
    ) is False
    assert controller._cold_active(
        DouyinAccount(platform="twitter", cold_start_until="not-a-date"), now_naive
    ) is False


def test_parse_utc_naive_normalises_all_formats():
    expected = datetime(2026, 12, 11, 12, 0, 0)
    for raw in (
        "2026-12-11T12:00:00Z",
        "2026-12-11T12:00:00+00:00",
        "2026-12-11 12:00:00.000000",
        datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc),
    ):
        assert parse_utc_naive(raw) == expected


# ── API entry points ────────────────────────────────────────────────────────

@pytest.fixture
def api_db(tmp_path, monkeypatch):
    init_db(str(tmp_path / "gate-api.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setattr(app_runtime, "login_tasks", {})
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    monkeypatch.setenv("WANGPO_VAULT_ROOT", str(tmp_path / "vault"))
    return tmp_path


def test_dispatch_preflight_and_batch_reject_image_set_gate(api_db, client):
    hashes = [chr(ord("a") + index) * 64 for index in range(4)]
    with get_session() as session:
        account, asset, variant, _ = _seed_xhs_asset(
            session, media_hashes=hashes, vault_root=tmp_path_for_vault(),
        )
        account_id, asset_id, variant_id = account.id, asset.id, variant.id

    target = {
        "variant_id": variant_id, "account_id": account_id,
        "scheduled_at": _iso(_now_naive() + timedelta(days=1)),
        "publish_action": "publish",
    }
    response = client.post("/api/l3/dispatch/preflight", json={
        "asset_id": asset_id, "targets": [target],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["results"][0]["content_gate_ok"] is False
    assert REASON_IMAGE_SET_MIN_5_REQUIRED in [
        error["code"] for error in body["results"][0]["errors"]
    ]

    response = client.post("/api/l3/dispatch/batch", json={
        "asset_id": asset_id, "targets": [target],
    })
    assert response.status_code == 200, response.text
    rejected = response.json()["rejected"]
    assert rejected[0]["reason"] == REASON_IMAGE_SET_MIN_5_REQUIRED
    assert response.json()["created_jobs"] == []


def test_dispatch_batch_allows_five_images(api_db, client):
    hashes = [chr(ord("a") + index) * 64 for index in range(5)]
    with get_session() as session:
        account, asset, variant, _ = _seed_xhs_asset(
            session, media_hashes=hashes, vault_root=tmp_path_for_vault(),
        )
        account_id, asset_id, variant_id = account.id, asset.id, variant.id

    response = client.post("/api/l3/dispatch/batch", json={
        "asset_id": asset_id, "targets": [{
            "variant_id": variant_id, "account_id": account_id,
            "scheduled_at": _iso(_now_naive() + timedelta(days=1)),
            "publish_action": "publish",
        }],
    })
    assert response.status_code == 200, response.text
    assert response.json()["rejected"] == []
    assert len(response.json()["created_jobs"]) == 1


def test_publish_api_rejects_four_images_smoke_and_duplicate(api_db, client):
    def make_images(count: int, prefix: str):
        paths = []
        for index in range(count):
            path = api_db / f"{prefix}-{index}.png"
            path.write_bytes(f"{prefix}-{index}".encode())
            paths.append(str(path))
        return paths

    with get_session() as session:
        session.add(DouyinAccount(
            id=21, platform="xhs", region="cn",
            creator_storage_state='{"cookies":[]}',
        ))
        session.commit()

    four = make_images(4, "four")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": four,
        "title": "公开测试标题", "desc": "公开测试正文",
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == REASON_IMAGE_SET_MIN_5_REQUIRED

    five = make_images(5, "five")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": five,
        "title": "公开测试标题", "desc": "公开测试正文",
    })
    assert response.status_code == 200, response.text

    # Re-queuing the same media on the same account is a hard duplicate.
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": five,
        "title": "公开测试标题", "desc": "公开测试正文",
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == REASON_DUPLICATE_MEDIA_SHA256

    # Smoke-test copy cannot be published, but a local draft may still be saved.
    smoke = make_images(5, "smoke")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": smoke,
        "title": "全平台实发压测", "desc": "冒烟测试正文",
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == REASON_SMOKE_TEST_PUBLISH_FORBIDDEN

    flagged = make_images(5, "flagged")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": flagged,
        "title": "公开测试标题", "desc": "公开测试正文", "is_smoke_test": True,
    })
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == REASON_SMOKE_TEST_PUBLISH_FORBIDDEN

    smoke_draft = make_images(5, "smoke-draft")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": smoke_draft,
        "title": "全平台实发压测", "desc": "冒烟测试正文",
        "publish_action": "draft",
    })
    assert response.status_code == 200, response.text

    local_draft = make_images(4, "local-draft")
    response = client.post("/api/publish", json={
        "account_id": 21, "media_type": "images", "media_paths": local_draft,
        "title": "公开测试标题", "desc": "公开测试正文", "save_as_draft": True,
    })
    assert response.status_code == 200, response.text
