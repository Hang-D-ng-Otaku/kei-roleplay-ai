"""Footer thong ke tang/giam gan vao reply, va chuyen nguoc lai thanh tag khi doc history."""
import re

import config

MOOD_EMOJI = {
    "joy": "😊", "warmth": "🫶", "excitement": "✨", "sadness": "😢", "anger": "😠",
    "anxiety": "😟", "surprise": "😮", "fatigue": "😴", "curiosity": "🤔",
}
REL_EMOJI = {
    "trust": "🤝", "respect": "🫡", "tension": "⚡", "playfulness": "😜", "ease": "😌", "openness": "🫂",
}
PREFIX = "-# "
_SHOCKED_RE = re.compile(r"^😱\s+Shocked:\s*(?P<reason>.+)$")
_SHOCKED_MAX = 400
FOOTER_RE = re.compile(r"^-# (?P<body>[^\n]*)$", re.MULTILINE)
_ITEM_RE = re.compile(r"^(?P<emoji>\S+)\s+(?P<name>.+?)\s+(?P<val>[+-]?\d+(?:\.\d+)?)$")


# Footer hiển thị theo đơn vị tag (vd joy+8), còn _stats lưu intensity (0.08).
_MOOD_UNIT = float(config.EMO_UNIT)
_REL_UNIT = float(config.REL_UNIT)
_TINY = 0.005          # intensity nhỏ hơn nửa đơn vị tag -> bỏ
_TINY_UNIT = 0.5       # nửa đơn vị tag


def _fmt(value):
    return f"{value:+g}"


def _units(value, unit):
    return round(float(value) / unit, 2) if unit else float(value)


def build(stats, include_nsfw: bool = True):
    if not stats:
        return ""
    parts = []
    if include_nsfw and stats.get("lust"):
        parts.append(f"🔥 Lust {_fmt(int(stats['lust']))}")
    bond = stats.get("bond")
    if bond is not None and abs(float(bond)) >= _TINY:
        parts.append(f"❤️ Bond {_fmt(round(float(bond), 2))}")
    shocked = (stats.get("shocked") or "").strip()
    for key, val in (stats.get("mood") or {}).items():
        if key == "surprise" and shocked:
            continue
        if val is None:
            continue
        units = _units(val, _MOOD_UNIT)
        if abs(units) >= _TINY_UNIT:
            parts.append(f"{MOOD_EMOJI.get(key, '•')} {key.capitalize()} {_fmt(units)}")
    for key, val in (stats.get("rel") or {}).items():
        if val is None:
            continue
        units = _units(val, _REL_UNIT)
        if abs(units) >= _TINY_UNIT:
            parts.append(f"{REL_EMOJI.get(key, '•')} {key.capitalize()} {_fmt(units)}")
    arousal = stats.get("arousal")
    if include_nsfw and arousal is not None and abs(float(arousal)) >= _TINY:
        parts.append(f"🥵 Arousal {_fmt(round(float(arousal), 2))}")
    if shocked:
        parts.append(f"😱 Shocked: {shocked}")
    return PREFIX + " · ".join(parts) if parts else ""


def _sanitize_reason(text):
    return " ".join(str(text).replace("<", "").replace(">", "").split())[:_SHOCKED_MAX]


def _parse_body(body):
    bond, arousal, lust = 0.0, 0.0, 0
    mood, rel, shocked = {}, {}, ""
    for part in body.split(" · "):
        shocked_match = _SHOCKED_RE.match(part.strip())
        if shocked_match:
            shocked = _sanitize_reason(shocked_match.group("reason"))
            continue
        match = _ITEM_RE.match(part.strip())
        if not match:
            return None
        name = match.group("name").strip().lower()
        value = float(match.group("val"))
        if name == "bond":
            bond = value if abs(value) >= _TINY else 0.0
        elif name == "arousal":
            arousal = value if abs(value) >= _TINY else 0.0
        elif name.startswith("lust"):
            lust = int(value)
        elif name in MOOD_EMOJI:
            if abs(value) >= _TINY_UNIT:
                mood[name] = value
        elif name in REL_EMOJI:
            if abs(value) >= _TINY_UNIT:
                rel[name] = value
        else:
            return None
    tags = ""
    if bond:
        tags += f"<bond>{_fmt(bond)}</bond>"
    if mood:
        tags += "<mood>" + " ".join(f"{k}{_fmt(v)}" for k, v in mood.items()) + "</mood>"
    if rel:
        tags += "<rel>" + " ".join(f"{k}{_fmt(v)}" for k, v in rel.items()) + "</rel>"
    if arousal:
        tags += f'<arousal_change amount="{_fmt(arousal)}"/>'
    if lust:
        tags += f'<lust_change amount="{lust:+d}"/>'
    if shocked:
        tags += f"<shocked>{shocked}</shocked>"
    return tags


def footer_to_tags(text):
    def _repl(match):
        tags = _parse_body(match.group("body"))
        return tags if tags else match.group(0)

    return FOOTER_RE.sub(_repl, text)
