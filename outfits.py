"""Outfit presets + panel cho Kei."""

import json, re, time, unicodedata, uuid
from pathlib import Path
import discord
from client import db
import config
import outfit_ai

SETTING_KEY = "outfit:state"
DEFAULT_KEY = "uniform"
MAX_CUSTOM, MAX_NAME, MAX_SELECT = 10, 30, 25
MAX_SCENE = 300
SCENE_TTL_SECONDS = 6 * 3600

PRESETS = json.loads(
    (Path(__file__).parent / "outfits" / "presets.json").read_text(encoding="utf-8")
)
_tool_last = {}
_ai_last = {}
AI_COOLDOWN_SECONDS = 15
_scene_outfits = {}

_SCENE_TAG_RE = re.compile(
    r"<(?P<set_tag>outfit_scene|scene_outfit)>(?P<body>.*?)</(?P=set_tag)\s*>"
    r"|<(?P<reset_tag>outfit_reset|scene_outfit_reset)\s*/?>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_SCENE_RE = re.compile(
    r"<(?:outfit_scene|scene_outfit)\b.*$",
    re.IGNORECASE | re.DOTALL,
)

def sanitize(text, limit=None):
    text = str(text or "").replace("<", "").replace(">", "")
    text = " ".join(text.split()).strip()
    return text[:limit] if limit else text

def _key(text):
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Mn").lower().split())

def _prune_scene(now=None):
    now = time.time() if now is None else now
    for cid, item in list(_scene_outfits.items()):
        if now - float(item.get("updated_at") or 0) > SCENE_TTL_SECONDS:
            _scene_outfits.pop(cid, None)

def get_scene_outfit(channel_id):
    if channel_id is None:
        return None
    _prune_scene()
    return _scene_outfits.get(int(channel_id))

def set_scene_outfit(channel_id, desc, turn_id=None):
    if channel_id is None:
        return None
    desc = sanitize(desc, MAX_SCENE)
    if not desc:
        reset_scene_outfit(channel_id)
        return None
    _scene_outfits[int(channel_id)] = {
        "desc": desc,
        "updated_at": time.time(),
        "turn_id": turn_id,
    }
    return desc

def reset_scene_outfit(channel_id):
    if channel_id is None:
        return False
    return _scene_outfits.pop(int(channel_id), None) is not None

def set_scene_default(channel_id, turn_id=None):
    """Đưa outfit theo cảnh về preset mặc định của Kei."""
    if channel_id is None:
        return None
    desc = PRESETS[DEFAULT_KEY]["desc"]
    _scene_outfits[int(channel_id)] = {
        "desc": desc,
        "updated_at": time.time(),
        "turn_id": turn_id,
    }
    return desc

_CATGIRL_MARKERS = ("tai meo", "cat ear", "catgirl", "cat girl")

def _catgirl_mode_block(label, desc, key=None):
    text = _key(f"{label} {desc}")
    if key != "uniform_cat" and not any(marker in text for marker in _CATGIRL_MARKERS):
        return ""
    return (
        "\n[Catgirl mode - BẮT BUỘC]\n"
        "- Kei đang mặc bộ có tai mèo và đuôi mèo phụ kiện. Kei có hành vi/âm thanh mèo nhẹ: thỉnh thoảng chèn \"nya\", \"meow\", \"mrrp\", \"nyaa~\", tiếng gừ \"grrr...\", \"purr\"; tai mèo giật/nhúc nhích theo cảm xúc. Đuôi mèo gắn ở cạp váy có khớp mềm nên có thể ve vẩy/ngoắc ngoẻo nhẹ theo chuyển động và cảm xúc; đây là phụ kiện tháo rời, không phải đuôi cơ thể.\n"
        "- Lượt bình thường hoặc trêu đùa: có ít nhất 1 tín hiệu mèo (âm thanh hoặc tai giật). Không cần câu nào cũng có; tối đa 1-2 âm thanh mèo mỗi lượt, tránh lặp.\n"
        "- Khi nghiêm túc/nguy hiểm/đau buồn: giảm hoặc bỏ âm thanh mèo, có thể chỉ còn phản ứng tai; vẫn giữ đúng Kei tsundere, lạnh lùng, càu, không đổi thành giọng dễ thương trơn.\n"
        "- CẤM thêm đuôi thứ hai hoặc biến đuôi phụ kiện thành đuôi cơ thể/plug; chỉ dùng đuôi đã có trong mô tả. CẤM gọi Sensei là \"chủ nhân\" trừ khi Sensei yêu cầu rõ; vẫn xưng \"em\" và gọi đúng \"Sensei/thầy/cô/chị\" theo quy tắc.\n"
        "- Âm thanh mèo phải nằm trong thoại, không thay toàn bộ câu và không dùng để né trả lời."
    )

