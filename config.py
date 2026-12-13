import json
import os
import re
from datetime import timedelta, timezone
from dotenv import load_dotenv

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(PROJECT_DIR, ".env"), encoding="utf-8-sig")


def _database_path(value: str) -> str:
    return value if os.path.isabs(value) else os.path.join(PROJECT_DIR, value)

LM_BASE_URL = os.environ.get("LM_BASE_URL", "https://192.168.1.96:1234/v1")
LM_API_KEY = os.environ.get("LM_API_KEY", "")
MODEL_NAME = os.environ.get("MODEL_NAME", "google/gemma4-12b-it")
REFLECTION_MODEL_NAME = MODEL_NAME
CUSTOM_ENDPOINT_ENCRYPTION_KEY = os.environ.get("CUSTOM_ENDPOINT_ENCRYPTION_KEY", "")


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _parse_model_choices(raw: str) -> dict[str, dict]:
    """Đọc MODEL_LIST từ env.

    Hỗ trợ cả format cũ {"tên": "id"} và format mới
    {"tên": {"id": "model-id", "multimodal": true/false}}.
    """
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}

    choices: dict[str, dict] = {}
    for name, entry in data.items():
        name = str(name).strip()
        description = ""
        if isinstance(entry, str):
            model_id = entry.strip()
            image = True
            audio = False
            video = False
            tool = True
        elif isinstance(entry, dict):
            raw_id = entry.get("id")
            model_id = str(raw_id).strip() if raw_id is not None else ""
            image = entry.get("image", entry.get("vision"))
            if image is None:
                image = entry.get("multimodal", True)
            image = _as_bool(image, default=True)
            audio = _as_bool(entry.get("audio"), default=False)
            video = _as_bool(entry.get("video"), default=False)
            tool = _as_bool(entry.get("tool"), default=True)
            description = str(entry.get("description") or entry.get("desc") or "").strip()
        else:
            continue

        if not name or not model_id:
            continue
        if len(model_id) > 100:   # Discord select option value limit
            continue
        choices[name[:100]] = {
            "id": model_id,
            "multimodal": image,   # giữ key cũ: "multimodal" = khả năng xem ảnh
            "image": image,
            "audio": audio,
            "video": video,
            "tool": tool,
            "description": description[:100],
        }
    return choices


MODEL_CHOICES = _parse_model_choices(
    os.environ.get("MODEL_LIST") or os.environ.get("MODELS") or ""
)

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")

try:
    STATUS_CHANNEL_ID = int(os.environ.get("STATUS_CHANNEL_ID", "0") or 0)
except ValueError:
    STATUS_CHANNEL_ID = 0   # 0 = tắt thông báo bật/tắt bot

try:
    CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "1234") or 1234)
except ValueError:
    CONTROL_PORT = 1234
CONTROL_SECRET = os.environ.get("CONTROL_SECRET", "")

JINA_API_KEY = ""

DB_PATH = _database_path("database/kei_bot.db")

# Fallback mặc định; mỗi user có thể override bằng HISTORY_TURNS_SETTING_KEY.
HISTORY_LIMIT = 20
# Số tin thô tối đa quét gần nhất để lấy đủ số lượt trên.
HISTORY_SCAN_LIMIT = 100
GLOBAL_HISTORY_KEEP = 60
GLOBAL_HISTORY_LIMIT = 30

# Intimacy stats: một scene giữ nguyên hành vi cho tới khi idle quá lâu.
INTIMACY_SCENE_IDLE_MINUTES = 45
INTIMACY_CUM_DEDUPE_MINUTES = 10
INTIMACY_PROMPT_RECENT_LIMIT = 5

# ── Lần đầu (first-time milestones) ──
# Mỗi "lần đầu" chỉ kích hoạt 1 lần; xong thì biến khỏi prompt.
FIRST_AFTERGLOW_MINUTES = 30
FIRST_BOND_BONUS_BY_ACT = {
    "kiss": 4.0, "hug": 3.0, "hand": 3.0, "cuddle": 4.0,
    "sleep": 6.0, "bathe": 6.0, "grope": 5.0, "show": 6.0,
    "oral": 8.0, "job": 7.0, "toy": 7.0, "finger": 7.0, "sex": 10.0,
}
FIRST_EXP_BONUS_BY_ACT = {
    "kiss": 2.0, "hug": 1.0, "hand": 1.0, "cuddle": 2.0,
    "sleep": 3.0, "bathe": 3.0, "grope": 3.0, "show": 3.0,
    "oral": 4.0, "job": 4.0, "toy": 4.0, "finger": 4.0, "sex": 5.0,
}

