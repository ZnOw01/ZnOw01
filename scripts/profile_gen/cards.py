"""SVG renderers for the profile dossier card, stack panel, notes panel, and repo tiles."""

from __future__ import annotations

import random
import textwrap
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from profile_gen.config import ASSETS, FONTS, ProfileConfig, ProfileData, Repo
from profile_gen.svg import esc, portrait, star_icon, wrap_svg
from profile_gen.theme import Theme

BAYER8: tuple[tuple[int, ...], ...] = (
    (0, 48, 12, 60, 3, 51, 15, 63),
    (32, 16, 44, 28, 35, 19, 47, 31),
    (8, 56, 4, 52, 11, 59, 7, 55),
    (40, 24, 36, 20, 43, 27, 39, 23),
    (2, 50, 14, 62, 1, 49, 13, 61),
    (34, 18, 46, 30, 33, 17, 45, 29),
    (10, 58, 6, 54, 9, 57, 5, 53),
    (42, 26, 38, 22, 41, 25, 37, 21),
)

_FULL_W = 960
_FULL_P = 18
_FULL_RX = 12
_HEADER_H = 48
_TILE_W = 460
_TILE_H = 168
_TILE_P = 10


def _parse_iso_utc(iso: str) -> datetime | None:
    text = iso.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def ago(iso: str, now: datetime | None = None) -> str:
    """Return a UTC calendar-day relative label (e.g., TODAY, 4D AGO, 2MO AGO, 1Y AGO)."""
    dt = _parse_iso_utc(iso)
    if dt is None:
        return "—"
    ref = now or datetime.now(UTC)
    ref_utc = ref.replace(tzinfo=UTC) if ref.tzinfo is None else ref.astimezone(UTC)
    days = (ref_utc.date() - dt.date()).days
    if days <= 0:
        return "TODAY"
    if days < 30:
        return f"{days}D AGO"
    if days < 360:
        return f"{days // 30}MO AGO"
    return f"{max(1, days // 365)}Y AGO"


def format_push_date(iso: str) -> str:
    """Format an ISO timestamp as a deterministic UTC YYYY-MM-DD date string."""
    dt = _parse_iso_utc(iso)
    if dt is None:
        return "—"
    return dt.strftime("%Y-%m-%d")


def _truncate(text: str, max_len: int, *, strip_chars: str = " .,;:-") -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_len:
        return cleaned
    if max_len <= 1:
        return "…"
    cut = cleaned[: max_len - 1].rstrip(strip_chars)
    if not cut:
        cut = cleaned[: max_len - 1]
    return f"{cut}…"


def _wrap_truncate(text: str, width: int, max_lines: int) -> list[str]:
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    lines = textwrap.wrap(
        cleaned,
        width=width,
        break_long_words=True,
        break_on_hyphens=False,
    )
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    tail = kept[-1]
    limit = max(1, width - 1)
    if len(tail) > limit:
        candidate = tail[:limit]
        if " " in candidate:
            candidate = candidate.rsplit(" ", 1)[0]
        tail = candidate
    else:
        # Leave room for ellipsis while preferring a clean word boundary if near limit.
        words = tail.split(" ")
        while len(" ".join(words)) > limit and len(words) > 1:
            words.pop()
        tail = " ".join(words)[:limit]
    tail = tail.rstrip(" .,;:-") or kept[-1][:limit]
    kept[-1] = f"{tail}…"
    return kept


def _compact_num(n: int) -> str:
    if n < 10_000:
        return str(n)
    if n < 1_000_000:
        val = f"{n / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{val}k"
    val = f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".")
    return f"{val}M"


def _mono_width(text: str, font_size: float, letter_spacing: float = 0.0) -> float:
    if not text:
        return 0.0
    return len(text) * (font_size * 0.6) + max(0, len(text) - 1) * letter_spacing


def _grain_path(width: int, height: int, theme: Theme, seed: int, count: int) -> str:
    rng = random.Random(seed)
    speck_d = "".join(
        f"M{rng.randint(6, width - 8)},{rng.randint(6, height - 8)}h2v2h-2z" for _ in range(count)
    )
    return f'<path fill="{theme.ink}" opacity="{theme.grain_opacity}" d="{speck_d}"/>'


def _corners_path(points: Sequence[tuple[int, int]], theme: Theme) -> str:
    corner_d = "".join(f"M{x - 3},{y - 3}h6v6h-6z" for x, y in points)
    return f'<path fill="{theme.ink}" d="{corner_d}"/>'