def scene_prompt_block(channel_id):
    item = get_scene_outfit(channel_id)
    if not item:
        return ""
    return (
        "<outfit>\n"
        "Trang phục hiện tại (theo cảnh, ưu tiên hơn mô tả cũ):\n"
        f"{item['desc']}\n"
        "</outfit>\n"
        "[Giữ nguyên trang phục này cho các lượt tiếp theo; chỉ đổi khi cảnh thay đổi thật "
        "hoặc có tag reset. Khi cập nhật, ghi TOÀN BỘ bộ đồ đang mặc, không chỉ phần vừa thay đổi. Nếu một phần không mặc gì, ghi rõ 'không mặc ...'; nếu khỏa thân hoàn toàn ghi rõ 'đang khỏa thân hoàn toàn'.]"
        + _catgirl_mode_block("", item["desc"])
    )

async def apply_scene_outfit_tags(text, channel_id, turn_id=None, apply=True, uid=None):
    changed = False
    actions = []

    def _replace(match):
        nonlocal changed
        changed = True
        if not apply:
            return ""
        actions.append(match.group("body"))
        return ""

    cleaned = _SCENE_TAG_RE.sub(_replace, text or "")
    cleaned = _UNCLOSED_SCENE_RE.sub("", cleaned)

    for body in actions:
        if body is not None:
            set_scene_outfit(channel_id, body, turn_id=turn_id)
            continue
        # Reset: nếu đang có scene thì đưa scene về mặc định; nếu không có scene
        # thì đổi luôn preset đã lưu về mặc định để custom cũ không quay lại.
        if get_scene_outfit(channel_id):
            set_scene_default(channel_id, turn_id=turn_id)
        elif uid is not None:
            err, _ = await set_preset(uid, DEFAULT_KEY, allow_locked=True)
            if err:
                set_scene_default(channel_id, turn_id=turn_id)
        else:
            set_scene_default(channel_id, turn_id=turn_id)

    return cleaned, changed

def _default_state():
    return {"current": {"type":"preset","key":DEFAULT_KEY}, "custom":[]}

async def get_state(uid):
    raw = await db.get_setting(uid, SETTING_KEY)
    try: state = json.loads(raw) if raw else {}
    except Exception: state = {}
    if not isinstance(state, dict): state = {}
    custom = []
    for item in (state.get("custom") if isinstance(state.get("custom"), list) else [])[:MAX_CUSTOM]:
        if not isinstance(item, dict): continue
        cid, name, desc = str(item.get("id") or "").strip(), sanitize(item.get("name"), MAX_NAME), sanitize(item.get("desc"))
        if cid and name and desc:
            custom.append({"id":cid,"name":name,"desc":desc,"created_at":item.get("created_at") or 0})
    current = state.get("current") if isinstance(state.get("current"), dict) else {"type":"preset","key":DEFAULT_KEY}
    return {"current":current,"custom":custom}

async def save_state(uid, state):
    await db.set_setting(uid, SETTING_KEY, json.dumps(state, ensure_ascii=False, separators=(",",":")))

def find_preset(text):
    n = _key(text)
    for k, p in PRESETS.items():
        if n and n in (_key(k), _key(p["name"])): return k
    return None

def find_custom(state, text):
    n = _key(text)
    for c in state.get("custom", []):
        if n in (_key(c["id"]), _key(c["name"])): return c
    return None

def resolve_state(state):
    cur = state.get("current") or {}
    if cur.get("type") == "inline":
        d = sanitize(cur.get("desc"))
        if d: return {"label":"Tự chọn","desc":d,"source":"inline","key":None,"id":None}
    if cur.get("type") == "custom":
        cid = str(cur.get("id") or "")
        for c in state.get("custom", []):
            if c["id"] == cid: return {"label":c["name"],"desc":c["desc"],"source":"custom","key":None,"id":cid}
    key = cur.get("key") if cur.get("key") in PRESETS else DEFAULT_KEY
    p = PRESETS[key]
    return {"label":p["name"],"desc":p["desc"],"source":"preset","key":key,"id":None}

