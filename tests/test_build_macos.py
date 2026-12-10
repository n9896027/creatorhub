import plistlib

from desktop.build_macos import (
    apply_bundle_metadata,
    prepare_output_directory,
    versioned_icon_filename,
)


def test_macos_build_marks_dist_to_skip_spotlight(tmp_path):
    output = tmp_path / "dist" / "macos-arm64"
    bundle = output / "WangpoHub.app"
    bundle.mkdir(parents=True)
    marker = tmp_path / "dist" / ".metadata_never_index"
    marker.write_text("stale", encoding="utf-8")

    prepare_output_directory(output)

    assert marker.is_file()
    assert marker.read_bytes() == b""
    assert not (bundle / ".metadata_never_index").exists()


def test_macos_bundle_metadata_uses_versioned_icns_and_keeps_legacy_copy(tmp_path):
    bundle = tmp_path / "WangpoHub.app"
    contents = bundle / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)
    plist_path = contents / "Info.plist"
    with plist_path.open("wb") as stream:
        plistlib.dump({"CFBundleIdentifier": "io.github.wangpohub.desktop"}, stream)

    icon_name = versioned_icon_filename("0.15.1")
    assert icon_name == "WangpoHub-0.15.1.icns"
    staged_icon = tmp_path / icon_name
    icon_payload = b"icns\x00\x00\x00\x10FAKEICONDATA"
    staged_icon.write_bytes(icon_payload)

    info = apply_bundle_metadata(bundle, "0.15.1", icon_source=staged_icon)

    assert info["CFBundleIconFile"] == "WangpoHub-0.15.1.icns"
    assert info["CFBundleShortVersionString"] == "0.15.1"
    assert info["CFBundleVersion"] == "0.15.1"
    with plist_path.open("rb") as stream:
        persisted = plistlib.load(stream)
    assert persisted["CFBundleIconFile"] == "WangpoHub-0.15.1.icns"
    assert persisted["CFBundleName"] == "WangpoHub"
    assert persisted["NSHighResolutionCapable"] is True
    assert (resources / "WangpoHub-0.15.1.icns").read_bytes() == icon_payload
    assert (resources / "WangpoHub.icns").read_bytes() == icon_payload
