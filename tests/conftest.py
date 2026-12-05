"""Shared fixtures, sample factories, and SVG/WOFF2 validators for tests."""

from __future__ import annotations

import base64
import functools
import io
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = str(ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from profile_gen.config import FONTS, ProfileConfig, ProfileData, Repo  # noqa: E402
from profile_gen.svg import FONT_SPECS  # noqa: E402

_FONT_FACE_RE = re.compile(
    r"@font-face\{font-family:'([^']+)';"
    r"src:url\(data:font/woff2;base64,([^)]+)\) format\('woff2'\);\}"
)


def sample_config(
    *,
    user: str = "ZnOw01",
    alias: str = "Pumpkin",
    role: str = "CS STUDENT",
    mode: str = "BUILD · BREAK · LEARN",
    bio: str = "MMMMMmmmmm...",
    reading: str = "CODE · LANGUAGES · TOOLS · LINUX",
    tagline: str = "Always building things, breaking things and learning a bit more every day.",
    now: tuple[tuple[str, str], ...] = (
        ("BUILDING", "New projects"),
        ("READING ABOUT", "Programming · Programming languages · Tools · Linux"),
    ),
    offline: tuple[tuple[str, str], ...] = (
        ("VIDEO GAMES", ""),
        ("BOOKS", "Programming · Classic literature"),
        ("LEARNING", "English"),
    ),
    sync_note: str = "AUTO-SYNCED EVERY 6H",
) -> ProfileConfig:
    return ProfileConfig(
        user=user,
        alias=alias,
        role=role,
        bio=bio,
        reading=reading,
        tagline=tagline,
        now=now,
        offline=offline,
        sync_note=sync_note,
        mode=mode,
    )


def sample_repo(
    name: str = "Ryliox",
    *,
    url: str | None = None,
    description: str = "Your O'Reilly Learning library, yours to keep.",
    stars: int = 4,
    pushed_at: str = "2026-11-23T10:00:00Z",
    langs: tuple[str, ...] = ("Python", "TypeScript", "CSS"),
    fork: bool = False,
    parent: str | None = None,
    archived: bool = False,
) -> Repo:
    return Repo(
        name=name,
        url=url or f"https://github.com/ZnOw01/{name}",
        description=description,
        stars=stars,
        pushed_at=pushed_at,
        langs=langs,
        fork=fork,
        parent=parent,
        archived=archived,
    )


def sample_data(
    *,
    login: str = "ZnOw01",
    name: str = "Pumpkin",
    bio: str = "CS & compilers",
    avatar_url: str = "https://avatars.githubusercontent.com/u/1?v=4",
    followers: int = 7,
    stars: int = 11,
    contributions: int = 365,
    weeks: tuple[int, ...] = (0, 2, 10, 40, 77),
    langs: tuple[tuple[str, int, int], ...] = (
        ("Python", 5, 50_000),
        ("C++", 4, 40_000),
        ("Kotlin", 3, 20_000),
    ),
    tools: tuple[tuple[str, int], ...] = (
        ("GitHub Actions", 4),
        ("CMake", 2),
        ("Ruff", 2),
        ("uv", 1),
    ),
    repos: tuple[Repo, ...] | None = None,
) -> ProfileData:
    if repos is None:
        repos = (
            sample_repo(),
            sample_repo(
                "SnowBooks",
                description="Readest ebook reader fork.",
                fork=True,
                parent="readest/readest",
                stars=0,
                pushed_at="2026-11-20T08:00:00Z",
                langs=("TypeScript", "Rust", "Lua"),
            ),
        )
    return ProfileData(
        login=login,
        name=name,
        bio=bio,
        avatar_url=avatar_url,
        followers=followers,
        repo_count=len(repos),
        original_count=sum(1 for repo in repos if not repo.fork),
        stars=stars,
        contributions=contributions,
        weeks=weeks,
        langs=langs,
        tools=tools,
        repos=repos,
    )


def extract_embedded_cmaps(svg_text: str) -> dict[str, set[int]]:
    """Decode every embedded WOFF2 @font-face in an SVG and return its Unicode cmap."""
    cmaps: dict[str, set[int]] = {}
    for family, b64 in _FONT_FACE_RE.findall(svg_text):
        font = TTFont(io.BytesIO(base64.b64decode(b64)))
        cmap = font.getBestCmap()
        assert cmap is not None
        cmaps[family] = set(cmap.keys())
    return cmaps


@functools.cache
def source_cmap(filename: str) -> set[int]:
    cmap = TTFont(FONTS / filename).getBestCmap()
    assert cmap is not None
    return set(cmap.keys())


def assert_svg_valid_and_glyphs_covered(
    svg_text: str,
    *,
    require_desc: bool = True,
) -> ET.Element:
    """Validate XML well-formedness, accessibility metadata, and WOFF2 glyph coverage.

    Verifies both <text> and nested <tspan> elements (including .tail text).
    """
    assert svg_text.endswith("\n")
    root = ET.fromstring(svg_text)
    assert root.tag.rsplit("}", 1)[-1] == "svg"
    assert root.attrib.get("role") == "img"
    labelledby = (root.attrib.get("aria-labelledby") or "").split()
    assert "svg-title" in labelledby

    title_el = next((el for el in root if el.tag.rsplit("}", 1)[-1] == "title"), None)
    assert title_el is not None and (title_el.text or "").strip()
    if require_desc:
        assert "svg-desc" in labelledby
        desc_el = next((el for el in root if el.tag.rsplit("}", 1)[-1] == "desc"), None)
        assert desc_el is not None and (desc_el.text or "").strip()

    cmaps = extract_embedded_cmaps(svg_text)

    def check_text_chars(chars: str, font_cls: str) -> None:
        family, filename = FONT_SPECS[font_cls]
        assert family in cmaps, f"missing @font-face for {family}"
        src_cmap = source_cmap(filename)
        for ch in chars:
            if ord(ch) in src_cmap:
                assert ord(ch) in cmaps[family], (
                    f"glyph {ch!r} (U+{ord(ch):04X}) missing in {family} subset"
                )

    def walk(el: ET.Element, inherited_cls: str | None) -> None:
        tag = el.tag.rsplit("}", 1)[-1]
        is_text = tag in {"text", "tspan"}
        classes = (el.attrib.get("class") or "").split()
        own_cls = next((c for c in classes if c in FONT_SPECS), None)
        active_cls = (own_cls or inherited_cls) if is_text else inherited_cls

        if is_text:
            assert active_cls is not None, f"{tag} element missing font class: {el.attrib}"
            if el.text:
                check_text_chars(el.text, active_cls)

        for child in el:
            walk(child, active_cls)
            if is_text and active_cls and child.tail:
                check_text_chars(child.tail, active_cls)

    walk(root, None)
    return root
