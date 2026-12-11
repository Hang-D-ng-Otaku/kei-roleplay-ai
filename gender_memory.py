"""Giới tính của user được lưu như một dòng memory chuẩn.

Không dùng bảng hay setting riêng. Mọi chỗ đọc/ghi giới tính đều đi qua module
này để tránh trùng dòng và để "không rõ" xóa dòng cũ.
"""

import re

GENDER_MALE = "male"
GENDER_FEMALE = "female"

GENDER_LABELS = {
    GENDER_MALE: "Nam",
    GENDER_FEMALE: "Nữ",
}

_GENDER_LINE_RE = re.compile(
    r"^\s*[-*•]?\s*(?:giới\s*tính|gioi\s*tinh|gender)\s*[:：]\s*(.*?)\s*$",
    re.IGNORECASE,
)
_GENDER_WORD_RE = re.compile(
    r"giới\s*tính|gioi\s*tinh|\bgender\b",
    re.IGNORECASE,
)

_MALE_VALUES = {
    "nam", "male", "m", "boy", "man", "trai", "con trai", "đàn ông", "dan ong",
}
_FEMALE_VALUES = {
    "nữ", "nu", "female", "f", "girl", "woman", "gái", "con gái", "con gai",
    "phụ nữ", "phu nu", "đàn bà", "dan ba",
}
_UNKNOWN_VALUES = {
    "", "không rõ", "khong ro", "unknown", "không xác định", "khong xac dinh",
    "chưa rõ", "chua ro", "none", "null", "bí mật", "bi mat",
}


def is_gender_line(text: str) -> bool:
    return bool(_GENDER_LINE_RE.match((text or "").strip()))


def is_gender_keyword(text: str) -> bool:
    return bool(_GENDER_WORD_RE.search((text or "").strip()))


def normalize(value: str | None) -> str | None:
    """Trả về 'male' / 'female' / None (không rõ hoặc không hợp lệ)."""
    text = (value or "").strip().lower()
    match = _GENDER_LINE_RE.match(text)
    if match:
        text = match.group(1).strip().lower()
    text = re.sub(r"\s+", " ", text).strip(" .,;:-")
    if text in _UNKNOWN_VALUES:
        return None
    if text in _MALE_VALUES:
        return GENDER_MALE
    if text in _FEMALE_VALUES:
        return GENDER_FEMALE
    return None


def parse(memory: str) -> str | None:
    """Đọc dòng giới tính cuối cùng trong memory. Không có = None."""
    value = None
    for line in (memory or "").splitlines():
        if is_gender_line(line):
            value = normalize(line)
    return value


def strip(memory: str) -> str:
    """Bỏ mọi dòng giới tính khỏi memory."""
    lines = [
        line for line in (memory or "").splitlines()
        if line.strip() and not is_gender_line(line)
    ]
    return "\n".join(lines).strip()


def canonical_line(value: str | None) -> str:
    normalized = normalize(value)
    if not normalized:
        return ""
    return f"- Giới tính: {GENDER_LABELS[normalized]}"


def upsert(memory: str, value: str | None) -> str:
    """Thay dòng giới tính cũ bằng dòng chuẩn. None = xóa dòng."""
    lines = [
        line for line in (memory or "").splitlines()
        if line.strip() and not is_gender_line(line)
    ]
    line = canonical_line(value)
    if line:
        lines.append(line)
    return "\n".join(lines).strip()
