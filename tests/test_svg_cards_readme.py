"""Tests for profile_gen.svg, profile_gen.cards, and profile_gen.readme."""

from __future__ import annotations

import base64
import io
import urllib.error
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import (
    assert_svg_valid_and_glyphs_covered,
    extract_embedded_cmaps,
    sample_config,
    sample_data,
    sample_repo,
)
from PIL import Image
from profile_gen import cards, readme, svg
from profile_gen.theme import DARK, LIGHT, THEMES, Theme

# ── svg.py ────────────────────────────────────────────────────────────────


def test_esc_strips_xml_control_chars_and_escapes_entities() -> None:
    raw = "A\x00B\x08C\x0bD\x0cE\x1fF\ufffeG\uffff <tag> & \"q\" 's'\t\n"
    escaped = svg.esc(raw)
    assert escaped == "ABCDEFG &lt;tag&gt; &amp; &quot;q&quot; &#x27;s&#x27;\t\n"
    # Must parse cleanly inside XML
    root = ET.fromstring(f"<t>{escaped}</t>")
    assert root.text == "ABCDEFG <tag> & \"q\" 's'\t\n"


def test_safe_repo_name_accepts_valid_and_rejects_traversal() -> None:
    assert svg.safe_repo_name("watermarks_removerFk") == "watermarks_removerFk"
    assert svg.safe_repo_name("my.repo-1") == "my.repo-1"
    for bad in ("", ".", "..", "../secret", "dir/repo", "repo name", "a\\b"):
        with pytest.raises(ValueError):
            svg.safe_repo_name(bad)


def test_font_face_valid_woff2_includes_digits_and_is_cached() -> None:
    rule1 = svg.font_face("JBMB", "JetBrainsMono-Bold.ttf", "ABC")
    rule2 = svg.font_face("JBMB", "JetBrainsMono-Bold.ttf", "CBA")
    assert rule1 == rule2

    cmaps = extract_embedded_cmaps(rule1)
    assert "JBMB" in cmaps
    for ch in "ABC 0123456789":
        assert ord(ch) in cmaps["JBMB"]


def test_collect_font_chars_handles_nested_tspan_and_tail_text() -> None:
    body = (
        '<text x="0" y="10" class="t">Hello '
        '<tspan class="b">BOLD</tspan> tail '
        "<tspan>INHERIT</tspan> end</text>"
    )
    used = svg.collect_font_chars(body)
    assert set(used) == {"t", "b"}
    assert set("Hello  tail INHERIT end") <= set(used["t"])
    assert set(used["b"]) == set("BOLD")


def test_wrap_svg_emits_accessible_metadata_and_handles_empty_desc() -> None:
    body = '<text x="10" y="20" class="t">Hi <tspan class="b">there</tspan>!</text>'
    with_desc = svg.wrap_svg(200, 40, "My <Title>", "My & Desc", body)
    root = assert_svg_valid_and_glyphs_covered(with_desc, require_desc=True)
    assert root.attrib["aria-labelledby"] == "svg-title svg-desc"

    no_desc = svg.wrap_svg(200, 40, "Only Title", "", body)
    root2 = assert_svg_valid_and_glyphs_covered(no_desc, require_desc=False)
    assert root2.attrib["aria-labelledby"] == "svg-title"
    assert "<desc" not in no_desc


def _decode_data_uri_image(uri: str) -> tuple[bytes, Image.Image]:
    prefix = "data:image/jpeg;base64,"
    assert uri.startswith(prefix)
    raw = base64.b64decode(uri[len(prefix) :])
    return raw, Image.open(io.BytesIO(raw))


def test_portrait_crops_resizes_and_passes_through_square_jpeg(tmp_path: Path) -> None:
    # 1) Non-square oversized image is center-cropped and resized to target_px (size * 2)
    wide = Image.new("RGB", (900, 600), color=(40, 120, 200))
    buf = io.BytesIO()
    wide.save(buf, "PNG")
    wide_bytes = buf.getvalue()

    uri = svg.portrait(
        "https://avatars.githubusercontent.com/u/1?v=4",
        size=100,
        theme=LIGHT,
        assets_dir=tmp_path,
        fetcher=lambda _url: wide_bytes,
    )
    _, decoded = _decode_data_uri_image(uri)
    assert decoded.size == (200, 200)

    # 2) Square RGB JPEG within target_px passes through byte-for-byte
    square = Image.new("RGB", (120, 120), color=(15, 25, 35))
    sq_buf = io.BytesIO()
    square.save(sq_buf, "JPEG", quality=85)
    sq_bytes = sq_buf.getvalue()

    assets2 = tmp_path / "sq"
    uri_sq = svg.portrait(
        "https://avatars.githubusercontent.com/u/2?v=4",
        size=100,
        theme=DARK,
        assets_dir=assets2,
        fetcher=lambda _url: sq_bytes,
    )
    raw_out, _ = _decode_data_uri_image(uri_sq)
    assert raw_out == sq_bytes


