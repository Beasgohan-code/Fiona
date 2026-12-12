"""Unicode text styles for the lightweight font-styler command."""
from __future__ import annotations

import string

_ASCII_UPPER = string.ascii_uppercase
_ASCII_LOWER = string.ascii_lowercase
_ASCII_DIGITS = string.digits


def _range(start: int, length: int) -> str:
    return "".join(chr(start + offset) for offset in range(length))


def _mapping(upper: str = "", lower: str = "", digits: str = "") -> dict[int, str]:
    mapping = {}
    for source, target in ((_ASCII_UPPER, upper), (_ASCII_LOWER, lower), (_ASCII_DIGITS, digits)):
        if target and len(source) != len(target):
            raise ValueError("a font mapping must provide one glyph for every supported character")
        mapping.update({ord(original): styled for original, styled in zip(source, target)})
    return mapping


_italic_lower = list(_range(0x1D44E, 26))
_italic_lower[7] = "ℎ"  # Unicode's legacy italic small h lives outside the math block.

_STYLE_MAPS = {
    "bold": _mapping(_range(0x1D400, 26), _range(0x1D41A, 26), _range(0x1D7CE, 10)),
    "italic": _mapping(_range(0x1D434, 26), "".join(_italic_lower)),
    "bold_italic": _mapping(_range(0x1D468, 26), _range(0x1D482, 26)),
    "script": _mapping(
        "𝒜ℬ𝒞𝒟ℰℱ𝒢ℋℐ𝒥𝒦ℒℳ𝒩𝒪𝒫𝒬ℛ𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵",
        "𝒶𝒷𝒸𝒹ℯ𝒻ℊ𝒽𝒾𝒿𝓀𝓁𝓂𝓃ℴ𝓅𝓆𝓇𝓈𝓉𝓊𝓋𝓌𝓍𝓎𝓏",
    ),
    "bold_script": _mapping(
        "𝓐𝓑𝓒𝓓𝓔𝓕𝓖𝓗𝓘𝓙𝓚𝓛𝓜𝓝𝓞𝓟𝓠𝓡𝓢𝓣𝓤𝓥𝓦𝓧𝓨𝓩",
        "𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃",
    ),
    "fraktur": _mapping(
        "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ",
        "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷",
    ),
    "double": _mapping(
        "𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ",
        "𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫",
        "𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡",
    ),
    "sans": _mapping(_range(0x1D5A0, 26), _range(0x1D5BA, 26), _range(0x1D7E2, 10)),
    "sans_bold": _mapping(_range(0x1D5D4, 26), _range(0x1D5EE, 26), _range(0x1D7EC, 10)),
    "monospace": _mapping(_range(0x1D670, 26), _range(0x1D68A, 26), _range(0x1D7F6, 10)),
    "fullwidth": {
        **{ord(char): chr(ord(char) + 0xFEE0) for char in string.punctuation + string.ascii_letters + string.digits},
        ord(" "): "　",
    },
    "circled": _mapping(
        "ⒶⒷⒸⒹⒺⒻⒼⒽⒾⒿⓀⓁⓂⓃⓄⓅⓆⓇⓈⓉⓊⓋⓌⓍⓎⓏ",
        "ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩ",
    ) | {ord(char): styled for char, styled in zip(_ASCII_DIGITS, "⓪①②③④⑤⑥⑦⑧⑨")},
    "small_caps": _mapping(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
    ),
}

STYLE_LABELS = {
    "bold": "Bold",
    "italic": "Italic",
    "bold_italic": "Bold italic",
    "script": "Script",
    "bold_script": "Bold script",
    "fraktur": "Fraktur",
    "double": "Double-struck",
    "sans": "Sans serif",
    "sans_bold": "Sans bold",
    "monospace": "Monospace",
    "fullwidth": "Full width",
    "circled": "Circled",
    "small_caps": "Small caps",
}

STYLE_ALIASES = {
    "bolditalic": "bold_italic",
    "bold-italic": "bold_italic",
    "boldscript": "bold_script",
    "bold-script": "bold_script",
    "double_struck": "double",
    "double-struck": "double",
    "mono": "monospace",
    "monospaced": "monospace",
    "wide": "fullwidth",
    "smallcaps": "small_caps",
    "small-caps": "small_caps",
}


def apply_style(text: str, style: str) -> str:
    """Apply a named Unicode mapping while leaving unsupported glyphs intact."""
    normalized = str(style or "").strip().casefold()
    normalized = STYLE_ALIASES.get(normalized, normalized)
    mapping = _STYLE_MAPS.get(normalized)
    if mapping is None:
        raise ValueError(f"unknown font style: {style}")
    return str(text or "").translate(mapping)
