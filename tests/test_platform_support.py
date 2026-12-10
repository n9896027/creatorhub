from pathlib import Path

from desktop import platform_support


def test_wangpo_home_has_priority(monkeypatch, tmp_path):
    preferred = tmp_path / "preferred"
    legacy = tmp_path / "legacy"
    monkeypatch.setenv("WANGPOHUB_HOME", str(preferred))
    monkeypatch.setenv("CREATORHUB_DESKTOP_HOME", str(legacy))
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "shared")

    assert platform_support.default_home() == preferred


def test_legacy_home_is_used_when_wangpo_home_is_missing(monkeypatch, tmp_path):
    legacy = tmp_path / "legacy"
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.setenv("CREATORHUB_DESKTOP_HOME", str(legacy))
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "shared")

    assert platform_support.default_home() == legacy


def test_existing_shared_database_selects_shared_home(monkeypatch, tmp_path):
    shared = tmp_path / "shared"
    (shared / "data").mkdir(parents=True)
    (shared / "data" / "creatorhub.db").touch()
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.delenv("CREATORHUB_DESKTOP_HOME", raising=False)
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", shared)

    assert platform_support.default_home() == shared


def test_missing_shared_database_falls_back_to_wangpo_home(monkeypatch, tmp_path):
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.delenv("CREATORHUB_DESKTOP_HOME", raising=False)
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "missing")
    monkeypatch.setattr(platform_support.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(platform_support.sys, "platform", "darwin")

    assert platform_support.default_home() == tmp_path / "Library" / "Application Support" / "WangpoHub" / "user-data"


def test_bind_local_port_reuses_addr_and_falls_back_when_occupied(monkeypatch):
    import socket
    from desktop import launcher

    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    sock = launcher.bind_local_port(0)
    try:
        if launcher.os.name != "nt":
            assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR) != 0
    finally:
        sock.close()

    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    occupied_port = holder.getsockname()[1]
    fallback = None
    try:
        fallback = launcher.bind_local_port(occupied_port)
        assigned_port = fallback.getsockname()[1]
        assert assigned_port != 0 and assigned_port != occupied_port
    finally:
        if fallback is not None:
            fallback.close()
        holder.close()
