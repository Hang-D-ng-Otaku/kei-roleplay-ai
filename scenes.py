"""Scene memory theo kênh + panel quản lý scene."""

import json
import time
import unicodedata
import uuid
from pathlib import Path

import discord

from client import db

SETTING_KEY = "scene:state"
MAX_CUSTOM, MAX_NAME, MAX_DESC, MAX_SELECT = 10, 40, 1200, 25
PANEL_COLOR = 0x8AB4F8

PRESETS = json.loads(
    (Path(__file__).parent / "scenes" / "presets.json").read_text(encoding="utf-8")
)


def sanitize(text, limit=MAX_DESC):
    text = str(text or "").replace("<", "").replace(">", "")
    return " ".join(text.split())[:limit].strip()


def _key(text):
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    return " ".join(
        "".join(c for c in text if unicodedata.category(c) != "Mn").lower().split()
    )


def _default_state():
    return {"current": {"type": "unset"}, "custom": []}


def _clean_state(state):
    if not isinstance(state, dict):
        state = {}
    custom = []
    for item in (state.get("custom") if isinstance(state.get("custom"), list) else [])[:MAX_CUSTOM]:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        name = sanitize(item.get("name"), MAX_NAME)
        desc = sanitize(item.get("desc"))
        if cid and name and desc:
            custom.append({"id": cid, "name": name, "desc": desc, "created_at": item.get("created_at") or 0})
    current = state.get("current") if isinstance(state.get("current"), dict) else {"type": "unset"}
    return {"current": current, "custom": custom}


async def get_state(channel_id):
    if channel_id is None:
        return _default_state()
    raw = await db.get_channel_setting(int(channel_id), SETTING_KEY)
    try:
        state = json.loads(raw) if raw else {}
    except Exception:
        state = {}
    return _clean_state(state)


async def save_state(channel_id, state):
    if channel_id is None:
        return
    await db.set_channel_setting(
        int(channel_id),
        SETTING_KEY,
        json.dumps(_clean_state(state), ensure_ascii=False, separators=(",", ":")),
    )


def resolve_state(state):
    cur = (state or {}).get("current") or {}
    if cur.get("type") == "temp":
        desc = sanitize(cur.get("desc"))
        if desc:
            return {"label": "Cảnh tạm", "desc": desc, "source": "temp", "key": None, "id": None}
    if cur.get("type") == "custom":
        cid = str(cur.get("id") or "")
        for item in (state or {}).get("custom", []):
            if item["id"] == cid:
                return {"label": item["name"], "desc": item["desc"], "source": "custom", "key": None, "id": cid}
    if cur.get("type") == "preset" and cur.get("key") in PRESETS:
        p = PRESETS[cur["key"]]
        return {"label": p["name"], "desc": p["desc"], "source": "preset", "key": cur["key"], "id": None}
    return {"label": "Chưa đặt", "desc": "", "source": "unset", "key": None, "id": None}


def find_preset(text):
    n = _key(text)
    for key, preset in PRESETS.items():
        if n and n in (_key(key), _key(preset["name"])):
            return key
    return None


def find_custom(state, text):
    n = _key(text)
    for item in (state or {}).get("custom", []):
        if n in (_key(item["id"]), _key(item["name"])):
            return item
    return None


async def set_preset(channel_id, key, allow_locked=False):
    preset = PRESETS.get(key)
    if not preset:
        return "Preset không tồn tại.", ""
    if preset.get("locked") and not allow_locked:
        return "Preset này đang khóa.", ""
    state = await get_state(channel_id)
    state["current"] = {"type": "preset", "key": key}
    await save_state(channel_id, state)
    return None, preset["name"]


async def set_custom(channel_id, cid):
    state = await get_state(channel_id)
    for item in state["custom"]:
        if item["id"] == cid:
            state["current"] = {"type": "custom", "id": cid}
            await save_state(channel_id, state)
            return None, item["name"]
    return "Không tìm thấy preset scene tự chọn.", ""


async def set_temp(channel_id, desc):
    desc = sanitize(desc)
    if not desc:
        return "Mô tả scene trống."
    state = await get_state(channel_id)
    state["current"] = {"type": "temp", "desc": desc}
    await save_state(channel_id, state)
    return None


