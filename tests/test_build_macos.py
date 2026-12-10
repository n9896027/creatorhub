from desktop.build_macos import prepare_output_directory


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