def _latest_push_repo(repos: Sequence[Repo]) -> Repo | None:
    best: Repo | None = None
    best_ts = float("-inf")
    for repo in repos:
        dt = _parse_iso_utc(repo.pushed_at)
        if dt is None:
            continue
        ts = dt.timestamp()
        if ts > best_ts:
            best_ts = ts
            best = repo
    return best


def activity_rows(weeks: Sequence[int], cols: int, rows: int) -> list[str]:
    """Convert weekly contribution counts into an ASCII histogram grid."""
    recent = list(weeks[-cols:])
    if len(recent) < cols:
        recent = [0] * (cols - len(recent)) + recent
    top = max(recent, default=0) or 1
    grid = [[" "] * cols for _ in range(rows)]
    for i, count in enumerate(recent):
        height = count / top * rows
        for r in range(rows):
            fill = height - (rows - 1 - r)
            if fill >= 1:
                grid[r][i] = "#"
            elif fill > 0.55:
                grid[r][i] = "+"
            elif fill > 0.2:
                grid[r][i] = "."
        if count and grid[rows - 1][i] == " ":
            grid[rows - 1][i] = "."
    return ["".join(row) for row in grid]


def _normalize_portrait_uri(
    data: ProfileData,
    portrait_uri: str | None,
    size: int,
    theme: Theme,
    assets_dir: Path,
) -> str:
    if portrait_uri is not None:
        if portrait_uri.startswith("data:"):
            return portrait_uri
        return f"data:image/jpeg;base64,{portrait_uri}"
    return portrait(data.avatar_url, size, theme, assets_dir=assets_dir)