async def get_current(uid): return resolve_state(await get_state(uid))

async def set_preset(uid, key, allow_locked=False):
    p = PRESETS.get(key)
    if not p: return "Preset không tồn tại.", ""
    if p.get("locked") and not allow_locked: return "Preset này đang khóa.", ""
    s = await get_state(uid); s["current"] = {"type":"preset","key":key}; await save_state(uid,s)
    return None, p["name"]

async def set_custom(uid, cid):
    s = await get_state(uid)
    if any(c["id"] == cid for c in s["custom"]):
        s["current"] = {"type":"custom","id":cid}; await save_state(uid,s); return None
    return "Không tìm thấy preset tự chọn."

async def set_inline(uid, desc):
    desc = sanitize(desc)
    if not desc: return "Mô tả trang phục trống."
    s = await get_state(uid); s["current"] = {"type":"inline","desc":desc}; await save_state(uid,s)
    return None

async def add_custom(uid, name, desc, equip=True):
    name, desc = sanitize(name, MAX_NAME), sanitize(desc)
    if not name or not desc: return "Tên và mô tả không được trống.", ""
    s = await get_state(uid)
    if len(s["custom"]) >= MAX_CUSTOM: return f"Tủ đồ đã đủ {MAX_CUSTOM} preset, xoá bớt trước nhé.", ""
    if any(_key(c["name"]) == _key(name) for c in s["custom"]): return "Tên preset này đã có rồi.", ""
    cid = uuid.uuid4().hex[:8]
    s["custom"].append({"id":cid,"name":name,"desc":desc,"created_at":int(time.time())})
    if equip:
        s["current"] = {"type":"custom","id":cid}
    await save_state(uid,s)
    return None, cid

async def edit_custom(uid, cid, name, desc):
    name, desc = sanitize(name, MAX_NAME), sanitize(desc)
    if not name or not desc: return "Tên và mô tả không được trống."
    s = await get_state(uid)
    for c in s["custom"]:
        if c["id"] == cid:
            if any(x["id"] != cid and _key(x["name"]) == _key(name) for x in s["custom"]): return "Tên preset này đã có rồi."
            c["name"], c["desc"] = name, desc; await save_state(uid,s); return None
    return "Không tìm thấy preset tự chọn."

async def delete_custom(uid, cid):
    s = await get_state(uid); before = len(s["custom"])
    s["custom"] = [c for c in s["custom"] if c["id"] != cid]
    if len(s["custom"]) == before: return "Không tìm thấy preset tự chọn."
    if (s.get("current") or {}).get("id") == cid: s["current"] = {"type":"preset","key":DEFAULT_KEY}
    await save_state(uid,s); return None

async def reset(uid):
    s = await get_state(uid); s["current"] = {"type":"preset","key":DEFAULT_KEY}; await save_state(uid,s)

async def build_prompt_block(uid, channel_id=None):
    scene = scene_prompt_block(channel_id)
    if scene:
        return scene
    c = await get_current(uid)
    return (
        "<outfit>\nTrang phục hiện tại: " + c["label"] + "\nMô tả: " + c["desc"] + "\n</outfit>"
        + _catgirl_mode_block(c["label"], c["desc"], c.get("key"))
    )

async def _auto_name(state):
    used = {_key(c["name"]) for c in state["custom"]}; n = 1
    while _key(f"Tự chọn {n}") in used: n += 1
    return f"Tự chọn {n}"

def _unique_ai_name(state, name):
    base = sanitize(name, MAX_NAME) or "AI Outfit"
    used = {_key(c["name"]) for c in state.get("custom", [])}
    used |= {_key(p["name"]) for p in PRESETS.values()}
    used |= {_key(k) for k in PRESETS}
    if _key(base) not in used:
        return base
    n = 2
    while True:
        suffix = f" {n}"
        cut = max(1, MAX_NAME - len(suffix))
        candidate = (base[:cut].rstrip() + suffix)[:MAX_NAME]
        if _key(candidate) not in used:
            return candidate
        n += 1

