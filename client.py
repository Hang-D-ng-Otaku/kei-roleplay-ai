import discord
from openai import AsyncOpenAI

import config
from database import Database

# Retry do retry_policy.py lo (exponential backoff + log). Để SDK tự retry nữa
# sẽ nhân chồng số lần gọi, nên tắt retry nội bộ ở đây.
client_ai = AsyncOpenAI(base_url=config.LM_BASE_URL, api_key=config.LM_API_KEY, max_retries=0)

intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

db = Database(config.DB_PATH)