def test_portrait_exif_transpose_and_alpha_composite_over_theme_paper(tmp_path: Path) -> None:
    # 1) EXIF orientation=6 (90° CW): top-left red band in raw (40x20) rotates to right side
    im = Image.new("RGB", (40, 20), color=(0, 0, 255))
    for x in range(20):
        for y in range(20):
            im.putpixel((x, y), (255, 0, 0))
    exif = im.getexif()
    exif[274] = 6
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes())
    exif_bytes = buf.getvalue()

    uri_exif = svg.portrait(
        "https://avatars.githubusercontent.com/u/3?v=4",
        size=20,
        theme=LIGHT,
        assets_dir=tmp_path / "exif",
        fetcher=lambda _url: exif_bytes,
    )
    _, out_exif = _decode_data_uri_image(uri_exif)
    assert out_exif.size == (20, 20)
    # After 90° CW rotation, the 20x40 image's center crop (y=10..30) splits top red / bottom blue
    top_px = out_exif.getpixel((10, 2))
    bot_px = out_exif.getpixel((10, 18))
    assert isinstance(top_px, tuple) and isinstance(bot_px, tuple)
    assert top_px[0] > 200 and bot_px[2] > 200

    # 2) Transparent RGBA PNG composites over theme.paper (not black!)
    rgba = Image.new("RGBA", (32, 32), color=(0, 0, 0, 0))
    rgba_buf = io.BytesIO()
    rgba.save(rgba_buf, "PNG")
    rgba_bytes = rgba_buf.getvalue()

    for theme, expected_rgb in ((LIGHT, (183, 216, 205)), (DARK, (21, 32, 29))):
        uri_alpha = svg.portrait(
            "https://avatars.githubusercontent.com/u/4?v=4",
            size=16,
            theme=theme,
            assets_dir=tmp_path / f"alpha-{theme.name}",
            fetcher=lambda _url: rgba_bytes,
        )
        _, out_alpha = _decode_data_uri_image(uri_alpha)
        px = out_alpha.getpixel((16, 16))
        assert isinstance(px, tuple)
        assert all(abs(a - b) <= 6 for a, b in zip(px, expected_rgb, strict=True))


def test_portrait_override_corrupt_fallback_and_missing_cache(tmp_path: Path) -> None:
    # Override takes precedence and never invokes fetcher
    override_dir = tmp_path / "override"
    override_dir.mkdir()
    ov_img = Image.new("RGB", (40, 40), color=(80, 90, 100))
    ov_img.save(override_dir / "portrait.png", "PNG")

    called = False

    def fail_if_called(_url: str) -> bytes:
        nonlocal called
        called = True
        raise AssertionError("fetcher should not be called when portrait override exists")

    uri_ov = svg.portrait(
        "https://avatars.githubusercontent.com/u/1?v=4",
        size=40,
        theme=LIGHT,
        assets_dir=override_dir,
        fetcher=fail_if_called,
    )
    assert not called
    _, decoded_ov = _decode_data_uri_image(uri_ov)
    assert decoded_ov.size == (40, 40)

    # Corrupt download falls back to existing cached avatar.jpg without overwriting it
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cached_img = Image.new("RGB", (64, 64), color=(10, 20, 30))
    c_buf = io.BytesIO()
    cached_img.save(c_buf, "JPEG")
    original_bytes = c_buf.getvalue()
    (cache_dir / "avatar.jpg").write_bytes(original_bytes)

    uri_corrupt = svg.portrait(
        "https://avatars.githubusercontent.com/u/1?v=4",
        size=64,
        theme=LIGHT,
        assets_dir=cache_dir,
        fetcher=lambda _url: b"not-an-image",
    )
    raw_corrupt, _ = _decode_data_uri_image(uri_corrupt)
    assert raw_corrupt == original_bytes
    assert (cache_dir / "avatar.jpg").read_bytes() == original_bytes

    # Network error + no cache raises RuntimeError
    def fail_net(_url: str) -> bytes:
        raise urllib.error.URLError("offline")

    with pytest.raises(RuntimeError, match="avatar unavailable"):
        svg.portrait(
            "https://avatars.githubusercontent.com/u/1?v=4",
            size=64,
            theme=LIGHT,
            assets_dir=tmp_path / "empty",
            fetcher=fail_net,
        )


