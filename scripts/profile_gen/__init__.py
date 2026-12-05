"""Profile README and SVG card generator package."""

from __future__ import annotations

from profile_gen.config import (
    ASSETS,
    DEFAULT_CONFIG_PATH,
    FONTS,
    PROJECTS,
    ROOT,
    ProfileConfig,
    ProfileData,
    Repo,
    load_config,
)
from profile_gen.theme import DARK, LIGHT, THEMES, Theme, contrast_ratio

__all__ = [
    "ASSETS",
    "DARK",
    "DEFAULT_CONFIG_PATH",
    "FONTS",
    "LIGHT",
    "PROJECTS",
    "ROOT",
    "THEMES",
    "ProfileConfig",
    "ProfileData",
    "Repo",
    "Theme",
    "contrast_ratio",
    "load_config",
]
