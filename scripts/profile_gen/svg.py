"""SVG primitives: XML escaping, WOFF2 font subsetting, portrait encoding, and icons."""

from __future__ import annotations

import base64
import functools
import html
import io
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageOps

from profile_gen.config import ASSETS, FONTS
from profile_gen.theme import Theme

FONT_SPECS: dict[str, tuple[str, str]] = {
    "t": ("JBM", "JetBrainsMono-Regular.ttf"),
    "b": ("JBMB", "JetBrainsMono-Bold.ttf"),
    "x": ("JBMX", "JetBrainsMono-ExtraBold.ttf"),
}

_SAFE_REPO_RE = re.compile(r"[A-Za-z0-9._-]+")
# XML 1.0 forbids C0 control characters except TAB (0x09), LF (0x0A), CR (0x0D), plus U+FFFE/U+FFFF.
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_EXIF_ORIENTATION_TAG = 274
_DEFAULT_DIGITS = " 0123456789"


def esc(text: str) -> str:
    """Strip XML 1.0 illegal control characters and HTML/XML-escape text."""
    cleaned = _ILLEGAL_XML_RE.sub("", text)
    return html.escape(cleaned, quote=True)


def safe_repo_name(name: str) -> str:
    """Validate that a repository name is safe as a flat filename stem."""
    if not name or name in {".", ".."} or not _SAFE_REPO_RE.fullmatch(name):
        raise ValueError(f"unsafe repository name for tile path: {name!r}")
    return name


@functools.cache
def _read_font_bytes(font_path: Path) -> bytes:
    return font_path.read_bytes()


@functools.cache
def _subset_woff2_b64(font_path: Path, normalized_chars: str) -> str:
    opts = subset.Options(flavor="woff2", hinting=False, layout_features=[])
    # recalcTimestamp=False guarantees byte-identical output for identical glyph sets.
    font = TTFont(io.BytesIO(_read_font_bytes(font_path)), recalcTimestamp=False)
    subsetter = subset.Subsetter(opts)
    subsetter.populate(text=normalized_chars)
    subsetter.subset(font)
    buf = io.BytesIO()
    font.flavor = "woff2"
    font.save(buf)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def font_face(family: str, filename: str, chars: str, fonts_dir: Path = FONTS) -> str:
    """Build an embedded WOFF2 @font-face CSS rule subsetted to the requested characters."""
    normalized = "".join(sorted(set(chars + _DEFAULT_DIGITS)))
    b64 = _subset_woff2_b64((fonts_dir / filename).resolve(), normalized)
    return (
        f"@font-face{{font-family:'{family}';"
        f"src:url(data:font/woff2;base64,{b64}) format('woff2');}}"
    )


def collect_font_chars(svg_body: str) -> dict[str, str]:
    """Collect sorted unique characters per font class across <text> and nested <tspan> nodes."""
    root = ET.fromstring(f'<svg xmlns="http://www.w3.org/2000/svg">{svg_body}</svg>')
    used: dict[str, set[str]] = {}

    def walk(el: ET.Element, inherited_cls: str | None) -> None:
        tag = el.tag.rsplit("}", 1)[-1]
        is_text = tag in {"text", "tspan"}
        classes = (el.attrib.get("class") or "").split()
        own_cls = next((c for c in classes if c in FONT_SPECS), None)
        active_cls = (own_cls or inherited_cls) if is_text else inherited_cls

        if is_text and active_cls and el.text:
            used.setdefault(active_cls, set()).update(el.text)

        for child in el:
            walk(child, active_cls)
            if is_text and active_cls and child.tail:
                used.setdefault(active_cls, set()).update(child.tail)

    walk(root, None)
    return {cls: "".join(sorted(chars)) for cls, chars in used.items() if chars}


