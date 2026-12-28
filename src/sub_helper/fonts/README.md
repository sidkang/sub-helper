# Bundled font

`Inter-Sub-VF.ttf` is a subset of Inter 4.001 (variable, axes opsz/wght), SIL Open Font
License 1.1 (`OFL.txt`). Modified only by subsetting to `charset.txt` (ASCII, Latin-1,
Latin Extended-A, Greek, basic Cyrillic, a few punctuation marks; 528 chars) and by
pointing the digit cmap entries at Inter's tabular-figure glyphs, so numbers line up
without OpenType shaping. The renderer selects wght 400/700 at runtime. Rebuild with
`tools/subset_font.py` (fontTools, dev-time only).

Characters outside `charset.txt` are drawn as `?`. A user name with no drawable
character at all is shown as `user #<user_id>`; the text reply keeps the real name.
