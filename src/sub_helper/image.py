"""Pillow renderer for /usage and /cost cards (Swiss Daylight Editorial).

Deterministic: no clock, no randomness, fixed fonts and sizes, PNG written
without metadata. Same Card + same Pillow build -> same bytes.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image, ImageDraw, ImageFont

from sub_helper.card import Card, CostSection, UsageSection

SCALE = 2
WIDTH = 440
MARGIN = 16
PAD = 20
CARD_R = 16
SECTION_GAP = 12
FONT_DIR = Path(__file__).resolve().parent / "fonts"

CANVAS_BG = (237, 241, 247)
CARD_BG = (255, 255, 255)
CARD_BORDER = (221, 229, 239)
TILE_BG = (247, 249, 252)
TILE_BORDER = (229, 236, 244)
INK = (15, 23, 42)
INK_SUB = (51, 65, 85)
MUTED = (100, 116, 139)
SCALE_MUTED = (132, 146, 166)
DIVIDER = (231, 237, 244)
TRACK = (225, 232, 240)
USER_BAR = (71, 98, 138)
GUIDE_LINE = (212, 220, 231)
GUIDE_NOTCH = (148, 163, 184)

ROSE = (225, 29, 72)
ROSE_SOFT = (255, 241, 242)
ROSE_BORDER = (254, 205, 211)
ROSE_INK = (190, 18, 60)

AMBER = (217, 119, 6)
AMBER_SOFT = (255, 251, 235)
AMBER_BORDER = (253, 230, 138)
AMBER_INK = (180, 83, 9)

PILL_BLUE_BG = (238, 244, 254)
PILL_BLUE_BORDER = (205, 223, 252)
PILL_BLUE_INK = (37, 99, 235)


def _s(v: float) -> int:
    return int(round(v * SCALE))


@lru_cache(maxsize=None)
def _font(weight: int, size: float, opsz: int | None = None) -> "ImageFont.FreeTypeFont":
    from PIL import ImageFont

    size_px = int(round(size * SCALE))
    font = ImageFont.truetype(str(FONT_DIR / "Inter-Sub-VF.ttf"), size_px, layout_engine=ImageFont.Layout.BASIC)
    optical = opsz if opsz is not None else max(14, min(32, int(round(size))))
    font.set_variation_by_axes([optical, weight])
    return font


@lru_cache(maxsize=1)
def _charset() -> frozenset[str]:
    return frozenset((FONT_DIR / "charset.txt").read_text(encoding="utf-8"))


def drawable(char: str) -> bool:
    return char in _charset()


def safe(text: str) -> str:
    return "".join(c if drawable(c) else "?" for c in text if c != "\ufe0f")


def _tw(font: "ImageFont.FreeTypeFont", text: str) -> float:
    return font.getlength(safe(text)) / SCALE


def _fit(font: "ImageFont.FreeTypeFont", text: str, max_w: float) -> str:
    cleaned = safe(text)
    if _tw(font, cleaned) <= max_w:
        return cleaned
    while cleaned and _tw(font, cleaned + "…") > max_w:
        cleaned = cleaned[:-1]
    return cleaned + "…"


def _quota_accent(
    remaining_pct: float,
) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    if remaining_pct <= 10:
        return (220, 38, 38), (254, 242, 242), (254, 202, 202), (185, 28, 28)
    if remaining_pct <= 25:
        return (234, 88, 12), (255, 247, 237), (254, 215, 170), (194, 65, 12)
    if remaining_pct <= 50:
        return AMBER, AMBER_SOFT, AMBER_BORDER, AMBER_INK
    return (16, 152, 92), (236, 250, 243), (187, 238, 212), (11, 118, 70)


def _fmt_hero_pct(value: float) -> str:
    rounded = round(max(0.0, min(100.0, value)), 1)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.1f}"


def _draw_aa_dot(img: "Image.Image", cx: float, cy: float, radius: float, fill: tuple[int, int, int]) -> None:
    from PIL import Image, ImageDraw

    ss = 4
    pad = 2
    diam = int(round(radius * 2 + pad * 2))
    patch = Image.new("RGBA", (diam * ss, diam * ss), (0, 0, 0, 0))
    pd = ImageDraw.Draw(patch)
    c = (diam * ss) / 2.0
    r = radius * ss
    pd.ellipse((c - r, c - r, c + r, c + r), fill=fill + (255,))
    patch = patch.resize((diam, diam), Image.Resampling.LANCZOS)
    img.alpha_composite(patch, (int(round(cx - diam / 2.0)), int(round(cy - diam / 2.0))))


def _draw_warn_icon(d: "ImageDraw.ImageDraw", x: float, baseline: float, size: float = 11) -> None:
    top = baseline - size
    pts = [(x + size / 2, top), (x + size, baseline), (x, baseline)]
    d.polygon([(_s(a), _s(b)) for a, b in pts], fill=AMBER)
    d.text((_s(x + size / 2), _s(baseline - 1)), "!", font=_font(700, 8, 14), fill=CARD_BG, anchor="ms")


def _usage_height(sec: UsageSection) -> float:
    h = PAD  # top pad
    h += 46  # title + time range
    h += 88 + 18  # bento KPI tiles + gap
    h += 46  # pool remaining bar + 0%/100% labels
    if sec.users:
        h += 14 + 16 + 22  # gap + divider + column headers
        h += len(sec.users) * 30
        if sec.hidden_users:
            h += 18
        h += PAD - 4
    else:
        h += PAD
    return h


def _cost_height(sec: CostSection) -> float:
    h = PAD + 22  # top pad + title
    if sec.warning:
        h += 24
    for i, period in enumerate(sec.periods):
        h += 16 if i else 14
        h += 18  # range + duration row
        h += len(period.lines) * 24
    h += PAD
    return h


def _draw_card_shell(img: "Image.Image", x0: float, y0: float, x1: float, y1: float) -> "Image.Image":
    from PIL import Image, ImageDraw, ImageFilter

    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle(
        (_s(x0), _s(y0 + 3), _s(x1), _s(y1 + 3)),
        radius=_s(CARD_R),
        fill=(15, 23, 42, 18),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=_s(6)))
    img = Image.alpha_composite(img, shadow)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        (_s(x0), _s(y0), _s(x1), _s(y1)),
        radius=_s(CARD_R),
        fill=CARD_BG,
        outline=CARD_BORDER,
        width=max(1, SCALE // 2),
    )
    return img


def _draw_usage_section(img: "Image.Image", sec: UsageSection, top: float) -> "Image.Image":
    from PIL import ImageDraw

    d = ImageDraw.Draw(img)
    ix0 = MARGIN + PAD
    ix1 = WIDTH - MARGIN - PAD
    iw = ix1 - ix0

    q_main, q_soft, q_border, q_ink = _quota_accent(sec.remaining_pct)
    time_left_pct = max(0.0, min(100.0, 100.0 - sec.time_elapsed_pct))
    delta = sec.remaining_pct - time_left_pct

    f_title = _font(700, 18, 24)
    f_range = _font(500, 11.5, 14)
    f_pill = _font(600, 10.5, 14)
    f_eyebrow = _font(600, 9.5, 14)
    f_hero_num = _font(700, 32, 32)
    f_hero_unit = _font(600, 16.5, 20)
    f_micro = _font(500, 11, 14)
    f_sec_hdr = _font(600, 9.5, 14)
    f_name = _font(500, 13, 14)
    f_name_over = _font(600, 13, 14)
    f_val = _font(600, 12.5, 14)
    f_val_over = _font(700, 12.5, 14)

    header_y = top + PAD
    d.text((_s(ix0), _s(header_y + 16)), safe(sec.title), font=f_title, fill=INK, anchor="ls")

    if sec.remaining_pct <= 0.005:
        pill_txt = "Depleted"
        pill_bg, pill_bd, pill_fg, dot_c = ROSE_SOFT, ROSE_BORDER, ROSE_INK, ROSE
    elif delta >= -2.0:
        pill_txt = "On pace"
        pill_bg, pill_bd, pill_fg, dot_c = q_soft, q_border, q_ink, q_main
    elif delta >= -10.0:
        pill_txt = "Ahead"
        pill_bg, pill_bd, pill_fg, dot_c = AMBER_SOFT, AMBER_BORDER, AMBER_INK, AMBER
    else:
        pill_txt = "Fast burn"
        pill_bg, pill_bd, pill_fg, dot_c = ROSE_SOFT, ROSE_BORDER, ROSE_INK, ROSE

    pw = _tw(f_pill, pill_txt) + 23
    ph = 22
    px0 = ix1 - pw
    py0 = header_y + 0.5
    d.rounded_rectangle(
        (_s(px0), _s(py0), _s(ix1), _s(py0 + ph)),
        radius=_s(ph / 2),
        fill=pill_bg,
        outline=pill_bd,
        width=max(1, SCALE // 2),
    )
    _draw_aa_dot(img, (px0 + 10.5) * SCALE, (py0 + ph / 2) * SCALE, 3.0 * SCALE, dot_c)
    d = ImageDraw.Draw(img)
    d.text((_s(px0 + 17.5), _s(py0 + ph / 2)), safe(pill_txt), font=f_pill, fill=pill_fg, anchor="lm")

    d.text((_s(ix0), _s(header_y + 35)), safe(sec.range), font=f_range, fill=MUTED, anchor="ls")

    # Dual Swiss Bento KPI Tiles
    kpi_y = header_y + 46
    kpi_h = 88
    gap = 10
    tile_w = (iw - gap) / 2
    t1_x0, t1_x1 = ix0, ix0 + tile_w
    t2_x0, t2_x1 = t1_x1 + gap, ix1

    for tx0, tx1 in ((t1_x0, t1_x1), (t2_x0, t2_x1)):
        d.rounded_rectangle(
            (_s(tx0), _s(kpi_y), _s(tx1), _s(kpi_y + kpi_h)),
            radius=_s(12),
            fill=TILE_BG,
            outline=TILE_BORDER,
            width=max(1, SCALE // 2),
        )

    hero_baseline = kpi_y + 56

    # Left tile: Quota Left
    d.text((_s(t1_x0 + 14), _s(kpi_y + 20)), "QUOTA LEFT", font=f_eyebrow, fill=MUTED, anchor="ls")
    num_str = _fmt_hero_pct(sec.remaining_pct)
    d.text((_s(t1_x0 + 14), _s(hero_baseline)), num_str, font=f_hero_num, fill=q_main, anchor="ls")
    nw = _tw(f_hero_num, num_str)
    d.text((_s(t1_x0 + 14 + nw + 0.5), _s(hero_baseline)), "%", font=f_hero_unit, fill=q_main, anchor="ls")
    pace_sign = "+" if delta >= 0 else ""
    d.text(
        (_s(t1_x0 + 14), _s(kpi_y + 76)),
        f"{pace_sign}{delta:.1f}% vs time pace",
        font=f_micro,
        fill=q_ink if delta >= -2.0 else ROSE_INK,
        anchor="ls",
    )

    # Right tile: Time Left
    d.text((_s(t2_x0 + 14), _s(kpi_y + 20)), "TIME LEFT", font=f_eyebrow, fill=MUTED, anchor="ls")
    parts = safe(sec.remaining_time).split()
    cx = t2_x0 + 14
    for idx, part in enumerate(parts):
        digits = "".join(c for c in part if c.isdigit() or c == ".")
        unit = "".join(c for c in part if not (c.isdigit() or c == "."))
        if digits:
            d.text((_s(cx), _s(hero_baseline)), digits, font=f_hero_num, fill=INK, anchor="ls")
            cx += _tw(f_hero_num, digits) + 1.0
        if unit:
            d.text((_s(cx), _s(hero_baseline)), unit, font=f_hero_unit, fill=MUTED if digits else INK, anchor="ls")
            cx += _tw(f_hero_unit, unit)
        if idx < len(parts) - 1:
            cx += 8
    d.text(
        (_s(t2_x0 + 14), _s(kpi_y + 76)),
        f"{sec.time_elapsed_pct:.0f}% of window elapsed",
        font=f_micro,
        fill=MUTED,
        anchor="ls",
    )

    # Pool Remaining Bar with Time-Left Pace Marker
    pace_y = kpi_y + kpi_h + 18
    label_cy = pace_y + 6.5
    d.text((_s(ix0), _s(label_cy)), "Pool remaining", font=f_micro, fill=INK_SUB, anchor="lm")

    leg_txt = f"Time left ({time_left_pct:.0f}%)"
    lw = _tw(f_micro, leg_txt)
    d.text((_s(ix1), _s(label_cy)), leg_txt, font=f_micro, fill=MUTED, anchor="rm")
    tx = ix1 - lw - 7
    d.rounded_rectangle(
        (_s(tx - 1.2), _s(label_cy - 4.5), _s(tx + 1.2), _s(label_cy + 4.5)),
        radius=_s(1),
        fill=INK,
    )

    bar_y = pace_y + 18
    bar_h = 10
    d.rounded_rectangle((_s(ix0), _s(bar_y), _s(ix1), _s(bar_y + bar_h)), radius=_s(bar_h / 2), fill=TRACK)
    if sec.remaining_pct > 0.005:
        fill_w = max(bar_h, iw * max(0.0, min(100.0, sec.remaining_pct)) / 100.0)
        d.rounded_rectangle(
            (_s(ix0), _s(bar_y), _s(ix0 + fill_w), _s(bar_y + bar_h)),
            radius=_s(bar_h / 2),
            fill=q_main,
        )
    mx = ix0 + iw * time_left_pct / 100.0
    d.rounded_rectangle(
        (_s(mx - 2.4), _s(bar_y - 3), _s(mx + 2.4), _s(bar_y + bar_h + 3)),
        radius=_s(2),
        fill=CARD_BG,
    )
    d.rounded_rectangle(
        (_s(mx - 1.2), _s(bar_y - 2), _s(mx + 1.2), _s(bar_y + bar_h + 2)),
        radius=_s(1),
        fill=INK,
    )
    d.text((_s(ix0), _s(bar_y + bar_h + 14)), "0%", font=f_eyebrow, fill=SCALE_MUTED, anchor="ls")
    d.text((_s(ix1), _s(bar_y + bar_h + 14)), "100%", font=f_eyebrow, fill=SCALE_MUTED, anchor="rs")

    if not sec.users:
        return img

    # Divider & Per-User Quota Grid
    div_y = pace_y + 46 + 14
    d.rectangle((_s(ix0), _s(div_y), _s(ix1), _s(div_y) + 1), fill=DIVIDER)

    users_hdr_y = div_y + 16
    users_start_y = users_hdr_y + 22
    row_h = 30

    name_col_w = 64
    pill_pad_x = 6
    val_col_w = 70
    bar_x0 = ix0 + name_col_w
    bar_x1 = ix1 - val_col_w - 10
    bar_span = bar_x1 - bar_x0

    max_scale = max(120.0, max((u.percent for u in sec.users), default=100.0) * 1.05)
    bench_x = bar_x0 + bar_span * (100.0 / max_scale)
    val_text_right = ix1 - pill_pad_x

    d.text((_s(ix0), _s(users_hdr_y + 9)), "MEMBER", font=f_sec_hdr, fill=MUTED, anchor="ls")
    d.text((_s(bench_x), _s(users_hdr_y + 9)), "100%", font=f_sec_hdr, fill=SCALE_MUTED, anchor="ms")
    d.text((_s(val_text_right), _s(users_hdr_y + 9)), "SHARE", font=f_sec_hdr, fill=MUTED, anchor="rs")

    guide_y0 = users_start_y + 3
    guide_y1 = users_start_y + len(sec.users) * row_h - 4
    d.rectangle((_s(bench_x), _s(guide_y0), _s(bench_x) + 1, _s(guide_y1)), fill=GUIDE_LINE)

    for i, u in enumerate(sec.users):
        ry = users_start_y + i * row_h
        cy = ry + row_h / 2
        nf = f_name_over if u.over else f_name
        d.text(
            (_s(ix0), _s(cy)),
            _fit(nf, u.name, name_col_w - 8),
            font=nf,
            fill=ROSE_INK if u.over else INK,
            anchor="lm",
        )
        uh = 7
        by0 = cy - uh / 2
        d.rounded_rectangle((_s(bar_x0), _s(by0), _s(bar_x1), _s(by0 + uh)), radius=_s(uh / 2), fill=TRACK)
        if u.percent > 0.005:
            fw = max(uh, bar_span * min(max_scale, u.percent) / max_scale)
            d.rounded_rectangle(
                (_s(bar_x0), _s(by0), _s(bar_x0 + fw), _s(by0 + uh)),
                radius=_s(uh / 2),
                fill=ROSE if u.over else USER_BAR,
            )
        d.rectangle((_s(bench_x), _s(by0 - 1.5), _s(bench_x) + 1, _s(by0 + uh + 1.5)), fill=GUIDE_NOTCH)

        if u.over:
            vw = _tw(f_val_over, u.value) + pill_pad_x * 2
            vh = 20
            vx0 = ix1 - vw
            vy0 = cy - vh / 2
            d.rounded_rectangle(
                (_s(vx0), _s(vy0), _s(ix1), _s(vy0 + vh)),
                radius=_s(6),
                fill=ROSE_SOFT,
                outline=ROSE_BORDER,
                width=max(1, SCALE // 2),
            )
            d.text((_s(val_text_right), _s(cy)), safe(u.value), font=f_val_over, fill=ROSE_INK, anchor="rm")
        else:
            d.text((_s(val_text_right), _s(cy)), safe(u.value), font=f_val, fill=INK_SUB, anchor="rm")

    if sec.hidden_users:
        hy = users_start_y + len(sec.users) * row_h + 10
        d.text((_s(ix0), _s(hy)), f"+{sec.hidden_users} more members not shown", font=f_micro, fill=MUTED, anchor="ls")

    return img


def _draw_cost_section(img: "Image.Image", sec: CostSection, top: float) -> "Image.Image":
    from PIL import ImageDraw

    d = ImageDraw.Draw(img)
    ix0 = MARGIN + PAD
    ix1 = WIDTH - MARGIN - PAD

    f_title = _font(700, 17, 24)
    f_period_cur = _font(600, 13.5, 14)
    f_period = _font(500, 13.5, 14)
    f_pill = _font(600, 10.5, 14)
    f_muted = _font(500, 12.5, 14)
    f_val = _font(700, 14.5, 16)

    y = top + PAD + 16
    d.text((_s(ix0), _s(y)), safe(sec.title), font=f_title, fill=INK, anchor="ls")
    y += 6

    if sec.warning:
        y += 22
        _draw_warn_icon(d, ix0, y)
        d.text((_s(ix0 + 16), _s(y)), safe(sec.warning), font=f_muted, fill=MUTED, anchor="ls")

    for i, period in enumerate(sec.periods):
        if i:
            y += 10
            d.rectangle((_s(ix0), _s(y), _s(ix1), _s(y) + 1), fill=DIVIDER)
            y += 6
        else:
            y += 14
        y += 14
        d.text(
            (_s(ix0), _s(y)),
            safe(period.range),
            font=f_period_cur if period.current else f_period,
            fill=INK if period.current else MUTED,
            anchor="ls",
        )
        rx = ix1
        if period.current:
            pw = _tw(f_pill, "Current") + 14
            ph = 18
            py0 = y - 14
            d.rounded_rectangle(
                (_s(ix1 - pw), _s(py0), _s(ix1), _s(py0 + ph)),
                radius=_s(ph / 2),
                fill=PILL_BLUE_BG,
                outline=PILL_BLUE_BORDER,
                width=max(1, SCALE // 2),
            )
            d.text((_s(ix1 - pw / 2), _s(py0 + ph / 2)), "Current", font=f_pill, fill=PILL_BLUE_INK, anchor="mm")
            rx = ix1 - pw - 8
        d.text((_s(rx), _s(y)), safe(period.duration), font=f_muted, fill=MUTED, anchor="rs")
        y += 4
        for line in period.lines:
            y += 24
            d.text((_s(ix0), _s(y)), safe(line.label), font=f_muted, fill=MUTED, anchor="ls")
            est_txt = f" / {safe(line.estimate)}"
            ew = _tw(f_muted, est_txt)
            d.text((_s(ix1), _s(y)), est_txt, font=f_muted, fill=MUTED, anchor="rs")
            d.text((_s(ix1 - ew), _s(y)), safe(line.value), font=f_val, fill=INK, anchor="rs")

    return img


def render_png(card: Card) -> bytes:
    from PIL import Image, ImageDraw

    heights = [
        _usage_height(sec) if isinstance(sec, UsageSection) else _cost_height(sec)
        for sec in card.sections
    ]
    total_h = MARGIN
    for i, h in enumerate(heights):
        if i:
            total_h += SECTION_GAP
        total_h += h
    if card.warnings:
        total_h += 8 + len(card.warnings) * 18
    total_h += MARGIN

    img = Image.new("RGBA", (_s(WIDTH), _s(total_h)), CANVAS_BG + (255,))
    y = float(MARGIN)
    for i, (sec, h) in enumerate(zip(card.sections, heights)):
        if i:
            y += SECTION_GAP
        img = _draw_card_shell(img, MARGIN, y, WIDTH - MARGIN, y + h)
        if isinstance(sec, UsageSection):
            img = _draw_usage_section(img, sec, y)
        else:
            img = _draw_cost_section(img, sec, y)
        y += h

    if card.warnings:
        d = ImageDraw.Draw(img)
        f_warn = _font(500, 12, 14)
        wy = y + 20
        for warning in card.warnings:
            _draw_warn_icon(d, MARGIN + 4, wy)
            d.text((_s(MARGIN + 20), _s(wy)), safe(warning), font=f_warn, fill=MUTED, anchor="ls")
            wy += 18

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=False, compress_level=6)
    return buf.getvalue()