def wrap_svg(
    w: int,
    h: int,
    title: str,
    desc: str,
    body: str,
    extra_css: str = "",
    fonts_dir: Path = FONTS,
) -> str:
    """Wrap SVG markup with accessible metadata and embedded subsetted WOFF2 @font-face rules."""
    used_chars = collect_font_chars(body)
    css_parts: list[str] = []
    for cls, (family, filename) in FONT_SPECS.items():
        chars = used_chars.get(cls)
        if chars:
            css_parts.append(font_face(family, filename, chars, fonts_dir=fonts_dir))
    for cls, (family, _) in FONT_SPECS.items():
        if cls in used_chars:
            css_parts.append(f".{cls}{{font-family:{family},monospace}}")
    if extra_css:
        css_parts.append(extra_css)

    labelledby = "svg-title svg-desc" if desc else "svg-title"
    desc_tag = f'<desc id="svg-desc">{esc(desc)}</desc>\n' if desc else ""
    style = "".join(css_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-labelledby="{labelledby}">\n'
        f'<title id="svg-title">{esc(title)}</title>\n'
        f"{desc_tag}"
        f"<style>{style}</style>\n"
        f"{body}\n"
        "</svg>\n"
    )


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"expected 6-digit hex color, got {hex_color!r}")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _avatar_request_url(avatar_url: str, target_px: int) -> str:
    parts = urllib.parse.urlsplit(avatar_url)
    if parts.scheme != "https":
        raise ValueError(f"refusing non-HTTPS avatar URL: {avatar_url}")
    params = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    if "s" not in params and "size" not in params:
        query = f"{parts.query}&s={target_px}" if parts.query else f"s={target_px}"
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
    return avatar_url


def _default_fetch(url: str) -> bytes:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"refusing non-HTTPS URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "profile-readme-builder"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return bytes(resp.read())


def _load_portrait_bytes(
    avatar_url: str,
    target_px: int,
    assets_dir: Path,
    fetcher: Callable[[str], bytes] | None,
) -> bytes:
    for ext in ("png", "jpg", "jpeg", "webp"):
        override = assets_dir / f"portrait.{ext}"
        if override.exists():
            return override.read_bytes()

    cache = assets_dir / "avatar.jpg"
    if avatar_url:
        fetch_fn = fetcher or _default_fetch
        try:
            raw = fetch_fn(_avatar_request_url(avatar_url, target_px))
            with Image.open(io.BytesIO(raw)) as probe:
                probe.verify()
            if not cache.exists() or cache.read_bytes() != raw:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(raw)
            return raw
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
            print(f"warning: avatar fetch failed ({err}); keeping cached copy", file=sys.stderr)

    if not cache.exists():
        raise RuntimeError(f"avatar unavailable and no cached copy at {cache}")
    return cache.read_bytes()


def portrait(
    avatar_url: str,
    size: int,
    theme: Theme,
    assets_dir: Path = ASSETS,
    fetcher: Callable[[str], bytes] | None = None,
) -> str:
    """Return a data URI for the square portrait, compositing alpha over theme.paper."""
    target_px = size * 2
    raw = _load_portrait_bytes(avatar_url, target_px, assets_dir, fetcher)

    with Image.open(io.BytesIO(raw)) as im:
        orientation = im.getexif().get(_EXIF_ORIENTATION_TAG)
        if (
            im.format == "JPEG"
            and im.mode == "RGB"
            and orientation in {None, 1}
            and im.width == im.height
            and im.width <= target_px
        ):
            b64 = base64.b64encode(raw).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"

        transposed = ImageOps.exif_transpose(im)
        work = transposed if transposed is not None else im.copy()

        has_alpha = work.mode in {"RGBA", "LA", "PA"} or (
            work.mode == "P" and "transparency" in work.info
        )
        if has_alpha:
            rgba = work.convert("RGBA")
            backdrop = Image.new("RGBA", rgba.size, (*_hex_to_rgb(theme.paper), 255))
            rgb = Image.alpha_composite(backdrop, rgba).convert("RGB")
        else:
            rgb = work.convert("RGB")

    w, h = rgb.size
    side = min(w, h)
    rgb = rgb.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    out_side = min(side, target_px)
    if out_side != side:
        rgb = rgb.resize((out_side, out_side), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=90, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def star_icon(x: float, y: float, size: float, fill: str) -> str:
    """Render a crisp vector 5-pointed star polygon inside the (x, y, size, size) box."""
    cx = x + size / 2
    cy = y + size * 0.52
    r_outer = size * 0.50
    r_inner = size * 0.21
    pts: list[str] = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = r_outer if i % 2 == 0 else r_inner
        px = cx + r * math.cos(angle)
        py = cy + r * math.sin(angle)
        pts.append(f"{px:.1f},{py:.1f}")
    return f'<polygon points="{" ".join(pts)}" fill="{fill}"/>'
