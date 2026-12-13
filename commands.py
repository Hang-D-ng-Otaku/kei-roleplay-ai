import json
import re

import discord

import config
import gender_memory
import gifts
import intimacy
import memories
import outfits
import scenes
import identity as identity_mod
import endpoint_profiles
import model_settings
from client import db
from logger import logger
from affection import affection

_MODEL_HELP_LINE = f"`{config.BOT_PREFIX} model` - Đổi model AI của riêng bạn (dropdown)\n"
_CONFIG_HELP_LINE = (
    f"`{config.BOT_PREFIX} config` - Mở bảng cấu hình: model, provider, trang phục, giới tính, identity, độ dài/max token output, số turn lịch sử, nội dung 18+, hành động\n"
)

_MOOD_VI = {
    "default": "Bình thường", "happy": "Vui vẻ", "delighted": "Rất vui",
    "motivated": "Hứng khởi", "sad": "Buồn", "angered": "Đang giận", "shocked": "Sốc",
}
_EMO_VI = {
    "joy": "vui vẻ", "warmth": "ấm áp", "excitement": "háo hức", "sadness": "buồn bã",
    "anger": "tức giận", "anxiety": "lo lắng", "surprise": "ngạc nhiên", "fatigue": "mệt mỏi",
    "curiosity": "tò mò",
}
_REL_AXIS_VI = {
    "trust": "tin tưởng", "respect": "tôn trọng", "tension": "căng thẳng",
    "playfulness": "tinh nghịch", "ease": "thoải mái", "openness": "cởi mở",
}
_REL_WORD_VI = {"very high": "rất cao", "high": "cao", "low": "thấp", "very low": "rất thấp"}
_INTENSITY_VI = ((0.75, "mãnh liệt"), (0.55, "mạnh"), (0.35, "vừa"), (0.15, "nhẹ"))
_AGE_VI = (
    (re.compile(r"\bjust now\b"), "vừa xong"),
    (re.compile(r"~(\d+)m ago"), r"~\1 phút trước"),
    (re.compile(r"~(\d+)h ago"), r"~\1 giờ trước"),
)
_REASON_VI = {
    "she just woke up from sleeping": "vừa ngủ dậy",
    "the machine she runs on is overheating": "trời nóng bức",
    "the machine she runs on is running hot": "trời oi bức",
    "it is very late at night": "đã khuya lắm rồi",
}


def _vi_intensity(x: float) -> str:
    for threshold, word in _INTENSITY_VI:
        if x >= threshold:
            return word
    return "thoáng qua"


def _vi_blend(vec: dict, dom: list[str]) -> str:
    if not dom:
        return "Tâm trạng khá bình ổn"
    out = f"Chủ yếu là {_EMO_VI.get(dom[0], dom[0])} ({_vi_intensity(vec.get(dom[0], 0.0))})"
    if len(dom) > 1:
        out += f", pha chút {_EMO_VI.get(dom[1], dom[1])} ({_vi_intensity(vec.get(dom[1], 0.0))})"
    if "fatigue" not in dom and vec.get("fatigue", 0.0) >= 0.30:
        out += ", cũng hơi mệt mỏi"
    return out + "."


def _vi_why(line: str) -> str:
    match = re.match(r"^([a-z]+): ", line)
    if match and match.group(1) in _EMO_VI:
        line = _EMO_VI[match.group(1)] + " — " + line[match.end():]
    line = line.replace("a private matter", "chuyện riêng tư")
    for english, vietnamese in _REASON_VI.items():
        line = line.replace(english, vietnamese)
    for pattern, replacement in _AGE_VI:
        line = pattern.sub(replacement, line)
    return line

HELP_TEXT = f"""**Lệnh của Kei Bot** (prefix: `{config.BOT_PREFIX}`)
`{config.BOT_PREFIX} <nội dung>` - Nói chuyện với Kei
{_CONFIG_HELP_LINE}{_MODEL_HELP_LINE}`{config.BOT_PREFIX} clear` - Đánh dấu mốc, Kei sẽ không đọc lịch sử cũ hơn mốc này nữa
`{config.BOT_PREFIX} addchannel` - Bật auto-respond cho kênh hiện tại (Kei trả lời mọi tin nhắn, không cần prefix/mention)
`{config.BOT_PREFIX} removechannel` - Tắt auto-respond cho kênh hiện tại
`{config.BOT_PREFIX} remember <nội dung>` - Nhờ Kei ghi nhớ điều gì đó về bạn
`{config.BOT_PREFIX} identity` - Đặt/sửa identity (mô tả bản thân/nhân vật) luôn được nạp vào context
`{config.BOT_PREFIX} forget` - Xoá toàn bộ ghi nhớ về bạn (xác nhận bằng modal)
`{config.BOT_PREFIX} reasoning` - Xem reasoning gần nhất mà model đã suy nghĩ ở kênh này (nếu model có hỗ trợ)
`{config.BOT_PREFIX} affection` - Xem mood, bond, lust, experience và quan hệ đặc biệt hiện tại
`{config.BOT_PREFIX} stats` - Xem thống kê thân mật (mọi nơi, có nút tóm tắt)
`{config.BOT_PREFIX} milestones` - Xem cột mốc, ngày bên nhau và sinh nhật sắp tới
`{config.BOT_PREFIX} treasures` - Xem 10 kỷ niệm gần nhất
`{config.BOT_PREFIX} birthday [DD/MM|clear]` - Lưu/xem/xoá sinh nhật của bạn
`{config.BOT_PREFIX} promises` - Xem lời hứa còn hiệu lực từ tóm tắt gần nhất (DM-only)
`{config.BOT_PREFIX} mood` - Xem toàn bộ trục cảm xúc (NSFW/DM kèm arousal)
`{config.BOT_PREFIX} action` - Bật/tắt mô tả hành động bằng \*...\*
`{config.BOT_PREFIX} lust reset` - Reset Lust về 0 (manual)
`{config.BOT_PREFIX} arousal reset [@user]` - Reset arousal (hưng phấn) về 0; kèm @user nếu là admin
`{config.BOT_PREFIX} speedrun` - Bật/tắt speedrun mode (lần đầu bật: Bond tối thiểu 60, Lust tối thiểu lv8; Bond tăng x2.5, 18+ mở ngay, phù hợp thỏa mãn nhanh. Tắt KHÔNG mất tiến độ đã gain)
`{config.BOT_PREFIX} gift` - Tặng quà cho Kei (dropdown, `gift <món>` hoặc quà tự chọn)
`{config.BOT_PREFIX} outfit` - Tủ đồ: đổi preset, thêm/sửa/xoá trang phục tự chọn (mô tả từ đầu đến chân: tóc, áo, váy/quần, tất/giày, phụ kiện, màu/chất liệu, lót; không chỉ phụ kiện)
`{config.BOT_PREFIX} outfit ai <ý tưởng>` - AI tạo draft trang phục từ ý tưởng/ảnh, xem trước rồi xác nhận lưu/mặc (không tự tạo; tự nhận kênh SFW/NSFW); AI không có web search/fetch nên cần ảnh hoặc mô tả chi tiết nếu muốn sát reference cụ thể
`{config.BOT_PREFIX} scene` - Mở bảng scene của kênh (preset, preset riêng, cảnh tạm)
`{config.BOT_PREFIX} help` - Xem lại danh sách lệnh này

"""


def _split_for_discord(text: str, limit: int = 1900) -> list[str]:
    """Chia text dài thành nhiều tin nhắn dưới giới hạn 2000 ký tự của Discord."""
    parts: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if current and len(current) + len(line) > limit:
            parts.append(current.rstrip())
            current = line
        else:
            current += line
    if current.strip():
        parts.append(current.rstrip())
    return parts or [text[:limit]]

def make_bar(val: float, max_val: float = 100.0, length: int = 10) -> str:
    val = max(0.0, min(val, max_val))
    filled = round((val / max_val) * length)
    return "▰" * filled + "▱" * (length - filled)


class ModelSelectView(discord.ui.View):
    PAGE_SIZE = 25

    def __init__(
        self,
        models: dict[str, dict],
        owner_id: int,
        current_model_name: str | None,
        current_info: dict | None = None,
        back_view: "ConfigView | None" = None,
    ):
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.models = list(models.items())
        self.current_model_name = current_model_name
        self.current_info = dict(current_info or {})
        self.back_view = back_view
        self.message = None
        current_index = next(
            (index for index, (name, _) in enumerate(self.models) if name == current_model_name),
            0,
        )
        self.page = current_index // self.PAGE_SIZE
        self._build_items()

    def _current_entry(self) -> tuple[str | None, dict]:
        """Tên + info của model đang dùng (kể cả khi không còn trong list)."""
        if self.current_model_name:
            for name, info in self.models:
                if name == self.current_model_name:
                    return name, info
        return None, self.current_info

    def _description_of(self, info: dict) -> str:
        text = (info.get("description") or "").strip()
        if not text:
            text = endpoint_profiles.capability_label(info)
        return text or "Chưa có mô tả."

    def render(self, changed: str | None = None) -> str:
        """Nội dung text của message (desc hiện bằng subtext cho dễ đọc)."""
        name, info = self._current_entry()
        label = name or info.get("name") or info.get("id") or "không có trong MODEL_LIST"
        lines = []
        if changed:
            lines.append(f"✅ Đã đổi: **{changed}**")
            lines.append(f"-# {self._description_of(info)}")
            lines.append("")
        lines.append(f"📋 Model đang dùng: **{label}**")
        lines.append(f"-# {self._description_of(info)}")
        pages = (len(self.models) + self.PAGE_SIZE - 1) // self.PAGE_SIZE
        if pages > 1:
            lines.append(f"-# Trang {self.page + 1}/{pages} · {len(self.models)} model")
        else:
            lines.append(f"-# {len(self.models)} model — mở menu bên dưới để đổi.")
        return "\n".join(lines)

    def _build_items(self):
        self.clear_items()
        start = self.page * self.PAGE_SIZE
        entries = self.models[start:start + self.PAGE_SIZE]
        options = [
            discord.SelectOption(
                label=name[:100],
                value=name,
                description=(info.get("description") or endpoint_profiles.capability_label(info))[:100],
                default=name == self.current_model_name,
            )
            for name, info in entries
        ]
        select = discord.ui.Select(
            placeholder="Chọn model...",
            options=options,
            min_values=1,
            max_values=1,
        )
        select.callback = self._on_select
        self.add_item(select)
        if self.page > 0:
            previous = discord.ui.Button(label="Trước", style=discord.ButtonStyle.secondary)
            previous.callback = self._previous_page
            self.add_item(previous)
        if start + self.PAGE_SIZE < len(self.models):
            following = discord.ui.Button(label="Tiếp", style=discord.ButtonStyle.secondary)
            following.callback = self._next_page
            self.add_item(following)
        if self.back_view is not None:
            back = discord.ui.Button(label="↩️ Quay lại cấu hình", style=discord.ButtonStyle.secondary)
            back.callback = self._back_to_config
            self.add_item(back)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hừ~... cái dropdown này của người khác mà Sensei.", ephemeral=True
            )
            return False
        return True

    async def _change_page(self, interaction: discord.Interaction, step: int):
        self.page += step
        self._build_items()
        await interaction.response.edit_message(content=self.render(), view=self)

    async def _previous_page(self, interaction: discord.Interaction):
        await self._change_page(interaction, -1)

    async def _next_page(self, interaction: discord.Interaction):
        await self._change_page(interaction, 1)

    async def _back_to_config(self, interaction: discord.Interaction):
        if self.back_view is None:
            return
        self.back_view.current_info = dict(self.current_info)
        await interaction.response.edit_message(
            content=None, embed=self.back_view.render_embed(), view=self.back_view
        )

    async def _on_select(self, interaction: discord.Interaction):
        selection = interaction.data["values"][0]
        try:
            name = await model_settings.set_model_for_user(self.owner_id, selection)
        except Exception:
            logger.exception("Không lưu được model đã chọn cho user=%s", self.owner_id)
            await interaction.response.send_message(
                "Lưu model không được rồi Sensei, thử lại sau nha.", ephemeral=True
            )
            return

        if name is None:
            await interaction.response.send_message(
                "Model này không còn trong MODEL_LIST nữa.", ephemeral=True
            )
            return

        if name == self.current_model_name:
            await interaction.response.send_message(
                "Model này đang dùng rồi nha Sensei.", ephemeral=True
            )
            return

        self.current_model_name = name
        self.current_info = dict(dict(self.models).get(name) or {})
        self.current_info["name"] = name
        if self.back_view is not None:
            self.back_view.current_info = dict(self.current_info)
        self._build_items()
        await interaction.response.edit_message(content=self.render(changed=name), view=self)