async def add_custom(channel_id, name, desc):
    name, desc = sanitize(name, MAX_NAME), sanitize(desc)
    if not name or not desc:
        return "Tên và mô tả không được trống.", ""
    state = await get_state(channel_id)
    if len(state["custom"]) >= MAX_CUSTOM:
        return f"Đã đủ {MAX_CUSTOM} preset scene tự chọn, xoá bớt trước nhé.", ""
    if any(_key(item["name"]) == _key(name) for item in state["custom"]):
        return "Tên preset scene này đã có rồi.", ""
    cid = uuid.uuid4().hex[:8]
    state["custom"].append({"id": cid, "name": name, "desc": desc, "created_at": int(time.time())})
    state["current"] = {"type": "custom", "id": cid}
    await save_state(channel_id, state)
    return None, cid


async def edit_custom(channel_id, cid, name, desc):
    name, desc = sanitize(name, MAX_NAME), sanitize(desc)
    if not name or not desc:
        return "Tên và mô tả không được trống."
    state = await get_state(channel_id)
    for item in state["custom"]:
        if item["id"] == cid:
            if any(x["id"] != cid and _key(x["name"]) == _key(name) for x in state["custom"]):
                return "Tên preset scene này đã có rồi."
            item["name"], item["desc"] = name, desc
            await save_state(channel_id, state)
            return None
    return "Không tìm thấy preset scene tự chọn."


async def delete_custom(channel_id, cid):
    state = await get_state(channel_id)
    before = len(state["custom"])
    state["custom"] = [item for item in state["custom"] if item["id"] != cid]
    if len(state["custom"]) == before:
        return "Không tìm thấy preset scene tự chọn."
    if (state.get("current") or {}).get("id") == cid:
        state["current"] = {"type": "unset"}
    await save_state(channel_id, state)
    return None


async def reset(channel_id):
    state = await get_state(channel_id)
    state["current"] = {"type": "unset"}
    await save_state(channel_id, state)


def scene_catalog(state):
    catalog = []
    for key, preset in PRESETS.items():
        if preset.get("locked"):
            continue
        catalog.append({"value": key, "label": preset["name"], "desc": preset["desc"], "source": "preset"})
    for item in (state or {}).get("custom", []):
        catalog.append({"value": "custom:" + item["id"], "label": item["name"], "desc": item["desc"], "source": "custom"})
    return catalog


async def available_scene_values(channel_id):
    state = await get_state(channel_id)
    return [item["value"] for item in scene_catalog(state)]


def _preset_summary():
    return ", ".join(f"{key} ({preset['name']})" for key, preset in PRESETS.items() if not preset.get("locked"))


async def prompt_block(channel_id):
    state = await get_state(channel_id)
    current = resolve_state(state)
    if current["source"] == "unset":
        return ""
    parts = [
        "<scene>",
        "Scene hiện tại của kênh (dùng chung cho mọi người trong kênh; ưu tiên hơn mô tả cũ):",
        f"- Tên: {current['label']}",
        f"- Mô tả: {current['desc']}",
        f"- Preset có sẵn: {_preset_summary()}",
    ]
    if state["custom"]:
        parts.append(
            "- Preset riêng của kênh: "
            + ", ".join(f"{item['name']} (custom:{item['id']})" for item in state["custom"])
        )
    parts.append(
        "[Giữ nguyên scene này cho các lượt tiếp theo; chỉ đổi khi có biến cố thật hoặc người dùng yêu cầu. "
        "Khi scene thay đổi, gọi tool scene_set: mode='preset' để chọn preset/custom, mode='temp' để đặt cảnh tạm. "
        "Với mode='temp', 'description' phải là TOÀN BỘ scene hiện tại (địa điểm, thời gian, không khí, ánh sáng, "
        "âm thanh, người/NPC, đồ vật, trạng thái), không chỉ phần vừa đổi. Không xuất tag scene trong câu trả lời.]"
    )
    parts.append("</scene>")
    return "\n".join(parts)


async def tool_set_scene(channel_id, args):
    mode = str(args.get("mode") or "").strip().lower()
    if mode == "preset":
        key = str(args.get("preset") or "").strip()
        if not key:
            return "Thiếu preset. Hãy chọn một giá trị trong enum 'preset'."
        if key.startswith("custom:"):
            err, label = await set_custom(channel_id, key.split(":", 1)[1])
        else:
            err, label = await set_preset(channel_id, key)
        if err:
            return err
        state = await get_state(channel_id)
        desc = resolve_state(state)["desc"]
        return f"Đã đổi scene của kênh sang **{label}**.\nMô tả: {desc}"
    if mode == "temp":
        desc = sanitize(args.get("description"))
        if not desc:
            return "Thiếu 'description'. Với mode='temp', phải gửi TOÀN BỘ mô tả scene hiện tại."
        err = await set_temp(channel_id, desc)
        if err:
            return err
        return f"Đã đặt scene tạm cho kênh.\nMô tả: {desc}"
    return "mode phải là 'preset' hoặc 'temp'."


