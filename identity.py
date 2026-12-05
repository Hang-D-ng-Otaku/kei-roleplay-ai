import os

import config


def is_identity_file(filename: str) -> bool:
    return os.path.splitext((filename or "").lower())[1] in config.IDENTITY_FILE_EXTENSIONS


def normalize_identity(text: str) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) > config.MAX_IDENTITY_CHARS:
        cleaned = cleaned[:config.MAX_IDENTITY_CHARS] + "\n...[đã cắt bớt do quá dài]..."
    return cleaned


async def read_identity_attachment(attachment) -> str:
    if not is_identity_file(getattr(attachment, "filename", "")):
        raise ValueError("Chỉ hỗ trợ file .txt, .md hoặc .markdown.")
    raw = await attachment.read()
    return normalize_identity(raw.decode("utf-8", errors="replace"))