def test_star_icon_renders_valid_polygon() -> None:
    markup = svg.star_icon(10.0, 20.0, 10.5, "#121A18")
    el = ET.fromstring(markup)
    assert el.tag == "polygon"
    assert el.attrib["fill"] == "#121A18"
    assert len(el.attrib["points"].split()) == 10


# ── cards.py ──────────────────────────────────────────────────────────────


def test_ago_calendar_days_edge_cases_and_360_day_fix() -> None:
    now = datetime(2026, 11, 23, 0, 5, tzinfo=UTC)
    assert cards.ago("2026-11-23T23:55:00Z", now=now) == "TODAY"
    assert cards.ago("2026-11-24T12:00:00Z", now=now) == "TODAY"
    # Calendar-day boundary: 10 minutes earlier across midnight UTC is 1D AGO
    assert cards.ago("2026-11-22T23:55:00Z", now=now) == "1D AGO"
    assert cards.ago("2026-11-10T12:00:00Z", now=now) == "13D AGO"
    assert cards.ago("2026-09-01T12:00:00Z", now=now) == "2MO AGO"
    # 360-364 days displays 1Y AGO instead of 12MO AGO
    assert cards.ago("2025-11-28T12:00:00Z", now=now) == "1Y AGO"
    assert cards.ago("2024-10-01T12:00:00Z", now=now) == "2Y AGO"
    # Empty, invalid, and naive ISO strings handled safely
    assert cards.ago("", now=now) == "—"
    assert cards.ago("not-a-date", now=now) == "—"
    assert cards.ago("2026-11-20T12:00:00", now=now) == "3D AGO"


def test_format_push_date_is_deterministic_utc() -> None:
    assert cards.format_push_date("2026-11-23T23:30:00-05:00") == "2026-11-24"
    assert cards.format_push_date("2026-11-23T10:00:00Z") == "2026-11-23"
    assert cards.format_push_date("") == "—"
    assert cards.format_push_date("invalid") == "—"


def test_activity_rows_aligns_right_and_handles_zero_and_empty() -> None:
    assert cards.activity_rows((), 52, 5) == [" " * 52] * 5
    assert cards.activity_rows([0, 0, 0], 10, 4) == [" " * 10] * 4

    short = cards.activity_rows([1, 10], 5, 3)
    assert len(short) == 3
    assert all(len(row) == 5 for row in short)
    assert [row[:3] for row in short] == ["   ", "   ", "   "]
    assert short[2][3] == "."
    assert [row[4] for row in short] == ["#", "#", "#"]


@pytest.mark.parametrize("theme", THEMES, ids=lambda t: t.name)
def test_all_renderers_valid_accessible_and_deterministic_across_themes(theme: Theme) -> None:
    cfg = sample_config()
    data = sample_data()
    t1 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 10, 18, 30, tzinfo=UTC)

    # Card: valid, accessible, deterministic across clock ticks
    card1 = cards.render_card(data, cfg, theme, now=t1, portrait_uri="data:image/jpeg;base64,AAAA")
    card2 = cards.render_card(data, cfg, theme, now=t2, portrait_uri="data:image/jpeg;base64,AAAA")
    assert card1 == card2
    card_root = assert_svg_valid_and_glyphs_covered(card1)
    assert "LATEST PUSH 2026-11-23" in card1

    # Corner registration path MUST appear after <image> so portrait cannot clip corners
    children = list(card_root)
    img_idx = next(i for i, el in enumerate(children) if el.tag.rsplit("}", 1)[-1] == "image")
    last_path_idx = max(i for i, el in enumerate(children) if el.tag.rsplit("}", 1)[-1] == "path")
    assert last_path_idx > img_idx

    # Stack: valid & deterministic
    stack1 = cards.render_stack(data, cfg, theme)
    stack2 = cards.render_stack(data, cfg, theme)
    assert stack1 == stack2
    assert_svg_valid_and_glyphs_covered(stack1)

    # Notes: valid & deterministic
    notes1 = cards.render_notes(cfg, theme)
    notes2 = cards.render_notes(cfg, theme)
    assert notes1 == notes2
    assert_svg_valid_and_glyphs_covered(notes1)

    # Tile: valid, deterministic across clock ticks, vector star (no ★ glyph)
    tile1 = cards.render_tile(data.repos[0], theme, now=t1)
    tile2 = cards.render_tile(data.repos[0], theme, now=t2)
    assert tile1 == tile2
    assert "★" not in tile1
    tile_root = assert_svg_valid_and_glyphs_covered(tile1)
    assert any(el.tag.rsplit("}", 1)[-1] == "polygon" for el in tile_root)