def _format_override_line(model_id: str, caps: dict) -> str:
    parts = [
        f"{modality}:{'true' if enabled else 'false'}"
        for modality, enabled in caps.items()
    ]
    return f"{model_id}={','.join(parts)}"


def _config_embed(
    profiles: list[dict],
    encryption_ready: bool,
    current_info: dict | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title="Cấu hình endpoint riêng",
        description=(
            "Chọn profile rồi bấm **Thêm / sửa**. API key chỉ nhập trong modal và được mã hóa trước khi lưu DB."
        ),
        color=discord.Color.blue(),
    )
    if current_info:
        label = current_info.get("name") or current_info.get("id") or "?"
        desc = (current_info.get("description") or "").strip()
        if not desc:
            desc = endpoint_profiles.capability_label(current_info)
        source = "endpoint riêng" if current_info.get("profile_id") else "danh sách chung"
        embed.description = (
            f"**Model đang dùng:** {label}\n{desc}\n-# Nguồn: {source}\n\n"
            + embed.description
        )
    if not encryption_ready:
        embed.description += (
            "\n\n⚠️ Chưa cấu hình `CUSTOM_ENDPOINT_ENCRYPTION_KEY` trong `.env`; "
            "hãy đặt secret trước khi lưu profile."
        )
    if profiles:
        lines = [
            f"• **{profile['name']}** — {len(profile['models'])} model"
            for profile in profiles
        ]
        embed.add_field(name="Profile của bạn", value="\n".join(lines), inline=False)
    else:
        embed.add_field(
            name="Profile của bạn",
            value="Chưa có profile. Bấm **Thêm / sửa** để tạo.",
            inline=False,
        )
    embed.add_field(
        name="Khả năng media",
        value=(
            "Tự đoán ảnh/audio/video theo model ID. Trong modal có thể đặt "
            "`model-id=image:true,audio:true,video:false` (hoặc `true/false/auto` cho ảnh)."
        ),
        inline=False,
    )
    embed.set_footer(text="Model sẽ tự dò từ endpoint; model riêng hiện trong !kei model.")
    return embed


