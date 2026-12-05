"""Light and dark risograph palettes with WCAG contrast verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Theme:
    name: Literal["light", "dark"]
    suffix: str
    paper: str
    ink: str
    ink_soft: str
    accent: str
    accent_text: str
    band_bg: str
    band_ink: str
    band_soft: str
    badge_bg: str
    badge_ink: str
    rule_opacity: str
    grain_opacity: str


LIGHT: Theme = Theme(
    name="light",
    suffix="",
    paper="#B7D8CD",
    ink="#121A18",
    ink_soft="#3E5852",
    accent="#E4572E",
    accent_text="#A42E0D",
    band_bg="#121A18",
    band_ink="#B7D8CD",
    band_soft="#7DA197",
    badge_bg="#121A18",
    badge_ink="#B7D8CD",
    rule_opacity=".25",
    grain_opacity=".055",
)

DARK: Theme = Theme(
    name="dark",
    suffix="-dark",
    paper="#15201D",
    ink="#CBE5DC",
    ink_soft="#7FA398",
    accent="#F26B41",
    accent_text="#F26B41",
    band_bg="#0B110F",
    band_ink="#CBE5DC",
    band_soft="#7FA398",
    badge_bg="#CBE5DC",
    badge_ink="#15201D",
    rule_opacity=".24",
    grain_opacity=".045",
)

THEMES: tuple[Theme, ...] = (LIGHT, DARK)


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"expected 6-digit hex color, got {hex_color!r}")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _linearize(channel: float) -> float:
        if channel <= 0.04045:
            return channel / 12.92
        return float(((channel + 0.055) / 1.055) ** 2.4)

    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def contrast_ratio(fg: str, bg: str) -> float:
    """Compute the WCAG 2.1 contrast ratio between two hex colors."""
    lum_fg = _relative_luminance(fg)
    lum_bg = _relative_luminance(bg)
    lighter = max(lum_fg, lum_bg)
    darker = min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)
