"""Tests for profile_gen.config and profile_gen.theme."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import sample_data, sample_repo
from profile_gen.config import DEFAULT_CONFIG_PATH, ProfileData, Repo, load_config
from profile_gen.theme import DARK, LIGHT, THEMES, Theme, contrast_ratio


def test_load_config_reads_repo_profile_toml() -> None:
    cfg = load_config(DEFAULT_CONFIG_PATH)
    assert cfg.user == "ZnOw01"
    assert cfg.alias == "Pumpkin"
    assert cfg.role == "CS STUDENT"
    assert cfg.mode == "BUILD · BREAK · LEARN"
    assert cfg.sync_note == "AUTO-SYNCED EVERY 6H"
    assert cfg.tagline
    assert len(cfg.now) == 2
    assert cfg.now[0] == ("BUILDING", "New projects")
    assert cfg.now[1][0] == "READING ABOUT"
    assert "Linux" in cfg.now[1][1]
    assert len(cfg.offline) == 3
    assert cfg.offline[0] == ("VIDEO GAMES", "")


def test_load_config_supports_scalar_value_and_validates_errors(tmp_path: Path) -> None:
    valid = tmp_path / "profile.toml"
    valid.write_text(
        '[profile]\nuser = "alice"\nalias = "Ali"\nrole = "DEV"\n\n'
        '[[now]]\nlabel = "FOCUS"\nvalue = "Testing"\n',
        encoding="utf-8",
    )
    cfg = load_config(valid)
    assert cfg.user == "alice"
    assert cfg.now == (("FOCUS", "Testing"),)
    assert cfg.offline == ()
    assert cfg.sync_note == "AUTO-SYNCED EVERY 6H"

    missing_table = tmp_path / "missing.toml"
    missing_table.write_text('foo = "bar"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing \\[profile\\]"):
        load_config(missing_table)

    missing_user = tmp_path / "missing_user.toml"
    missing_user.write_text('[profile]\nalias = "A"\nrole = "R"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"profile\.user"):
        load_config(missing_user)

    bad_items = tmp_path / "bad_items.toml"
    bad_items.write_text(
        '[profile]\nuser = "a"\nalias = "b"\nrole = "c"\n\n'
        '[[now]]\nlabel = "X"\nitems = "not-a-list"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="items"):
        load_config(bad_items)

    missing_label = tmp_path / "missing_label.toml"
    missing_label.write_text(
        '[profile]\nuser = "a"\nalias = "b"\nrole = "c"\n\n[[offline]]\nitems = ["x"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="label"):
        load_config(missing_label)


def test_repo_and_profile_data_json_round_trip() -> None:
    repo = sample_repo(
        "MyRepo",
        fork=True,
        parent="org/upstream",
        archived=True,
        stars=42,
        langs=("Rust", "Python"),
    )
    encoded_repo = json.loads(json.dumps(repo.to_dict()))
    assert Repo.from_dict(encoded_repo) == repo

    data = sample_data(repos=(sample_repo("Alpha"), repo))
    encoded_data = json.loads(json.dumps(data.to_dict()))
    decoded = ProfileData.from_dict(encoded_data)
    assert decoded == data


def test_profile_data_from_dict_infers_counts_and_legacy_langs() -> None:
    raw = {
        "login": "tester",
        "langs": [["Python", 2]],
        "repos": [
            {"name": "Orig", "url": "https://github.com/tester/Orig", "fork": False},
            {"name": "Forked", "url": "https://github.com/tester/Forked", "fork": True},
        ],
    }
    data = ProfileData.from_dict(raw)
    assert data.name == "tester"
    assert data.repo_count == 2
    assert data.original_count == 1
    assert data.langs == (("Python", 2, 0),)
    assert data.repos[0].archived is False
    assert data.repos[0].parent is None


def test_contrast_ratio_basics_and_invalid_hex() -> None:
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#121A18", "#121A18") == pytest.approx(1.0, abs=0.001)
    with pytest.raises(ValueError):
        contrast_ratio("#FFF", "#000000")


@pytest.mark.parametrize("theme", THEMES, ids=lambda t: t.name)
def test_theme_text_pairs_meet_wcag_aa(theme: Theme) -> None:
    pairs = [
        ("ink on paper", theme.ink, theme.paper, 7.0),
        ("ink_soft on paper", theme.ink_soft, theme.paper, 4.5),
        ("accent_text on paper", theme.accent_text, theme.paper, 4.5),
        ("band_ink on band_bg", theme.band_ink, theme.band_bg, 7.0),
        ("band_soft on band_bg", theme.band_soft, theme.band_bg, 4.5),
        ("badge_ink on badge_bg", theme.badge_ink, theme.badge_bg, 7.0),
    ]
    for label, fg, bg, minimum in pairs:
        ratio = contrast_ratio(fg, bg)
        assert ratio >= minimum, (
            f"{theme.name} {label} ({fg} on {bg}) ratio {ratio:.2f}:1 < {minimum}:1"
        )


def test_theme_suffixes_and_names() -> None:
    assert LIGHT.name == "light"
    assert LIGHT.suffix == ""
    assert DARK.name == "dark"
    assert DARK.suffix == "-dark"
