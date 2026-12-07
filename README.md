# Hoshino Roleplay AI

A long-term-memory Discord roleplay bot that plays **Takanashi Hoshino** from *Blue Archive*.
It talks to any OpenAI-compatible chat-completions endpoint, streams replies in Discord,
remembers the user across days, tracks an emotional/relationship state machine, and exposes
the whole thing as a process that MCSS (the server panel this folder ships inside) can start
and stop.

> Bot invite link:
> **https://discord.com/oauth2/authorize?client_id=1546006920324849755**

---

## Table of contents

- [Features](#features)
- [How it works](#how-it-works)
- [Project layout](#project-layout)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration (`.env`)](#configuration-env)
- [Running the bot](#running-the-bot)
- [Discord commands](#discord-commands)
- [Per-user endpoints and models](#per-user-endpoints-and-models)
- [Memory, personalization and daily summaries](#memory-personalization-and-daily-summaries)
- [Affection system](#affection-system)
- [Tools the model can call](#tools-the-model-can-call)
- [Media attachments](#media-attachments)
- [MCSS integration & control server](#mcss-integration--control-server)
- [Logging and console commands](#logging-and-console-commands)
- [Tests](#tests)
- [Troubleshooting](#troubleshooting)
- [Security notes](#security-notes)

---

## Features

- **Character roleplay** — Hoshino personality, speech style, lore, SFW/NSFW behavior driven by a
  carefully layered system prompt ([`prompts.py`](prompts.py)).
- **Streaming replies** — responses are streamed token-by-token and sent line-by-line to Discord,
  with reasoning tags (`<think>`, `<|channel>thought`, …) never leaking into chat.
- **Per-user persistent memory** — a memory notebook (`!hoshino remember`, `update_memory` tool),
  automatic personality/personalization reflection, and daily conversation summaries.
- **Long-term affection engine** — bond (0–100), mood as a 9-emotion vector, per-user relationship
  axes (trust/respect/tension/playfulness/ease/openness), a special relationship label, persistent
  lust level, transient arousal, and an "experience/treasure" counter.
- **Multi-user aware** — understands `Name: message` group-chat, remembers only the current
  speaker's bond/mood, and avoids infinite bot-to-bot loops.
- **Vision / audio / video support** — pass images, audio or video to multimodal models when the
  selected model supports it; otherwise the attachment is replaced with a text note.
- **Per-user endpoints** — every user can add their own OpenAI-compatible endpoint (with multiple
  API keys and automatic key rotation) and pick a model from a dropdown.
- **Tool calling** — web search, web crawling, history search, memory updates, and lore/wiki reading.
- **Gift system** — give Hoshino curated or free-form gifts that affect bond/mood/relationship.
- **Milestones & treasures** — automatic first-meet, confession, lover, date, kiss, ring, bond,
  intimacy, gift, and anniversary milestones; a treasure log; birthday countdown; and promise tracker.
- **Speedrun mode** — optional accelerated bonding for users who want to fast-forward the relationship.
- **MCSS-ready** — fake "server started" log lines for the panel plus `/stop` and `/restart`
  HTTP endpoints, and a live console.
- **SQLite storage** — everything is stored in a single WAL-mode SQLite database.

---

## How it works

```
Discord message
    │
    ▼
events.on_message  ──►  command router (commands.py)  ──►  restart/stop/help/affection/...
    │
    ├─ collect channel history (context.py) + memory + personalization + daily summaries
    ├─ affection.on_interaction()  → state + hidden <affection> prompt block
    │
    ▼
model.call_model  ──►  OpenAI-compatible endpoint (streaming)
    │   ├─ tool calls → tools.py (search, crawl, history, memory, wiki) → loop
    │   ├─ strip reasoning tags
    │   ├─ parse & apply <mood>/<bond>/<rel>/<lust_change>/<experience_change>
    │   └─ stream visible lines to Discord
    ▼
memory_reflection  ──►  update personalization guide (async, after reply)
daily_memory loop  ──►  summarize previous UTC day at 00:00 UTC
```

1. A message is accepted if it starts with `!hoshino`, mentions the bot, is a DM, or the channel
   has auto-respond enabled.
2. Messages from the **same user** cancel the in-progress turn and get merged; other users are
   queued per channel so replies do not interleave.
3. The model is called with a system prompt that includes lore, the current user's memory,
   personalization guide, recent daily-summary context, and the affection block.
4. The reply is streamed, control tags are applied and stripped, and the visible text is sent.
5. After the reply, a background **reflection** call updates the user's personalization guide and
   may apply a hidden mood tag. A **daily summary** job compacts old conversations.

---

## Project layout

| File / folder | Purpose |
| --- | --- |
| `bot.py` | Entry point: signals, control server, console thread, Discord lifecycle, restart logic. |
| `client.py` | Shared Discord client, OpenAI `AsyncOpenAI` client, and `Database` instance. |
| `config.py` | All constants, `.env` loading, model list parsing, affection tuning, tag regexes. |
| `events.py` | `on_ready` / `on_message`, per-channel request queue, reply cancellation, reflection spawn. |
| `commands.py` | `!hoshino` command implementation and Discord UI (model/endpoint selectors, modals). |
| `context.py` | Builds the message list (system prompt + channel history + media + memory + affection). |
| `model.py` | Streaming completion loop, tool-call handling, reasoning/control-tag filtering, sending. |
| `prompts.py` | Hoshino system prompt, SFW/NSFW rules, reflection/summarizer prompts. |
| `attachments.py` | Validates and converts images/audio/video/text attachments for the model. |
| `formatting.py` | Thought-tag extraction, error summaries, safe message splitting (code fences). |
| `stats_footer.py` | Renders the hidden `-# …` stats footer and converts it back to tags for history. |
| `intimacy.py` | Parses hidden intimacy/cum tags, records scene events, and formats prompt-state lines. |
| `retry_policy.py` | Application-level exponential backoff for transient provider errors (429/5xx). |
| `database.py` | Async SQLite layer: memory, settings, history, summaries, lust/arousal, experience, memory events. |
| `memories.py` | Lazy milestone/treasure log, birthday countdown, and promise tracker (DB-only, no model call). |
| `memory_reflection.py` | Post-reply reflection call that updates the personalization guide. |
| `daily_memory.py` | Daily summary + compaction worker (runs at UTC midnight). |
| `personalization.py` | Validates/projects the `Pacing/Language/Tone/H-Preference` guide. |
| `model_settings.py` | Per-user model selection cache and resolution (global list + endpoint profiles). |
| `endpoint_profiles.py` | Encrypted per-user endpoint profiles, model discovery, API-key rotation. |
| `tools.py` | Tool schemas + dispatcher (web search/crawl, history, memory, wiki). |
| `wiki_tool.py` | Auto-discovers `wiki/*.md` and exposes them as a read tool. |
| `gifts.py` | Gift catalog, cooldowns, NSFW gating, dropdown/modal UI. |
| `affection/` | Emotion vector, bond, relationship axes, special relationship, lust/arousal, experience. |
| `wiki/` | Markdown lore documents the model can read on demand. |
| `status_notifier.py` | Sends online/offline/restart notices to `STATUS_CHANNEL_ID`. |
| `control_server.py` | `aiohttp` server exposing `/stop` and `/restart` for MCSS. |
| `mc_console.py` | Console listener (`status`, `reload`, `stop`) and fake MCSS startup log. |
| `console.py` | Compatibility shim so ported modules call the project logger. |
| `logger.py` | Rotating file logger + console handler. |
| `notify_discord.py` | Standalone CLI to send a message through a Discord webhook. |
| `tests/` | Pytest suite for formatting, gifts, endpoint profiles, lust/arousal, personalization, etc. |

---

## Requirements

- **Python 3.10+** (uses `X | Y` type hints and `zoneinfo`).
- A **Discord bot application** with the **Message Content Intent** enabled.
- An **OpenAI-compatible** chat-completions endpoint (`/v1/chat/completions`) and model name.
  Any provider that follows the OpenAI schema works (LM Studio, llama.cpp server, OpenRouter,
  vLLM, Ollama with the OpenAI shim, etc.).
- Optional: a Discord **webhook URL** if you want commit notifications via the bundled workflow.

Install dependencies:

```bash
pip install -r requirements.txt
```

Key dependencies: `discord.py`, `openai`, `python-dotenv`, `aiosqlite`, `aiohttp`, `ddgs`
(DuckDuckGo search), `psutil`, `cryptography` (endpoint profile encryption), `wmi` (Windows
temperature reading).

---

## Installation

1. **Clone / copy** this folder somewhere writable. In MCSS it lives under
   `servers/hoshino-roleplay-ai`.
2. **Create the environment file**:

   ```bash
   cp .env.example .env
   ```

   Save it as **UTF-8 without BOM** (Notepad: *Save as → UTF-8*; a BOM will corrupt the first key).

3. **Create a Discord bot** at <https://discord.com/developers/applications>, then:
   - Enable **Message Content Intent** under *Bot → Privileged Gateway Intents*.
   - Copy the bot token into `DISCORD_TOKEN`.
   - Invite it with the link below (or your own OAuth2 URL with `bot` + `applications.commands`
     and permission to read/send messages).

   > **https://discord.com/oauth2/authorize?client_id=1546006920324849755**

4. **Point it at a model endpoint** by filling in `LM_BASE_URL`, `LM_API_KEY`, `MODEL_NAME`
   (and optionally `MODEL_LIST`).
5. **Run it** (see next section).

---

## Configuration (`.env`)

All runtime configuration is read from `.env` in the project root. The file is loaded with
`utf-8-sig` so a BOM is tolerated, but UTF-8 without BOM is recommended.

| Variable | Required | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | **Yes** | Discord bot token. The bot refuses to start without it. |
| `LM_BASE_URL` | Yes | OpenAI-compatible base URL, e.g. `https://localhost:1234/v1`. |
| `LM_API_KEY` | Yes* | API key for the default endpoint (some local servers accept any string). |
| `MODEL_NAME` | Yes | Default model ID used when a user has not selected one. |
| `MODEL_LIST` | No | JSON map of selectable models for `!hoshino model`. Supports `multimodal`, `image`, `audio`, `video`, `tool`, `description`. |
| `CUSTOM_ENDPOINT_ENCRYPTION_KEY` | No** | Secret (≥ 32 chars) used to encrypt per-user endpoint profiles. |
| `STATUS_CHANNEL_ID` | No | Channel ID for online/offline/restart notices (`0` disables). |
| `CONTROL_PORT` | No | Port for the MCSS control server (default `1234`). |
| `CONTROL_SECRET` | No | Shared secret required by `/stop` and `/restart`. Empty disables both (always 401). |
| `DISCORD_WEBHOOK_URL` | No | Webhook used by `notify_discord.py` and the GitHub workflow. |

\* Required for hosted providers; local servers often ignore it.
\** Required only if users use `!hoshino config` (custom endpoints).

### `MODEL_LIST` format

Two formats are accepted. The object form is recommended:

```json
{
  "Roleplay": {
    "id": "imgxh/roleplay",
    "multimodal": true,
    "description": "Vision + roleplay model"
  },
  "Gemma 12B": {
    "id": "huihui/gemma4-12b-it-abliterated",
    "multimodal": false,
    "description": "Text only"
  }
}
```

- `multimodal` / `image` — whether the model accepts images.
- `audio`, `video` — whether the model accepts those attachment types.
- `tool` — whether tool calling is enabled for the model (default `true`).
- `description` — short label shown in the Discord dropdown (max 100 chars).

The legacy `{"Name": "model-id"}` form still works (treated as image-capable).

### Generating the encryption key

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put the output in `CUSTOM_ENDPOINT_ENCRYPTION_KEY`. **Do not change it later** unless you are
fine with losing every stored endpoint profile — the profiles are encrypted with a key derived
from this secret.

---

## Running the bot

```bash
# Windows helper
run.bat

# or directly
python bot.py
```

On startup the bot:

1. Opens the MCSS control server on `CONTROL_PORT`.
2. Starts a console command listener (`status`, `reload`, `stop`).
3. Waits for Discord `on_ready`, then initializes the database and affection engine.
4. Prints fake Minecraft-style startup lines (`Listening on …`, `Done (…)`) so the panel marks
   the server as running.
5. Sends `🟢 Hoshino đã bật.` to `STATUS_CHANNEL_ID` if configured.

Graceful shutdown sends `🔴 Hoshino đã tắt.`; a restart from the control server prints
`🔄 Hoshino đang khởi động lại...` and re-launches the process.

> The bot is designed to be launched by **MCSS** (the panel in this folder). MCSS calls the
> `python bot.py` startup line and uses `/stop` + `/restart` over HTTP. You can still run it
> manually for development.

---

## Discord commands

The default prefix is `!hoshino`. Most commands also work when you simply **mention** the bot, in
**DMs**, or in channels where auto-respond is enabled. Commands that change server-wide behavior
require the **Manage Server** permission.

| Command | Description |
| --- | --- |
| `!hoshino <text>` | Talk to Hoshino. |
| `!hoshino model` | Choose your personal model from a paginated dropdown. |
| `!hoshino config` | Create/edit/delete your own encrypted endpoint profiles and models. |
| `!hoshino clear` | Mark a boundary; older history before this point is ignored. |
| `!hoshino addchannel` | Enable auto-respond in the current channel (Manage Server). |
| `!hoshino removechannel` | Disable auto-respond in the current channel (Manage Server). |
| `!hoshino remember <text>` | Ask Hoshino to remember something about you. |
| `!hoshino identity` | Set/edit your identity (typed or `.txt`/`.md` upload), always injected into the prompt. |
| `!hoshino forget` | Wipe your memory, identity, personalization, global history, bond and relationship. |
| `!hoshino reasoning` | Show the most recent reasoning trace for this channel (if the model emits one). |
| `!hoshino affection` | Show mood, bond, lust, experience, relationship axes and special relationship. |
| `!hoshino stats` | Intimacy totals (sex/job/toy/finger/oral/show, finish places) with summary/last buttons. |
| `!hoshino milestones` | Show days together, saved milestones, birthday countdown, and the next 100-day/year mark. |
| `!hoshino treasures` | Show the 10 latest treasure-log snippets and total experience. |
| `!hoshino birthday [DD/MM\|clear]` | DM-only: view/set/clear your birthday (day and month only). |
| `!hoshino promises` | DM-only: show up to 5 active promises from the latest daily summary/compaction. |
| `!hoshino lust reset` | Reset your transient arousal to 0. |
| `!hoshino speedrun` | Toggle speedrun mode (one-time bond/lust boost; disabling never removes progress). |
| `!hoshino gift` | Open the gift picker, e.g. `!hoshino gift <item>` or a free-form gift. |
| `!hoshino help` | Show the command list. |

### Replying to a message

Reply to a message and the answered text is injected into the prompt as `(Replying to Name: …)`,
so Hoshino can follow threads.

### Group chats and bots

In channels with multiple people/bots, messages are formatted as `Name: text`. Hoshino only
answers the last speaker and uses that speaker's memory/bond/mood. Consecutive bot-only turns
are counted; at high counts she shortens replies and eventually emits an internal `<!-- ignore -->`
to stop bot-to-bot loops.

---

## Per-user endpoints and models

`!hoshino config` lets each user register their own OpenAI-compatible endpoint:

- Endpoint URL (`http(s)://host/v1`).
- One or more API keys (comma-separated). Keys are rotated automatically on temporary
  rate-limit/5xx errors.
- Optional per-model capability overrides, one per line:

  ```text
  model-id=image:true,audio:true,video:false
  model-id=true          # legacy: image only
  model-id=image:auto     # auto-detect from the model ID
  ```

Profiles are encrypted with Fernet (key derived from `CUSTOM_ENDPOINT_ENCRYPTION_KEY`), stored
in the `user_settings` table, and capped at 25 profiles per user. Models discovered from
`/models` appear in `!hoshino model` as `Profile Name / model-id`.

If a profile request fails with a retryable status, the bot cycles to the next API key. If the
endpoint does not support images/audio/video (HTTP 415), the request is retried as text-only.

---

## Memory, personalization and daily summaries

Four separate layers keep Hoshino consistent over time:

1. **Explicit memory** (`user_memory` table)
   - Written by `!hoshino remember` or the `update_memory` tool.
   - Lines are plain bullet notes; a `Relationship: label | description` line stores the special
     relationship.
   - `!hoshino forget` clears memory, identity, personalization, global history, bond and relationship.

2. **Personalization guide** (`user_personalization` table)
   - After each reply, a background **reflection** call rewrites a short guide with fixed
     sections: `Pacing —`, `Language —`, `Tone —`, and (NSFW context only) `H-Preference —`
     (nullable). This never changes Hoshino's core personality — only how she adapts to the
     user's preferences.
   - Invalid output is retried once, then ignored. The reflection may also apply a hidden
     `<mood>` tag if the main reply did not already update mood.

3. **Daily summaries** (`daily_summaries` + `daily_summary_compactions` tables)
   - At **00:00 UTC** the worker summarizes the previous day's conversations per user into a
     compact JSON of facts, promises, H-preferences and emotional milestones (< 150 tokens).
   - Old summaries beyond the retention window are **compacted** into one rolling summary.
   - The latest compaction + up to 3 recent daily summaries are injected into the prompt.

4. **Identity** (`user_identity` table)
   - Free-form text set with `!hoshino identity` (typed in a modal or uploaded as `.txt`/`.md`).
   - Written directly by the user, never edited by reflection, and always injected into the
     system prompt as `[Identity of <name> (provided by the user)]`.
   - `!hoshino identity clear` removes it; `!hoshino forget` also clears it.

The bot also keeps a **global history** (last N turns per user across all channels/DMs) that the
`search_history` tool and reflection use. `!hoshino clear` marks a per-channel cutoff.

---

## Affection system

The affection engine (`affection/`) is a port of a larger project and is intentionally deep. All
state is per-user and stored in SQLite. Model output can steer it through hidden tags that are
always stripped from the visible reply.

| Layer | Range | Meaning |
| --- | --- | --- |
| **Bond** | 0–100 | Long-term closeness. Grows per message (rank-dependent), decays slowly after 30 idle days, and is nudged by `<bond>N</bond>` tags. |
| **Mood** | 9 emotions | `joy, warmth, excitement, sadness, anger, anxiety, surprise, fatigue, curiosity`, each 0–1 with a global vector + per-user offset + cause journal. Rendered as a label (happy/angered/shocked…). |
| **Relationship axes** | 0–1 (tension 0) | `trust, respect, tension, playfulness, ease, openness`, updated by `<rel>…</rel>`, decay toward rest. |
| **Special relationship** | memory line | A label like `tri kỷ | luôn ở bên Sensei`, gated by bond ≥ 25 and health of the relationship axes. |
| **Lust (persistent)** | 0–5 | Long-term "lewdness" personality level. Very slow, capped per day, no decay by default. |
| **Arousal (transient)** | 0–100 | Momentary excitement with a 30-minute half-life; reset on climax. |
| **Experience** | ≥ 0 | A "treasures/memories" counter influenced by the model and gifts. Positive changes also create treasure-log entries. |

Relevant hidden tags (never shown to the user):

```text
<mood>joy+8 anxiety+3 | short reason</mood>
<shocked>reason</shocked>
<bond>+3</bond>
<rel>trust+3 tension-2 | reason</rel>
<lust_change amount="+1"/>
<arousal_change amount="+20"/>
<climax/>
<experience_change amount="+1"/>
<intimacy act="show"/>
<milestone key="date|kiss|ring"/>
```

Use `!hoshino affection` to inspect the current state, `!hoshino lust reset` to clear arousal, and
`!hoshino speedrun` to start with bond 60 and a lust bonus (bond gain ×2.5, lower NSFW threshold).

**SFW vs NSFW** is decided per message: DMs and channels marked NSFW use the NSFW prompt path;
everything else uses the SFW safety rules. The selected model must also accept the media type.

---

## Tools the model can call

Tool calling is enabled when the selected model has `tool: true` (default). The bot retries
without tools if the backend rejects them. Tools are executed server-side:

| Tool | Function |
| --- | --- |
| `web_search` | DuckDuckGo text search (via `ddgs`). |
| `web_crawl` | Fetch a page's text through `r.jina.ai`. |
| `update_memory` | Add/remove lines of the user's memory (diff-based). |
| `search_history` | Search the user's global conversation history by query/channel/guild. |
| `read_wiki` | Read one of the Markdown lore files in `wiki/`. |

**Wiki:** drop any `*.md` file into `wiki/` and it becomes selectable by `read_wiki`
automatically on the next start (no code changes). The schema enumerates file stems.

---

## Media attachments

The model can receive attachments based on the selected model's capabilities:

- **Images** (png/jpg/webp/gif/bmp) — validated by magic bytes, max 4 per message, 8 MB each.
- **Audio** (mp3/wav/ogg/m4a/flac/aac/opus) — max 2 per message, 20 MB each.
- **Video** (mp4/mov/webm/mkv/…) — max 1 per message, 20 MB each.
- **Text files** (txt/md/json/py/js/…) — inlined, truncated at 4000 characters.

Unsupported or over-limit attachments are replaced with a short text note so the model knows they
were skipped. If the backend returns HTTP 415 for media, the request is retried text-only.

---

## MCSS integration & control server

The bot is packaged as an MCSS server. Two things make it panel-friendly:

1. **Fake Minecraft startup log** (`mc_console.print_fake_mc_done_log`) prints
   `Listening on …` and `Done (…)` once Discord is ready, so MCSS marks the server as started.
2. **HTTP control server** (`control_server.py`) on `CONTROL_PORT`:
   - `POST /stop` and `POST /restart`.
   - Requires the `CONTROL_SECRET` via `X-API-Key`, `X-Secret`, `Authorization: Bearer …`, or a
     `?secret=` query parameter. If `CONTROL_SECRET` is empty, both endpoints always return 401.

Graceful stop sends the offline notice, flushes pending affection writes, and closes Discord.
Restart re-launches `bot.py` detached (Windows) or via `os.execv` (POSIX).

The stale `mcss_server_config.json` / `velocity.toml` files in this folder are MCSS runtime
artifacts; they are ignored by git.

---

## Logging and console commands

- Logs go to `logs/hoshino_bot.log` (5 MB × 5 rotating files) and to the console.
- Configure level and console output in `config.py` (`LOG_LEVEL`, `LOG_TO_CONSOLE`,
  `LOG_CONSOLE_LEVEL`).
- The console (stdin) accepts:
  - `status <dnd|idle|online|invisible> <P|L|S|W|C|T> "text" [url]` — change Discord presence.
  - `reload` — reload `.env`, rebuild the AI client and invalidate the model cache **without a restart**.
  - `stop` / `end` — graceful shutdown.

Example:

```text
status online T "you have a sandevistan too?"
```

`notify_discord.py` is a standalone helper:

```bash
python notify_discord.py "Deployment finished"
```

It reads `DISCORD_WEBHOOK_URL` from the environment or `.env`, splits long messages, and never
pings everyone.

---

## Tests

The project ships a pytest suite:

```bash
pip install pytest
pytest
```

Covered areas: endpoint profile parsing/encryption, formatting/thought tags, gift rules, lust and
arousal tag parsing, personalization validation, speedrun behavior, stats footer, and memory events
round-tripping.

---

## Troubleshooting

**Bot starts but ignores messages**
- Enable **Message Content Intent** in the Discord developer portal.
- Use `!hoshino`, mention the bot, DM it, or run `!hoshino addchannel` (needs Manage Server).

**`Backend không nhận tool calling` / replies look plain**
- The endpoint rejected tools; the bot retries without them automatically. Disable `tool` in
  `MODEL_LIST` / overrides to avoid the first failed attempt.

**`Chưa cấu hình CUSTOM_ENDPOINT_ENCRYPTION_KEY`**
- Set a ≥ 32-char secret in `.env` before using `!hoshino config`.

**`Không giải mã được profile`**
- `CUSTOM_ENDPOINT_ENCRYPTION_KEY` changed or is missing. Restore the original key, or delete the
  affected profiles and recreate them.

**Images fail with HTTP 415 / `Unsupported Media Type`**
- The model is not actually multimodal. Set `multimodal: false` (or fix overrides); the bot will
  fall back to text automatically.

**`/stop` or `/restart` returns 401**
- `CONTROL_SECRET` is empty or the request did not send the matching header/query.

**Responses are cut off**
- The model stopped early. The bot can auto-retry once or twice with a larger `max_tokens` when
  the reply is only control tags; otherwise raise `MAX_OUTPUT_TOKENS_DEFAULT`.

---

## Security notes

- **Never commit `.env`.** It contains the Discord token, API keys and encryption secret
  (already listed in `.gitignore`).
- Endpoint profiles are encrypted at rest, but the encryption secret lives in `.env`; protect it.
- The `CONTROL_SECRET` guards `/stop` and `/restart`. Use a long random value and keep the control
  port on a trusted network.
- The bot reads message content and attachments. Only invite it to servers/DMs where that is
  acceptable, and remember that all users share the same model endpoint unless they configure
  their own.
- Logs may contain conversation metadata; review and rotate them as needed.

---

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
