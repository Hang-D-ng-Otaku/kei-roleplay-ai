import asyncio

import config
import intimacy
import memories
import outfits
from affection import affection
from affection import mood as mood_mod
from client import client_ai, db
from logger import logger
from model import split_reasoning
import retry_policy
from personalization import (
    personalization_format_retry_prompt,
    project_personalization_guide,
    validate_personalization_output,
)
from prompts import get_memory_reflection_system_prompt


def _render_transcript_for_reflection(messages: list) -> str:
    lines = []
    for message in messages:
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        content = message.get("content")
        if isinstance(content, list):
            text_bits = [
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            ]
            content = " ".join(text for text in text_bits if text).strip()
            if any(
                isinstance(item, dict) and item.get("type") == "image_url"
                for item in message.get("content", [])
            ):
                content = (content + " [kèm ảnh]").strip()
        else:
            content = (content or "").strip()

        if content:
            lines.append(content if role == "user" else f"Kei: {content}")

    return "\n".join(lines).strip()


async def _apply_personalization_output(
    content: str,
    author,
    allow_h_preference: bool,
    mood_already_applied: bool,
    is_dm: bool,
    turn_id,
) -> bool:
    validated = validate_personalization_output(
        content,
        allow_h_preference=allow_h_preference,
    )
    if validated is None:
        return False

    updated_guide, mood_tag, wake = validated
    if mood_tag and not mood_already_applied:
        affection.parse_and_apply_mood_tag(
            mood_tag,
            user_id=author.id,
            scope={"is_dm": is_dm},
            turn_id=turn_id,
        )
        logger.info("Reflection applied hidden mood tag for author_id=%s", author.id)

    if wake and mood_mod.is_sleeping():
        mood_mod.wake()
        logger.info("Reflection applied hidden wake tag for author_id=%s", author.id)

    if updated_guide is not None:
        await db.set_personalization(author.id, updated_guide)
        logger.info("Reflection updated personalization for author_id=%s", author.id)
    elif not mood_tag or mood_already_applied:
        logger.debug("Reflection found no personalization or mood update for author_id=%s", author.id)

    return True


async def reflect_and_update_memory(
    channel_id: int,
    author,
    messages_with_reply: list,
    allow_h_preference: bool = False,
    mood_already_applied: bool = False,
    scene_outfit_already_applied: bool = False,
    is_dm: bool = False,
    turn_id=None,
):
    try:
        transcript = _render_transcript_for_reflection(messages_with_reply)
        if not transcript:
            return

        global_rows = await db.get_global_history(author.id, limit=config.GLOBAL_HISTORY_LIMIT)
        global_transcript = _render_transcript_for_reflection(global_rows)
        current_memory = project_personalization_guide(
            await db.get_personalization(author.id),
            allow_h_preference=allow_h_preference,
        )
        user_content = (
            f"[Hướng dẫn cá nhân hóa hiện có về {author.display_name}]:\n"
            f"{current_memory or '(chưa có gì)'}\n\n"
            f"[Lịch sử trò chuyện dài hạn (gộp mọi kênh/DM)]:\n"
            f"{global_transcript or '(chưa có)'}\n\n"
            f"[Đoạn hội thoại gần đây]:\n{transcript}\n\n"
            "[Mood của lượt trả lời chính đã được cập nhật: "
            f"{'có' if mood_already_applied else 'không'}]\n"
            "[Trang phục của lượt trả lời chính đã được cập nhật: "
            f"{'có' if scene_outfit_already_applied else 'không'}]\n"
            f"[Trang phục theo cảnh hiện tại]:\n"
            f"{outfits.scene_prompt_block(channel_id) or '(chưa có)'}\n"
            f"[Đang ngủ: {'có' if mood_mod.is_sleeping() else 'không'}]"
        )
        if not current_memory.strip():
            user_content = (
                "[BẮT BUỘC] Guide hiện có đang trống; phải tạo guide mới đủ các section, KHÔNG được xuất '-'.\n\n"
                + user_content
            )
        messages = [
            {
                "role": "system",
                "content": get_memory_reflection_system_prompt(allow_h_preference),
            },
            {"role": "user", "content": user_content},
        ]

        for attempt in range(2):
            logger.info(
                "Reflection calling model for author_id=%s (timeout=%ss, max_tokens=%s)",
                author.id,
                config.REFLECTION_TIMEOUT_SECONDS,
                config.REFLECTION_MAX_TOKENS,
            )
            response = await retry_policy.run_with_retry(
                lambda: asyncio.wait_for(
                    client_ai.chat.completions.create(
                        model=config.REFLECTION_MODEL_NAME,
                        messages=messages,
                        temperature=0.5,
                        max_tokens=config.REFLECTION_MAX_TOKENS,
                    ),
                    timeout=config.REFLECTION_TIMEOUT_SECONDS,
                ),
                label=f"reflection author={author.id}",
            )
            clean_content, _ = split_reasoning(response.choices[0].message.content)
            clean_content = clean_content.strip()

            # Lưới an toàn: chỉ áp dụng tag trang phục khi lượt chính không xuất tag.
            # <outfit_scene> là override tạm; <outfit_reset/> có thể đưa preset về default.
            # Nếu lượt chính đã cập nhật, chỉ strip tag lạ.
            clean_content, _scene_tagged = await outfits.apply_scene_outfit_tags(
                clean_content,
                channel_id,
                turn_id=turn_id,
                apply=not scene_outfit_already_applied,
                uid=author.id,
            )
            if _scene_tagged:
                logger.info(
                    "Reflection %s scene outfit for channel=%s turn=%s",
                    "ignored" if scene_outfit_already_applied else "updated",
                    channel_id,
                    turn_id,
                )

            # Reflection chỉ được bổ sung tag thiếu trong NSFW; SFW bỏ qua.
            if allow_h_preference:
                try:
                    await intimacy.record_tags(
                        author.id, channel_id, turn_id, clean_content, source="reflection"
                    )
                    await memories.sync_intimacy_milestones(author.id)
                except Exception:
                    logger.exception("Reflection không ghi được intimacy cho author_id=%s", author.id)
            clean_content = intimacy.strip_tags(clean_content)
            if not clean_content:
                return

            if await _apply_personalization_output(
                clean_content,
                author,
                allow_h_preference,
                mood_already_applied,
                is_dm,
                turn_id,
            ):
                return

            if attempt == 0:
                logger.warning(
                    "Reflection output had invalid format; retrying for author_id=%s",
                    author.id,
                )
                messages.extend([
                    {"role": "assistant", "content": clean_content},
                    {
                        "role": "user",
                        "content": personalization_format_retry_prompt(allow_h_preference),
                    },
                ])
                continue

            logger.warning(
                "Ignoring invalid personalization output after retry for author_id=%s:\n%s",
                author.id,
                clean_content,
            )
    except Exception:
        logger.exception(
            "Reflection memory failed for author_id=%s channel_id=%s",
            author.id,
            channel_id,
        )