async def quick_set(uid, desc):
    desc = sanitize(desc)
    if not desc: return "Sensei chưa nhập mô tả. Ghi từ đầu đến chân: tóc, áo, váy/quần, tất/giày, phụ kiện, màu/chất liệu, lót nếu có."
    s = await get_state(uid)
    for c in s["custom"]:
        if c["desc"] == desc:
            s["current"] = {"type":"custom","id":c["id"]}; await save_state(uid,s); return f"Đã mặc lại **{c['name']}**."
    if len(s["custom"]) >= MAX_CUSTOM:
        await set_inline(uid, desc); return "Đã đổi trang phục tạm (tủ đồ đã đầy, chưa lưu preset)."
    name = await _auto_name(s); err, _ = await add_custom(uid, name, desc)
    return err or f"Đã lưu và mặc **{name}**."

async def available_outfits(uid):
    """Enum trang phuc cho tool cua model (preset + preset tu chon), cap nhat realtime."""
    state = await get_state(uid)
    return [*PRESETS.keys(), *(c["name"] for c in state["custom"])]

async def tool_set_outfit(uid, args):
    now = time.time()
    if now - _tool_last.get(uid, 0) < 20: return "Vừa đổi trang phục xong, đừng đổi liên tục."
    outfit = str(args.get("outfit") or "").strip()
    name, desc = sanitize(args.get("name"), MAX_NAME), sanitize(args.get("description"))

    if outfit:
        key = find_preset(outfit)
        if key:
            err, label = await set_preset(uid, key)
            if err: return err
            _tool_last[uid] = now; return f"Đã đổi sang {label}."
        item = find_custom(await get_state(uid), outfit)
        if item:
            err = await set_custom(uid, item["id"])
            if err: return err
            _tool_last[uid] = now; return f"Đã đổi sang {item['name']}."
        return "Trang phục không có trong danh sách. Dùng đúng giá trị trong enum 'outfit'."

    if not desc: return "Cần 'outfit' để mặc bộ có sẵn, hoặc 'description' để tạo/sửa bộ mới."

    state = await get_state(uid)
    target = find_custom(state, name) if name else None
    if not target:
        same = next((c for c in state["custom"] if c["desc"] == desc), None)
        if same: target = same
    if target:
        err = await edit_custom(uid, target["id"], target["name"], desc)
        if err: return err
        _tool_last[uid] = now; return f"Đã cập nhật và mặc lại **{target['name']}**."
    if name and find_preset(name): return "Tên này trùng preset có sẵn, chọn trong enum 'outfit' thay vì tạo mới."
    if not name: name = await _auto_name(state)
    err, _cid = await add_custom(uid, name, desc)
    if err: return err
    _tool_last[uid] = now; return f"Đã tạo và mặc **{name}**."

async def _owner_ok(it, uid):
    if it.user.id != uid:
        await it.response.send_message("Tủ đồ này không phải của bạn nha.", ephemeral=True); return False
    return True

def _public_desc(desc, lust):
    """An phan lot: khoi panel khi Lust nen < 4 (easter egg)."""
    if int(lust or 0) >= 4:
        return desc
    i = desc.find("lót:")
    return desc[:i].rstrip("; ").rstrip() if i >= 0 else desc

def _short_desc(text, limit=3500):
    text = str(text or "")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"

def _ai_cooldown(uid):
    now = time.time()
    last = _ai_last.get(uid, 0)
    if now - last < AI_COOLDOWN_SECONDS:
        return False, int(AI_COOLDOWN_SECONDS - (now - last)) + 1
    _ai_last[uid] = now
    return True, 0

def _channel_nsfw(channel):
    if channel is None:
        return False
    try:
        value = getattr(channel, "nsfw", False)
        if callable(value):
            value = value()
        if value:
            return True
    except Exception:
        pass
    try:
        fn = getattr(channel, "is_nsfw", None)
        if callable(fn):
            return bool(fn())
    except Exception:
        pass
    return False

def _is_image_attachment(a):
    ct = (getattr(a, "content_type", "") or "").lower()
    if ct.startswith("image/"):
        return True
    url = (getattr(a, "url", "") or "").split("?")[0].lower()
    return url.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))

