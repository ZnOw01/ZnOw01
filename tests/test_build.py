"""End-to-end tests for scripts/build.py CLI and atomic asset generation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import build
import pytest
from conftest import assert_svg_valid_and_glyphs_covered, sample_config, sample_data, sample_repo
from PIL import Image
from profile_gen.config import DEFAULT_CONFIG_PATH, ProfileData


def _seed_assets_dir(assets_dir: Path) -> None:
    assets_dir.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 64), color=(30, 80, 70))
    img.save(assets_dir / "avatar.jpg", "JPEG")


def test_build_cli_e2e_from_json_dump_json_stale_cleanup_and_zero_clock_churn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assets_cache = tmp_path / "cache_assets"
    _seed_assets_dir(assets_cache)
    monkeypatch.setattr(build, "ASSETS", assets_cache)

    data = sample_data()
    in_json = tmp_path / "input.json"
    in_json.write_text(json.dumps(data.to_dict()), encoding="utf-8")
    dump_json = tmp_path / "dumped.json"
    out_dir = tmp_path / "out"

    # Pre-seed stale project SVGs that must be removed after build
    stale_dir = out_dir / "assets" / "projects"
    stale_dir.mkdir(parents=True)
    stale_light = stale_dir / "DeletedRepo.svg"
    stale_dark = stale_dir / "DeletedRepo-dark.svg"
    stale_light.write_text("<svg/>", encoding="utf-8")
    stale_dark.write_text("<svg/>", encoding="utf-8")

    build.main(
        [
            "--config",
            str(DEFAULT_CONFIG_PATH),
            "--from-json",
            str(in_json),
            "--dump-json",
            str(dump_json),
            "--out-dir",
            str(out_dir),
            "--now",
            "2026-11-23T12:00:00Z",
        ]
    )

    # Dumped snapshot round-trips cleanly
    assert ProfileData.from_dict(json.loads(dump_json.read_text(encoding="utf-8"))) == data

    # Stale project tiles were deleted
    assert not stale_light.exists()
    assert not stale_dark.exists()

    expected_files = [
        out_dir / "README.md",
        out_dir / "assets" / "card.svg",
        out_dir / "assets" / "card-dark.svg",
        out_dir / "assets" / "stack.svg",
        out_dir / "assets" / "stack-dark.svg",
        out_dir / "assets" / "notes.svg",
        out_dir / "assets" / "notes-dark.svg",
        out_dir / "assets" / "projects" / "Ryliox.svg",
        out_dir / "assets" / "projects" / "Ryliox-dark.svg",
        out_dir / "assets" / "projects" / "SnowBooks.svg",
        out_dir / "assets" / "projects" / "SnowBooks-dark.svg",
    ]
    for path in expected_files:
        assert path.exists(), f"missing expected output {path}"
        if path.suffix == ".svg":
            assert_svg_valid_and_glyphs_covered(path.read_text(encoding="utf-8"))

    first_snapshot = {p: p.read_text(encoding="utf-8") for p in expected_files}

    # Re-run 10 days later: every single output file must be byte-for-byte identical
    build.main(
        [
            "--config",
            str(DEFAULT_CONFIG_PATH),
            "--from-json",
            str(in_json),
            "--out-dir",
            str(out_dir),
            "--now",
            "2026-12-03T23:59:59Z",
        ]
    )
    second_snapshot = {p: p.read_text(encoding="utf-8") for p in expected_files}
    assert second_snapshot == first_snapshot


def test_build_outputs_rejects_unsafe_repo_name_before_writing(tmp_path: Path) -> None:
    assets_cache = tmp_path / "cache_assets"
    _seed_assets_dir(assets_cache)
    bad_data = sample_data(repos=(sample_repo("../escape"),))
    with pytest.raises(ValueError, match="unsafe repository name"):
        build.build_outputs(
            bad_data,
            sample_config(),
            assets_dir=assets_cache,
            offline=True,
        )


def test_parse_now_and_write_atomic(tmp_path: Path) -> None:
    aware = build._parse_now("2026-12-01T10:30:00Z")
    assert aware == datetime(2026, 12, 1, 10, 30, tzinfo=UTC)

    naive = build._parse_now("2026-12-01T10:30:00")
    assert naive == datetime(2026, 12, 1, 10, 30, tzinfo=UTC)

    default_now = build._parse_now(None)
    assert default_now.tzinfo is not None

    target = tmp_path / "nested" / "file.txt"
    build._write_atomic(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"
    mtime_before = target.stat().st_mtime_ns
    # Identical content is a no-op (does not rewrite file)
    build._write_atomic(target, "hello\n")
    assert target.stat().st_mtime_ns == mtime_before
    # No stray .tmp files left behind
    assert list(target.parent.glob("*.tmp")) == []
