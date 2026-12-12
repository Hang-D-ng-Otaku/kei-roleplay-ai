import asyncio
import re

import aiohttp

import config
import gender_memory
import outfits
import scenes
import sensei_status
from client import db
from logger import logger
from wiki_tool import WIKI_TOOL_SCHEMA, tool_read_wiki


def _run_ddgs_search(query: str, max_results: int = 5):
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS

    with DDGS() as ddgs:
        results = list(ddgs.text(query, max_results=max_results))
    return results


async def tool_web_search(query: str, max_results: int = 5) -> str:
    logger.info("Tool web_search: query=%r max_results=%s", query, max_results)
    try:
        results = await asyncio.to_thread(_run_ddgs_search, query, max_results)
    except Exception as e:
        logger.exception("Tool web_search lỗi với query=%r", query)
        return f"[Lỗi tìm kiếm: {e}]"

    if not results:
        return "Không tìm thấy kết quả nào."

    lines = []
    for i, r in enumerate(results, 1):
        title = r.get("title", "")
        href = r.get("href") or r.get("link", "")
        body = r.get("body", "")
        lines.append(f"{i}. {title}\n{href}\n{body}")
    return "\n\n".join(lines)


async def tool_web_crawl(url: str) -> str:
    if not re.match(r"^https?://", url):
        url = "https://" + url
    jina_url = f"https://r.jina.ai/{url}"
    headers = {}
    if config.JINA_API_KEY:
        headers["Authorization"] = f"Bearer {config.JINA_API_KEY}"

    logger.info("Tool web_crawl: url=%r", url)
    try:
        timeout = aiohttp.ClientTimeout(total=25)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(jina_url, headers=headers) as resp:
                text = await resp.text()
                if resp.status != 200:
                    logger.warning("Tool web_crawl trả về status %s cho url=%r", resp.status, url)
                    return f"[Lỗi crawl ({resp.status}): {text[:300]}]"
                return text[:6000]
    except Exception as e:
        logger.exception("Tool web_crawl lỗi với url=%r", url)
        return f"[Lỗi crawl: {e}]"


async def tool_search_history(
    author_id: int, query: str = None, scope: str = "all", channel_id: int = None, guild_id: int = None,
    channel_name: str = None, guild_name: str = None, limit: int = 10,
) -> str:
    filter_channel_id = channel_id if scope == "channel" else None
    filter_guild_id = guild_id if scope == "guild" else None
    logger.info(
        "Tool search_history: author_id=%s query=%r scope=%s channel_name=%r guild_name=%r limit=%s",
        author_id, query, scope, channel_name, guild_name, limit,
    )
    rows = await db.search_global_history(
        author_id, query=query, channel_id=filter_channel_id, guild_id=filter_guild_id,
        channel_name=channel_name, guild_name=guild_name, limit=limit,
    )
    if not rows:
        return "Không tìm thấy gì trong lịch sử trò chuyện trước đây."

    lines = [
        f"[{r['created_at']} | #{r.get('channel_name') or '?'} @ {r.get('guild_name') or 'DM'}] ({r['role']}) {r['content']}"
        for r in rows
    ]
    return "\n".join(lines)


OUTFIT_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "set_outfit",
        "description": "Đổi trang phục Kei. 'outfit' là enum các bộ có sẵn (preset + bộ tự chọn của user, cập nhật realtime). Muốn tạo/sửa bộ tự chọn: bỏ trống 'outfit', dùng 'name' + 'description'; nếu 'name' đã có sẽ SỬA bộ đó thay vì tạo trùng. 'description' phải là TOÀN BỘ bộ đồ hiện tại sau thay đổi (phần giữ nguyên + phần mới), không chỉ phụ kiện vừa thêm.",
        "parameters": {
            "type": "object",
            "properties": {
                "outfit": {
                    "type": "string",
                    "enum": ["uniform", "uniform_cat", "maid_classic", "maid_anime", "unarmed", "prototype", "amas"],
                    "description": "Bộ có sẵn để mặc (xem enum).",
                },
                "name": {
                    "type": "string",
                    "description": "Tên bộ tự chọn khi tạo/sửa. Không dùng khi đã chọn 'outfit'.",
                },
                "description": {
                    "type": "string",
                    "description": "Mô tả bộ tự chọn khi tạo/sửa. Phải ghi TOÀN BỘ bộ đồ hiện tại, không chỉ một phụ kiện.",
                },
            },
            "required": [],
        },
    },
}

