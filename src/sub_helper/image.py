"""Pillow renderer for the /usage and /cost cards.

Deterministic: no clock, no randomness, fixed fonts and sizes, PNG written
without metadata. Same Card + same Pillow build -> same bytes.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import ImageDraw, ImageFont

from sub_helper.card import Card, CostSection, UsageSection

SCALE = 2
WIDTH = 400
MARGIN = 14
PAD = 14
RADIUS = 14
BAR_H = 8
FONT_DIR = Path(__file__).resolve().parent / "fonts"

BG = (237, 241, 245)
CARD = (255, 255, 255)
INK = (24, 28, 33)
MUTED = (104, 112, 122)
TRACK = (226, 231, 237)
DIVIDER = (232, 236, 241)
GREEN = (34, 160, 92)
AMBER = (224, 150, 20)
ORANGE = (236, 104, 36)
RED = (214, 48, 49)
USER = (78, 96, 120)
PILL = (232, 240, 254)
PILL_INK = (52, 84, 200)

VALUE_TEMPLATE = "000.00%"
VALUE_GAP = 7.5


def _s(v: float) -> int:
    return int(round(v * SCALE))


@lru_cache(maxsize=None)
def _font(bold: bool, size: int) -> "ImageFont.FreeTypeFont":
    from PIL import ImageFont

    font = ImageFont.truetype(str(FONT_DIR / "Inter-Sub-VF.ttf"), _s(size), layout_engine=ImageFont.Layout.BASIC)
    font.set_variation_by_axes([14, 700 if bold else 400])
    return font


@lru_cache(maxsize=1)
def _charset() -> frozenset[str]:
    return frozenset((FONT_DIR / "charset.txt").read_text(encoding="utf-8"))


def drawable(char: str) -> bool:
    return char in _charset()


def safe(text: str) -> str:
    return "".join(c if drawable(c) else "?" for c in text if c != "\ufe0f")


def _quota_color(p: float) -> tuple[int, int, int]:
    if p >= 90:
        return RED
    if p >= 75:
        return ORANGE
    if p >= 50:
        return AMBER
    return GREEN


def _value_col_w() -> float:
    return _font(True, 14).getlength(VALUE_TEMPLATE) / SCALE + VALUE_GAP


class _Pen:
    def __init__(self, draw: "ImageDraw.ImageDraw | None") -> None:
        self.d = draw
        self.y = 0.0

    def text(self, x: float, y: float, s: str, font, fill, anchor: str = "ls") -> None:
        if self.d:
            self.d.text((_s(x), _s(y)), safe(s), font=font, fill=fill, anchor=anchor)

    def width(self, s: str, font) -> float:
        return font.getlength(safe(s)) / SCALE

    def rrect(self, box, r, fill) -> None:
        if self.d:
            x0, y0, x1, y1 = box
            self.d.rounded_rectangle((_s(x0), _s(y0), _s(x1), _s(y1)), radius=_s(r), fill=fill)

    def bar(self, x0, y0, x1, pct, color, marker=None) -> None:
        h = BAR_H
        self.rrect((x0, y0, x1, y0 + h), h / 2, TRACK)
        p = max(0.0, min(100.0, pct))
        if round(p, 2) > 0:
            w = max(h, (x1 - x0) * p / 100)
            self.rrect((x0, y0, x0 + w, y0 + h), h / 2, color)
        if marker is not None and self.d:
            m = x0 + (x1 - x0) * max(0.0, min(100.0, marker)) / 100
            self.d.rectangle((_s(m) - _s(1), _s(y0 - 3), _s(m) + _s(1) - 1, _s(y0 + h + 3)), fill=INK)

    def warn_icon(self, x, baseline, size=11) -> None:
        if self.d:
            top = baseline - size
            pts = [(x + size / 2, top), (x + size, baseline), (x, baseline)]
            self.d.polygon([(_s(a), _s(b)) for a, b in pts], fill=AMBER)
            f = _font(True, 8)
            self.d.text((_s(x + size / 2), _s(baseline - 1)), "!", font=f, fill=CARD, anchor="ms")

    def fit(self, s: str, font, max_w: float) -> str:
        if self.width(s, font) <= max_w:
            return s
        while s and self.width(s + "…", font) > max_w:
            s = s[:-1]
        return s + "…"


def _usage_section(pen: _Pen, sec: UsageSection, x0: float, x1: float) -> None:
    top = pen.y
    ix0, ix1 = x0 + PAD, x1 - PAD
    y = top + PAD + 15
    pen.text(ix0, y, sec.title, _font(True, 16), INK)
    pen.text(ix1, y, sec.range, _font(False, 13), MUTED, anchor="rs")
    y += 10
    for m in sec.meters:
        y += 20
        pen.text(ix0, y, m.label, _font(False, 13), MUTED)
        dw = pen.width(m.detail, _font(False, 13))
        pen.text(ix1, y, m.detail, _font(False, 13), MUTED, anchor="rs")
        color = _quota_color(m.percent)
        pen.text(ix1 - dw - 10, y, m.value, _font(True, 15), color, anchor="rs")
        y += 8
        pen.bar(ix0, y, ix1, m.percent, color, marker=m.pace)
        y += BAR_H + 15
        pen.text(ix0, y, m.time_note, _font(False, 12), MUTED)
    if sec.users:
        y += 12
        if pen.d:
            pen.d.rectangle((_s(ix0), _s(y), _s(ix1) - 1, _s(y) + max(1, _s(0.5)) - 1), fill=DIVIDER)
        y += 4
        name_w = 80
        val_w = _value_col_w()
        vf = _font(True, 14)
        for u in sec.users:
            y += 22
            f = _font(False, 14)
            pen.text(ix0, y, pen.fit(u.name, f, name_w - 4), f, INK)
            pen.text(ix1, y, u.value, vf, RED if u.over else INK, anchor="rs")
            bar_x1 = ix1 - max(val_w, pen.width(u.value, vf) + VALUE_GAP)
            pen.bar(ix0 + name_w, y - 9, bar_x1, u.percent, USER)
        if sec.hidden_users:
            y += 20
            pen.text(ix0, y, f"+{sec.hidden_users} more users not shown", _font(False, 12), MUTED)
    y += PAD
    pen.y = y


def _cost_section(pen: _Pen, sec: CostSection, x0: float, x1: float) -> None:
    top = pen.y
    ix0, ix1 = x0 + PAD, x1 - PAD
    y = top + PAD + 15
    pen.text(ix0, y, sec.title, _font(True, 16), INK)
    if sec.warning:
        y += 24
        pen.warn_icon(ix0, y)
        pen.text(ix0 + 16, y, sec.warning, _font(False, 13), MUTED)
    for i, p in enumerate(sec.periods):
        y += 12
        if i and pen.d:
            pen.d.rectangle((_s(ix0), _s(y - 4), _s(ix1) - 1, _s(y - 4) + 1), fill=DIVIDER)
        y += 16
        pen.text(ix0, y, p.range, _font(True if p.current else False, 14), INK if p.current else MUTED)
        rx = ix1
        if p.current:
            f = _font(True, 11)
            w = pen.width("Current", f) + 12
            pen.rrect((ix1 - w, y - 13, ix1, y + 4), 8.5, PILL)
            pen.text(ix1 - w / 2, y - 0.5, "Current", f, PILL_INK, anchor="ms")
            rx = ix1 - w - 8
        pen.text(rx, y, p.duration, _font(False, 13), MUTED, anchor="rs")
        for line in p.lines:
            y += 22
            pen.text(ix0, y, line.label, _font(False, 13), MUTED)
            ef = _font(False, 13)
            ew = pen.width(f" / {line.estimate}", ef)
            pen.text(ix1, y, f" / {line.estimate}", ef, MUTED, anchor="rs")
            pen.text(ix1 - ew, y, line.value, _font(True, 15), INK, anchor="rs")
    y += PAD
    pen.y = y


def _layout(pen: _Pen, card: Card) -> float:
    x0, x1 = MARGIN, WIDTH - MARGIN
    pen.y = MARGIN
    for sec in card.sections:
        start = pen.y
        measure = _Pen(None)
        measure.y = start
        (_usage_section if isinstance(sec, UsageSection) else _cost_section)(measure, sec, x0, x1)
        pen.rrect((x0, start, x1, measure.y), RADIUS, CARD)
        pen.y = start
        (_usage_section if isinstance(sec, UsageSection) else _cost_section)(pen, sec, x0, x1)
        pen.y += 10
    for w in card.warnings:
        pen.y += 16
        pen.warn_icon(x0 + 2, pen.y)
        pen.text(x0 + 18, pen.y, w, _font(False, 13), MUTED)
    return pen.y + MARGIN - 10 + (6 if card.warnings else 0)


def render_png(card: Card) -> bytes:
    from PIL import Image, ImageDraw

    height = _layout(_Pen(None), card)
    img = Image.new("RGB", (_s(WIDTH), _s(height)), BG)
    _layout(_Pen(ImageDraw.Draw(img)), card)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False, compress_level=6)
    return buf.getvalue()
