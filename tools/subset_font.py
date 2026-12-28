#!/usr/bin/env python3
"""Build the bundled Latin font (dev-time only; fontTools is not a runtime dep).

Inter 4.001 variable font (OFL 1.1), subset to ASCII, Latin-1, Latin Extended-A,
Greek, basic Cyrillic and a few punctuation marks. Digits are remapped in the cmap
to their tabular (tnum) glyphs so numbers line up without OpenType shaping (Pillow
BASIC layout). Stays variable: the renderer picks wght 400/700 at runtime via
Pillow's set_variation_by_axes. Writes Inter-Sub-VF.ttf + charset.txt.

usage: subset_font.py --inter /path/Inter-VariableFont_opsz,wght.ttf --out DIR
"""
import argparse, pathlib
from fontTools.ttLib import TTFont
from fontTools import subset

RANGES = [(0x20, 0x7E), (0xA0, 0x17F), (0x370, 0x3FF), (0x400, 0x45F)]
EXTRA = "·…→—–‘’“”•−×"

ap = argparse.ArgumentParser()
ap.add_argument("--inter", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)

font = TTFont(a.inter)
cmap = font.getBestCmap()
chars = sorted(c for c in {chr(c) for lo, hi in RANGES for c in range(lo, hi + 1)} | set(EXTRA) if ord(c) in cmap)
opts = subset.Options(); opts.layout_features = ["kern", "tnum"]; opts.hinting = False
opts.name_IDs = ["*"]; opts.notdef_outline = True
sub = subset.Subsetter(opts); sub.populate(unicodes=[ord(c) for c in chars]); sub.subset(font)
gsub = font["GSUB"].table; tnum = {}
for fr in gsub.FeatureList.FeatureRecord:
    if fr.FeatureTag == "tnum":
        for li in fr.Feature.LookupListIndex:
            for st in gsub.LookupList.Lookup[li].SubTable:
                st = getattr(st, "ExtSubTable", st); tnum.update(getattr(st, "mapping", {}) or {})
n = 0
for t in font["cmap"].tables:
    if t.isUnicode():
        for cp in range(0x30, 0x3A):
            g = t.cmap.get(cp)
            if g in tnum:
                t.cmap[cp] = tnum[g]; n += 1
font.save(out / "Inter-Sub-VF.ttf")
(out / "charset.txt").write_text("".join(chars), encoding="utf-8")
print(len(chars), "chars;", n, "digit cmap entries -> tnum")