class EndpointProfileModal(discord.ui.Modal, title="Cấu hình endpoint profile"):
    def __init__(self, owner_id: int, config_view, profile: dict | None = None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.config_view = config_view
        self.profile_id = profile.get("id") if profile else None
        self.name_input = discord.ui.TextInput(
            label="Tên profile",
            placeholder="Ví dụ: OpenRouter",
            default=profile.get("name", "") if profile else None,
            max_length=40,
        )
        self.endpoint_input = discord.ui.TextInput(
            label="OpenAI-compatible endpoint",
            placeholder="https://host.example/v1",
            default=profile.get("base_url", "") if profile else None,
            max_length=500,
        )
        self.keys_input = discord.ui.TextInput(
            label="API key (nhiều key cách nhau bằng dấu phẩy)",
            placeholder="Để trống khi sửa nếu muốn giữ key hiện tại",
            required=False,
            style=discord.TextStyle.paragraph,
            max_length=4000,
        )
        overrides = profile.get("overrides", {}) if profile else {}
        override_text = "\n".join(
            _format_override_line(model_id, caps)
            for model_id, caps in overrides.items()
            if caps
        )
        self.overrides_input = discord.ui.TextInput(
            label="Override media (ảnh/audio/video)",
            placeholder="Mỗi dòng: model-id=image:true,audio:true,video:false",
            default=override_text[:4000] if override_text else None,
            required=False,
            style=discord.TextStyle.paragraph,
            max_length=4000,
        )
        self.add_item(self.name_input)
        self.add_item(self.endpoint_input)
        self.add_item(self.keys_input)
        self.add_item(self.overrides_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            profile, model_count = await endpoint_profiles.save_profile(
                self.owner_id,
                self.profile_id,
                self.name_input.value,
                self.endpoint_input.value,
                self.keys_input.value,
                self.overrides_input.value,
            )
            model_settings.invalidate_user_cache(self.owner_id)
            self.config_view.profiles = await endpoint_profiles.list_profiles(self.owner_id)
            self.config_view.selected_profile_id = profile["id"]
            self.config_view._build_items()
            if self.config_view.config_message:
                await self.config_view.config_message.edit(
                    embed=_config_embed(
                        self.config_view.profiles,
                        endpoint_profiles.encryption_configured(),
                        self.config_view.current_info,
                    ),
                    view=self.config_view,
                )
            action = "Cập nhật" if self.profile_id else "Tạo"
            await interaction.followup.send(
                f"{action} profile **{profile['name']}** thành công; đã dò được {model_count} model. "
                f"Dùng `{config.BOT_PREFIX} model` để chọn model.",
                ephemeral=True,
            )
        except endpoint_profiles.ProfileStoreError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except Exception:
            logger.exception("Không lưu được endpoint profile của user=%s", self.owner_id)
            await interaction.followup.send(
                "Lưu profile không thành công. Kiểm tra cấu hình endpoint rồi thử lại.",
                ephemeral=True,
            )


class DeleteProfileView(discord.ui.View):
    def __init__(self, config_view, profile_id: str, owner_id: int):
        super().__init__(timeout=60)
        self.config_view = config_view
        self.profile_id = profile_id
        self.owner_id = int(owner_id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng xác nhận này không phải của bạn.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Xóa profile", style=discord.ButtonStyle.danger)
    async def confirm_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            name = await endpoint_profiles.delete_profile(self.owner_id, self.profile_id)
            model_settings.invalidate_user_cache(self.owner_id)
            self.config_view.profiles = await endpoint_profiles.list_profiles(self.owner_id)
            self.config_view.selected_profile_id = None
            self.config_view._build_items()
            if self.config_view.config_message:
                await self.config_view.config_message.edit(
                    embed=_config_embed(
                        self.config_view.profiles,
                        endpoint_profiles.encryption_configured(),
                        self.config_view.current_info,
                    ),
                    view=self.config_view,
                )
            await interaction.followup.send(f"Đã xóa profile **{name}**.", ephemeral=True)
        except Exception:
            logger.exception("Không xóa được endpoint profile của user=%s", self.owner_id)
            await interaction.followup.send("Xóa profile không thành công.", ephemeral=True)
        self.stop()

    @discord.ui.button(label="Hủy", style=discord.ButtonStyle.secondary)
    async def cancel_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Đã hủy.", view=None)
        self.stop()


class EndpointConfigView(discord.ui.View):
    def __init__(self, owner_id: int, profiles: list[dict], current_info: dict | None = None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.profiles = profiles
        self.current_info = dict(current_info or {})
        self.selected_profile_id = None
        self.config_message = None
        self._build_items()

    def _build_items(self):
        self.clear_items()
        if self.profiles:
            options = [
                discord.SelectOption(
                    label=profile["name"],
                    value=profile["id"],
                    description=f"{len(profile['models'])} model",
                    default=profile["id"] == self.selected_profile_id,
                )
                for profile in self.profiles
            ]
            select = discord.ui.Select(
                placeholder="Chọn profile để sửa hoặc xóa...",
                options=options,
                min_values=1,
                max_values=1,
            )
            select.callback = self._select_profile
            self.add_item(select)

        edit_button = discord.ui.Button(
            label="Thêm / sửa profile",
            style=discord.ButtonStyle.primary,
            disabled=not endpoint_profiles.encryption_configured(),
        )
        edit_button.callback = self._edit_profile
        self.add_item(edit_button)
        if self.profiles:
            delete_button = discord.ui.Button(
                label="Xóa profile",
                style=discord.ButtonStyle.danger,
                disabled=self.selected_profile_id is None,
            )
            delete_button.callback = self._delete_profile
            self.add_item(delete_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hừ~... bảng cấu hình này của người khác mà Sensei.", ephemeral=True
            )
            return False
        return True

    async def _select_profile(self, interaction: discord.Interaction):
        self.selected_profile_id = interaction.data["values"][0]
        self._build_items()
        await interaction.response.edit_message(view=self)

    async def _edit_profile(self, interaction: discord.Interaction):
        profile = None
        if self.selected_profile_id:
            try:
                profile = await endpoint_profiles.get_profile(
                    self.owner_id, self.selected_profile_id
                )
            except endpoint_profiles.ProfileStoreError as exc:
                await interaction.response.send_message(str(exc), ephemeral=True)
                return
        await interaction.response.send_modal(
            EndpointProfileModal(self.owner_id, self, profile)
        )

    async def _delete_profile(self, interaction: discord.Interaction):
        if not self.selected_profile_id:
            await interaction.response.send_message(
                "Chọn profile trước đã nha.", ephemeral=True
            )
            return
        profile = next(
            (p for p in self.profiles if p["id"] == self.selected_profile_id), None
        )
        await interaction.response.send_message(
            f"Chắc chắn xóa profile **{profile['name'] if profile else 'đã chọn'}**?",
            view=DeleteProfileView(self, self.selected_profile_id, self.owner_id),
            ephemeral=True,
        )

    async def on_timeout(self):
        self.stop()


def _max_tokens_value(raw) -> int:
    try:
        value = int(raw) if raw else config.MAX_OUTPUT_TOKENS_DEFAULT
    except (TypeError, ValueError):
        value = config.MAX_OUTPUT_TOKENS_DEFAULT
    return max(config.MAX_OUTPUT_TOKENS_MIN, min(value, config.MAX_OUTPUT_TOKENS_LIMIT))


def _length_label(value: str) -> str:
    value = (value or "auto").strip()
    if value.startswith("custom:"):
        return "Tự nhập" if value.split(":", 1)[1].strip() else "Tự động"
    return {
        "auto": "Tự động",
        "short": "Ngắn",
        "medium": "Vừa",
        "long": "Dài",
    }.get(value, "Tự động")


def _length_help(value: str) -> str:
    value = (value or "auto").strip()
    if value.startswith("custom:"):
        text = value.split(":", 1)[1].strip()
        return text or "Bot tự quyết định theo ngữ cảnh."
    return {
        "auto": "Bot tự quyết định theo trí nhớ và ngữ cảnh. Phù hợp nếu bạn không muốn chỉnh tay.",
        "short": "Khoảng 1 câu thoại. Hợp khi muốn trả lời nhanh, gọn.",
        "medium": "Khoảng 2-3 câu thoại. Cân bằng giữa gọn và đủ ý.",
        "long": "Khoảng 4-6 câu thoại. Hợp với roleplay chi tiết.",
    }.get(value, "Bot tự quyết định theo ngữ cảnh.")


def _max_tokens_help(value: int) -> str:
    if value <= 4096:
        return "Rất ngắn — dễ bị cắt nếu bot cần suy nghĩ nhiều."
    if value <= 8192:
        return "Vừa — mức khuyến nghị cho hầu hết mọi người."
    if value <= 12288:
        return "Dài — hợp với roleplay chi tiết."
    return "Rất dài — bot có thể viết dài hơn và tốn thời gian hơn."


def _history_turns_value(raw) -> int:
    return config.history_turns_value(raw)


def _history_turns_help(value: int) -> str:
    value = _history_turns_value(value)
    if value <= 15:
        return "Ngắn — ít context, phản hồi nhanh, dễ quên chuyện cũ."
    if value <= 20:
        return "Mặc định — cân bằng giữa context và tốc độ."
    if value <= 30:
        return "Dài — nhớ nhiều diễn biến hơn, tốn token hơn."
    return "Rất dài — hợp RP dài; có thể chậm và dễ loãng context."


_GENDER_LABELS = {"male": "Nam", "female": "Nữ", "unknown": "Không rõ"}
_GENDER_HELP = {
    "male": "Bot dùng đại từ nam khi phù hợp. Chỉ áp dụng cho bạn, không phải nhân vật BA/OC.",
    "female": "Bot dùng đại từ nữ khi phù hợp; nếu là Sensei sẽ không gọi 'thầy'.",
    "unknown": "Bot không đoán giới tính từ tên/ngoại hình; dùng tên hoặc 'Sensei'.",
}


def _gender_label(value: str) -> str:
    return _GENDER_LABELS.get(str(value or "unknown").lower(), "Không rõ")


def _gender_help(value: str) -> str:
    return _GENDER_HELP.get(str(value or "unknown").lower(), _GENDER_HELP["unknown"])


async def _settings_state(user_id: int) -> dict:
    """Đọc trạng thái các toggle hiển thị (giá trị "0" = tắt, còn lại = bật)."""

    async def _on(key: str) -> bool:
        return await db.get_setting(user_id, key) != "0"

    return {
        "nsfw_master": await _on(config.NSFW_MASTER_SETTING_KEY),
        "show_lust_level": await _on(config.SHOW_LUST_LEVEL_SETTING_KEY),
        "lust_bar": await _on(config.LUST_BAR_SETTING_KEY),
        "show_arousal": await _on(config.SHOW_AROUSAL_SETTING_KEY),
        "show_nsfw_footer": await _on(config.SHOW_NSFW_FOOTER_SETTING_KEY),
        "action_style": await _on(config.ACTION_STYLE_SETTING_KEY),
        "gender": gender_memory.parse(await db.get_memory(user_id)) or "unknown",
        "response_length": (await db.get_setting(user_id, config.RESPONSE_LENGTH_SETTING_KEY)) or "auto",
        "max_output_tokens": _max_tokens_value(await db.get_setting(user_id, config.MAX_OUTPUT_TOKENS_SETTING_KEY)),
        "history_turns": _history_turns_value(await db.get_setting(user_id, config.HISTORY_TURNS_SETTING_KEY)),
    }


_SETTING_KEY_BY_NAME = {
    "nsfw_master": config.NSFW_MASTER_SETTING_KEY,
    "show_lust_level": config.SHOW_LUST_LEVEL_SETTING_KEY,
    "lust_bar": config.LUST_BAR_SETTING_KEY,
    "show_arousal": config.SHOW_AROUSAL_SETTING_KEY,
    "show_nsfw_footer": config.SHOW_NSFW_FOOTER_SETTING_KEY,
    "action_style": config.ACTION_STYLE_SETTING_KEY,
}


def _onoff(enabled: bool) -> str:
    return "🟢 BẬT" if enabled else "🔴 TẮT"


class ConfigView(discord.ui.View):
    """Bảng cấu hình chính; phần NSFW tách sang bảng riêng."""

    def __init__(self, owner_id: int, profiles: list[dict], current_info: dict | None, settings: dict):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.profiles = list(profiles)
        self.current_info = dict(current_info or {})
        self.settings = dict(settings)
        self._sync_action_button()

    def _sync_action_button(self):
        button = self.toggle_action
        enabled = bool(self.settings.get("action_style"))
        button.label = f"✍️ Hành động: {'BẬT' if enabled else 'TẮT'}"
        button.style = discord.ButtonStyle.success if enabled else discord.ButtonStyle.secondary

    def render_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="⚙️ Cấu hình của bạn",
            description=(
                "Bấm các nút bên dưới để chỉnh. Mọi thay đổi chỉ áp dụng cho bạn."
                + chr(10) +
                "Không biết chọn gì? Cứ để mặc định rồi mở từng bảng xem mô tả."
            ),
            colour=discord.Colour.blurple(),
        )
        label = self.current_info.get("name") or self.current_info.get("id") or "mặc định"
        desc = (self.current_info.get("description") or "").strip()
        if not desc:
            desc = (
                endpoint_profiles.capability_label(self.current_info)
                if self.current_info
                else "Chưa đọc được model hiện tại."
            )
        source = "endpoint bạn tự thêm" if self.current_info.get("profile_id") else "model có sẵn"
        embed.add_field(
            name="🤖 Model đang trả lời",
            value=f"**{label}**\n{desc}\n-# Nguồn: {source}",
            inline=False,
        )
        if self.settings.get("nsfw_master"):
            nsfw_line = " · ".join(
                (
                    f"🔥 Mức ham muốn: {_onoff(bool(self.settings.get('show_lust_level')))}",
                    f"💦 Thanh độ dâm: {_onoff(bool(self.settings.get('lust_bar')))}",
                    f"💗 Độ kích thích: {_onoff(bool(self.settings.get('show_arousal')))}",
                    f"🧾 Dòng trạng thái: {_onoff(bool(self.settings.get('show_nsfw_footer')))}",
                )
            )
            nsfw_summary = f"🟢 BẬT — các mục nội dung 18+ sẽ hiện.\n{nsfw_line}"
        else:
            nsfw_summary = "🔴 TẮT — đang ẩn toàn bộ nội dung 18+."
        embed.add_field(name="🔞 Nội dung 18+", value=nsfw_summary, inline=False)
        gender_value = self.settings.get("gender", "unknown")
        embed.add_field(
            name="🧑 Giới tính của bạn",
            value=f"**{_gender_label(gender_value)}**" + chr(10) + _gender_help(gender_value),
            inline=False,
        )
        length_value = self.settings.get('response_length', 'auto')
        max_tokens_value = self.settings.get('max_output_tokens', config.MAX_OUTPUT_TOKENS_DEFAULT)
        action_on = bool(self.settings.get('action_style'))
        embed.add_field(
            name="💬 Cách bot trả lời",
            value=(
                f"📏 **Độ dài output:** {_length_label(length_value)}" + chr(10) +
                _length_help(length_value) + chr(10) +
                f"🔢 **Max token output:** {max_tokens_value}" + chr(10) +
                _max_tokens_help(_max_tokens_value(max_tokens_value)) + chr(10) +
                f"✍️ **Hành động:** {_onoff(action_on)} — " +
                ("bot được tả hành động bằng *...*." if action_on else "bot chỉ trả lời thoại, không tả hành động.")
            ),
            inline=False,
        )
        history_value = _history_turns_value(self.settings.get("history_turns", config.HISTORY_TURNS_DEFAULT))
        embed.add_field(
            name="🧠 Lịch sử trò chuyện",
            value=f"**{history_value} turn**" + chr(10) + _history_turns_help(history_value),
            inline=False,
        )
        embed.set_footer(text="Bảng riêng của bạn · chỉ áp dụng cho bạn")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hừ~... bảng cấu hình này của người khác mà Sensei.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="🌐 Cấu hình provider", style=discord.ButtonStyle.primary, row=0)
    async def open_provider(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = EndpointConfigView(self.owner_id, self.profiles, self.current_info)
        view.config_message = await interaction.response.send_message(
            embed=_config_embed(
                self.profiles,
                endpoint_profiles.encryption_configured(),
                self.current_info,
            ),
            view=view,
        )

    @discord.ui.button(label="🤖 Đổi model", style=discord.ButtonStyle.primary, row=0)
    async def open_model(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            models = await model_settings.available_models(self.owner_id)
            current_info = await model_settings.get_model_for_user(self.owner_id)
        except endpoint_profiles.ProfileStoreError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        if not models:
            await interaction.response.send_message(
                "Chưa có model nào được cấu hình.", ephemeral=True
            )
            return
        current_name = current_info.get("name") or model_settings.name_for(current_info.get("id"))
        view = ModelSelectView(
            models, self.owner_id, current_name, current_info, back_view=self
        )
        await interaction.response.edit_message(content=view.render(), embed=None, view=view)

    @discord.ui.button(label="🔞 Cấu hình NSFW", style=discord.ButtonStyle.danger, row=0)
    async def open_nsfw(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = NsfwConfigView(self.owner_id, self.profiles, self.current_info, self.settings)
        await interaction.response.edit_message(embed=view.render_embed(), view=view)

    @discord.ui.button(label="👗 Tủ đồ", style=discord.ButtonStyle.primary, row=1)
    async def open_outfit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await outfits.open_panel(interaction, self.owner_id, back_view=self)

    @discord.ui.button(label="✍️ Hành động: BẬT", style=discord.ButtonStyle.success, row=1)
    async def toggle_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.settings["action_style"] = not self.settings.get("action_style")
        await db.set_setting(
            self.owner_id,
            config.ACTION_STYLE_SETTING_KEY,
            "1" if self.settings["action_style"] else "0",
        )
        self._sync_action_button()
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    @discord.ui.button(label="📏 Độ dài output", style=discord.ButtonStyle.primary, row=1)
    async def open_length(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = LengthConfigView(self.owner_id, self.settings, back_view=self)
        view.message = interaction.message
        await interaction.response.edit_message(embed=view.render_embed(), view=view)

    @discord.ui.button(label="🔢 Max token output", style=discord.ButtonStyle.primary, row=1)
    async def open_max_tokens(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MaxTokenConfigView(self.owner_id, self.settings, back_view=self)
        view.message = interaction.message
        await interaction.response.edit_message(embed=view.render_embed(), view=view)

    @discord.ui.button(label="🧠 Lịch sử", style=discord.ButtonStyle.primary, row=2)
    async def open_history(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = HistoryConfigView(self.owner_id, self.settings, back_view=self)
        view.message = interaction.message
        await interaction.response.edit_message(embed=view.render_embed(), view=view)

    @discord.ui.button(label="🧑 Giới tính", style=discord.ButtonStyle.primary, row=2)
    async def open_gender(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = GenderConfigView(self.owner_id, self.settings, back_view=self)
        view.message = interaction.message
        await interaction.response.edit_message(embed=view.render_embed(), view=view)

    @discord.ui.button(label="🪪 Identity", style=discord.ButtonStyle.primary, row=2)
    async def open_identity(self, interaction: discord.Interaction, button: discord.ui.Button):
        current = await db.get_identity(self.owner_id)
        view = IdentityView(self.owner_id, current, back_view=self)
        view.message = interaction.message
        await interaction.response.edit_message(content=view.render(), embed=None, view=view)

    @discord.ui.button(label="Đóng", style=discord.ButtonStyle.secondary, row=1)
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Đã đóng bảng cấu hình.", embed=None, view=None
        )
        self.stop()



class LengthCustomModal(discord.ui.Modal, title="Độ dài output tự nhập"):
    def __init__(self, owner_id: int, length_view: "LengthConfigView"):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.length_view = length_view
        self.value = discord.ui.TextInput(
            label="Mô tả độ dài bạn muốn",
            placeholder="Ví dụ: 3 câu thoại, tối đa 2 hành động; trả lời ngắn gọn...",
            max_length=200,
            required=False,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction):
        text = (self.value.value or "").strip()
        value = f"custom:{text}" if text else "auto"
        await db.set_setting(self.owner_id, config.RESPONSE_LENGTH_SETTING_KEY, value)
        self.length_view.settings["response_length"] = value
        await interaction.response.defer()
        if self.length_view.message:
            await self.length_view.message.edit(embed=self.length_view.render_embed(), view=self.length_view)


class LengthConfigView(discord.ui.View):
    def __init__(self, owner_id: int, settings: dict, back_view=None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.settings = dict(settings)
        self.back_view = back_view
        self.message = None

    def render_embed(self) -> discord.Embed:
        current = self.settings.get("response_length", "auto")
        embed = discord.Embed(
            title="📏 Độ dài output",
            description=(
                "Chọn bot trả lời ngắn hay dài. "
                "Phần tả hành động *...* không tính vào số câu thoại."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Đang dùng",
            value=f"**{_length_label(current)}**" + chr(10) + _length_help(current),
            inline=False,
        )
        embed.add_field(
            name="Mẹo",
            value="Để **Tự động** nếu muốn bot linh hoạt theo ngữ cảnh. Chọn Ngắn/Vừa/Dài nếu muốn cố định.",
            inline=False,
        )
        embed.set_footer(text="Chỉ áp dụng cho bạn")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return False
        return True

    async def _set(self, interaction: discord.Interaction, value: str):
        await db.set_setting(self.owner_id, config.RESPONSE_LENGTH_SETTING_KEY, value)
        self.settings["response_length"] = value
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    @discord.ui.button(label="Tự động", style=discord.ButtonStyle.secondary, row=0)
    async def set_auto(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "auto")

    @discord.ui.button(label="Ngắn", style=discord.ButtonStyle.secondary, row=0)
    async def set_short(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "short")

    @discord.ui.button(label="Vừa", style=discord.ButtonStyle.secondary, row=0)
    async def set_medium(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "medium")

    @discord.ui.button(label="Dài", style=discord.ButtonStyle.secondary, row=0)
    async def set_long(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "long")

    @discord.ui.button(label="Tự nhập", style=discord.ButtonStyle.primary, row=1)
    async def set_custom(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.message = interaction.message
        await interaction.response.send_modal(LengthCustomModal(self.owner_id, self))

    @discord.ui.button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.back_view:
            self.back_view.settings = await _settings_state(self.owner_id)
            await interaction.response.edit_message(embed=self.back_view.render_embed(), view=self.back_view)
        else:
            await interaction.response.defer()


class MaxTokenCustomModal(discord.ui.Modal, title="Max token output"):
    def __init__(self, owner_id: int, token_view: "MaxTokenConfigView"):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.token_view = token_view
        self.value = discord.ui.TextInput(
            label="Nhập số token output (4096-16384)",
            placeholder="8192",
            max_length=5,
            required=True,
        )
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            value = int((self.value.value or "").strip())
        except (TypeError, ValueError):
            await interaction.response.send_message("Chỉ nhập số từ 4096 đến 16384.", ephemeral=True)
            return
        value = max(config.MAX_OUTPUT_TOKENS_MIN, min(value, config.MAX_OUTPUT_TOKENS_LIMIT))
        await db.set_setting(self.owner_id, config.MAX_OUTPUT_TOKENS_SETTING_KEY, str(value))
        self.token_view.settings["max_output_tokens"] = value
        await interaction.response.defer()
        if self.token_view.message:
            await self.token_view.message.edit(embed=self.token_view.render_embed(), view=self.token_view)


class MaxTokenConfigView(discord.ui.View):
    def __init__(self, owner_id: int, settings: dict, back_view=None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.settings = dict(settings)
        self.back_view = back_view
        self.message = None

    def render_embed(self) -> discord.Embed:
        current = _max_tokens_value(self.settings.get("max_output_tokens"))
        embed = discord.Embed(
            title="🔢 Max token output",
            description=(
                "Giới hạn độ dài tối đa của mỗi câu trả lời. "
                "Số càng cao bot càng viết dài; quá thấp có thể bị cắt hoặc trả lời rỗng."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Đang dùng",
            value=f"**{current} token**" + chr(10) + _max_tokens_help(current),
            inline=False,
        )
        embed.add_field(
            name="Nên chọn",
            value="**8192** là mức an toàn cho hầu hết mọi người. Chỉ tăng nếu bot hay bị cắt giữa câu.",
            inline=False,
        )
        embed.set_footer(text="Chỉ áp dụng cho bạn")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return False
        return True

    async def _set(self, interaction: discord.Interaction, value: int):
        value = max(config.MAX_OUTPUT_TOKENS_MIN, min(int(value), config.MAX_OUTPUT_TOKENS_LIMIT))
        await db.set_setting(self.owner_id, config.MAX_OUTPUT_TOKENS_SETTING_KEY, str(value))
        self.settings["max_output_tokens"] = value
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    @discord.ui.button(label="4096 (ngắn)", style=discord.ButtonStyle.secondary, row=0)
    async def set_4096(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, 4096)

    @discord.ui.button(label="8192 (vừa)", style=discord.ButtonStyle.secondary, row=0)
    async def set_8192(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, 8192)

    @discord.ui.button(label="12288 (dài)", style=discord.ButtonStyle.secondary, row=0)
    async def set_12288(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, 12288)

    @discord.ui.button(label="16384 (tối đa)", style=discord.ButtonStyle.secondary, row=0)
    async def set_16384(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, 16384)

    @discord.ui.button(label="Tự nhập", style=discord.ButtonStyle.primary, row=1)
    async def set_custom(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.message = interaction.message
        await interaction.response.send_modal(MaxTokenCustomModal(self.owner_id, self))

    @discord.ui.button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.back_view:
            self.back_view.settings = await _settings_state(self.owner_id)
            await interaction.response.edit_message(embed=self.back_view.render_embed(), view=self.back_view)
        else:
            await interaction.response.defer()


class HistoryConfigView(discord.ui.View):
    def __init__(self, owner_id: int, settings: dict, back_view=None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.settings = dict(settings)
        self.back_view = back_view
        self.message = None
        self._build_items()

    def _current(self) -> int:
        return _history_turns_value(self.settings.get("history_turns", config.HISTORY_TURNS_DEFAULT))

    def _build_items(self):
        self.clear_items()
        current = self._current()
        options = [
            discord.SelectOption(
                label=f"{turns} turn",
                value=str(turns),
                description=_history_turns_help(turns)[:100],
                default=turns == current,
            )
            for turns in config.HISTORY_TURNS_CHOICES
        ]
        select = discord.ui.Select(
            placeholder="Chọn số turn lịch sử...",
            options=options,
            min_values=1,
            max_values=1,
        )
        select.callback = self._on_select
        self.add_item(select)
        back = discord.ui.Button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
        back.callback = self._back
        self.add_item(back)

    def render_embed(self) -> discord.Embed:
        current = self._current()
        embed = discord.Embed(
            title="🧠 Số turn lịch sử",
            description=(
                "Số lượt hội thoại gần nhất bot đọc lại trong kênh. "
                "Tin liên tiếp cùng người gửi được tính là 1 turn."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Đang dùng",
            value=f"**{current} turn**" + chr(10) + _history_turns_help(current),
            inline=False,
        )
        embed.add_field(
            name="Nên chọn",
            value="**20 turn** là mặc định, cân bằng giữa context và tốc độ. Tăng nếu muốn bot nhớ lâu hơn; giảm nếu thấy chậm/lặp.",
            inline=False,
        )
        embed.set_footer(text="Chỉ áp dụng cho bạn · áp dụng từ lượt sau")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction):
        value = config.history_turns_value(interaction.data["values"][0])
        await db.set_setting(self.owner_id, config.HISTORY_TURNS_SETTING_KEY, str(value))
        self.settings["history_turns"] = value
        self._build_items()
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    async def _back(self, interaction: discord.Interaction):
        if self.back_view:
            self.back_view.settings = await _settings_state(self.owner_id)
            await interaction.response.edit_message(embed=self.back_view.render_embed(), view=self.back_view)
        else:
            await interaction.response.defer()


class GenderConfigView(discord.ui.View):
    def __init__(self, owner_id: int, settings: dict, back_view=None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.settings = dict(settings)
        self.back_view = back_view
        self.message = None
        self._sync_buttons()

    def _sync_buttons(self):
        current = str(self.settings.get("gender") or "unknown").lower()
        for value, button in (
            ("male", self.set_male),
            ("female", self.set_female),
            ("unknown", self.set_unknown),
        ):
            button.style = (
                discord.ButtonStyle.success
                if current == value
                else discord.ButtonStyle.secondary
            )

    def render_embed(self) -> discord.Embed:
        value = str(self.settings.get("gender") or "unknown").lower()
        embed = discord.Embed(
            title="🧑 Giới tính của bạn",
            description=(
                "Chọn giới tính để bot xưng hô đúng hơn. "
                "Đây là giới tính của bạn, không phải giới tính nhân vật BA/OC."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Đang chọn",
            value=f"**{_gender_label(value)}**" + chr(10) + _gender_help(value),
            inline=False,
        )
        embed.set_footer(text="Chỉ áp dụng cho bạn · lưu trong memory")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return False
        return True

    async def _set(self, interaction: discord.Interaction, value: str):
        stored = None if value == "unknown" else value
        await db.set_gender_memory(self.owner_id, stored)
        self.settings["gender"] = stored or "unknown"
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    @discord.ui.button(label="Nam", style=discord.ButtonStyle.secondary, row=0)
    async def set_male(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "male")

    @discord.ui.button(label="Nữ", style=discord.ButtonStyle.secondary, row=0)
    async def set_female(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "female")

    @discord.ui.button(label="Không rõ", style=discord.ButtonStyle.secondary, row=0)
    async def set_unknown(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "unknown")

    @discord.ui.button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.back_view:
            self.back_view.settings = await _settings_state(self.owner_id)
            await interaction.response.edit_message(
                content=None, embed=self.back_view.render_embed(), view=self.back_view
            )
        else:
            await interaction.response.defer()


class NsfwConfigView(discord.ui.View):
    """Bảng con: bật/tắt hiển thị các mục NSFW (không đụng dữ liệu/logic AI)."""

    _GRANULAR = (
        ("show_lust_level", "🔥 Mức ham muốn", "mức ham muốn của bot"),
        ("lust_bar", "💦 Thanh độ dâm", "thanh độ dâm"),
        ("show_arousal", "💗 Độ kích thích", "mức kích thích"),
        ("show_nsfw_footer", "🧾 Dòng trạng thái", "dòng cảm xúc NSFW cuối tin nhắn"),
    )

    def __init__(self, owner_id: int, profiles: list[dict], current_info: dict | None, settings: dict):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.profiles = list(profiles)
        self.current_info = dict(current_info or {})
        self.settings = dict(settings)
        self._sync_buttons()

    def _sync_buttons(self):
        master = bool(self.settings.get("nsfw_master"))
        master_button = self.toggle_nsfw_master
        master_button.label = f"🔞 Nội dung 18+: {'BẬT' if master else 'TẮT'}"
        master_button.style = (
            discord.ButtonStyle.success if master else discord.ButtonStyle.secondary
        )
        labels = {name: label for name, label, _ in self._GRANULAR}
        for name, button in (
            ("show_lust_level", self.toggle_lust_level),
            ("lust_bar", self.toggle_lust_bar),
            ("show_arousal", self.toggle_arousal),
            ("show_nsfw_footer", self.toggle_footer),
        ):
            enabled = bool(self.settings.get(name))
            button.label = f"{labels[name]}: {'BẬT' if enabled else 'TẮT'}"
            button.style = (
                discord.ButtonStyle.success if enabled and master else discord.ButtonStyle.secondary
            )
            button.disabled = not master

    def render_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🔞 Cấu hình nội dung 18+",
            description="Bật/tắt các phần nội dung người lớn mà bạn muốn thấy. Chỉ thay đổi hiển thị, không xoá dữ liệu hay đổi cách AI trả lời.",
            colour=discord.Colour.red(),
        )
        master = bool(self.settings.get("nsfw_master"))
        embed.add_field(
            name="Bật/tắt tất cả",
            value=(
                "🟢 BẬT — các mục bên dưới có thể chỉnh."
                if master
                else "🔴 TẮT — đang ẩn toàn bộ nội dung 18+."
            ),
            inline=False,
        )
        if master:
            lines = [
                f"{label}: {_onoff(bool(self.settings.get(name)))}"
                + ("" if self.settings.get(name) else f" — bật để hiện {desc}")
                for name, label, desc in self._GRANULAR
            ]
        else:
            lines = ["Đang tắt toàn bộ. Bật lại ở trên nếu muốn chỉnh từng mục."]
        embed.add_field(name="Các mục hiển thị", value="\n".join(lines), inline=False)
        embed.set_footer(text="Bảng riêng của bạn · chỉ áp dụng cho bạn")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hừ~... bảng cấu hình này của người khác mà Sensei.", ephemeral=True
            )
            return False
        return True

    async def _toggle(self, interaction: discord.Interaction, name: str):
        self.settings[name] = not self.settings.get(name)
        await db.set_setting(
            self.owner_id,
            _SETTING_KEY_BY_NAME[name],
            "1" if self.settings[name] else "0",
        )
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.render_embed(), view=self)

    @discord.ui.button(label="🔞 Nội dung 18+: BẬT", style=discord.ButtonStyle.success, row=0)
    async def toggle_nsfw_master(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, "nsfw_master")

    @discord.ui.button(label="🔥 Mức ham muốn: BẬT", style=discord.ButtonStyle.success, row=0)
    async def toggle_lust_level(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, "show_lust_level")

    @discord.ui.button(label="💦 Thanh độ dâm: BẬT", style=discord.ButtonStyle.success, row=0)
    async def toggle_lust_bar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, "lust_bar")

    @discord.ui.button(label="💗 Độ kích thích: BẬT", style=discord.ButtonStyle.success, row=1)
    async def toggle_arousal(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, "show_arousal")

    @discord.ui.button(label="🧾 Dòng trạng thái: BẬT", style=discord.ButtonStyle.success, row=1)
    async def toggle_footer(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, "show_nsfw_footer")

    @discord.ui.button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
    async def back_to_main(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ConfigView(self.owner_id, self.profiles, self.current_info, self.settings)
        await interaction.response.edit_message(embed=view.render_embed(), view=view)


class IdentityModal(discord.ui.Modal, title="Identity của bạn"):
    def __init__(self, owner_id: int, identity_view: "IdentityView | None" = None):
        super().__init__(timeout=600)
        self.owner_id = int(owner_id)
        self.identity_view = identity_view
        self.text_input = discord.ui.TextInput(
            placeholder="Mô tả bản thân/nhân vật của bạn (có thể để trống nếu upload file)...",
            required=False,
            style=discord.TextStyle.paragraph,
            max_length=4000,
        )
        self.file_input = discord.ui.FileUpload(required=False, max_values=1)
        self.add_item(
            discord.ui.Label(
                text="Nội dung identity",
                description="Gõ trực tiếp nếu không upload file.",
                component=self.text_input,
            )
        )
        self.add_item(
            discord.ui.Label(
                text="Hoặc upload file",
                description="Hỗ trợ .txt / .md, tối đa 1 file.",
                component=self.file_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if self.file_input.values:
                content = await identity_mod.read_identity_attachment(self.file_input.values[0])
            if not content:
                content = identity_mod.normalize_identity(self.text_input.value)
            if not content:
                await interaction.followup.send(
                    "Chưa có nội dung nào. Gõ vào ô hoặc upload file .txt/.md rồi thử lại nha.",
                    ephemeral=True,
                )
                return
            await db.set_identity(self.owner_id, content)
            if self.identity_view is not None:
                self.identity_view.current = content
                self.identity_view._build_items()
                if self.identity_view.message is not None:
                    await self.identity_view.message.edit(
                        content=self.identity_view.render(),
                        view=self.identity_view,
                    )
            preview = content if len(content) <= 500 else content[:500] + "..."
            await interaction.followup.send(
                f"Đã lưu identity ({len(content)} ký tự):\n>>> {preview}",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except Exception:
            logger.exception("Không lưu được identity của user=%s", self.owner_id)
            await interaction.followup.send(
                "Lưu identity không thành công, thử lại sau nha.", ephemeral=True
            )


class IdentityView(discord.ui.View):
    def __init__(self, owner_id: int, current: str, back_view=None):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.current = current or ""
        self.back_view = back_view
        self.message = None
        self._build_items()

    def render(self) -> str:
        if not self.current:
            return (
                "**Identity** — chưa đặt.\n"
                "Bấm **Nhập / Sửa** để gõ trực tiếp hoặc upload file `.txt`/`.md`."
            )
        preview = self.current if len(self.current) <= 300 else self.current[:300] + "..."
        return f"**Identity hiện tại** ({len(self.current)} ký tự):\n>>> {preview}"

    def _build_items(self):
        self.clear_items()
        edit_button = discord.ui.Button(label="Nhập / Sửa", style=discord.ButtonStyle.primary, row=0)
        edit_button.callback = self._edit
        self.add_item(edit_button)
        view_button = discord.ui.Button(label="Xem", style=discord.ButtonStyle.secondary, row=0)
        view_button.callback = self._view
        self.add_item(view_button)
        if self.current:
            delete_button = discord.ui.Button(label="Xóa", style=discord.ButtonStyle.danger, row=0)
            delete_button.callback = self._delete
            self.add_item(delete_button)
        if self.back_view is not None:
            back_button = discord.ui.Button(label="↩️ Quay lại", style=discord.ButtonStyle.secondary, row=1)
            back_button.callback = self._back
            self.add_item(back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hừ~... identity này của người khác mà Sensei.", ephemeral=True
            )
            return False
        return True

    async def _edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(IdentityModal(self.owner_id, self))

    async def _view(self, interaction: discord.Interaction):
        if not self.current:
            await interaction.response.send_message(
                "Chưa có identity nào. Bấm **Nhập / Sửa** để thêm nha.", ephemeral=True
            )
            return
        text = self.current
        if len(text) > 1900:
            text = text[:1900] + "\n...[cắt bớt]..."
        await interaction.response.send_message(
            f"**Identity hiện tại:**\n>>> {text}", ephemeral=True
        )

    async def _back(self, interaction: discord.Interaction):
        if self.back_view is None:
            await interaction.response.defer()
            return
        self.back_view.settings = await _settings_state(self.owner_id)
        await interaction.response.edit_message(
            content=None, embed=self.back_view.render_embed(), view=self.back_view
        )

    async def _delete(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await db.clear_identity(self.owner_id)
            self.current = ""
            self._build_items()
            if self.message is not None:
                await self.message.edit(content=self.render(), view=self)
            await interaction.followup.send("Đã xóa identity rồi nha.", ephemeral=True)
        except Exception:
            logger.exception("Không xóa được identity của user=%s", self.owner_id)
            await interaction.followup.send(
                "Xóa identity không thành công, thử lại sau nha.", ephemeral=True
            )



async def _forget_user_data(user_id: int) -> None:
    await db.clear_memory(user_id)
    await db.clear_user_settings(user_id)
    await db.clear_personalization(user_id)
    await db.clear_identity(user_id)
    await db.clear_global_history(user_id)
    await memories.forget(user_id)
    from affection import bond, special
    await bond.clear_bond(user_id)
    special.invalidate(user_id)


class ForgetConfirmModal(discord.ui.Modal, title="Xác nhận xóa toàn bộ dữ liệu"):
    def __init__(self, owner_id: int, expected_username: str, confirm_view: "ForgetConfirmView"):
        super().__init__(timeout=300)
        self.owner_id = int(owner_id)
        self.expected_username = expected_username
        self.confirm_view = confirm_view
        self.username_input = discord.ui.TextInput(
            label="Nhập chính xác username của bạn",
            placeholder=expected_username[:100],
            max_length=100,
            required=True,
        )
        self.phrase_input = discord.ui.TextInput(
            label='Nhập cụm "XOA" để xác nhận',
            placeholder="XOA",
            max_length=10,
            required=True,
        )
        self.add_item(self.username_input)
        self.add_item(self.phrase_input)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Modal này không phải của bạn.", ephemeral=True
            )
            return
        username = str(self.username_input.value or "").strip()
        phrase = str(self.phrase_input.value or "").strip()
        if username != self.expected_username:
            await interaction.response.send_message(
                "Username không khớp. Phải nhập chính xác, phân biệt hoa thường.",
                ephemeral=True,
            )
            return
        if phrase.upper() != "XOA":
            await interaction.response.send_message(
                'Cụm xác nhận phải là "XOA".', ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await _forget_user_data(self.owner_id)
        except Exception:
            logger.exception("Không xóa được dữ liệu của user=%s", self.owner_id)
            await interaction.followup.send(
                "Xóa dữ liệu không thành công. Thử lại sau nha.", ephemeral=True
            )
            return
        self.confirm_view.stop()
        if self.confirm_view.message is not None:
            try:
                await self.confirm_view.message.edit(
                    content="Đã xóa toàn bộ dữ liệu của Sensei. Coi như mới quen lại từ đầu.",
                    view=None,
                )
            except discord.HTTPException:
                pass
        await interaction.followup.send(
            "Đã xóa toàn bộ memory, personalization, identity, lịch sử chat và bond.",
            ephemeral=True,
        )


class ForgetConfirmView(discord.ui.View):
    def __init__(self, owner_id: int, expected_username: str):
        super().__init__(timeout=120)
        self.owner_id = int(owner_id)
        self.expected_username = expected_username
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng xác nhận này không phải của bạn.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Tôi hiểu, xác nhận xóa", style=discord.ButtonStyle.danger)
    async def open_modal(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            ForgetConfirmModal(self.owner_id, self.expected_username, self)
        )

    @discord.ui.button(label="Hủy", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Đã hủy. Không xóa dữ liệu nào.", view=None
        )
        self.stop()


_INTIMACY_ACT_ORDER = ("sex", "job", "toy", "finger", "oral")


def _intimacy_time(iso: str | None) -> str:
    if not iso:
        return "?"
    try:
        from datetime import datetime, timezone
        when = datetime.fromisoformat(str(iso))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.astimezone(config.GMT7).strftime("%H:%M %d/%m")
    except (TypeError, ValueError):
        return "?"


def _intimacy_event_label(row: dict | None) -> str:
    if not row:
        return "chưa có"
    if row.get("kind") == "cum":
        place = row.get("cum_place") or "?"
        return f"Xuất ({intimacy.CUM_LABELS.get(place, place)})"
    act = row.get("act") or "?"
    return intimacy.ACT_LABELS.get(act, act)


async def _intimacy_stats_embed(user_id: int) -> discord.Embed:
    stats = await db.get_intimacy_stats(user_id)
    acts = stats.get("acts") or {}
    cums = stats.get("cums") or {}
    lines = []
    act_line = " · ".join(
        f"**{intimacy.ACT_LABELS.get(act, act)}** {acts[act]}"
        for act in _INTIMACY_ACT_ORDER if acts.get(act)
    )
    if act_line:
        lines.append(act_line)
    elif not acts.get("show"):
        lines.append("*Chưa có dữ liệu thân mật.*")
    if acts.get("show"):
        lines.append(f"👀 Show: **{acts['show']}**")
    if cums:
        cum_line = " · ".join(
            f"{intimacy.CUM_LABELS.get(place, place)} {count}"
            for place, count in sorted(cums.items(), key=lambda kv: -kv[1])
        )
        lines.append(f"💦 Xuất: {cum_line}")
    last = stats.get("last")
    if last:
        lines.append(
            f"🕒 Gần nhất: {_intimacy_event_label(last)} · {_intimacy_time(last.get('created_at'))}"
        )
    embed = discord.Embed(
        title="💞 Thống kê thân mật",
        description="\n".join(lines),
        colour=discord.Colour.from_rgb(244, 143, 177),
    )
    return embed


async def _intimacy_summary_embed(user_id: int) -> discord.Embed:
    row = await db.get_latest_daily_summary(user_id)
    if not row:
        return discord.Embed(
            title="📝 Tóm tắt gần đây",
            description="*Chưa có tóm tắt nào.*",
            colour=discord.Colour.from_rgb(149, 117, 205),
        )
    try:
        payload = json.loads(row.get("summary_json") or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    labels = (
        ("facts", "Sự kiện"),
        ("promises", "Lời hứa"),
        ("emotional_milestones", "Cột mốc"),
        ("h_preferences", "Sở thích"),
    )
    lines = []
    for key, label in labels:
        values = payload.get(key) if isinstance(payload, dict) else None
        if not isinstance(values, list) or not values:
            continue
        shown = []
        for value in values[:2]:
            text = str(value).strip().replace("\n", " ")
            if text:
                shown.append(text[:160])
        if shown:
            lines.append(f"**{label}:** " + " · ".join(shown))
    description = "\n".join(lines)[:900] or "*Chưa có nội dung tóm tắt.*"
    embed = discord.Embed(
        title="📝 Tóm tắt gần đây",
        description=description,
        colour=discord.Colour.from_rgb(149, 117, 205),
    )
    embed.set_footer(text="Tóm tắt mới nhất · không phải transcript")
    return embed


async def _intimacy_last_embed(user_id: int) -> discord.Embed:
    events = await db.get_recent_intimacy_events(user_id, limit=8, kind=None)
    if not events:
        description = "*Chưa có hoạt động nào.*"
    else:
        description = "\n".join(
            f"• {_intimacy_time(row.get('created_at'))} — {_intimacy_event_label(row)}"
            for row in events
        )
    embed = discord.Embed(
        title="🕒 Hoạt động gần đây",
        description=description,
        colour=discord.Colour.from_rgb(255, 183, 77),
    )
    embed.set_footer(text="8 sự kiện mới nhất")
    return embed


def _countdown(days: int | None) -> str:
    if days is None:
        return "?"
    return "hôm nay" if days == 0 else f"còn {days} ngày"


async def _milestones_embed(user_id: int, include_nsfw: bool = False) -> discord.Embed:
    await memories.ensure_milestones(user_id, bond=affection.get_bond(user_id))
    all_rows = await memories.get_milestones(user_id, limit=24)
    rows = [
        row for row in all_rows
        if include_nsfw or row.get("event_key") not in memories.NSFW_MILESTONE_KEYS
    ]
    hidden = len(rows) < len(all_rows)
    rows = rows[:8]
    upcoming = await memories.upcoming_dates(user_id)
    lines = [f"💞 Bên nhau: **{upcoming['days_together']} ngày**"]

    birthday = upcoming.get("birthday")
    if birthday:
        lines.append(
            f"🎂 Sinh nhật Sensei: **{birthday['day']:02d}/{birthday['month']:02d}** — "
            f"{_countdown(birthday['days_left'])}"
        )
    else:
        lines.append(
            f"🎂 Sinh nhật: *chưa lưu* — dùng `{config.BOT_PREFIX} birthday DD/MM`"
        )

    next_100 = upcoming["next_100"]
    lines.append(f"⏳ Mốc tiếp theo: **{next_100['days']} ngày** — {_countdown(next_100['days_left'])}")
    next_365 = upcoming["next_365"]
    if next_365["days"] != next_100["days"]:
        lines.append(f"🎉 1 năm: **{next_365['days']} ngày** — {_countdown(next_365['days_left'])}")

    if rows:
        lines.append("")
        lines.append("**Đã ghi nhận:**")
        for row in rows:
            title = str(row.get("title") or "?").strip()
            if row.get("event_key") == "first_special":
                detail = str(row.get("detail") or "").strip()
                if detail and detail != title:
                    title = f"{title} — {detail}"
            lines.append(f"• {_intimacy_time(row.get('created_at'))} — {title}")
    else:
        lines.append("")
        lines.append("*Chưa có cột mốc nào.*")
    if hidden:
        lines.append("*Một số cột mốc riêng tư được ẩn.*")

    embed = discord.Embed(
        title="🏅 Cột mốc của hai người",
        description="\n".join(lines)[:3500],
        colour=discord.Colour.from_rgb(244, 143, 177),
    )
    return embed


async def _treasures_embed(user_id: int, include_nsfw: bool = False) -> discord.Embed:
    all_rows = await memories.get_treasures(user_id, limit=30)
    filtered = [
        row for row in all_rows
        if include_nsfw or "nsfw" not in str(row.get("source") or "").lower()
    ]
    rows = filtered[:10]
    hidden = len(filtered) < len(all_rows)
    exp = await affection.get_experience(user_id)
    lines = [f"✨ Tổng kỷ niệm vặt: **{exp:.1f}**", ""]
    if rows:
        for row in rows:
            amount = float(row.get("amount") or 0.0)
            detail = str(row.get("detail") or "").strip().replace("\n", " ")[:120]
            lines.append(
                f"• {_intimacy_time(row.get('created_at'))} — **{amount:+g}**"
                + (f" · {detail}" if detail else "")
            )
    else:
        lines.append("*Chưa có kỷ niệm nào.*")
    if hidden:
        lines.append("*Một số kỷ niệm riêng tư được ẩn.*")
    embed = discord.Embed(
        title="💎 Kỷ niệm gần đây",
        description="\n".join(lines)[:3500],
        colour=discord.Colour.from_rgb(255, 183, 77),
    )
    return embed


async def _promises_embed(user_id: int) -> discord.Embed:
    promises = await memories.get_promises(user_id, limit=5)
    if not promises:
        description = (
            "*Chưa có lời hứa nào trong tóm tắt gần nhất.*\n"
            "Daily summary chạy lúc 00:00 giờ địa phương; thử lại sau khi có tóm tắt nha."
        )
    else:
        lines = []
        for promise in promises:
            line = f"• {promise['text']}"
            if promise.get("expires_at"):
                line += f" *(hết hạn {promise['expires_at']})*"
            lines.append(line)
        description = "\n".join(lines)[:3500]
    embed = discord.Embed(
        title="🤝 Lời hứa còn hiệu lực",
        description=description,
        colour=discord.Colour.from_rgb(149, 117, 205),
    )
    return embed


async def _birthday_embed(user_id: int) -> discord.Embed:
    status = await memories.birthday_status(user_id)
    if not status:
        description = (
            "*Chưa lưu sinh nhật.*\n"
            f"Dùng `{config.BOT_PREFIX} birthday DD/MM` để lưu, ví dụ `{config.BOT_PREFIX} birthday 14/02`."
        )
    else:
        upcoming = await memories.upcoming_dates(user_id)
        description = (
            f"🎂 Sinh nhật: **{status['text']}**\n"
            f"⏳ {_countdown(status['days_left'])}\n"
            f"💞 Bên nhau: **{upcoming['days_together']} ngày**"
        )
    embed = discord.Embed(
        title="🎂 Sinh nhật của Sensei",
        description=description,
        colour=discord.Colour.from_rgb(255, 138, 128),
    )
    embed.set_footer(text="Chỉ lưu ngày/tháng · DM-only")
    return embed


class IntimacyStatsView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=300)
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "Hừ~ mấy số này của người khác mà...", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="📊 Số liệu", style=discord.ButtonStyle.primary)
    async def stats_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=await _intimacy_stats_embed(self.user_id), view=self
        )

    @discord.ui.button(label="📝 Tóm tắt", style=discord.ButtonStyle.secondary)
    async def summary_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=await _intimacy_summary_embed(self.user_id), view=self
        )

    @discord.ui.button(label="🕒 Lần cuối", style=discord.ButtonStyle.secondary)
    async def last_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=await _intimacy_last_embed(self.user_id), view=self
        )


async def handle_command(message: discord.Message, user_text: str) -> bool:
    lowered = user_text.lower().strip()
    logger.info(
        "[CMD] %s (%s) trong channel=%s: %r",
        message.author, message.author.id, message.channel.id, lowered,
    )

    if lowered == "clear":
        await message.channel.send(config.CLEAR_CONFIRM_TEXT)
        return True

    if lowered == "gift" or lowered.startswith("gift "):
        arg = user_text.strip()[4:].strip()
        await gifts.handle(message, arg)
        return True

    if lowered == "outfit" or lowered.startswith("outfit "):
        arg = user_text.strip()[6:].strip()
        await outfits.handle(message, arg)
        return True

    if lowered == "scene":
        await scenes.send_panel(message)
        return True

    if lowered == "help":
        for part in _split_for_discord(HELP_TEXT):
            await message.channel.send(part)
        return True

    if lowered == "config":
        try:
            profiles = await endpoint_profiles.list_profiles(message.author.id)
        except endpoint_profiles.ProfileStoreError as exc:
            await message.channel.send(str(exc))
            return True
        try:
            current_info = await model_settings.get_model_for_user(message.author.id)
        except Exception:
            logger.exception("Không đọc được model hiện tại của user=%s", message.author.id)
            current_info = None
        settings = await _settings_state(message.author.id)
        view = ConfigView(message.author.id, profiles, current_info, settings)
        await message.channel.send(embed=view.render_embed(), view=view)
        return True

    if lowered in ("addchannel", "add channel"):
        perms = getattr(message.author, "guild_permissions", None)
        if not message.guild or not (perms and perms.manage_guild):
            await message.channel.send("Hừ~... cái này cần quyền quản lý server mới bật được á Sensei.")
            return True
        await db.add_auto_channel(message.channel.id, message.guild.id)
        await message.channel.send(f"Đã bật auto-respond ở kênh này. Giờ em sẽ trả lời mọi tin nhắn ở đây luôn~")
        return True

    if lowered in ("removechannel", "remove channel"):
        perms = getattr(message.author, "guild_permissions", None)
        if not message.guild or not (perms and perms.manage_guild):
            await message.channel.send("Hừ~... cái này cần quyền quản lý server mới tắt được á Sensei.")
            return True
        removed = await db.remove_auto_channel(message.channel.id)
        if removed:
            await message.channel.send("Đã tắt auto-respond ở kênh này rồi nha.")
        else:
            await message.channel.send("Kênh này đâu có bật auto-respond đâu Sensei?")
        return True

    if lowered.startswith("remember "):
        note = user_text[len("remember "):].strip()
        if note:
            await db.append_memory(message.author.id, note)
            await message.channel.send("Hừ~ em nhớ rồi đó nha.")
        else:
            await message.channel.send("Nhớ... cái gì cơ Sensei? Chưa thấy nói gì hết á.")
        return True

    if lowered in ("identity", "id"):
        if message.attachments:
            try:
                content = await identity_mod.read_identity_attachment(message.attachments[0])
                await db.set_identity(message.author.id, content)
                await message.channel.send(
                    f"Đã lưu identity từ file ({len(content)} ký tự)."
                )
            except ValueError as exc:
                await message.channel.send(str(exc))
                return True
        current = await db.get_identity(message.author.id)
        view = IdentityView(message.author.id, current)
        view.message = await message.channel.send(view.render(), view=view)
        return True

    if lowered in ("identity clear", "id clear"):
        await db.clear_identity(message.author.id)
        await message.channel.send("Đã xóa identity của bạn rồi nha.")
        return True

    if lowered == "forget":
        username = getattr(message.author, "name", None) or str(message.author)
        view = ForgetConfirmView(message.author.id, username)
        view.message = await message.channel.send(
            f"⚠️ **Xóa toàn bộ dữ liệu của bạn?** Việc này xóa memory, personalization, identity, lịch sử chat, bond và quan hệ đặc biệt; không thể hoàn tác. Bấm nút bên dưới, rồi nhập chính xác username **{username}** và cụm **XOA** để xác nhận.",
            view=view,
        )
        return True

    if lowered == "reasoning":
        row = await db.get_last_reasoning(message.channel.id, message.author.id)
        if not row:
            await message.channel.send("Chưa có reasoning nào được lưu ở kênh này (model có thể không hỗ trợ, hoặc chưa trả lời lần nào).")
        else:
            text = row["reasoning"]
            if len(text) > 1800:
                text = text[:1800] + "\n...[cắt bớt]..."
            await message.channel.send(f"🧠 Reasoning gần nhất ({row['created_at']}):\n```{text}```")
        return True

    if lowered == "model":
        try:
            models = await model_settings.available_models(message.author.id)
            current_info = await model_settings.get_model_for_user(message.author.id)
        except endpoint_profiles.ProfileStoreError as exc:
            await message.channel.send(str(exc))
            return True
        if not models:
            await message.channel.send("Chưa có model nào được cấu hình.")
            return True
        current_name = current_info.get("name") or model_settings.name_for(current_info.get("id"))
        view = ModelSelectView(models, message.author.id, current_name, current_info)
        view.message = await message.channel.send(view.render(), view=view)
        return True

    if lowered in ("action", "actions") or lowered.startswith("action "):
        enabled = None
        arg = lowered.split(" ", 1)[1].strip() if " " in lowered else ""
        if arg in ("on", "bat", "bật", "1"):
            enabled = True
        elif arg in ("off", "tat", "tắt", "0"):
            enabled = False
        if enabled is None:
            current = await db.get_setting(message.author.id, config.ACTION_STYLE_SETTING_KEY)
            enabled = current == "0"
        await db.set_setting(message.author.id, config.ACTION_STYLE_SETTING_KEY, "1" if enabled else "0")
        await message.channel.send(
            "Đã BẬT kiểu mô tả hành động bằng \\*...\\* nha~" if enabled
            else "Đã TẮT kiểu mô tả hành động bằng \\*...\\* nha~"
        )
        return True

    if lowered == "lust reset":
        await affection.reset_lewd(message.author.id)
        await message.channel.send("Đã reset Lust của Sensei về 0 nha~")
        return True

    if lowered in ("arousal reset", "reset arousal"):
        target = message.author
        mentioned = message.mentions[0] if message.mentions else None
        if mentioned and mentioned.id != message.author.id:
            perms = getattr(message.author, "guild_permissions", None)
            if not perms or not (perms.administrator or perms.manage_guild):
                await message.channel.send("Chỉ admin mới reset arousal cho người khác được nha~")
                return True
            target = mentioned
        await affection.reset_arousal(target.id)
        if target.id == message.author.id:
            await message.channel.send("Đã reset arousal (hưng phấn) của Sensei về 0 nha~")
        else:
            await message.channel.send(f"Đã reset arousal của {target.display_name} về 0 nha~")
        return True

    if lowered == "speedrun":
        result = await affection.toggle_speedrun(message.author.id)
        if result["state"]:
            lines = ["Hừ~ Speedrun mode đã BẬT rồi đó nha~"]
            if result.get("bond_raised"):
                lines.append(
                    f"Bond của Sensei đã được nâng lên mốc {int(config.SPEEDRUN_BOND_START)} "
                    f"(từ {result['bond_before']:.1f})."
                )
            else:
                lines.append(f"Bond hiện tại {result['bond']:.1f} giữ nguyên.")
            if result.get("lust_floor_applied"):
                lines.append(
                    f"Lust nền tối thiểu lv{int(config.SPEEDRUN_LUST_FLOOR)} "
                    f"(lv{result['lust_before']} → lv{result['lust_after']})."
                )
            else:
                lines.append(
                    f"Lust nền hiện tại lv{result['lust']} "
                    f"(mức tối thiểu khi bật speedrun: lv{int(config.SPEEDRUN_LUST_FLOOR)})."
                )
            lines.append(
                f"Từ giờ Bond tăng nhanh hơn (x{config.SPEEDRUN_BOND_MULT}), ngưỡng Bond cho phép "
                f"chủ động 18+ hạ xuống {int(config.SPEEDRUN_NSFW_BOND_THRESHOLD)}."
            )
            lines.append(
                "Bật speedrun là đủ điều kiện 18+ ngay, dành cho Sensei muốn thỏa mãn nhanh; "
                "không cần dạo đầu dài."
            )
            lines.append(
                "Lưu ý: tắt speedrun **KHÔNG** làm giảm Bond/Lust đã có — phần đã tăng là không thể hoàn tác, "
                "tắt chỉ ngừng việc tăng nhanh thôi nha."
            )
        else:
            lines = [
                "Hừ~ Speedrun mode đã TẮT rồi đó nha~",
                "Bond và Lust Sensei đã có vẫn giữ nguyên, không bị giảm đâu — chỉ là hết tăng nhanh thôi.",
            ]
        await message.channel.send("\n".join(lines))
        return True

    if lowered == "mood":
        is_dm = message.guild is None or bool(getattr(message.channel, "nsfw", False))
        d = affection.describe_mood(message.author.id, is_dm=is_dm)
        vec = d.get("vec") or {}
        mood_label = _MOOD_VI.get(d["label"], d["label"])
        lines = [
            f"🎭 **Mood** — {mood_label} ({d['valence']:+.1f})",
            "📊 **Tất cả trục cảm xúc:**",
        ]
        for key, label in _EMO_VI.items():
            val = float(vec.get(key, 0.0) or 0.0)
            lines.append(f"- {label} (`{key}`): {val * 100:.0f}% ({_vi_intensity(val)})")
        from affection import mood as mood_mod
        if mood_mod.is_sleeping():
            lines.append("😴 Đang ngủ")
        show_arousal = (
            await db.get_setting(message.author.id, config.NSFW_MASTER_SETTING_KEY) != "0"
            and await db.get_setting(message.author.id, config.SHOW_AROUSAL_SETTING_KEY) != "0"
        )
        if is_dm and show_arousal:
            arousal = await affection.get_arousal(message.author.id)
            lines.append(f"💗 **Độ nứng** — {make_bar(arousal, 100.0, 10)} {arousal:.0f}/100")
        await message.channel.send("\n".join(lines))
        return True

    if lowered == "stats":
        await message.channel.send(
            embed=await _intimacy_stats_embed(message.author.id),
            view=IntimacyStatsView(message.author.id),
        )
        return True

    if lowered in ("milestones", "milestone"):
        include_nsfw = message.guild is None or bool(getattr(message.channel, "nsfw", False))
        await message.channel.send(
            embed=await _milestones_embed(message.author.id, include_nsfw=include_nsfw)
        )
        return True

    if lowered in ("treasures", "treasure"):
        include_nsfw = message.guild is None or bool(getattr(message.channel, "nsfw", False))
        await message.channel.send(
            embed=await _treasures_embed(message.author.id, include_nsfw=include_nsfw)
        )
        return True

    if lowered == "promises":
        if message.guild is not None:
            await message.channel.send("Hừ~ chuyện lời hứa chỉ xem trong DM thôi nha Sensei.")
            return True
        await message.channel.send(embed=await _promises_embed(message.author.id))
        return True

    if lowered == "birthday" or lowered.startswith("birthday "):
        arg = user_text.strip()[len("birthday"):].strip()
        if not arg or arg.lower() in ("view", "xem"):
            await message.channel.send(embed=await _birthday_embed(message.author.id))
            return True
        if arg.lower() in ("clear", "xoa", "xoá", "reset"):
            await memories.clear_birthday(message.author.id)
            await message.channel.send("Đã xoá sinh nhật rồi nha Sensei.")
            return True
        stored = await memories.set_birthday(message.author.id, arg)
        if not stored:
            await message.channel.send(
                f"Nhập ngày theo dạng DD/MM nha Sensei, ví dụ: `{config.BOT_PREFIX} birthday 14/02`."
            )
            return True
        await message.channel.send(embed=await _birthday_embed(message.author.id))
        return True

    if lowered in ("affection", "bond"):
        is_dm = message.guild is None or bool(getattr(message.channel, "nsfw", False))
        d = affection.describe_mood(message.author.id, is_dm=is_dm)
        bond = affection.get_bond(message.author.id)
        bond_rank = affection.get_rank(message.author.id)
        arousal = await affection.get_arousal(message.author.id)
        lust_level = await affection.get_lust_level(message.author.id)
        lust_name = affection.get_lust_label(lust_level)
        exp = await affection.get_experience(message.author.id)
        display = await _settings_state(message.author.id)
        show_nsfw = display["nsfw_master"]
        show_lust_level = show_nsfw and display["show_lust_level"]
        show_lust_bar = show_nsfw and display["lust_bar"]
        show_arousal = show_nsfw and display["show_arousal"]
        bond_bar = make_bar(bond, 100.0, 10)
        arousal_bar = make_bar(arousal, 100.0, 10)
        vec = d.get("vec") or {}
        dom = list(d.get("dominant") or [])
        mood_label = _MOOD_VI.get(d["label"], d["label"])
        blend = _vi_blend(vec, dom)
        if d["label"] != "default":
            mood_block = f"- {d['desc']}\n- *{blend}*"
        else:
            mood_block = f"- *{blend}*"
        parts = [
            f"🌸 **Cảm xúc** — {mood_label} ({d['valence']:+.1f})\n{mood_block}",
        ]
        if d.get("why"):
            seen, why_lines = set(), []
            for w in d["why"]:
                line = _vi_why(w)
                key = re.sub(r" \(.*\)$", "", line)
                if key in seen:
                    continue
                seen.add(key)
                why_lines.append("- " + line)
            parts.append("☕ **Lý do:**\n" + "\n".join(why_lines))
        parts.append(f"💕 **Bond** — {bond_bar} {bond:.1f}/100\n- {bond_rank}")
        if await affection.is_speedrun(message.author.id):
            parts.append(
                f"⚡ **Speedrun mode: ON** — 18+ mở ngay, Bond tăng nhanh, "
                f"Lust tối thiểu lv{int(config.SPEEDRUN_LUST_FLOOR)}."
            )
        if vec:
            top = sorted(vec.items(), key=lambda kv: -kv[1])[:5]
            parts.append("📊 **Chi tiết:** " + " · ".join(
                f"{_EMO_VI.get(k, k)} {v * 100:.0f}%" for k, v in top))
        from affection import mood as mood_mod, relation
        if mood_mod.is_sleeping():
            parts.append("😴 Đang ngủ")
        rel_axes = relation.levels(message.author.id)
        if rel_axes:
            parts.append("↔️ **Quan hệ:** " + ", ".join(
                f"{_REL_AXIS_VI.get(a, a)} {_REL_WORD_VI.get(w, w)}" for a, w in rel_axes))
        if show_lust_level:
            parts.append(f"🔥 **Lust nền** — lv{lust_level}/{int(config.LUST_MAX_LEVEL)} · {lust_name}")
        if is_dm:
            if show_lust_bar:
                _lewd = await affection.get_lewd(message.author.id)
                _max_lv = int(config.LUST_MAX_LEVEL)
                if lust_level >= _max_lv:
                    _need = float(config.lust_level_need(_max_lv))
                    _shown = _need
                    _cap = " (MAX)"
                else:
                    _need = float(config.lust_level_need(lust_level + 1))
                    _shown = min(_lewd["points"], _need)
                    _cap = f" → lv{lust_level + 1}"
                parts.append(
                    f"💦 **Độ dâm** — {make_bar(_shown, _need, 10)} {_shown:.0f}/{_need:.0f}{_cap}"
                )
            if show_arousal:
                parts.append(f"💗 **Độ nứng** — {arousal_bar} {arousal:.0f}%")
        from affection import experience as experience_mgr, special
        if exp > 0:
            exp_label, exp_desc = experience_mgr.get_experience_label(exp)
            parts.append(f"✨ **Kỷ niệm vặt** — {exp:.1f} · {exp_label}: {exp_desc}")
        rel = special.embed_line(message.author.id)
        if rel:
            parts.append(f"💞 **Quan hệ đặc biệt** — {rel.strip()}")
        await message.channel.send("\n".join(parts))
        return True

    return False
