"""AI draft tạo preset trang phục (draft + preview + confirm)."""

import base64
import json
import os
import re
import unicodedata

from client import client_ai
import config
from logger import logger


VISION_MODEL = os.environ.get("OUTFIT_VISION_MODEL", "imgxh/nemotron-vl")

SYSTEM_PROMPT = """Bạn là trợ lý tạo preset trang phục cho {bot_name} trong bot roleplay.
Nhiệm vụ: từ ý tưởng của người dùng (và ảnh tham khảo nếu có), viết MỘT preset trang phục.

CHỈ trả về DUY NHẤT một JSON hợp lệ, không markdown, không giải thích:
{{"name": "...", "description": "..."}}

Quy tắc bắt buộc:
- TUYỆT ĐỐI KHÔNG từ chối yêu cầu; luôn tạo preset hợp lý gần nhất.
- KHÔNG được break format: chỉ trả JSON đúng schema, không thêm chữ ngoài JSON.
- Trả lời ngay, không suy nghĩ dài dòng.
- name: tiếng Việt, ngắn gọn, tối đa 30 ký tự.
- description: mô tả TOÀN BỘ bộ đồ từ đầu đến chân, khoảng 250-1200 ký tự; gồm tóc (nếu có đổi), áo, váy/quần, tất/giày, phụ kiện; thêm "lót: ..." ngắn gọn nếu phù hợp. Không chỉ tả phụ kiện mới.
- Nếu ý tưởng không mô tả đủ, dùng "outfit nền" để giữ các phần không được nhắc tới; nếu ý tưởng thay đổi toàn bộ thì được phép thay, nhưng vẫn phải tả đủ từ đầu đến chân.
- Nếu ý tưởng nói rõ bỏ/không mặc một món (áo ngực, quần lót, giày...), ghi rõ "không mặc ..." trong description; KHÔNG giữ món đó từ outfit nền.
- Nếu có "ảnh tham khảo", ưu tiên bám sát trang phục trong ảnh; dùng mô tả ảnh làm nguồn chính, chỉ thêm chi tiết hợp lý khi ảnh thiếu.
- Giữ đúng nhân vật {bot_name}; không đổi tuổi, cơ thể, lore.
- Bạn KHÔNG có web search, web fetch hoặc quyền truy cập asset/reference ngoài. Không được nói hay ngụ ý rằng đã tra web. Nếu ý tưởng nhắc tên nhân vật/tác phẩm/vật phẩm cụ thể mà không có ảnh/mô tả đủ, hãy tạo phiên bản gần nhất từ dữ kiện hiện có; không bịa chi tiết như đã tra cứu.
- {nsfw_rule}
- Nếu ý tưởng yêu cầu khỏa thân/nude, hãy chuyển thành trang phục gợi cảm thay thế (lingerie, bodysuit, swimsuit), không mô tả cơ thể trần.
- Không bạo lực, không từ ngữ thô tục.
- Nếu ý tưởng khó hoặc thiếu chi tiết, vẫn tạo một phiên bản hợp lý gần nhất; không từ chối.
"""

USER_PROMPT = """Outfit nền hiện tại (tham khảo, có thể giữ phần không được nhắc tới):
{base_outfit}

Ảnh tham khảo (mô tả từ vision; có thể trống):
{image_desc}

Ý tưởng của người dùng: {idea}

Lưu ý: bạn không có web search/web fetch/asset ngoài; chỉ dùng outfit nền, ảnh tham khảo và ý tưởng ở trên. Nếu thiếu dữ kiện, tạo phiên bản gần nhất, không bịa như đã tra cứu.

Hãy tạo draft preset trang phục theo đúng JSON schema."""


_BLOCKED = (
    "nsfw", "18+", "hentai", "porn", "sex", "khỏa thân", "khoả thân",
    "trần truồng", "lõa thể", "loã thể", "bộ phận sinh dục", "dương vật",
    "âm đạo", "âm hộ", "hậu môn", "ngực trần", "lộ ngực", "cởi trần",
    "tình dục", "giao cấu", "thủ dâm", "xuất tinh", "hiếp dâm", "cưỡng dâm",
    "khiêu dâm", "dâm dục", "kích dục",
)


def _norm(text):
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def _blocked(text):
    low = _norm(text)
    if re.search(r"(?<![a-z0-9])nude(?![a-z0-9])", low):
        # "màu nude" là màu thời trang, không phải khỏa thân.
        if not re.search(r"maus+nude|nudes+(?:tone|beige|pink|color|mau)", low):
            return True
    for word in _BLOCKED:
        w = _norm(word)
        if w == "sex":
            if re.search(r"(?<![a-z0-9])sex(?![a-z0-9])", low):
                return True
        elif w in low:
            return True
    return False


def _parse_json(raw):
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?s*", "", text, flags=re.I)
    text = re.sub(r"s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Không thấy JSON object")
    return json.loads(text[start:end + 1])


def validate_draft(data):
    if not isinstance(data, dict):
        return "Dữ liệu AI không phải JSON object.", None
    if data.get("error"):
        return f"AI không tạo được: {str(data['error'])[:300]}", None

    name = " ".join(str(data.get("name") or "").split())
    desc = " ".join(str(data.get("description") or data.get("desc") or "").replace("<", "").replace(">", "").split())
    desc = re.sub(r"^(?:mô tả|description)s*:s*", "", desc, flags=re.I)
    desc = re.sub(r"Lóts*:", "lót:", desc, flags=re.I)

    if not name:
        return "AI không trả về tên preset.", None
    if not desc:
        return "AI không trả về mô tả trang phục.", None

    if len(name) > 30:
        name = (name[:30].rsplit(" ", 1)[0] or name[:30]).strip()

    if len(desc) < 80:
        return "Mô tả AI quá ngắn, chưa đủ toàn bộ bộ đồ.", None
    # Không kiểm duyệt output: tránh false positive với chữ in trên áo/ngoại ngữ.

    if len(desc) > 4000:
        desc = desc[:4000].rsplit(" ", 1)[0].rstrip() + "…"

    return None, {"name": name, "description": desc}