async def _read_first_image(attachments):
    for a in attachments or []:
        if not _is_image_attachment(a):
            continue
        size = int(getattr(a, "size", 0) or 0)
        if size > 8 * 1024 * 1024:
            return None, None, "Ảnh tham khảo quá lớn (tối đa 8MB)."
        try:
            data = await a.read()
        except Exception:
            continue
        mime = (getattr(a, "content_type", "") or "image/jpeg").lower()
        if not mime.startswith("image/"):
            mime = "image/jpeg"
        return data, mime, None
    return None, None, None

async def _message_image(message):
    data, mime, err = await _read_first_image(getattr(message, "attachments", []) or [])
    if data or err:
        return data, mime, err
    ref = getattr(message, "reference", None)
    if ref is None:
        return None, None, None
    resolved = getattr(ref, "resolved", None)
    if resolved is None:
        mid = getattr(ref, "message_id", None)
        if mid:
            try:
                resolved = await message.channel.fetch_message(mid)
            except Exception:
                resolved = None
    if resolved is None:
        return None, None, None
    return await _read_first_image(getattr(resolved, "attachments", []) or [])

def _ai_embed(uid, draft, idea):
    e = discord.Embed(
        title="🪄 AI Outfit Draft",
        description=(
            f"**Tên preset:** `{draft['name']}`\n\n"
            f"**Mô tả:**\n{_short_desc(draft['description'], 3500)}"
        ),
        color=0xC77DFF,
    )
    e.set_footer(text="Chưa lưu. Kiểm tra rồi bấm Lưu & mặc / Chỉ lưu để xác nhận. AI không có web search/fetch; muốn sát reference cụ thể thì gửi ảnh hoặc mô tả chi tiết hơn.")
    return e

class AIDraftView(discord.ui.View):
    def __init__(self, uid, idea, draft, image_desc=""):
        super().__init__(timeout=300)
        self.uid = uid
        self.idea = idea
        self.draft = draft
        self.image_desc = image_desc

    def _embed(self):
        return _ai_embed(self.uid, self.draft, self.idea)

    @discord.ui.button(label="Lưu & mặc", emoji="✅", style=discord.ButtonStyle.success)
    async def save_equip(self, it, button):
        if not await _owner_ok(it, self.uid):
            return
        await it.response.defer()
        err, _cid = await add_custom(self.uid, self.draft["name"], self.draft["description"], equip=True)
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        if getattr(it, "channel", None) is not None:
            reset_scene_outfit(it.channel.id)
        await it.edit_original_response(content=f"Đã lưu và mặc **{self.draft['name']}**.", embed=None, view=None)

    @discord.ui.button(label="Chỉ lưu", emoji="💾", style=discord.ButtonStyle.secondary)
    async def save_only(self, it, button):
        if not await _owner_ok(it, self.uid):
            return
        await it.response.defer()
        err, _cid = await add_custom(self.uid, self.draft["name"], self.draft["description"], equip=False)
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        await it.edit_original_response(content=f"Đã lưu **{self.draft['name']}** (chưa mặc).", embed=None, view=None)

    @discord.ui.button(label="Tạo lại", emoji="🔁", style=discord.ButtonStyle.primary)
    async def regenerate(self, it, button):
        if not await _owner_ok(it, self.uid):
            return
        await it.response.defer()
        state = await get_state(self.uid)
        base = resolve_state(state)
        err, draft = await outfit_ai.generate_draft(
            self.idea, bot_name="Kei",
            base_outfit=f"{base['label']}: {base['desc']}",
            image_desc=self.image_desc,
            nsfw=_channel_nsfw(it.channel),
        )
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        draft["name"] = _unique_ai_name(state, draft["name"])
        self.draft = draft
        await it.edit_original_response(embed=self._embed(), view=self)

    @discord.ui.button(label="Huỷ", emoji="✖️", style=discord.ButtonStyle.danger)
    async def cancel(self, it, button):
        if not await _owner_ok(it, self.uid):
            return
        await it.response.edit_message(content="Đã huỷ draft.", embed=None, view=None)

