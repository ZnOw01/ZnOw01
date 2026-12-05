#!/usr/bin/env python3
"""Generate profile README cards (light + dark) and README.md from GitHub data.

Outputs (under --out-dir, default repo root):
  assets/card.svg, assets/card-dark.svg
  assets/stack.svg, assets/stack-dark.svg
  assets/notes.svg, assets/notes-dark.svg
  assets/projects/<repo>.svg, assets/projects/<repo>-dark.svg
  README.md

Needs GITHUB_TOKEN (or GH_TOKEN) unless --from-json is provided.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from profile_gen.cards import (  # noqa: E402
    render_card,
    render_notes,
    render_stack,
    render_tile,
)
from profile_gen.config import (  # noqa: E402
    ASSETS,
    DEFAULT_CONFIG_PATH,
    FONTS,
    ROOT,
    ProfileConfig,
    ProfileData,
    load_config,
)
from profile_gen.github import download_bytes, fetch_profile  # noqa: E402
from profile_gen.readme import render_readme  # noqa: E402
from profile_gen.svg import portrait, safe_repo_name  # noqa: E402
from profile_gen.theme import THEMES  # noqa: E402


def _parse_now(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(UTC)
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp_path.chmod(0o644)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def build_outputs(
    data: ProfileData,
    cfg: ProfileConfig,
    *,
    now: datetime | None = None,
    fonts_dir: Path = FONTS,
    assets_dir: Path = ASSETS,
    offline: bool = False,
) -> tuple[dict[Path, str], set[str]]:
    """Render all light/dark SVGs and README.md in memory before touching disk."""
    outputs: dict[Path, str] = {}
    keep_projects: set[str] = set()

    # Validate every repository filename upfront before rendering or writing.
    safe_names = [safe_repo_name(repo.name) for repo in data.repos]

    for idx, theme in enumerate(THEMES):
        sfx = theme.suffix
        avatar_url = "" if (offline or idx > 0) else data.avatar_url
        portrait_uri = portrait(
            avatar_url,
            380,
            theme,
            assets_dir=assets_dir,
            fetcher=download_bytes,
        )
        outputs[Path("assets") / f"card{sfx}.svg"] = render_card(
            data,
            cfg,
            theme,
            now=now,
            portrait_uri=portrait_uri,
            fonts_dir=fonts_dir,
            assets_dir=assets_dir,
        )
        outputs[Path("assets") / f"stack{sfx}.svg"] = render_stack(
            data,
            cfg,
            theme,
            fonts_dir=fonts_dir,
        )
        outputs[Path("assets") / f"notes{sfx}.svg"] = render_notes(
            cfg,
            theme,
            fonts_dir=fonts_dir,
        )
        for repo, safe_name in zip(data.repos, safe_names, strict=True):
            fname = f"{safe_name}{sfx}.svg"
            outputs[Path("assets") / "projects" / fname] = render_tile(
                repo,
                theme,
                now=now,
                fonts_dir=fonts_dir,
            )
            keep_projects.add(fname)

    outputs[Path("README.md")] = render_readme(data, cfg)
    return outputs, keep_projects


def write_outputs(
    out_dir: Path,
    outputs: dict[Path, str],
    keep_projects: set[str],
) -> None:
    """Atomically write rendered outputs and remove stale project tile SVGs."""
    for rel_path, content in outputs.items():
        _write_atomic(out_dir / rel_path, content)

    projects_dir = out_dir / "assets" / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    for svg_file in projects_dir.glob("*.svg"):
        if svg_file.name not in keep_projects:
            svg_file.unlink()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate GitHub profile SVG cards (light + dark) and README.md."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to profile.toml configuration file.",
    )
    parser.add_argument(
        "--from-json",
        type=Path,
        default=None,
        help="Load ProfileData from a local JSON snapshot instead of calling GitHub.",
    )
    parser.add_argument(
        "--dump-json",
        type=Path,
        default=None,
        help="Write fetched/loaded ProfileData as JSON to this path.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT,
        help="Output root directory for assets/ and README.md.",
    )
    parser.add_argument(
        "--now",
        type=str,
        default=None,
        help="Override current UTC timestamp (ISO-8601) for deterministic builds.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    cfg = load_config(args.config)
    now = _parse_now(args.now)

    if args.from_json is not None:
        raw = json.loads(args.from_json.read_text(encoding="utf-8"))
        data = ProfileData.from_dict(raw)
    else:
        data = fetch_profile(cfg.user)

    if args.dump_json is not None:
        snapshot = json.dumps(data.to_dict(), indent=2, ensure_ascii=False) + "\n"
        _write_atomic(args.dump_json, snapshot)

    outputs, keep_projects = build_outputs(
        data,
        cfg,
        now=now,
        fonts_dir=FONTS,
        assets_dir=ASSETS,
        offline=args.from_json is not None,
    )
    write_outputs(args.out_dir, outputs, keep_projects)
    print(
        "ok",
        len(data.repos),
        "repos",
        [lang for lang, _, _ in data.langs],
        [tool for tool, _ in data.tools],
    )


if __name__ == "__main__":
    main()