def render_card(
    data: ProfileData,
    cfg: ProfileConfig,
    theme: Theme,
    now: datetime | None = None,
    portrait_uri: str | None = None,
    fonts_dir: Path = FONTS,
    assets_dir: Path = ASSETS,
) -> str:
    """Render the main profile dossier card SVG."""
    del now  # Footer uses deterministic latest push date so zero-change runs stay quiet.
    w, h = _FULL_W, 640
    p = _FULL_P
    top = p + _HEADER_H  # 66
    ph = 380
    px0, px1 = p, p + ph  # 18..398
    rx0, rx1 = px1, w - p  # 398..942
    bot = top + ph  # 446
    foot = h - p - 36  # 586

    login = data.login or cfg.user
    alias = data.name or cfg.alias
    bio_text = _truncate(data.bio or cfg.bio or "MMMMMmmmmm...", 36)
    stack_str = _truncate(" · ".join(lang.upper() for lang, *_ in data.langs[:3]) or "—", 34)

    latest = _latest_push_repo(data.repos)
    latest_date = format_push_date(latest.pushed_at) if latest is not None else "—"
    if latest is not None:
        latest_row = ("LATEST", f"{_truncate(latest.name, 20)} · {latest_date}")
    else:
        latest_row = ("READING", _truncate(cfg.reading or "—", 34))

    info_rows: list[tuple[str, str]] = [
        ("HANDLE", _truncate(login, 32)),
        ("ALIAS", _truncate(alias, 32)),
        ("ROLE", _truncate(cfg.role, 32)),
        ("MODE", _truncate(cfg.mode, 34)),
        ("STACK", stack_str),
        latest_row,
        ("SIGNAL", bio_text),
    ]
    stats: list[tuple[str, int]] = [
        ("REPOS", data.repo_count),
        ("STARS", data.stars),
        ("CONTRIB/YR", data.contributions),
        ("FOLLOWERS", data.followers),
    ]

    act_cols, act_rows = 52, 5
    recent_weeks = list(data.weeks[-act_cols:])
    if len(recent_weeks) < act_cols:
        recent_weeks = [0] * (act_cols - len(recent_weeks)) + recent_weeks
    act = activity_rows(recent_weeks, act_cols, act_rows)
    peak_val = max(recent_weeks, default=0)
    active_weeks = sum(1 for count in recent_weeks if count > 0)
    peak_col = max(range(act_cols), key=recent_weeks.__getitem__) if peak_val > 0 else -1

    img_uri = _normalize_portrait_uri(data, portrait_uri, ph, theme, assets_dir)

    s: list[str] = []
    a = s.append
    a(f'<rect width="{w}" height="{h}" rx="{_FULL_RX}" fill="{theme.paper}"/>')
    a(_grain_path(w, h, theme, seed=7, count=90))

    # Main structural grid lines
    a(f'<rect x="{p}" y="{p}" width="{w - 2 * p}" height="{h - 2 * p}" class="ln"/>')
    a(f'<line x1="{p}" y1="{top}" x2="{w - p}" y2="{top}" class="ln"/>')
    a(f'<line x1="{p}" y1="{bot}" x2="{w - p}" y2="{bot}" class="ln"/>')
    a(f'<line x1="{px1}" y1="{top}" x2="{px1}" y2="{bot}" class="ln"/>')
    a(f'<line x1="{p}" y1="{foot}" x2="{w - p}" y2="{foot}" class="ln"/>')

    # Header bar (dynamic accent square position, aligned with right status squares)
    title_text = f"SUBJECT // {_truncate(login.upper(), 24)}"
    title_x = p + 20
    title_y = p + 31
    title_w = _mono_width(title_text, 20.0, 1.0)
    a(
        f'<text x="{title_x}" y="{title_y}" class="x" font-size="20" '
        f'letter-spacing="1">{esc(title_text)}</text>'
    )
    a(
        f'<rect x="{title_x + title_w + 14:.1f}" y="{title_y - 13}" '
        f'width="11" height="11" fill="{theme.accent}"/>'
    )
    sys_label = f"{_truncate(alias.upper(), 16)}.SYS"
    a(
        f'<text x="{w - p - 88}" y="{title_y - 2}" class="b" font-size="12.5" '
        f'text-anchor="end" letter-spacing="1.5">{esc(sys_label)}</text>'
    )
    for i in range(3):
        sq_fill = theme.ink if i < 2 else "none"
        a(
            f'<rect x="{w - p - 72 + i * 19}" y="{title_y - 13}" width="11" height="11" '
            f'fill="{sq_fill}" stroke="{theme.ink}" stroke-width="1.5"/>'
        )

    # Portrait frame
    a(
        f'<image x="{px0}" y="{top}" width="{ph}" height="{ph}" '
        f'preserveAspectRatio="xMidYMid slice" href="{esc(img_uri)}"/>'
    )
    a(f'<rect x="{px0}" y="{top}" width="{ph}" height="{ph}" class="ln"/>')

    # Dossier metadata rows
    row_h = 38
    y0 = top
    for i, (row_key, row_val) in enumerate(info_rows):
        yb = y0 + (i + 1) * row_h
        yt = yb - 13
        a(
            f'<text x="{rx0 + 20}" y="{yt}" class="b soft" font-size="12.5" '
            f'letter-spacing="1.5">{esc(row_key)}</text>'
        )
        if row_key == "SIGNAL":
            a(
                f'<text x="{rx1 - 34}" y="{yt}" class="b" font-size="14.5" '
                f'text-anchor="end">{esc(row_val)}</text>'
            )
            a(
                f'<rect x="{rx1 - 28}" y="{yt - 13}" width="9" height="16" '
                f'fill="{theme.accent}" class="cur"/>'
            )
        else:
            a(
                f'<text x="{rx1 - 20}" y="{yt}" class="b" font-size="14.5" '
                f'text-anchor="end">{esc(row_val)}</text>'
            )
        if i < len(info_rows) - 1:
            a(f'<line x1="{rx0}" y1="{yb}" x2="{rx1}" y2="{yb}" class="hair"/>')

    # Inverted stats strip
    sy0 = y0 + len(info_rows) * row_h
    sh = bot - sy0
    a(f'<rect x="{rx0}" y="{sy0}" width="{rx1 - rx0}" height="{sh}" fill="{theme.band_bg}"/>')
    a(f'<rect x="{rx0}" y="{sy0}" width="{rx1 - rx0}" height="{sh}" class="ln"/>')
    cw = (rx1 - rx0) / len(stats)
    for i, (stat_label, stat_val) in enumerate(stats):
        cx = rx0 + cw * i + 20
        val_str = _compact_num(stat_val)
        val_size = 36 if len(val_str) <= 4 else 30
        a(
            f'<text x="{cx:.1f}" y="{sy0 + 50}" class="x band-ink" '
            f'font-size="{val_size}">{esc(val_str)}</text>'
        )
        a(
            f'<text x="{cx:.1f}" y="{sy0 + 76}" class="b band-soft" font-size="11" '
            f'letter-spacing="1.5">{esc(stat_label)}</text>'
        )
        if i:
            div_x = rx0 + cw * i
            a(
                f'<line x1="{div_x:.1f}" y1="{sy0 + 18}" x2="{div_x:.1f}" '
                f'y2="{sy0 + sh - 18}" stroke="{theme.band_ink}" stroke-width="1" '
                f'stroke-dasharray="2 3" opacity="{theme.rule_opacity}"/>'
            )

    # 52-week ASCII activity chart (exact 17px integer pitch: 52 * 17 = 884px)
    ax0, ax1 = p + 20, w - p - 20  # 38..922 -> 884px
    wk_word = "WK" if active_weeks == 1 else "WKS"
    a(
        f'<text x="{ax0}" y="{bot + 24}" class="b soft" font-size="11.5" '
        'letter-spacing="1.5">ACTIVITY // 52 WEEKS</text>'
    )
    a(
        f'<text x="{ax1}" y="{bot + 24}" class="b soft" font-size="11.5" '
        f'letter-spacing="1.5" text-anchor="end">'
        f"PEAK {peak_val} / WK · {active_weeks} ACTIVE {wk_word}</text>"
    )

    colw = (ax1 - ax0) / act_cols  # 17.0
    baseline_dots: list[str] = []
    for c, count in enumerate(recent_weeks):
        if count == 0:
            dx = ax0 + c * colw + colw / 2 - 1
            baseline_dots.append(f"M{dx:.1f},{bot + 100}h2v2h-2z")
    if baseline_dots:
        a(f'<path fill="{theme.ink}" opacity=".22" d="{"".join(baseline_dots)}"/>')

    for r, line in enumerate(act):
        y = bot + 46 + r * 14
        for c, ch in enumerate(line):
            if ch == " ":
                continue
            cls = "x acc-txt" if c == peak_col else "x"
            a(
                f'<text x="{ax0 + c * colw + colw / 2:.1f}" y="{y}" '
                f'class="{cls}" font-size="14.5" text-anchor="middle">{ch}</text>'
            )

    axis_y = bot + 46 + act_rows * 14 - 6  # 556
    a(f'<line x1="{ax0}" y1="{axis_y}" x2="{ax1}" y2="{axis_y}" class="hair"/>')
    axis_label_y = axis_y + 18  # 574
    a(
        f'<text x="{ax0}" y="{axis_label_y}" class="b soft" font-size="10" '
        'letter-spacing="1.2">52W AGO</text>'
    )
    a(
        f'<text x="{(ax0 + ax1) / 2:.1f}" y="{axis_label_y}" class="b soft" font-size="10" '
        'letter-spacing="1.2" text-anchor="middle">26W AGO</text>'
    )
    a(
        f'<text x="{ax1}" y="{axis_label_y}" class="b soft" font-size="10" '
        'letter-spacing="1.2" text-anchor="end">NOW</text>'
    )

    # Footer bar (deterministic latest push date — zero hourly/daily clock churn)
    foot_y = h - p - 14
    a(
        f'<text x="{p + 20}" y="{foot_y}" class="t" font-size="11.5" '
        f'letter-spacing="1.2">&gt; LATEST PUSH {esc(latest_date)} · '
        f"{esc(cfg.sync_note)}</text>"
    )
    a(
        f'<text x="{w - p - 20}" y="{foot_y}" class="t" font-size="11.5" '
        f'letter-spacing="1.2" text-anchor="end">github.com/{esc(login)}</text>'
    )

    # Emit corner registration squares LAST so neither portrait nor stats strip clips them
    corners = [
        (p, p),
        (w - p, p),
        (p, top),
        (px1, top),
        (w - p, top),
        (p, bot),
        (px1, bot),
        (w - p, bot),
        (p, foot),
        (w - p, foot),
        (p, h - p),
        (w - p, h - p),
    ]
    a(_corners_path(corners, theme))

    extra_css = (
        f".t,.b,.x{{fill:{theme.ink}}}"
        f".soft{{fill:{theme.ink_soft}}}"
        f".band-ink{{fill:{theme.band_ink}}}"
        f".band-soft{{fill:{theme.band_soft}}}"
        f".acc-txt{{fill:{theme.accent_text}}}"
        f".ln{{stroke:{theme.ink};stroke-width:1.5;fill:none}}"
        f".hair{{stroke:{theme.ink};stroke-width:1;stroke-dasharray:2 3;"
        f"opacity:{theme.rule_opacity}}}"
        "@keyframes blink{0%,49%{opacity:1}50%,100%{opacity:0}}"
        ".cur{animation:blink 1.1s steps(1) infinite}"
        "@media (prefers-reduced-motion:reduce){.cur{animation:none}}"
    )
    desc = (
        f"{login} ({alias}): {cfg.role}. {cfg.tagline} "
        f"{data.repo_count} repos, {data.stars} stars, {data.contributions} yearly contributions, "
        f"{data.followers} followers, peak {peak_val} contributions in a week."
    )
    return wrap_svg(
        w,
        h,
        f"{login} · {alias}",
        desc,
        "\n".join(s),
        extra_css=extra_css,
        fonts_dir=fonts_dir,
    )