async def tool_reset_scene(channel_id):
    await reset(channel_id)
    return "Đã xoá scene hiện tại của kênh."


def _panel_embed(state):
    current = resolve_state(state)
    if current["source"] == "unset":
        body = "*Kênh này chưa đặt scene. Chọn preset bên dưới hoặc dùng nút **Temp** để bắt đầu.*"
    else:
        body = f"**{current['label']}**\n{current['desc']}"
    description = (
        f"**Scene hiện tại**\n{body}\n\n"
        "Chọn preset bên dưới để đổi scene. **Thêm/Sửa** tạo preset riêng cho kênh; "
        "**Temp** đặt cảnh tạm không lưu vào danh sách preset."
    )
    embed = discord.Embed(title="🎬 Scene của kênh", description=description[:4096], color=PANEL_COLOR)
    embed.set_footer(text=f"Preset riêng: {len(state.get('custom', []))}/{MAX_CUSTOM} · Scene dùng chung cho cả kênh")
    return embed


async def _refresh_panel(it, panel, channel_id):
    state = await get_state(channel_id)
    view = SceneView(channel_id, state)
    view.message = panel
    await panel.edit(embed=_panel_embed(state), view=view)


class SceneSelect(discord.ui.Select):
    def __init__(self, channel_id, state):
        self.channel_id = channel_id
        current = resolve_state(state)
        options = []
        for item in scene_catalog(state):
            options.append(
                discord.SelectOption(
                    label=item["label"][:100],
                    value=("p:" + item["value"]) if item["source"] == "preset" else ("c:" + item["value"].split(":", 1)[1]),
                    description=item["desc"][:100],
                    default=(
                        (current["source"] == "preset" and current["key"] == item["value"])
                        or (current["source"] == "custom" and item["value"] == "custom:" + str(current["id"]))
                    ),
                )
            )
        super().__init__(placeholder="Chọn scene...", options=options[:MAX_SELECT], row=0)

    async def callback(self, it):
        value = self.values[0]
        if value.startswith("p:"):
            err, _label = await set_preset(self.channel_id, value[2:])
        else:
            err, _label = await set_custom(self.channel_id, value[2:])
        if err:
            await it.response.send_message(err, ephemeral=True)
            return
        await self.view._refresh_view(it)


class AddSceneModal(discord.ui.Modal, title="Thêm preset scene"):
    name = discord.ui.TextInput(
        label="Tên preset",
        placeholder="VD: Phòng ký túc xá",
        max_length=MAX_NAME,
    )
    desc = discord.ui.TextInput(
        label="Mô tả toàn bộ scene",
        style=discord.TextStyle.paragraph,
        placeholder="Địa điểm, thời gian, không khí, ánh sáng, âm thanh, người/NPC, đồ vật...",
        max_length=MAX_DESC,
    )

    def __init__(self, view):
        super().__init__()
        self.panel = view

    async def on_submit(self, it):
        await it.response.defer()
        err, _cid = await add_custom(self.panel.channel_id, str(self.name), str(self.desc))
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        await _refresh_panel(it, self.panel.message, self.panel.channel_id)


class EditSceneModal(discord.ui.Modal, title="Sửa preset scene"):
    name = discord.ui.TextInput(label="Tên preset", max_length=MAX_NAME)
    desc = discord.ui.TextInput(
        label="Mô tả toàn bộ scene",
        style=discord.TextStyle.paragraph,
        placeholder="Cả scene hiện tại, không chỉ phần vừa đổi...",
        max_length=MAX_DESC,
    )

    def __init__(self, view, item):
        super().__init__()
        self.panel = view
        self.cid = item["id"]
        self.name.default = item["name"]
        self.desc.default = item["desc"]

    async def on_submit(self, it):
        await it.response.defer()
        err = await edit_custom(self.panel.channel_id, self.cid, str(self.name), str(self.desc))
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        await _refresh_panel(it, self.panel.message, self.panel.channel_id)