def test_render_card_edge_cases_escaping_compact_stats_and_zero_repos() -> None:
    cfg = sample_config(bio="MMMMMmmmmmmmmmm.................................")
    data = sample_data(
        name='A<B>&"C"\x00',
        bio="",
        weeks=(),
        contributions=123_456,
        stars=2_500_000,
        followers=12_345,
        langs=(),
        repos=(),
    )
    svg_out = cards.render_card(data, cfg, LIGHT, portrait_uri="AAAA")
    root = assert_svg_valid_and_glyphs_covered(svg_out)
    texts = ["".join(el.itertext()) for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "text"]

    assert 'A<B>&"C"' in texts
    assert "123.5k" in texts
    assert "2.5M" in texts
    assert "12.3k" in texts
    # Empty repos -> READING fallback row and LATEST PUSH —
    assert "READING" in texts
    assert any("LATEST PUSH —" in t for t in texts)
    # Trailing dots stripped before ellipsis
    signal_val = next(t for t in texts if t.startswith("MMMMM"))
    assert not signal_val.endswith(".…")


def test_render_stack_edge_cases_dedup_empty_and_scope_label() -> None:
    cfg = sample_config()
    data = sample_data(
        langs=(("Python", 3, 10_000), ("CMake", 2, 5_000)),
        tools=(("CMake", 2), ("Ruff", 2), ("uv", 1)),
    )
    svg_out = cards.render_stack(data, cfg, LIGHT)
    assert_svg_valid_and_glyphs_covered(svg_out)
    cmaps = extract_embedded_cmaps(svg_out)
    assert "JBM" not in cmaps
    assert set(cmaps) == {"JBMB", "JBMX"}
    assert "Ruff · 2" in svg_out
    assert "CMake · 2" not in svg_out  # deduplicated against Languages
    assert "DETECTED FROM 1 ORIGINAL REPO" in svg_out

    # Empty langs, empty tools, zero original repos
    empty = sample_data(langs=(), tools=(), repos=())
    empty_svg = cards.render_stack(empty, cfg, DARK)
    assert_svg_valid_and_glyphs_covered(empty_svg)
    assert "No languages detected yet." in empty_svg
    assert "TOOLS" not in empty_svg
    assert "DETECTED FROM 0 PUBLIC REPOS" in empty_svg


def test_render_notes_wrapping_empty_items_and_escaping() -> None:
    cfg = sample_config(
        now=(("READING & <CODE>", "Alpha · Beta · Gamma · Delta · Epsilon · Zeta · Eta"),),
        offline=(("VIDEO GAMES", ""),),
        tagline='Keep <building> & "learning"\x1f every day.',
    )
    svg_out = cards.render_notes(cfg, DARK)
    root = assert_svg_valid_and_glyphs_covered(svg_out)
    texts = ["".join(el.itertext()) for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "text"]
    assert "READING & <CODE>" in texts
    assert any('Keep <building> & "learning" every day.' in t for t in texts)
    # No wrapped line begins with an orphan middle dot
    assert not any(t.lstrip().startswith("·") for t in texts)