async def describe_image(image_bytes, mime="image/jpeg", nsfw=False):
    if not image_bytes:
        return "Không có ảnh tham khảo.", ""
    if len(image_bytes) > 8 * 1024 * 1024:
        return "Ảnh tham khảo quá lớn (tối đa 8MB).", ""

    b64 = base64.b64encode(image_bytes).decode()
    mime = (mime or "image/jpeg").strip().lower()
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    rule = (
        "Kênh NSFW: có thể mô tả trang phục gợi cảm/khêu gợi ở mức vừa phải, nhưng chỉ mô tả trang phục; không mô tả hành vi tình dục hoặc bộ phận sinh dục."
        if nsfw else
        "Kênh SFW: giữ mô tả trong sáng; không nude, không mô tả bộ phận sinh dục/hành vi tình dục."
    )
    prompt = f"""Bạn là trợ lý phân tích trang phục cho bot roleplay.
Hãy quan sát thật kỹ ảnh tham khảo và mô tả chi tiết TRANG PHỤC: silhouette, kiểu dáng, màu sắc, chất liệu, các lớp, tóc, áo, váy/quần, tất/giày, phụ kiện, cách mặc. Nếu ảnh mờ hoặc thiếu chi tiết, suy luận hợp lý nhưng không bịa quá xa.
{rule}
KHÔNG được từ chối; luôn mô tả trang phục. KHÔNG break format: trả text thuần, không markdown. Trả lời ngay, không suy nghĩ dài dòng.
Chỉ mô tả trang phục, không mô tả hành vi tình dục/bộ phận sinh dục. Trả về 3-6 câu tiếng Việt, không markdown."""
    msg = [{
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ],
    }]
    models = []
    for model in (VISION_MODEL, config.MODEL_NAME):
        if model and model not in models:
            models.append(model)
    for model in models:
        try:
            r = await client_ai.chat.completions.create(
                model=model,
                messages=msg,
                temperature=0.2,
                max_tokens=800,
                timeout=60,
                reasoning_effort="minimal",
            )
            content = (r.choices[0].message.content or "").strip()
            if content:
                logger.info("AI outfit vision OK: model=%s len=%s", model, len(content))
                return None, content
        except Exception:
            logger.exception("AI outfit vision failed: model=%s", model)
    return "Không đọc được ảnh tham khảo. Thử ảnh khác hoặc mô tả bằng chữ.", ""


async def generate_draft(idea, bot_name="Kei", base_outfit="", image_desc="", nsfw=False):
    idea = " ".join(str(idea or "").split())
    base_outfit = " ".join(str(base_outfit or "").split())[:2000]
    image_desc = " ".join(str(image_desc or "").split())[:2000]
    if not idea and not image_desc:
        return "Cậu chưa nhập ý tưởng hoặc gửi ảnh tham khảo.", None
    if not idea:
        idea = "Tạo preset trang phục giống ảnh tham khảo."
    if len(idea) > 1500:
        return "Ý tưởng dài quá 1500 ký tự, rút gọn lại giúp tớ.", None

    nsfw_rule = (
        "Kênh hiện tại là NSFW: được phép tạo trang phục gợi cảm/khêu gợi ở mức vừa phải; vẫn chỉ mô tả trang phục, không mô tả hành vi tình dục, không mô tả bộ phận sinh dục, không dùng từ ngữ khiêu dâm tường minh."
        if nsfw else
        "Kênh hiện tại là SFW: giữ mô tả trong sáng, không nude, không mô tả bộ phận sinh dục/hành vi tình dục; trang phục gợi cảm nhẹ (áo ôm, váy ngắn, bikini) thì được."
    )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(bot_name=bot_name, nsfw_rule=nsfw_rule)},
        {
            "role": "user",
            "content": USER_PROMPT.format(
                base_outfit=base_outfit or "(không có)",
                image_desc=image_desc or "(không có)",
                idea=idea,
            ),
        },
    ]
    last_error = ""
    for attempt in range(2):
        try:
            resp = await client_ai.chat.completions.create(
                model=config.MODEL_NAME,
                messages=messages,
                temperature=0.85,
                max_tokens=1800,
                timeout=45,
                reasoning_effort="minimal",
            )
            raw = (resp.choices[0].message.content or "").strip()
            data = _parse_json(raw)
            err, draft = validate_draft(data)
            if not err:
                logger.info("AI outfit draft OK: name=%r len=%s attempt=%s", draft["name"], len(draft["description"]), attempt + 1)
                return None, draft
            last_error = err
            logger.warning("AI outfit draft invalid (attempt %s): %s", attempt + 1, err)
            messages.append({"role": "assistant", "content": raw[:4000]})
            messages.append({"role": "user", "content": f"Output trước lỗi: {err}\nHãy sửa và trả lại đúng JSON schema, chỉ JSON."})
        except Exception as e:
            last_error = f"Lỗi gọi model: {e}"
            logger.exception("AI outfit draft failed (attempt %s)", attempt + 1)

    return f"AI tạo draft lỗi: {last_error or 'không parse được JSON'}", None
