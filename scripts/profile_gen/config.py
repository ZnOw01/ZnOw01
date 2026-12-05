"""Configuration loading and core data models for the profile generator."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[2]
ASSETS: Path = ROOT / "assets"
FONTS: Path = ASSETS / "fonts"
PROJECTS: Path = ASSETS / "projects"
DEFAULT_CONFIG_PATH: Path = ROOT / "profile.toml"


@dataclass(frozen=True, slots=True)
class ProfileConfig:
    user: str
    alias: str
    role: str
    bio: str
    reading: str
    tagline: str
    now: tuple[tuple[str, str], ...]
    offline: tuple[tuple[str, str], ...]
    sync_note: str
    mode: str = "BUILD · BREAK · LEARN"


def _parse_note_section(raw_entries: object, section: str) -> tuple[tuple[str, str], ...]:
    if raw_entries is None:
        return ()
    if not isinstance(raw_entries, Sequence) or isinstance(raw_entries, (str, bytes)):
        raise ValueError(f"profile config [{section}] must be a list of tables")
    out: list[tuple[str, str]] = []
    for entry in raw_entries:
        if not isinstance(entry, Mapping):
            raise ValueError(f"profile config [[{section}]] entries must be tables")
        label = str(entry.get("label") or "").strip()
        if not label:
            raise ValueError(f"profile config [[{section}]] entry missing 'label'")
        if "items" in entry:
            items = entry["items"]
            if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
                raise ValueError(f"profile config [[{section}]] 'items' must be a list")
            value = " · ".join(str(item).strip() for item in items if str(item).strip())
        else:
            value = str(entry.get("value") or "").strip()
        out.append((label, value))
    return tuple(out)


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> ProfileConfig:
    """Load owner profile settings from a TOML file."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    profile = data.get("profile")
    if not isinstance(profile, Mapping):
        raise ValueError(f"missing [profile] table in {path}")

    def _req_str(key: str) -> str:
        val = profile.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"missing or empty profile.{key} in {path}")
        return val.strip()

    return ProfileConfig(
        user=_req_str("user"),
        alias=_req_str("alias"),
        role=_req_str("role"),
        bio=str(profile.get("bio") or "").strip(),
        reading=str(profile.get("reading") or "").strip(),
        tagline=str(profile.get("tagline") or "").strip(),
        now=_parse_note_section(data.get("now"), "now"),
        offline=_parse_note_section(data.get("offline"), "offline"),
        sync_note=str(profile.get("sync_note") or "AUTO-SYNCED EVERY 6H").strip(),
        mode=str(profile.get("mode") or "BUILD · BREAK · LEARN").strip(),
    )


@dataclass(frozen=True, slots=True)
class Repo:
    name: str
    url: str
    description: str
    stars: int
    pushed_at: str
    langs: tuple[str, ...]
    fork: bool
    parent: str | None
    archived: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "description": self.description,
            "stars": self.stars,
            "pushed_at": self.pushed_at,
            "langs": list(self.langs),
            "fork": self.fork,
            "parent": self.parent,
            "archived": self.archived,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Repo:
        langs_raw = raw.get("langs") or ()
        parent_raw = raw.get("parent")
        return cls(
            name=str(raw["name"]),
            url=str(raw["url"]),
            description=str(raw.get("description") or ""),
            stars=int(raw.get("stars") or 0),
            pushed_at=str(raw.get("pushed_at") or ""),
            langs=tuple(str(lang) for lang in langs_raw),
            fork=bool(raw.get("fork", False)),
            parent=str(parent_raw) if parent_raw is not None else None,
            archived=bool(raw.get("archived", False)),
        )


@dataclass(frozen=True, slots=True)
class ProfileData:
    login: str
    name: str
    bio: str
    avatar_url: str
    followers: int
    repo_count: int
    original_count: int
    stars: int
    contributions: int
    weeks: tuple[int, ...]
    langs: tuple[tuple[str, int, int], ...]
    tools: tuple[tuple[str, int], ...]
    repos: tuple[Repo, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "login": self.login,
            "name": self.name,
            "bio": self.bio,
            "avatar_url": self.avatar_url,
            "followers": self.followers,
            "repo_count": self.repo_count,
            "original_count": self.original_count,
            "stars": self.stars,
            "contributions": self.contributions,
            "weeks": list(self.weeks),
            "langs": [[name, count, size] for name, count, size in self.langs],
            "tools": [[name, count] for name, count in self.tools],
            "repos": [repo.to_dict() for repo in self.repos],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ProfileData:
        repos = tuple(Repo.from_dict(item) for item in (raw.get("repos") or ()))
        langs = tuple(
            (str(item[0]), int(item[1]), int(item[2]) if len(item) > 2 else 0)
            for item in (raw.get("langs") or ())
        )
        tools = tuple((str(item[0]), int(item[1])) for item in (raw.get("tools") or ()))
        weeks = tuple(int(w) for w in (raw.get("weeks") or ()))
        repo_count = int(raw["repo_count"]) if "repo_count" in raw else len(repos)
        original_count = (
            int(raw["original_count"])
            if "original_count" in raw
            else sum(1 for repo in repos if not repo.fork)
        )
        return cls(
            login=str(raw["login"]),
            name=str(raw.get("name") or raw["login"]),
            bio=str(raw.get("bio") or ""),
            avatar_url=str(raw.get("avatar_url") or ""),
            followers=int(raw.get("followers") or 0),
            repo_count=repo_count,
            original_count=original_count,
            stars=int(raw.get("stars") or 0),
            contributions=int(raw.get("contributions") or 0),
            weeks=weeks,
            langs=langs,
            tools=tools,
            repos=repos,
        )