def test_render_tile_edge_cases_escaping_fork_archived_and_empty_fields() -> None:
    # 1) Escaping, control char stripping, archived flag, long parent/name/langs, >2-line wrap
    repo = sample_repo(
        name="super-long-repository-name-that-keeps-going-and-going",
        description=(
            "Checks XML <escaping> & 'quotes'\x00 plus a very long sentence "
            "that definitely wraps past two lines and requires clean truncation at word end."
        ),
        fork=True,
        parent="very-long-organization-name/very-long-upstream-repository-name",
        archived=True,
        stars=1500,
        langs=("TypeScript", "JavaScript", "C++"),
    )
    svg_out = cards.render_tile(repo, LIGHT)
    assert "★" not in svg_out
    root = assert_svg_valid_and_glyphs_covered(svg_out)
    texts = ["".join(el.itertext()) for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "text"]
    assert "ARCHIVED" in texts
    assert any("Checks XML <escaping> & 'quotes'" in t for t in texts)
    assert any(t.endswith("…") for t in texts)
    assert any(el.tag.rsplit("}", 1)[-1] == "polygon" for el in root)

    # 2) 0-star fork without parent, empty description, empty langs, empty pushed_at
    bare_fork = sample_repo(
        name="BareFork",
        description="",
        fork=True,
        parent=None,
        stars=0,
        pushed_at="",
        langs=(),
    )
    bare_svg = cards.render_tile(bare_fork, DARK)
    bare_root = assert_svg_valid_and_glyphs_covered(bare_svg)
    bare_texts = [
        "".join(el.itertext()) for el in bare_root.iter() if el.tag.rsplit("}", 1)[-1] == "text"
    ]
    assert "FORK" in bare_texts
    assert "No description provided." in bare_texts
    assert "—" in bare_texts
    # 0-star fork omits vector star polygon
    assert not any(el.tag.rsplit("}", 1)[-1] == "polygon" for el in bare_root)


# ── readme.py ─────────────────────────────────────────────────────────────


def test_readme_dual_theme_picture_layout_originals_vs_forks_and_alt_text() -> None:
    cfg = sample_config()
    data = sample_data(
        repos=(
            sample_repo("Alpha", stars=1, description="First <app> & tool"),
            sample_repo(
                "BetaFork",
                fork=True,
                parent="org/up",
                stars=0,
                description="Fork desc",
                langs=("Rust",),
            ),
            sample_repo("GammaFork", fork=True, parent="org/up2", stars=3),
        )
    )
    out = readme.render_readme(data, cfg)

    # Dual-theme <picture> elements for cards and tiles; no <table>; no self-link around card.svg
    assert "<table" not in out
    assert '<a href="https://github.com/ZnOw01">\n  <img' not in out
    assert 'srcset="assets/card-dark.svg"' in out
    assert 'srcset="assets/stack-dark.svg"' in out
    assert 'srcset="assets/notes-dark.svg"' in out
    assert 'srcset="assets/projects/Alpha-dark.svg"' in out
    assert 'srcset="assets/projects/BetaFork-dark.svg"' in out
    assert 'width="49%"' in out

    # Originals vs Forks separation
    assert "### Projects" in out
    assert "1 original project · newest push first" in out
    assert "<details>" in out
    assert "Forks &amp; Experiments (2)" in out

    # Rich accessible alt text (live counts, languages + tools, per-repo metadata)
    assert "3 repos, 11 stars, 365 yearly contributions, 7 followers" in out
    assert "Languages: Python, C++, Kotlin; Tools: GitHub Actions, CMake, Ruff, uv." in out
    assert (
        "Alpha (original): First &lt;app&gt; &amp; tool (Python, TypeScript, CSS · 1 star)" in out
    )
    assert "BetaFork (fork of org/up): Fork desc (Rust)" in out


def test_readme_zero_repos_and_forks_only_edge_cases() -> None:
    cfg = sample_config()

    # Zero repos and zero langs/tools
    empty = sample_data(langs=(), tools=(), repos=())
    out_empty = readme.render_readme(empty, cfg)
    assert "No public repositories yet." in out_empty
    assert 'alt="Languages and tools detected from public repositories."' in out_empty
    assert "<details>" not in out_empty

    # Forks only -> ### Repositories (no <details>)
    forks_only = sample_data(
        repos=(sample_repo("OnlyFork", fork=True, parent="a/b", stars=0),),
    )
    out_forks = readme.render_readme(forks_only, cfg)
    assert "### Repositories" in out_forks
    assert "1 public fork · newest push first" in out_forks
    assert "<details>" not in out_forks