def _chips(
    items: Sequence[str],
    x0: float,
    y: float,
    x1: float,
    theme: Theme,
    size: float = 12.5,
    gap: float = 8.0,
) -> tuple[list[str], float]:
    """Lay out bordered tool chips left to right, wrapping cleanly."""
    if not items:
        return [], y
    out: list[str] = []
    x = x0
    cw = size * 0.6
    h = 26.0
    baseline_offset = 17.5
    for item in items:
        w = len(item) * cw + 18.0
        if x + w > x1 and x > x0:
            x = x0
            y += h + gap
        out.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="2" '
            f'fill="none" stroke="{theme.ink}" stroke-width="1.25"/>'
        )
        out.append(
            f'<text x="{x + 9.0:.1f}" y="{y + baseline_offset:.1f}" class="b" '
            f'font-size="{size}">{esc(item)}</text>'
        )
        x += w + gap
    return out, y + h


def render_stack(
    data: ProfileData,
    cfg: ProfileConfig,
    theme: Theme,
    fonts_dir: Path = FONTS,
) -> str:
    """Render the discovered languages and tools stack panel SVG."""
    del cfg
    w = _FULL_W
    p = _FULL_P
    top = p + _HEADER_H  # 66

    langs = data.langs
    lang_names_lower = {name.lower() for name, *_ in langs}
    filtered_tools = [
        (tool, count) for tool, count in data.tools if tool.lower() not in lang_names_lower
    ]
    tool_labels = [f"{tool} · {count}" if count > 1 else tool for tool, count in filtered_tools]

    lang_rows = max(1, len(langs))
    row_y0 = top + 52  # 118
    row_step = 26
    tools_rule_y = row_y0 + lang_rows * row_step + 4
    chips_x0 = float(p + 20)
    chips_x1 = float(w - p - 20)
    chips, chips_bot = (
        _chips(tool_labels, chips_x0, tools_rule_y + 36, chips_x1, theme)
        if tool_labels
        else ([], 0.0)
    )
    h = round(chips_bot) + p + 22 if tool_labels else row_y0 + lang_rows * row_step + p + 12

    if data.original_count > 0:
        repo_word = "REPO" if data.original_count == 1 else "REPOS"
        scope_label = f"DETECTED FROM {data.original_count} ORIGINAL {repo_word}"
    else:
        repo_word = "REPO" if data.repo_count == 1 else "REPOS"
        scope_label = f"DETECTED FROM {data.repo_count} PUBLIC {repo_word}"

    title_text = "STACK //"
    title_x = p + 20
    title_y = p + 31
    title_w = _mono_width(title_text, 20.0, 1.0)

    s: list[str] = [
        f'<rect width="{w}" height="{h}" rx="{_FULL_RX}" fill="{theme.paper}"/>',
        _grain_path(w, h, theme, seed=19, count=65),
        f'<rect x="{p}" y="{p}" width="{w - 2 * p}" height="{h - 2 * p}" class="ln"/>',
        f'<line x1="{p}" y1="{top}" x2="{w - p}" y2="{top}" class="ln"/>',
        (
            f'<text x="{title_x}" y="{title_y}" class="x" font-size="20" '
            f'letter-spacing="1">{title_text}</text>'
        ),
        (
            f'<rect x="{title_x + title_w + 14:.1f}" y="{title_y - 13}" '
            f'width="11" height="11" fill="{theme.accent}"/>'
        ),
        (
            f'<text x="{w - p - 20}" y="{title_y - 2}" class="b soft" font-size="11.5" '
            f'letter-spacing="1.3" text-anchor="end">{esc(scope_label)}</text>'
        ),
        (
            f'<text x="{p + 20}" y="{top + 26}" class="b soft" font-size="11.5" '
            'letter-spacing="1.3">LANGUAGES</text>'
        ),
        (
            f'<text x="{w - p - 20}" y="{top + 26}" class="b soft" font-size="11.5" '
            'letter-spacing="1.3" text-anchor="end">REPOS</text>'
        ),
    ]

    if langs:
        top_count = max(count for _, count, *_ in langs) or 1
        bx0 = 192
        cells = 60
        cell_pitch = 11
        bar_w = 8
        top_bar_d: list[str] = []
        ink_bar_d: list[str] = []
        dot_d: list[str] = []

        for i, (lang_name, count, *_rest) in enumerate(langs):
            y = row_y0 + i * row_step
            label = _truncate(lang_name, 18)
            s.append(f'<text x="{p + 20}" y="{y}" class="b" font-size="13.5">{esc(label)}</text>')
            filled = max(1, round(count / top_count * cells))
            target_bar = top_bar_d if i == 0 else ink_bar_d
            for c in range(cells):
                cx = bx0 + c * cell_pitch
                if c < filled:
                    target_bar.append(f"M{cx},{y - 11}h{bar_w}v12h-{bar_w}z")
                elif c % 2 == 0:
                    dot_d.append(f"M{cx + 3},{y - 6}h2v2h-2z")
            s.append(
                f'<text x="{w - p - 20}" y="{y}" class="x" font-size="13.5" '
                f'text-anchor="end">{count}</text>'
            )

        if top_bar_d:
            s.append(f'<path fill="{theme.accent}" d="{"".join(top_bar_d)}"/>')
        if ink_bar_d:
            s.append(f'<path fill="{theme.ink}" d="{"".join(ink_bar_d)}"/>')
        if dot_d:
            s.append(f'<path fill="{theme.ink}" opacity=".30" d="{"".join(dot_d)}"/>')
    else:
        s.append(
            f'<text x="{p + 20}" y="{row_y0}" class="t soft" font-size="13">'
            "No languages detected yet.</text>"
        )

    if tool_labels:
        s.append(
            f'<line x1="{p + 20}" y1="{tools_rule_y}" x2="{w - p - 20}" y2="{tools_rule_y}" '
            f'class="hair"/>'
        )
        s.append(
            f'<text x="{p + 20}" y="{tools_rule_y + 24}" class="b soft" font-size="11.5" '
            'letter-spacing="1.3">TOOLS</text>'
        )
        s.extend(chips)

    corners = [(p, p), (w - p, p), (p, top), (w - p, top), (p, h - p), (w - p, h - p)]
    s.append(_corners_path(corners, theme))

    extra_css = (
        f".t,.b,.x{{fill:{theme.ink}}}"
        f".soft{{fill:{theme.ink_soft}}}"
        f".ln{{stroke:{theme.ink};stroke-width:1.5;fill:none}}"
        f".hair{{stroke:{theme.ink};stroke-width:1;stroke-dasharray:2 3;"
        f"opacity:{theme.rule_opacity}}}"
    )
    langs_desc = ", ".join(lang for lang, *_ in langs) or "none"
    tools_desc = ", ".join(tool for tool, _ in filtered_tools) or "none"
    desc = f"Languages ({langs_desc}) and tools ({tools_desc}) detected from public repositories."
    return wrap_svg(
        w,
        h,
        "Stack",
        desc,
        "\n".join(s),
        extra_css=extra_css,
        fonts_dir=fonts_dir,
    )