class AIDraftModal(discord.ui.Modal, title="AI tạo preset trang phục"):
    idea = discord.ui.TextInput(
        label="Ý tưởng (AI không có web, cần ảnh/mô tả)",
        style=discord.TextStyle.paragraph,
        placeholder="VD: áo hoodie đen, chân váy xám, tất đen, sneaker trắng...",
        max_length=1500,
    )

    def __init__(self, panel):
        super().__init__()
        self.panel = panel

    async def on_submit(self, it):
        if it.user.id != self.panel.uid:
            await it.response.send_message("Không phải tủ đồ của bạn nha.", ephemeral=True)
            return
        ok, wait = _ai_cooldown(self.panel.uid)
        if not ok:
            await it.response.send_message(f"Đợi {wait}s nữa rồi thử lại nha.", ephemeral=True)
            return
        await it.response.defer()
        state = await get_state(self.panel.uid)
        base = resolve_state(state)
        err, draft = await outfit_ai.generate_draft(
            str(self.idea), bot_name="Kei",
            base_outfit=f"{base['label']}: {base['desc']}",
            nsfw=_channel_nsfw(it.channel),
        )
        if err:
            await it.followup.send(err, ephemeral=True)
            return
        draft["name"] = _unique_ai_name(state, draft["name"])
        await it.followup.send(embed=_ai_embed(self.panel.uid, draft, str(self.idea)), view=AIDraftView(self.panel.uid, str(self.idea), draft))

async def start_ai_draft(message, idea):
    uid = message.author.id
    idea = " ".join(str(idea or "").split())
    image_bytes, image_mime, image_err = await _message_image(message)
    if image_err:
        await message.channel.send(image_err)
        return
    if not idea and not image_bytes:
        await message.channel.send(f"Dùng: `{config.BOT_PREFIX} outfit ai <ý tưởng>` (có thể đính kèm ảnh). AI không có web search/fetch, nên muốn sát nhân vật/vật phẩm cụ thể thì gửi ảnh hoặc mô tả chi tiết — VD: `{config.BOT_PREFIX} outfit ai hoodie mèo đen + chân váy`.")
        return
    ok, wait = _ai_cooldown(uid)
    if not ok:
        await message.channel.send(f"Đợi {wait}s nữa rồi thử lại nha.")
        return
    msg = await message.channel.send("🪄 Đang phân tích ảnh tham khảo..." if image_bytes else "🪄 Đang tạo draft outfit...")
    image_desc = ""
    nsfw = _channel_nsfw(message.channel)
    if image_bytes:
        err, image_desc = await outfit_ai.describe_image(image_bytes, image_mime, nsfw=nsfw)
        if err:
            await msg.edit(content=err)
            return
        await msg.edit(content="🪄 Đang tạo draft outfit...")
    state = await get_state(uid)
    base = resolve_state(state)
    err, draft = await outfit_ai.generate_draft(
        idea, bot_name="Kei",
        base_outfit=f"{base['label']}: {base['desc']}",
        image_desc=image_desc,
        nsfw=nsfw,
    )
    if err:
        await msg.edit(content=err)
        return
    state = await get_state(uid)
    draft["name"] = _unique_ai_name(state, draft["name"])
    await msg.edit(content=None, embed=_ai_embed(uid, draft, idea), view=AIDraftView(uid, idea, draft, image_desc=image_desc))

def _panel_embed(state, lust=0):
    c = resolve_state(state)
    e = discord.Embed(title="🎀 Tủ đồ của Kei", description=f"**Đang mặc:** {c['label']}\n{_short_desc(_public_desc(c['desc'], lust))}\n\nChọn preset bên dưới, hoặc thêm/sửa preset tự chọn. Khi nhập thủ công, mô tả từ đầu đến chân: tóc, áo, váy/quần, tất/giày, phụ kiện, màu sắc/chất liệu và lớp lót nếu có; càng chi tiết càng tốt, không chỉ món mới.", color=0xE88BB5)
    e.set_footer(text=f"Preset tự chọn: {len(state.get('custom', []))}/{MAX_CUSTOM}")
    return e

async def _refresh_panel(it, panel, uid, back_view=None):
    s = await get_state(uid); v = OutfitView(uid, s, back_view=back_view); v.message = panel
    await panel.edit(embed=_panel_embed(s, await db.get_lust_level(uid)), view=v)

