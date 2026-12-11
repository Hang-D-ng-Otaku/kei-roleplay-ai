import re


_H_PREFERENCE_RE = re.compile(
    r"^\*{0,2}H-Preference\*{0,2}(?:\s*[—:-]\s*|\s+)(.*)$",
    re.IGNORECASE,
)
_BASE_SECTIONS = ("Pacing", "Language", "Tone")

# Cụm mô tả nhịp/cảm xúc của một scene đang diễn ra, không phải sở thích ổn định.
# Nếu reflection nhét mấy cụm này vào Pacing/Language/Tone, bỏ qua bản cập nhật
# để guide không bị nhiễm style của cảnh hiện tại.
_TRANSIENT_SCENE_STYLE_RE = re.compile(
    r"(đứt quãng|hơi thở (?:dồn dập|nóng hổi)|nóng hổi|thở dốc|phục tùng|áp đảo|"
    r"tập trung (?:vào )?(?:cảm giác )?xúc giác|kháng cự bằng lời|run rẩy|đỏ bừng)",
    re.IGNORECASE,
)


def _has_transient_scene_style(content: str) -> bool:
    for line in (content or "").splitlines():
        text = line.strip().strip("`")
        if not re.match(r"^\*{0,2}(Pacing|Language|Tone)\*{0,2}(?:\s*[—:-]|\s+)", text, re.IGNORECASE):
            continue
        if _TRANSIENT_SCENE_STYLE_RE.search(text):
            return True
    return False


def personalization_format_retry_prompt(allow_h_preference: bool = False) -> str:
    expected_sections = ("Pacing", "Language", "Tone", "H-Preference") if allow_h_preference else (
        "Pacing", "Language", "Tone"
    )
    sections = ", ".join(expected_sections)
    return (
        "Câu trả lời trước chưa đúng định dạng. Hãy dùng nội dung đó làm bản nháp: giữ lại thông tin "
        "cá nhân hóa hợp lệ và chỉ sửa định dạng, không phân tích lại từ đầu. Tuân theo hướng dẫn hệ thống "
        "và chỉ xuất đúng một dòng cho mỗi section theo thứ tự: "
        f"{sections}. Mỗi dòng bắt đầu bằng tên section, theo sau là dấu `—`. "
        "Viết 1-3 câu tiếng Việt cho mỗi section; không dùng markdown, dòng trống hay lời giải thích. "
        + (
            "Nếu không có thông tin H-Preference rõ ràng, ghi `H-Preference — null`. "
            if allow_h_preference else ""
        )
        + "Nếu ĐÃ CÓ guide và không có thông tin mới cần lưu, xuất '-' trước; nếu guide hiện có là '(chưa có gì)', BẮT BUỘC xuất đủ các section, KHÔNG xuất '-'. Có thể thêm một dòng mood tag riêng "
        "ở cuối nếu mood của lượt này cần cập nhật."
    )


def _ensure_h_preference_null(content: str) -> str:
    """Bảo đảm guide có dòng H-Preference (nullable).

    Nếu model chính từ chối / bỏ trống phần H, tự điền `H-Preference — null`
    thay vì để format hỏng. Chỉ can thiệp khi 3 section gốc đã có đủ.
    """
    lines = [line.strip().strip("`") for line in (content or "").splitlines() if line.strip()]
    if not lines or lines == ["-"]:
        return "\n".join(lines)

    base_patterns = [
        re.compile(rf"^\*{{0,2}}{re.escape(name)}\*{{0,2}}(?:\s|—|:)", re.IGNORECASE)
        for name in _BASE_SECTIONS
    ]
    if not all(any(pattern.match(line) for line in lines) for pattern in base_patterns):
        return "\n".join(lines)

    for index, line in enumerate(lines):
        match = _H_PREFERENCE_RE.match(line)
        if match:
            if not match.group(1).strip().strip("`").strip():
                lines[index] = "H-Preference — null"
            return "\n".join(lines)

    lines.append("H-Preference — null")
    return "\n".join(lines)


def project_personalization_guide(content: str, allow_h_preference: bool = False) -> str:
    """Return only sections allowed for the current conversation context."""
    allowed = {"Pacing", "Language", "Tone"}
    if allow_h_preference:
        allowed.add("H-Preference")
    lines = []
    for raw_line in (content or "").splitlines():
        line = raw_line.strip().strip("`")
        if not line:
            continue
        section_match = re.match(r"^\**([A-Za-z-]+)\**(?:\s*[—:-]|\s+)", line)
        if section_match and section_match.group(1) in allowed:
            lines.append(line)
    return "\n".join(lines)


def validate_personalization_guide(content: str, allow_h_preference: bool = False) -> str | None:
    if allow_h_preference:
        content = _ensure_h_preference_null(content)
    lines = [line.strip().strip("`") for line in (content or "").splitlines() if line.strip()]
    expected = ("Pacing", "Language", "Tone", "H-Preference") if allow_h_preference else (
        "Pacing", "Language", "Tone"
    )
    if len(lines) != len(expected):
        return None

    section_indexes = []
    for section_name in expected:
        matches = [
            index for index, line in enumerate(lines)
            if re.match(rf"^\*{{0,2}}{re.escape(section_name)}\*{{0,2}}(?:\s|—|:)", line)
        ]
        if len(matches) != 1:
            return None
        section_indexes.append(matches[0])

    if section_indexes != sorted(section_indexes):
        return None
    joined = "\n".join(lines)
    if _has_transient_scene_style(joined):
        return None
    return joined


_MOOD_OUTPUT_TAG_RE = re.compile(
    r"(?m)^[ \t]*(<mood>[^<>\r\n]*</mood>)[ \t]*$",
    re.IGNORECASE,
)
_WAKE_OUTPUT_TAG_RE = re.compile(
    r"(?m)^[ \t]*(<wake\s*/>|<wake>\s*</wake>)[ \t]*$",
    re.IGNORECASE,
)


def validate_personalization_output(
    content: str,
    allow_h_preference: bool = False,
) -> tuple[str | None, str | None, bool] | None:
    mood_tags = list(_MOOD_OUTPUT_TAG_RE.finditer(content or ""))
    if len(mood_tags) > 1:
        return None
    wake_tags = list(_WAKE_OUTPUT_TAG_RE.finditer(content or ""))
    if len(wake_tags) > 1:
        return None

    guide_content = _MOOD_OUTPUT_TAG_RE.sub("", content or "")
    guide_content = _WAKE_OUTPUT_TAG_RE.sub("", guide_content).strip()
    if re.search(r"</?(?:mood|wake)\b", guide_content, re.IGNORECASE):
        return None

    if not guide_content and not wake_tags:
        return None
    if guide_content in ("", "-"):
        updated_guide = None
    else:
        updated_guide = validate_personalization_guide(
            guide_content,
            allow_h_preference=allow_h_preference,
        )
        if updated_guide is None:
            return None

    mood_tag = mood_tags[0].group(1) if mood_tags else None
    return updated_guide, mood_tag, bool(wake_tags)