def _wrap_note_value(value: str, width: int) -> list[str]:
    """Wrap a note value cleanly, avoiding orphan leading '·' separators on wrapped lines."""
    if " · " not in value:
        return textwrap.wrap(
            value,
            width=width,
            break_long_words=True,
            break_on_hyphens=False,
        )
    parts = [part.strip() for part in value.split(" · ") if part.strip()]
    lines: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current} · {part}" if current else part
        if current and len(candidate) > width:
            lines.append(current)
            current = part
        else:
            current = candidate
    if current:
        lines.append(current)
    out: list[str] = []
    for ln in lines:
        if len(ln) > width:
            out.extend(
                textwrap.wrap(ln, width=width, break_long_words=True, break_on_hyphens=False)
            )
        else:
            out.append(ln)
    return out


def render_notes(
    cfg: ProfileConfig,
    theme: Theme,
    fonts_dir: Path = FONTS,
) -> str:
    """Render the Now / Offline notes panel SVG with unified dossier chrome."""
    w = _FULL_W
    p = _FULL_P
    top = p + _HEADER_H  # 66
    mid = w // 2  # 480

    cols: list[tuple[str, tuple[tuple[str, str], ...]]] = [
        ("NOW", cfg.now),
        ("OFFLINE", cfg.offline),
    ]

    col_svg: list[str] = []
    max_y = top + 64
    for ci, (col_title, group) in enumerate(cols):
        x0 = (p + 20) if ci == 0 else (mid + 20)
        header_text = f"{col_title} //"
        header_y = p + 31
        header_w = _mono_width(header_text, 20.0, 1.0)
        col_svg.append(
            f'<text x="{x0}" y="{header_y}" class="x" font-size="20" '
            f'letter-spacing="1">{header_text}</text>'
        )
        sq_x = x0 + header_w + 14
        if ci == 0:
            col_svg.append(
                f'<rect x="{sq_x:.1f}" y="{header_y - 13}" width="11" height="11" '
                f'fill="{theme.accent}"/>'
            )
        else:
            col_svg.append(
                f'<rect x="{sq_x:.1f}" y="{header_y - 13}" width="11" height="11" '
                f'fill="none" stroke="{theme.ink}" stroke-width="1.5"/>'
            )

        y = top + 34
        bullet_fill = theme.accent if ci == 0 else theme.ink
        for label, value in group:
            col_svg.append(
                f'<rect x="{x0}" y="{y - 10}" width="8" height="8" fill="{bullet_fill}"/>'
            )
            col_svg.append(
                f'<text x="{x0 + 18}" y="{y}" class="b" font-size="13" '
                f'letter-spacing="1.3">{esc(_truncate(label, 38))}</text>'
            )
            y += 28
            if value.strip():
                wrapped = _wrap_note_value(value.strip(), width=44)
                for li, ln in enumerate(wrapped):
                    col_svg.append(
                        f'<text x="{x0 + 18}" y="{y - 6}" class="t" '
                        f'font-size="13.5">{esc(ln)}</text>'
                    )
                    y += 28 if li == len(wrapped) - 1 else 21
            else:
                y += 4
        max_y = max(max_y, y)

    foot = max_y + 6
    h = foot + 46 + p
    tagline = _truncate(cfg.tagline, 102)

    s = [
        f'<rect width="{w}" height="{h}" rx="{_FULL_RX}" fill="{theme.paper}"/>',
        _grain_path(w, h, theme, seed=31, count=45),
        f'<rect x="{p}" y="{p}" width="{w - 2 * p}" height="{h - 2 * p}" class="ln"/>',
        f'<line x1="{p}" y1="{top}" x2="{w - p}" y2="{top}" class="ln"/>',
        f'<line x1="{mid}" y1="{p}" x2="{mid}" y2="{foot}" class="ln"/>',
        f'<line x1="{p}" y1="{foot}" x2="{w - p}" y2="{foot}" class="ln"/>',
        *col_svg,
        (
            f'<text x="{p + 20}" y="{foot + 28}" class="t" font-size="13.5">'
            f"&gt; {esc(tagline)}</text>"
        ),
    ]
    corners = [
        (p, p),
        (mid, p),
        (w - p, p),
        (p, top),
        (mid, top),
        (w - p, top),
        (p, foot),
        (mid, foot),
        (w - p, foot),
        (p, h - p),
        (w - p, h - p),
    ]
    s.append(_corners_path(corners, theme))

    extra_css = f".t,.b,.x{{fill:{theme.ink}}}.ln{{stroke:{theme.ink};stroke-width:1.5;fill:none}}"
    now_desc = "; ".join(f"{k}: {v}" if v else k for k, v in cfg.now)
    off_desc = "; ".join(f"{k}: {v}" if v else k for k, v in cfg.offline)
    desc = f"Now: {now_desc}. Offline: {off_desc}. {cfg.tagline}"
    return wrap_svg(
        w,
        h,
        "Now and offline",
        desc,
        "\n".join(s),
        extra_css=extra_css,
        fonts_dir=fonts_dir,
    )