REFLECTION_TIMEOUT_SECONDS = 300
REFLECTION_MAX_TOKENS = 8192
DAILY_SUMMARY_TIMEOUT_SECONDS = 90
DAILY_SUMMARY_MAX_TOKENS = 149

BOT_PREFIX = "!kei"
BOT_REPLY_DELAY = 5.0
BOT_TYPING_WINDOW = 8.0
BOT_CHAT_SOFT_TURNS = 30
BOT_CHAT_SOFT_MINUTES = 15
MAX_TOOL_ITER = 4
MAX_OUTPUT_TOKENS_DEFAULT = 8192
MAX_OUTPUT_TOKENS_LIMIT = 16384

# Retry cho lỗi tạm thời của provider (502/503/504, 429, mất kết nối...).
# LLM_MAX_RETRIES = số lần thử lại sau lần gọi đầu tiên (tổng = 1 + 3 = 4 lần).
LLM_MAX_RETRIES = 3
LLM_RETRY_BASE_DELAY = 1.5      # giây, nhân đôi mỗi lần: 1.5s, 3s, 6s...
LLM_RETRY_MAX_DELAY = 20.0      # chặn trên cho backoff và Retry-After
LLM_RETRY_STATUSES = (408, 409, 429, 500, 502, 503, 504)