async def refresh_outfit_schema(uid):
    """Cập nhật enum 'outfit' theo preset + bộ tự chọn hiện có của user."""
    OUTFIT_TOOL_SCHEMA["function"]["parameters"]["properties"]["outfit"]["enum"] = await outfits.available_outfits(uid)


SCENE_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "scene_set",
        "description": (
            "Đổi scene hiện tại của kênh. mode='preset' để chọn preset/custom (xem enum 'preset'); "
            "mode='temp' để đặt cảnh tạm với 'description' là TOÀN BỘ mô tả scene hiện tại "
            "(địa điểm, thời gian, không khí, ánh sáng, âm thanh, người/NPC, đồ vật, trạng thái). "
            "Chỉ gọi khi scene thay đổi thật; không xuất tag scene trong câu trả lời."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["preset", "temp"],
                    "description": "preset = dùng preset/custom có sẵn; temp = cảnh tạm tự mô tả.",
                },
                "preset": {
                    "type": "string",
                    "enum": list(scenes.PRESETS.keys()),
                    "description": "Preset scene khi mode='preset'. Enum cập nhật realtime theo kênh.",
                },
                "description": {
                    "type": "string",
                    "description": "Mô tả TOÀN BỘ scene khi mode='temp', không chỉ phần vừa đổi.",
                },
            },
            "required": ["mode"],
        },
    },
}

SCENE_RESET_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "scene_reset",
        "description": "Xoá scene hiện tại của kênh, quay về trạng thái chưa đặt scene.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


async def refresh_scene_schema(channel_id):
    """Cập nhật enum 'preset' theo preset + custom scene hiện có của kênh."""
    try:
        values = await scenes.available_scene_values(channel_id)
    except Exception:
        values = list(scenes.PRESETS.keys())
    SCENE_TOOL_SCHEMA["function"]["parameters"]["properties"]["preset"]["enum"] = values or list(scenes.PRESETS.keys())


TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Tìm tin tức, sự kiện mới hoặc dữ liệu chưa rõ trên internet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Từ khóa tìm kiếm."},
                    "max_results": {"type": "integer", "description": "Số kết quả (mặc định 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_crawl",
            "description": "Đọc toàn bộ nội dung văn bản của 1 trang web.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL cần đọc."}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_memory",
            "description": "Cập nhật bộ nhớ về user. Khi đổi tên: lưu add='Sensei nickname: <tên>' hoặc 'Kei nickname: <tên>', xóa tên cũ ở remove trong cùng lượt. Khi user nói rõ mình là Sensei hoặc KHÔNG phải Sensei: thêm add='Sensei confirmed: true' hoặc 'Sensei confirmed: false' và luôn thêm 'Sensei confirmed:' vào remove để thay marker cũ. Khi user TỰ NÓI RÕ giới tính của mình: gọi ngay với add='Giới tính: Nam' hoặc 'Giới tính: Nữ'; nếu user nói không rõ/không muốn lưu thì remove='Giới tính:'. TUYỆT ĐỐI không suy giới tính từ tên, ngoại hình, cách viết hay lore nhân vật khác.",
            "parameters": {
                "type": "object",
                "properties": {
                    "add": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ghi nhớ mới ngắn gọn.",
                    },
                    "remove": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Từ khóa khớp để xóa ghi nhớ cũ.",
                    },
                },
                "required": [],
            },
        },
    },
#    {
#        "type": "function",
#        "function": {
#            "name": "increase_output_tokens",
#            "description": "Tăng giới hạn output lượt kế nếu 512 token không đủ trả lời dài.",
#            "parameters": {
#                "type": "object",
#                "properties": {
#                    "max_tokens": {
#                        "type": "integer",
#                        "description": "Giới hạn output mới (vd: 16384, 32768).",
#                    }
#                },
#                "required": ["max_tokens"],
#            },
#        },
#    },
    {
        "type": "function",
        "function": {
            "name": "search_history",
            "description": "Tìm trong lịch sử chat cũ/ngoài kênh với Sensei.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Từ khóa tìm kiếm (bỏ trống = lấy tin gần nhất).",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["all", "channel", "guild"],
                        "description": "Phạm vi: 'all' (mặc định), 'channel', 'guild'.",
                    },
                    "channel_name": {
                        "type": "string",
                        "description": "Tên kênh cụ thể.",
                    },
                    "guild_name": {
                        "type": "string",
                        "description": "Tên server cụ thể.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Số kết quả tối đa (mặc định 10).",
                    },
                },
                "required": [],
            },
        },
    },
    OUTFIT_TOOL_SCHEMA,
    SCENE_TOOL_SCHEMA,
    SCENE_RESET_TOOL_SCHEMA,
    WIKI_TOOL_SCHEMA,
    {
        "type": "function",
        "function": {
            "name": "set_action_style",
            "description": "Bật/tắt kiểu mô tả hành động/cử chỉ bằng *...* trong câu trả lời. Gọi khi Sensei yêu cầu bật/tắt action hoặc đổi cách viết hành động.",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "true = bật *action*, false = tắt.",
                    }
                },
                "required": ["enabled"],
            },
        },
    },
]