class OutfitSelect(discord.ui.Select):
    def __init__(self, uid, state):
        self.uid = uid; c = resolve_state(state); opts = []
        for k, p in PRESETS.items():
            if p.get("locked"): continue
            opts.append(discord.SelectOption(label=p["name"][:100], value="p:"+k, description=p["desc"][:100], default=c["source"]=="preset" and c["key"]==k))
        for x in state.get("custom", []):
            opts.append(discord.SelectOption(label=("✏️ "+x["name"])[:100], value="c:"+x["id"], description=x["desc"][:100], default=c["source"]=="custom" and c["id"]==x["id"]))
        super().__init__(placeholder="Chọn trang phục...", options=opts[:MAX_SELECT], row=0)
    async def callback(self, it):
        if not await _owner_ok(it, self.uid): return
        v = self.values[0]
        err = (await set_preset(self.uid, v[2:]))[0] if v.startswith("p:") else await set_custom(self.uid, v[2:])
        if err: await it.response.send_message(err, ephemeral=True); return
        await self.view._refresh_view(it)

class AddOutfitModal(discord.ui.Modal, title="Thêm preset trang phục"):
    name = discord.ui.TextInput(label="Tên preset", placeholder="VD: Đồ đi học", max_length=MAX_NAME)
    desc = discord.ui.TextInput(label="Mô tả trọn bộ (tóc→giày, màu, lót)", style=discord.TextStyle.paragraph, placeholder="Từ đầu đến chân: tóc, áo, váy/quần, tất/giày, phụ kiện, màu/chất liệu, lót...")
    def __init__(self, view): super().__init__(); self.panel = view
    async def on_submit(self, it):
        if it.user.id != self.panel.uid: await it.response.send_message("Không phải tủ đồ của bạn nha.", ephemeral=True); return
        await it.response.defer(); err, _ = await add_custom(self.panel.uid, str(self.name), str(self.desc))
        if err: await it.followup.send(err, ephemeral=True); return
        await _refresh_panel(it, self.panel.message, self.panel.uid, self.panel.back_view)

class EditOutfitModal(discord.ui.Modal, title="Sửa preset trang phục"):
    name = discord.ui.TextInput(label="Tên preset", max_length=MAX_NAME)
    desc = discord.ui.TextInput(label="Mô tả trọn bộ (tóc→giày, màu, lót)", style=discord.TextStyle.paragraph, placeholder="Sửa cả bộ: tóc, áo, váy/quần, tất/giày, phụ kiện, màu/chất liệu, lót...")
    def __init__(self, view, item):
        super().__init__(); self.panel = view; self.cid = item["id"]; self.name.default = item["name"]; self.desc.default = item["desc"]
    async def on_submit(self, it):
        if it.user.id != self.panel.uid: await it.response.send_message("Không phải tủ đồ của bạn nha.", ephemeral=True); return
        await it.response.defer(); err = await edit_custom(self.panel.uid, self.cid, str(self.name), str(self.desc))
        if err: await it.followup.send(err, ephemeral=True); return
        await _refresh_panel(it, self.panel.message, self.panel.uid, self.panel.back_view)

class ConfirmDeleteView(discord.ui.View):
    def __init__(self, panel, cid): super().__init__(timeout=60); self.panel, self.cid = panel, cid
    @discord.ui.button(label="Xoá luôn", style=discord.ButtonStyle.danger)
    async def yes(self, it, button):
        if not await _owner_ok(it, self.panel.uid): return
        await it.response.defer(); err = await delete_custom(self.panel.uid, self.cid)
        if err: await it.followup.send(err, ephemeral=True); return
        await it.edit_original_response(content="Đã xoá preset.", embed=None, view=None)
        await _refresh_panel(it, self.panel.message, self.panel.uid, self.panel.back_view)
    @discord.ui.button(label="Thôi", style=discord.ButtonStyle.secondary)
    async def no(self, it, button):
        if not await _owner_ok(it, self.panel.uid): return
        await it.response.edit_message(content="Đã huỷ.", embed=None, view=None)

