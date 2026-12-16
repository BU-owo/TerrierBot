"""Build the fallback fonts quoteCog uses for characters DejaVu doesn't have
(kaomoji pieces like ツ ಠ ︵ ༼ ꒰, etc.). Not imported by the bot; run it only
to regenerate assets/fonts/fallback/.

Needs fontTools (not a bot dependency):

    python3 -m venv /tmp/ftvenv && /tmp/ftvenv/bin/pip install fonttools
    /tmp/ftvenv/bin/python scripts/build_quote_fonts.py <dir with the Noto sources>

Sources, all from https://github.com/google/fonts/tree/main/ofl (SIL OFL 1.1):
    notosansjp/NotoSansJP[wght].ttf
    notosans/NotoSans[wdth,wght].ttf
    notosanskannada/NotoSansKannada[wdth,wght].ttf
    notosansthai/NotoSansThai[wdth,wght].ttf
    notoseriftibetan/NotoSerifTibetan[wght].ttf
    notosansyi/NotoSansYi-Regular.ttf
    notosanscanadianaboriginal/NotoSansCanadianAboriginal[wght].ttf

Variable fonts are pinned to static weights, and the big ones are subset to
just the ranges kaomoji draw from, so the repo doesn't carry ~15 MB of fonts.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

OUT = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "fallback"

# Japanese font: kana, CJK punctuation, full/halfwidth forms, the vertical/
# small form variants (︵ ﹏), Hangul compatibility jamo (ㅅ ㅂ), plus the
# handful of kanji that show up in kaomoji. Full CJK ideographs would be
# ~4 MB per weight; add ranges here if quoting CJK text becomes a thing.
JP_RANGES = [
    (0x3000, 0x303F),  # CJK symbols & punctuation
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x3130, 0x318F),  # Hangul compatibility jamo
    (0x31F0, 0x31FF),  # Katakana phonetic extensions
    (0xFE30, 0xFE4F),  # CJK compatibility forms
    (0xFE50, 0xFE6F),  # Small form variants
    (0xFF00, 0xFFEF),  # Halfwidth & fullwidth forms
]
JP_EXTRA = "益彡皿口凸卍工艸冂乂丶丿亠人入八冖几凵刀力勹匕十卜厂厶又囗土夕大女子宀寸小尢尸山川巛己巾干幺广廴廾弋弓彐彳心戈戸手支文斗斤方日月木欠止歹殳母比毛氏气水火爪父爻片牛犬玄玉瓜瓦甘生用田疋白皮目矛矢石示禸禾穴立竹米糸缶网羊羽老而耳聿肉臣自至臼舌舛舟艮色虍虫血行衣西見角言谷豆豕豸貝赤走足身車辛辰辵邑酉釆里金長門阜隶隹雨青非面革韋韭音頁風飛食首香馬骨高髟鬥鬯鬲鬼魚鳥鹵鹿麦麻黄黍黒黹黽鼎鼓鼠鼻齊歯龍亀龠"

# (source file, output name, weights, "jp" / list of (lo, hi) ranges / None for everything)
BUILDS = [
    ("NotoSansJP[wght].ttf", "NotoSansJP-kaomoji", (400, 700), "jp"),
    # Only the bits DejaVu is thin on: modifier letters (˶ ˘), combining marks,
    # phonetic extensions (ᵔ ᴗ ᵕ).
    ("NotoSans[wdth,wght].ttf", "NotoSans-marks", (400,), [(0x02B0, 0x036F), (0x1D00, 0x1DFF)]),
    ("NotoSansKannada[wdth,wght].ttf", "NotoSansKannada", (400,), None),
    ("NotoSansThai[wdth,wght].ttf", "NotoSansThai", (400,), None),
    # Only Tibetan's punctuation/marks block (the ༼ ༽ brackets kaomoji use);
    # the full font is ~700 KB of stacked-consonant ligatures.
    ("NotoSerifTibetan[wght].ttf", "NotoSerifTibetan-marks", (400,), [(0x0F00, 0x0F3F)]),
    # Yi radicals (the ꒰ ꒱ brackets) plus the one syllable kaomoji use (ꈍ).
    ("NotoSansYi-Regular.ttf", "NotoSansYi-kaomoji", (400,), [(0xA490, 0xA4CF), (0xA20D, 0xA20D)]),
    ("NotoSansCanadianAboriginal[wght].ttf", "NotoSansCanadianAboriginal", (400,), None),
]
WEIGHT_NAMES = {400: "Regular", 700: "Bold"}


def _jp_unicodes() -> list[int]:
    cps = {cp for lo, hi in JP_RANGES for cp in range(lo, hi + 1)}
    cps.update(ord(c) for c in JP_EXTRA)
    return sorted(cps)


def build(src_dir: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for src, name, weights, ranges in BUILDS:
        for weight in weights:
            font = TTFont(src_dir / src)
            if "fvar" in font:
                axes = {a.axisTag: a for a in font["fvar"].axes}
                pin = {}
                if "wght" in axes:
                    pin["wght"] = weight
                if "wdth" in axes:
                    pin["wdth"] = 100
                font = instancer.instantiateVariableFont(font, pin)

            options = subset.Options()
            options.layout_features = ["*"]
            options.name_IDs = ["*"]
            options.notdef_outline = True
            options.drop_tables += ["STAT"]
            subsetter = subset.Subsetter(options)
            if ranges == "jp":
                subsetter.populate(unicodes=_jp_unicodes())
            elif ranges is not None:
                subsetter.populate(unicodes=[cp for lo, hi in ranges for cp in range(lo, hi + 1)])
            else:
                subsetter.populate(unicodes=list(font.getBestCmap().keys()))
            subsetter.subset(font)

            out = OUT / f"{name}-{WEIGHT_NAMES[weight]}.ttf"
            font.save(out)
            print(f"{out.name}: {out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]))
