"""Marker nội bộ: user tự xác nhận là Sensei hay không.

Marker chỉ dùng ở tầng code, bị strip khỏi memory trước khi đưa vào prompt.
"""

import re

_RE = re.compile(
    r"^\s*[-*•]?\s*Sensei\s+confirmed\s*:\s*(true|false|yes|no|1|0)\s*$",
    re.IGNORECASE,
)


def parse(memory: str) -> bool | None:
    """Trả về True/False nếu có marker, None nếu chưa xác nhận. Marker cuối thắng."""
    status = None
    for line in (memory or "").splitlines():
        match = _RE.match(line)
        if not match:
            continue
        status = match.group(1).lower() in ("true", "yes", "1")
    return status


def strip(memory: str) -> str:
    """Bỏ các dòng marker khỏi memory trước khi gửi model."""
    lines = [line for line in (memory or "").splitlines() if not _RE.match(line)]
    return "\n".join(lines).strip()