def render_tile(
    repo: Repo,
    theme: Theme,
    now: datetime | None = None,
    fonts_dir: Path = FONTS,
) -> str:
    """Render a repository tile SVG with Bayer dither edge, WCAG badge, and vector star icon."""
    del now  # Static push date keeps tiles deterministic across clock ticks.
    w, h, p = _TILE_W, _TILE_H, _TILE_P
    display_name = _truncate(repo.name, 34)
    name_size = 24 if len(display_name) <= 16 else (20 if len(display_name) <= 24 else 16)

    lines = _wrap_truncate(repo.description, width=46, max_lines=2)

    # Deterministic per-repo Bayer phase (adding/removing repos won't churn other tiles).
    phase = sum(ord(ch) for ch in repo.name) % 8
    stripe_d = "".join(
        f"M{p + x},{p + y}h4v4h-4z"
        for y in range(0, h - 2 * p, 4)
        for x in range(0, 16, 4)
        if BAYER8[(y // 4 + phase) % 8][(x // 4) % 8] < (y / (h - 2 * p)) * 64
    )
    stripe_fill = theme.accent if not repo.fork else theme.ink_soft

    # Right footer: vector star icon (omitted on 0-star forks) + deterministic YYYY-MM-DD date.
    footer_fs = 11.5
    footer_ls = 1.0
    date_str = format_push_date(repo.pushed_at)
    show_star = repo.stars > 0 or not repo.fork
    right_text = f"{_compact_num(repo.stars)} · {date_str}" if show_star else date_str
    right_anchor_x = float(w - 24)
    right_text_w = _mono_width(right_text, footer_fs, footer_ls)
    right_text_x0 = right_anchor_x - right_text_w
    star_size = 10.5
    star_gap = 5.0
    right_edge = (right_text_x0 - star_size - star_gap) if show_star else right_text_x0

    # Left footer: dynamically cap languages so they can never collide with right footer.
    avail_px = max(40.0, right_edge - 42.0 - 16.0)
    lang_parts = [lang.upper() for lang in repo.langs[:3]]
    while (
        len(lang_parts) > 1 and _mono_width(" · ".join(lang_parts), footer_fs, footer_ls) > avail_px
    ):
        lang_parts.pop()
    lang_str = " · ".join(lang_parts) or "—"
    if _mono_width(lang_str, footer_fs, footer_ls) > avail_px:
        max_chars = max(3, int((avail_px + footer_ls) / (footer_fs * 0.6 + footer_ls)))
        lang_str = _truncate(lang_str, max_chars)

    s: list[str] = [
        f'<rect width="{w}" height="{h}" rx="{_FULL_RX}" fill="{theme.paper}"/>',
        f'<rect x="{p}" y="{p}" width="{w - 2 * p}" height="{h - 2 * p}" class="ln"/>',
        f'<path fill="{stripe_fill}" d="{stripe_d}"/>',
        f'<line x1="26" y1="{p}" x2="26" y2="{h - p}" class="ln"/>',
    ]

    # Top origin indicator: high-contrast inverted pill on ORIGINAL, muted text on FORK.
    if not repo.fork:
        s.append(f'<rect x="42" y="26" width="7" height="7" fill="{theme.accent}"/>')
        s.append(f'<rect x="54" y="21" width="76" height="17" rx="2" fill="{theme.badge_bg}"/>')
        s.append(
            '<text x="92" y="33" class="b badge-ink" font-size="10" '
            'letter-spacing="1.3" text-anchor="middle">ORIGINAL</text>'
        )
    else:
        raw_tag = f"FORK OF {repo.parent}" if repo.parent else "FORK"
        tag = _truncate(raw_tag, 44)
        s.append(
            f'<text x="42" y="34" class="b soft" font-size="10.5" '
            f'letter-spacing="1.2">{esc(tag)}</text>'
        )

    if repo.archived:
        s.append(
            f'<text x="{w - 24}" y="33" class="b soft" font-size="9.5" '
            'letter-spacing="1.2" text-anchor="end">ARCHIVED</text>'
        )

    s.append(
        f'<text x="42" y="61" class="x" font-size="{name_size}" '
        f'letter-spacing=".5">{esc(display_name)}</text>'
    )

    if lines:
        for i, ln in enumerate(lines):
            s.append(f'<text x="42" y="{86 + i * 18}" class="t" font-size="13">{esc(ln)}</text>')
    else:
        s.append(
            '<text x="42" y="92" class="t soft" font-size="12.5">No description provided.</text>'
        )

    s.append(f'<line x1="26" y1="{h - 44}" x2="{w - p}" y2="{h - 44}" class="hair"/>')
    s.append(
        f'<text x="42" y="{h - 21}" class="b" font-size="{footer_fs}" '
        f'letter-spacing="{footer_ls}">{esc(lang_str)}</text>'
    )
    if show_star:
        s.append(star_icon(right_edge, h - 30.5, star_size, theme.ink))
    s.append(
        f'<text x="{right_anchor_x:.0f}" y="{h - 21}" class="b" font-size="{footer_fs}" '
        f'letter-spacing="{footer_ls}" text-anchor="end">{esc(right_text)}</text>'
    )

    extra_css = (
        f".t,.b,.x{{fill:{theme.ink}}}"
        f".soft{{fill:{theme.ink_soft}}}"
        f".badge-ink{{fill:{theme.badge_ink}}}"
        f".ln{{stroke:{theme.ink};stroke-width:1.5;fill:none}}"
        f".hair{{stroke:{theme.ink};stroke-width:1;stroke-dasharray:2 3;"
        f"opacity:{theme.rule_opacity}}}"
    )
    origin_desc = (
        f"fork of {repo.parent}"
        if repo.fork and repo.parent
        else ("fork" if repo.fork else "original repository")
    )
    desc_text = repo.description or "No description."
    langs_desc = ", ".join(repo.langs) or "no languages detected"
    desc = (
        f"{repo.name} ({origin_desc}): {desc_text} "
        f"Languages: {langs_desc}. Stars: {repo.stars}. Last push: {date_str}."
    )
    return wrap_svg(
        w,
        h,
        repo.name,
        desc,
        "\n".join(s),
        extra_css=extra_css,
        fonts_dir=fonts_dir,
    )