class TempSceneModal(discord.ui.Modal, title="Đặt scene tạm"):
    desc = discord.ui.TextInput(
        label="Mô tả toàn bộ scene",
        style=discord.TextStyle.paragraph,
        placeholder="Địa điểm, thời gian, không khí, ánh sáng, âm thanh, người/NPC, đồ vật...",
        max_length=MAX_DESC,
    )

    def __init__(self, view, default=""):
        super().__init__()
        self.panel = view
        if default:
            self.desc.default = default

    async def on_submit(self, it):
        await it.response.defer()
        err = await set_temp(self.panel.channel_id, str(self.desc))
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        await _refresh_panel(it, self.panel.message, self.panel.channel_id)


class ConfirmDeleteView(discord.ui.View):
    def __init__(self, panel, cid):
        super().__init__(timeout=60)
        self.panel = panel
        self.cid = cid

    @discord.ui.button(label="Xoá luôn", style=discord.ButtonStyle.danger)
    async def yes(self, it, button):
        await it.response.defer()
        err = await delete_custom(self.panel.channel_id, self.cid)
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        await it.edit_original_response(content="Đã xoá preset scene.", embed=None, view=None)
        await _refresh_panel(it, self.panel.message, self.panel.channel_id)

    @discord.ui.button(label="Thôi", style=discord.ButtonStyle.secondary)
    async def no(self, it, button):
        await it.response.edit_message(content="Đã huỷ.", embed=None, view=None)


class SceneView(discord.ui.View):
    def __init__(self, channel_id, state):
        super().__init__(timeout=180)
        self.channel_id = channel_id
        self.message = None
        self.add_item(SceneSelect(channel_id, state))
        for label, emoji, style, callback in (
            ("Thêm", "➕", discord.ButtonStyle.success, self._add),
            ("Sửa", "✏️", discord.ButtonStyle.primary, self._edit),
            ("Temp", "⚡", discord.ButtonStyle.secondary, self._temp),
            ("Xoá", "🗑️", discord.ButtonStyle.danger, self._delete),
            ("Reset", "↩️", discord.ButtonStyle.secondary, self._reset),
            ("Đóng", "✖️", discord.ButtonStyle.secondary, self._close),
        ):
            button = discord.ui.Button(label=label, emoji=emoji, style=style)
            button.callback = callback
            self.add_item(button)

    async def _refresh_view(self, it):
        state = await get_state(self.channel_id)
        view = SceneView(self.channel_id, state)
        view.message = it.message
        await it.response.edit_message(embed=_panel_embed(state), view=view)

    async def _add(self, it):
        await it.response.send_modal(AddSceneModal(self))

    async def _edit(self, it):
        state = await get_state(self.channel_id)
        current = resolve_state(state)
        if current["source"] == "custom":
            item = next((x for x in state["custom"] if x["id"] == current["id"]), None)
            if not item:
                await it.response.send_message("Không tìm thấy preset scene.", ephemeral=True)
                return
            await it.response.send_modal(EditSceneModal(self, item))
            return
        if current["source"] == "temp":
            await it.response.send_modal(TempSceneModal(self, current["desc"]))
            return
        await it.response.send_message(
            "Preset gốc không sửa được. Bấm **Thêm** để tạo bản sao, hoặc **Temp** để sửa cảnh tạm.",
            ephemeral=True,
        )

    async def _temp(self, it):
        state = await get_state(self.channel_id)
        current = resolve_state(state)
        default = current["desc"] if current["source"] == "temp" else ""
        await it.response.send_modal(TempSceneModal(self, default))

    async def _delete(self, it):
        state = await get_state(self.channel_id)
        current = resolve_state(state)
        if current["source"] != "custom":
            await it.response.send_message("Chỉ xoá được preset scene tự chọn của kênh thôi.", ephemeral=True)
            return
        await it.response.send_message(
            f"Xoá preset scene **{current['label']}**?",
            view=ConfirmDeleteView(self, current["id"]),
            ephemeral=True,
        )

    async def _reset(self, it):
        await reset(self.channel_id)
        await self._refresh_view(it)

    async def _close(self, it):
        await it.response.edit_message(view=None)


async def send_panel(message):
    state = await get_state(message.channel.id)
    view = SceneView(message.channel.id, state)
    view.message = await message.channel.send(embed=_panel_embed(state), view=view)


async def handle(message, arg=""):
    await send_panel(message)