class OutfitView(discord.ui.View):
    def __init__(self, uid, state, back_view=None):
        super().__init__(timeout=300 if back_view else 180)
        self.uid = uid
        self.message = None
        self.back_view = back_view
        self.add_item(OutfitSelect(uid, state))
        for label, emoji, style, cb in (("Thêm","➕",discord.ButtonStyle.success,self._add),("Sửa","✏️",discord.ButtonStyle.primary,self._edit),("Xoá","🗑️",discord.ButtonStyle.danger,self._delete),("Reset","↩️",discord.ButtonStyle.secondary,self._reset),("Đóng","✖️",discord.ButtonStyle.secondary,self._close)):
            b = discord.ui.Button(label=label, emoji=emoji, style=style); b.callback = cb; self.add_item(b)
        b = discord.ui.Button(label="AI tạo", emoji="🪄", style=discord.ButtonStyle.success, row=2)
        b.callback = self._ai
        self.add_item(b)
        if back_view is not None:
            b = discord.ui.Button(label="↩️ Quay lại cấu hình", style=discord.ButtonStyle.secondary, row=2)
            b.callback = self._back_to_config
            self.add_item(b)
    async def _refresh_view(self, it):
        s = await get_state(self.uid); v = OutfitView(self.uid, s, back_view=self.back_view); v.message = it.message
        await it.response.edit_message(embed=_panel_embed(s, await db.get_lust_level(self.uid)), view=v)
    async def _back_to_config(self, it):
        if self.back_view is None: return
        if not await _owner_ok(it, self.uid): return
        await it.response.edit_message(content=None, embed=self.back_view.render_embed(), view=self.back_view)
    async def _add(self, it):
        if await _owner_ok(it, self.uid): await it.response.send_modal(AddOutfitModal(self))
    async def _ai(self, it):
        if await _owner_ok(it, self.uid): await it.response.send_modal(AIDraftModal(self))
    async def _edit(self, it):
        if not await _owner_ok(it, self.uid): return
        s = await get_state(self.uid); c = resolve_state(s)
        if c["source"] != "custom": await it.response.send_message("Preset gốc không sửa được. Bấm **Thêm** để tạo bản sao nhé.", ephemeral=True); return
        item = next((x for x in s["custom"] if x["id"] == c["id"]), None)
        if not item: await it.response.send_message("Không tìm thấy preset.", ephemeral=True); return
        await it.response.send_modal(EditOutfitModal(self, item))
    async def _delete(self, it):
        if not await _owner_ok(it, self.uid): return
        c = resolve_state(await get_state(self.uid))
        if c["source"] != "custom": await it.response.send_message("Chỉ xoá được preset tự chọn của bạn thôi.", ephemeral=True); return
        await it.response.send_message(f"Xoá preset **{c['label']}**?", view=ConfirmDeleteView(self, c["id"]), ephemeral=True)
    async def _reset(self, it):
        if not await _owner_ok(it, self.uid): return
        await reset(self.uid); await self._refresh_view(it)
    async def _close(self, it):
        if await _owner_ok(it, self.uid):
            await it.response.edit_message(content="Đã đóng tủ đồ.", embed=None, view=None)

async def send_panel(message):
    s = await get_state(message.author.id); v = OutfitView(message.author.id, s)
    v.message = await message.channel.send(embed=_panel_embed(s, await db.get_lust_level(message.author.id)), view=v)

async def open_panel(interaction, uid, back_view=None):
    s = await get_state(uid)
    v = OutfitView(uid, s, back_view=back_view)
    v.message = interaction.message
    await interaction.response.edit_message(embed=_panel_embed(s, await db.get_lust_level(uid)), view=v)
    return v

async def handle(message, arg):
    arg = (arg or "").strip(); low = arg.lower(); uid = message.author.id
    if not arg or low in ("menu","list","panel"): await send_panel(message); return
    if low == "ai" or low.startswith("ai "):
        await start_ai_draft(message, arg[3:].strip())
        return
    if low == "reset": await reset(uid); await message.channel.send("Đã quay lại đồng phục Millennium mặc định."); return
    if low.startswith("set "): await message.channel.send(await quick_set(uid, arg[4:])); return
    key = find_preset(arg)
    if key:
        err, name = await set_preset(uid, key); await message.channel.send(err or f"Đã đổi sang **{name}**."); return
    item = find_custom(await get_state(uid), arg)
    if item:
        err = await set_custom(uid, item["id"]); await message.channel.send(err or f"Đã đổi sang **{item['name']}**."); return
    await message.channel.send("Không rõ preset. Dùng '!outfit' để mở tủ đồ, hoặc '!outfit set <mô tả từ đầu đến chân: tóc, áo, váy/quần, tất/giày, phụ kiện, màu/chất liệu, lót>' để mặc đồ tự chọn.")