CLEAR_CONFIRM_TEXT = "Hừ~, ok Sensei, em xoá trí nhớ tạm ở đây từ giờ trở đi nha!"

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".log", ".json", ".yaml", ".yml",
    ".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".html", ".css",
    ".xml", ".ini", ".toml", ".sh", ".bat", ".sql",
}
TEXT_EXTRA_MIMES = {"application/json", "application/xml", "application/x-yaml"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus"}
VIDEO_EXTENSIONS = {".mp4", ".mpeg", ".mpg", ".mov", ".webm", ".m4v", ".avi", ".mkv"}

MAX_TEXT_FILE_CHARS = 4000
MAX_IDENTITY_CHARS = 8000
IDENTITY_FILE_EXTENSIONS = {".txt", ".md", ".markdown"}
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 20 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 4
MAX_AUDIOS_PER_MESSAGE = 2
MAX_VIDEOS_PER_MESSAGE = 1

THOUGHT_TAG_PAIRS = (
    ("<|channel>thought", "<channel|>"),
    ("<think>", "</think>"),
    ("<thought>", "</thought>"),
)

GMT7 = timezone(timedelta(hours=7))

LOG_DIR = "logs"
LOG_LEVEL = "INFO"
# Bật/tắt log ra console. Toàn bộ log luôn được ghi vào file.
LOG_TO_CONSOLE = True
LOG_CONSOLE_LEVEL = "WARNING"   # chỉ dùng khi LOG_TO_CONSOLE = False

AFFECTION_DB_PATH = DB_PATH
AFFECTION_BASE_EXP_MIN = 0.8
AFFECTION_BASE_EXP_MAX = 1.2

AFFECTION_RANKS = (
    (0, 10, "Người lạ - Xã giao lịch sự, giữ khoảng cách", 1.00),
    (10, 25, "Quen biết - Lạnh lùng, trêu chọc xã giao", 0.75),
    (25, 45, "Bạn bớt lạ - Thoải mái rủ rê đi chơi cùng", 0.55),
    (45, 60, "Sensei đáng tin - Coi là người lớn dựa dẫm được, nhưng vẫn giấu quá khứ", 0.38),
    (60, 75, "Ranh giới mở lòng - Bắt đầu rạn nứt bức tường tâm lý, phụ thuộc ngầm", 0.25),
    (75, 90, "Điểm tựa quý giá - Mở lòng hoàn toàn.", 0.14),
    (90, 100, "Tri kỷ không thể thay thế - Được chữa lành tổn thương quá khứ, gắn bó tuyệt đối", 0.07),
    (100, 101, "Báu vật quan trọng nhất của Kei", 0.00),
)

AFFECTION_MOOD_LEVELS = (
    (-100, -60, "distressed", "Kei đang rất suy sụp, hoang mang hoặc bị tổn thương nặng."),
    (-60, -20, "unhappy", "Kei đang bực bội, dỗi hoặc khó chịu trong người."),
    (-20, 20, "neutral", "Kei đang thong thả, lạnh lùng đúng kiểu thường ngày."),
    (20, 60, "cheerful", "Kei đang vui vẻ, thoải mái và thích trêu đùa Sensei."),
    (60, 101, "happy", "Kei đang cực kỳ vui vẻ và tràn đầy năng lượng."),
)

AFFECTION_TICK_INTERVAL = 10.0
AFFECTION_DB_FLUSH_EVERY_N = 6
AFFECTION_TEMP_READ_EVERY_N = 5
AFFECTION_SLEEP_AFTER = 1800.0
AFFECTION_WAKE_DISPLAY_WINDOW = 30.0
AFFECTION_SLEEP_REGEN_PER_TICK = 1.0
AFFECTION_HAPPY_CAP = 40.0
AFFECTION_SHOCKED_DURATION_SECONDS = 60.0
AFFECTION_DRIFT_STD = 0.75
AFFECTION_DECAY_PER_TICK = 0.25
AFFECTION_TEMP_FREEZE = 38.0
AFFECTION_TEMP_FREEZE_DELTA = -0.6
AFFECTION_TEMP_COOL = 42.0
AFFECTION_TEMP_COOL_DELTA = 0.0
AFFECTION_TEMP_SWEET = 52.0
AFFECTION_TEMP_SWEET_DELTA = 0.3
AFFECTION_TEMP_WARM = 68.0
AFFECTION_TEMP_WARM_DELTA = -0.5
AFFECTION_TEMP_HOT = 78.0
AFFECTION_TEMP_HOT_DELTA = -1.0
AFFECTION_TEMP_OVER = 87.0
AFFECTION_TEMP_OVER_DELTA = -3.0
AFFECTION_AROUSED_RANDOM_LEVEL1_CHANCE = 0.02
AFFECTION_AROUSED_RANDOM_LEVEL2_CHANCE = 0.0005
AFFECTION_AROUSED_RANDOM_DURATION_SECONDS = 180
AFFECTION_AROUSED_MODEL_DURATION_SECONDS = 3600
AFFECTION_AROUSED_COOLDOWN_SECONDS = 300
AFFECTION_AROUSED_BOND_THRESHOLD = 75


# ── Affection system v2 (emotion vector + bond decay + special relationship) ──
# Ported from the arona project. These names are what affection/*.py import.

TIMEZONE = "Asia/Ho_Chi_Minh"   # daily bond cap and night-time fatigue

# Tick timing
TICK_INTERVAL = AFFECTION_TICK_INTERVAL
DB_FLUSH_EVERY_N = AFFECTION_DB_FLUSH_EVERY_N
TEMP_READ_EVERY_N = AFFECTION_TEMP_READ_EVERY_N

# Idle / sleep thresholds (seconds)
SLEEP_AFTER = AFFECTION_SLEEP_AFTER
AUTO_SLEEP_IDLE_SECONDS = 3600.0
AUTO_SLEEP_ONLY_AT_NIGHT = True
SLEEP_NIGHT_START_HOUR = 23
SLEEP_NIGHT_END_HOUR = 6
WAKE_DISPLAY_WINDOW = AFFECTION_WAKE_DISPLAY_WINDOW

# CPU temperature thresholds (aliases to the legacy AFFECTION_* values)
TEMP_FREEZE = AFFECTION_TEMP_FREEZE
TEMP_FREEZE_DELTA = AFFECTION_TEMP_FREEZE_DELTA
TEMP_COOL = AFFECTION_TEMP_COOL
TEMP_COOL_DELTA = AFFECTION_TEMP_COOL_DELTA
TEMP_SWEET = AFFECTION_TEMP_SWEET
TEMP_SWEET_DELTA = AFFECTION_TEMP_SWEET_DELTA
TEMP_WARM = AFFECTION_TEMP_WARM
TEMP_WARM_DELTA = AFFECTION_TEMP_WARM_DELTA
TEMP_HOT = AFFECTION_TEMP_HOT
TEMP_HOT_DELTA = AFFECTION_TEMP_HOT_DELTA
TEMP_OVER = AFFECTION_TEMP_OVER
TEMP_OVER_DELTA = AFFECTION_TEMP_OVER_DELTA

# Bond ranks + exp (aliases kept for affection/bond.py)
RANKS = AFFECTION_RANKS
BASE_EXP_MIN = AFFECTION_BASE_EXP_MIN
BASE_EXP_MAX = AFFECTION_BASE_EXP_MAX

# Bond idle decay: each whole day beyond the grace period costs BOND_DECAY_PER_DAY,
# never dropping below the lower bound of the user's current rank.
BOND_DECAY_GRACE_DAYS = 30.0
BOND_DECAY_PER_DAY = 0.25
BOND_DECAY_CHECK_SECS = 3600.0

# Model-driven bond change via <bond>N</bond>
BOND_TAG_MIN = -8.0
BOND_TAG_MAX = 5.0
BOND_TAG_COOLDOWN = 300.0   # seconds between applied NEGATIVE tags per user
BOND_TAG_DAILY_CAP = 15.0   # max bond gained per user per day through positive tags

# Special relationship (saved-info line `Relationship: label | description`)
SPECIAL_MIN_BOND = 25.0
SPECIAL_STRAINED_BOND = 15.0
SPECIAL_LABEL_MAX = 30
SPECIAL_DESC_MAX = 80
SPECIAL_DECAY_MULT = 0.5
SPECIAL_LEAK_MULT = 1.5
SPECIAL_WARMTH_BONUS = 0.05

# Per-user relationship axes (affection/relation.py). Rest = 0.5 (tension rests at 0). Half-lives are in seconds.
REL_ENABLED = True
REL_UNIT = 0.01              # <rel>trust+3</rel> = 0.03
REL_TAG_MAX = 15             # max units per axis per tag
REL_TAG_MAX_COUNT = 3        # axes per tag
REL_HALFLIFE = {"trust": 60 * 86400.0, "respect": 60 * 86400.0, "tension": 3 * 86400.0,
                "playfulness": 14 * 86400.0, "ease": 14 * 86400.0, "openness": 30 * 86400.0}
REL_EVENTS_KEEP = 6          # recent changes remembered per user (RAM)
REL_EVENTS_WINDOW = 6 * 3600.0   # only changes newer than this are shown to the model
REL_SHOW_DEV = 0.12          # an axis is shown in the prompt only when |level - rest| >= this
REL_TENSION_HL_MULT = 1.5    # negative-feeling half-life x (1 + this * tension)
REL_TRUST_FORGIVE = 0.4      # ... x (1 - this * (trust - 0.5))
REL_TENSION_EXP_CUT = 0.5    # bond gain per message x (1 - this * tension)
REL_SPECIAL_MIN_TRUST = 0.5  # special relationship needs trust >= this and tension <= next
REL_SPECIAL_MAX_TENSION = 0.3

CHANGE_STRONG = 0.10         # |applied delta| >= this -> "strong"
CHANGE_MEDIUM = 0.05         # >= this -> "medium", below -> "slight"

# Emotion vector
EMOTIONS = ("joy", "warmth", "excitement", "sadness", "anger", "anxiety", "surprise", "fatigue", "curiosity")
POSITIVE_EMOS = ("joy", "warmth", "excitement", "curiosity")
NEGATIVE_EMOS = ("sadness", "anger", "anxiety")

EMO_BASELINE = {
    "joy": 0.25, "warmth": 0.30, "excitement": 0.10, "sadness": 0.05, "anger": 0.03,
    "anxiety": 0.05, "surprise": 0.0, "fatigue": 0.02, "curiosity": 0.25,
}
EMO_HALFLIFE = {
    "joy": 40 * 60, "warmth": 90 * 60, "excitement": 20 * 60, "sadness": 120 * 60, "anger": 60 * 60,
    "anxiety": 45 * 60, "surprise": 60, "fatigue": 90 * 60, "curiosity": 30 * 60,
}
VALENCE_WEIGHTS = {
    "joy": 1.0, "warmth": 0.7, "excitement": 0.5, "curiosity": 0.2,
    "sadness": -1.0, "anger": -1.0, "anxiety": -0.5, "fatigue": -0.2, "surprise": 0.0,
}

EMO_INTERACTIONS = [
    ("anger", "joy", -0.004), ("anger", "warmth", -0.002), ("anger", "curiosity", -0.002),
    ("warmth", "anger", -0.003),
    ("joy", "sadness", -0.003), ("joy", "anxiety", -0.001), ("joy", "curiosity", +0.001),
    ("sadness", "joy", -0.0015), ("sadness", "anxiety", +0.002),
    ("anxiety", "curiosity", -0.002),
    ("excitement", "curiosity", +0.001),
    ("fatigue", "excitement", -0.003), ("fatigue", "curiosity", -0.002), ("fatigue", "joy", -0.0015),
]

TEMP_ANXIETY_COEF = 0.0005
TEMP_ANGER_COEF = 0.0004
TEMP_WARMTH_COEF = 0.0004

# Tags: <mood>joy+8 anxiety+3 | reason</mood> (1 unit = 0.01 intensity)
EMO_UNIT = 0.01
EMO_TAG_MAX = 15
EMO_TAG_MAX_COUNT = 3
LEGACY_TAG_SCALE = 0.15 / 30.0
TAG_DEDUPE_WINDOW = 120.0

OFFLINE_DECAY_MULT = {"anger": 0.4, "anxiety": 0.4, "sadness": 0.7}

USER_OFFSET_MAX = 0.6
USER_HALFLIFE = {
    "joy": 90 * 60, "warmth": 180 * 60, "excitement": 60 * 60, "sadness": 150 * 60, "anger": 120 * 60,
    "anxiety": 90 * 60, "surprise": 120, "curiosity": 60 * 60,
}
USER_IDLE_PURGE = 24 * 3600.0
LEAK_POSITIVE = 0.25
LEAK_NEGATIVE = 0.10
LEAK_HOURLY_CAP = 0.10
BOND_FORGIVE_DIV = 250.0
BOND_FORGIVE_MAX = 0.4
BOND_WARMTH_PER_POINT = 0.002
BOND_WARMTH_MAX = 0.2
WARMTH_FLOOR_PER_BOND = 0.001

COLLAPSE_MIN = 30.0
COLLAPSE_MAX = 60.0
COLLAPSE_TEMP = 0.15
COLLAPSE_SECOND_MIN = 0.12
COLLAPSE_SECOND_RATIO = 0.5
COLLAPSE_OVERRIDE_DELTA = 0.12
COLLAPSE_OVERRIDE_SURPRISE = 0.4
COLLAPSE_OVERRIDE_MARGIN = 0.2
COLLAPSE_OVERRIDE_MIN_GAP = 10.0

CAUSE_REASON_MAX = 400
CAUSE_MIN_DELTA = 0.03
CAUSE_SHOW_MIN = 0.05
CAUSE_PRUNE_MIN = 0.01
CAUSE_MAX_AGE = 48 * 3600.0
CAUSE_MAX_PER_EMO = 3
CAUSE_TOTAL_MAX = 200

FATIGUE_RISE_HALFLIFE = 90 * 60
FATIGUE_SLEEP_HALFLIFE = 30 * 60
FATIGUE_ACTIVITY_WINDOW = 1800.0
FATIGUE_ACTIVITY_FULL = 60
FATIGUE_ACTIVITY_MAX = 0.06
FATIGUE_NIGHT_BONUS = 0.08
FATIGUE_LATE_BONUS = 0.03
FATIGUE_WAKE_BUMP = 0.03
SLEEP_JOY_REGEN_PER_TICK = 0.001
SLEEP_JOY_CAP = 0.45

LABEL_THRESHOLDS = {"surprise": 0.30, "anger": 0.10, "sadness": 0.12, "excitement": 0.15, "joy": 0.12, "warmth": 0.10}
LABEL_DELIGHTED_JOY = 0.65
EMO_DRIFT_STD = 0.002

MOOD_LABEL_DESC = {
    "default": "Kei đang ở trạng thái thường ngày, lạnh lùng, kiêu hãnh, hơi cáu nhưng vẫn để ý Sensei.",
    "happy": "Kei đang vui nhưng cố giấu bằng vẻ tsundere, giọng vẫn hơi gắt.",
    "delighted": "Kei đang cực kỳ vui, bật cười tinh nghịch rồi lập tức đỏ mặt quay đi.",
    "motivated": "Kei đang tràn đầy năng lượng, ánh mắt sắc lạnh đầy tự tin.",
    "sad": "Kei đang buồn nhưng cố tỏ ra không sao, thu mình lại.",
    "angered": "Kei đang thực sự giận, lạnh nhạt, nói cay và tránh ánh mắt Sensei.",
    "shocked": "Kei đang sốc, mắt mở to rồi lập tức quay mặt giấu biểu cảm.",
}

# ── Speedrun mode ──
ACTION_STYLE_SETTING_KEY = "action_style"
RESPONSE_LENGTH_SETTING_KEY = "response_length"
MAX_OUTPUT_TOKENS_SETTING_KEY = "max_output_tokens"
HISTORY_TURNS_SETTING_KEY = "history_turns"
HISTORY_TURNS_DEFAULT = 20
HISTORY_TURNS_CHOICES = (10, 15, 20, 25, 30, 40)

def history_turns_value(raw) -> int:
    try:
        value = int(raw) if raw not in (None, "") else HISTORY_TURNS_DEFAULT
    except (TypeError, ValueError):
        value = HISTORY_TURNS_DEFAULT
    return min(HISTORY_TURNS_CHOICES, key=lambda item: abs(item - value))

MAX_OUTPUT_TOKENS_MIN = 4096
RESPONSE_LENGTH_PRESETS = {
    "auto": "",
    "short": "Chỉ 1 câu thoại (action tính riêng, tối đa 1 cụm); đi thẳng vào ý chính.",
    "medium": "2-3 câu thoại (action tính riêng, tối đa 1-2 cụm); đủ ý, không lan man.",
    "long": "4-6 câu thoại (action tính riêng, tối đa 2-3 cụm); chi tiết hơn nhưng vẫn gọn.",
}
SPEEDRUN_SETTING_KEY = "speedrun"
SPEEDRUN_BONUS_APPLIED_KEY = "speedrun_bonus_applied"
SPEEDRUN_LUST_FLOOR_APPLIED_KEY = "speedrun_lust_floor_v1"
SPEEDRUN_BOND_START = 60.0
SPEEDRUN_LUST_FLOOR = 8
SPEEDRUN_BOND_MULT = 2.5
SPEEDRUN_NSFW_BOND_THRESHOLD = 50.0

# ── Bật/tắt hiển thị NSFW (chỉ ẩn hiển thị, không tắt logic AI) ──
# Mặc định (None) = BẬT. Giá trị "0" = TẮT.
NSFW_MASTER_SETTING_KEY = "nsfw_master"           # master: tắt -> ẩn mọi mục NSFW bên dưới
SHOW_LUST_LEVEL_SETTING_KEY = "show_lust_level"   # dòng "🔥 Lust nền lvX/10"
LUST_BAR_SETTING_KEY = "lust_bar"                 # thanh "💦 Độ dâm"
SHOW_AROUSAL_SETTING_KEY = "show_arousal"         # dòng "💗 Độ nứng / arousal"
SHOW_NSFW_FOOTER_SETTING_KEY = "show_nsfw_footer" # Lust/Arousal trong footer mỗi reply

# ── Lust (persistent level) + Arousal (transient) ──
# Lust = tính cách dâm LÂU DÀI, lưu DB theo cấp độ 0..LUST_MAX_LEVEL, mặc định KHÔNG decay.
LUST_MAX_LEVEL = 10
LUST_LEVEL_NAMES = (
    "Trong sáng", "Tò mò", "Hứng thú", "Ngại ngùng", "Dâm ngầm",
    "Dâm rõ", "Dâm cực", "Cuồng dâm", "Nghiện", "Thèm khát", "Buông thả",
)
LUST_LEVEL_DESC = {
    0: "chưa để ý gì đến chuyện 18+, thuần khiết",
    1: "bắt đầu để ý, ngại nhưng không ghét",
    2: "hứng thú rõ, dễ bị trêu",
    3: "nghĩ tới nhưng còn giữ kẽ, ngại ngùng",
    4: "dâm ngầm, nghĩ nhiều, bắt đầu thích",
    5: "dâm rõ, chủ động hơn",
    6: "dâm cực, thường xuyên nghĩ tới",
    7: "cuồng dâm, khó kiềm chế",
    8: "nghiện cảm giác, thèm được chạm",
    9: "thèm khát rõ rệt, gần như lúc nào cũng muốn",
    10: "dâm tính cực độ, rất khó kiềm chế, nhưng vẫn giữ nguyên tính cách",
}
LUST_TAG_MAX = 1              # 1 tag chỉ đổi tối đa 1 cấp
LUST_DAILY_CAP = 0           # legacy: đã bỏ cap cấp/ngày
LUST_DECAY_PER_DAY = 0.0
LUST_CURVE_BASE = 20.0          # tổng điểm tới cấp n = BASE * n^2 + LINEAR * n
LUST_CURVE_LINEAR = 40.0        # thành phần tuyến tính: cấp đầu dễ, cấp sau khó dần
LUST_INTIMACY_PER_LEVEL = 100.0  # legacy (không còn dùng để tính cấp)
LUST_CLIMAX_BONUS = 20.0         # điểm thưởng khi climax
LUST_POINTS_PER_AROUSAL = 0.5    # arousal -> điểm dâm (một phần, tránh tăng quá nhanh)
LUST_PROACTIVE_LEVEL = 8         # từ cấp này coi là "Lust nền cao" (tương đương lv4/5 cũ)
LUST_INTIMACY_MIN_AROUSAL = 10.0 # arousal dưới ngưỡng này coi là "ngọt", không tính điểm
LUST_SWEET_POINTS = -2.0         # cảnh ngọt/SFW trừ điểm (trong sáng lại)
LUST_DECAY_DAYS = 30.0           # không thân mật N ngày -> trừ 1 ngưỡng điểm     # 0 = không decay; >0 = mất bấy nhiêu cấp/ngày


def lust_total_points(level: int) -> float:
    """Tổng điểm tích luỹ cần để đạt `level` (parabol, cấp càng cao càng khó)."""
    level = max(0, min(int(level), LUST_MAX_LEVEL))
    return float(LUST_CURVE_BASE) * level * level + float(LUST_CURVE_LINEAR) * level


def lust_level_need(level: int) -> float:
    """Điểm cần thêm để lên `level` từ level-1."""
    level = max(1, min(int(level), LUST_MAX_LEVEL))
    return lust_total_points(level) - lust_total_points(level - 1)

# Arousal = hưng phấn TỨC THỜI 0..100, decay theo half-life, reset khi climax.
AROUSAL_MAX = 100.0
AROUSAL_HALFLIFE = 30 * 60.0   # giây
AROUSAL_LEVEL1 = 50.0
AROUSAL_LEVEL2 = 75.0
AROUSAL_TAG_MAX = 40.0


def reload_env() -> dict:
    """Nạp lại các biến phụ thuộc .env mà không cần restart bot.

    Chỉ đụng tới phần đọc từ .env (endpoint, key, model list...). Các giá trị
    khác trong file này (prompt, hệ số affection...) vẫn là hằng số.
    """
    global LM_BASE_URL, LM_API_KEY, MODEL_NAME, REFLECTION_MODEL_NAME
    global CUSTOM_ENDPOINT_ENCRYPTION_KEY, MODEL_CHOICES

    load_dotenv(os.path.join(PROJECT_DIR, ".env"), encoding="utf-8-sig", override=True)

    LM_BASE_URL = os.environ.get("LM_BASE_URL", "https://192.168.1.96:1234/v1")
    LM_API_KEY = os.environ.get("LM_API_KEY", "")
    MODEL_NAME = os.environ.get("MODEL_NAME", "google/gemma4-12b-it")
    REFLECTION_MODEL_NAME = MODEL_NAME
    CUSTOM_ENDPOINT_ENCRYPTION_KEY = os.environ.get("CUSTOM_ENDPOINT_ENCRYPTION_KEY", "")
    MODEL_CHOICES = _parse_model_choices(
        os.environ.get("MODEL_LIST") or os.environ.get("MODELS") or ""
    )
    return {
        "model_name": MODEL_NAME,
        "base_url": LM_BASE_URL,
        "model_count": len(MODEL_CHOICES),
    }