async def execute_tool_call(name: str, args: dict, author_id: int, channel_id: int = None, guild_id: int = None) -> str:
    logger.info("Execute tool '%s' cho author_id=%s args=%s", name, author_id, args)
    if name == "web_search":
        return await tool_web_search(args.get("query", ""), int(args.get("max_results", 5) or 5))
    if name == "web_crawl":
        return await tool_web_crawl(args.get("url", ""))
    if name == "update_memory":
        add = args.get("add") or []
        remove = args.get("remove") or []
        if isinstance(add, str):
            add = [add]
        if isinstance(remove, str):
            remove = [remove]
        # Tương thích ngược nếu model vẫn gọi với memory_text kiểu cũ
        legacy_text = args.get("memory_text", "").strip()
        if legacy_text:
            add = [*add, legacy_text]

        if not add and not remove:
            return "Không có nội dung để cập nhật."

        from affection import special

        relationship_touched = any(special.is_relationship_item(r) for r in remove)
        gender_touched = False
        gender_value = None
        prepared_add = []
        for note in add:
            if gender_memory.is_gender_line(note):
                gender_touched = True
                gender_value = gender_memory.normalize(note)
                continue
            if special.is_relationship_item(note):
                err, normalized = special.validate(author_id, special.extract_value(note))
                if err:
                    return err
                prepared_add.append(special.memory_line(normalized))
                relationship_touched = True
                if not any(special.is_relationship_item(r) for r in remove):
                    remove = [*remove, "Relationship:"]
            else:
                prepared_add.append(note)
        if any(gender_memory.is_gender_keyword(r) for r in remove):
            gender_touched = True
            if not prepared_add:
                gender_value = None
        add = prepared_add

        new_memory = await db.apply_memory_diff(author_id, add=add, remove=remove)
        if gender_touched:
            new_memory = await db.set_gender_memory(author_id, gender_value)
        if relationship_touched:
            special.invalidate(author_id)
        try:
            import memories
            await memories.sync_memory_milestones(author_id)
        except Exception:
            logger.exception("Không ghi được confession/relationship milestone cho user=%s", author_id)
        logger.info(
            "Đã cập nhật memory (diff) cho author_id=%s: add=%s remove=%s", author_id, add, remove
        )
        # Marker Sensei confirmed là nội bộ, không trả về cho model đọc.
        display_memory = sensei_status.strip(new_memory)
        return f"Đã cập nhật ghi nhớ.\n\nGhi nhớ hiện tại:\n{display_memory or '(trống)'}"
    if name == "increase_output_tokens":
        return "Đã tăng giới hạn output cho lượt kế tiếp."
    if name == "set_outfit":
        return await outfits.tool_set_outfit(author_id, args)
    if name == "scene_set":
        if channel_id is None:
            return "[Không xác định được kênh để đổi scene]"
        return await scenes.tool_set_scene(channel_id, args)
    if name == "scene_reset":
        if channel_id is None:
            return "[Không xác định được kênh để xoá scene]"
        return await scenes.tool_reset_scene(channel_id)
    if name == "read_wiki":
        return await tool_read_wiki(args.get("file", ""))
    if name == "set_action_style":
        enabled = bool(args.get("enabled"))
        await db.set_setting(author_id, config.ACTION_STYLE_SETTING_KEY, "1" if enabled else "0")
        return "Đã bật *action*." if enabled else "Đã tắt *action*."
    if name == "search_history":
        return await tool_search_history(
            author_id,
            query=args.get("query") or None,
            scope=args.get("scope", "all"),
            channel_id=channel_id,
            guild_id=guild_id,
            channel_name=args.get("channel_name") or None,
            guild_name=args.get("guild_name") or None,
            limit=int(args.get("limit", 10) or 10),
        )
    logger.warning("Model gọi tool không tồn tại: %r", name)
    return f"[Không có tool tên '{name}']"
