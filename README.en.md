# osu!lazer Chat Chinese Translator

[简体中文](README.md) | English

An external, non-invasive translation overlay for osu!lazer chat: it **captures the osu!lazer window with `PrintWindow`, reads the chat area with the built-in Windows OCR, sends new messages to a translation endpoint, and shows Simplified Chinese translations in an always-on-top panel**.

By default it uses Microsoft Edge's free, key-less translation endpoint (no API key, no sign-up). You can set `"provider": "openai"` in `settings.json` to switch to any OpenAI-compatible `/chat/completions` endpoint instead (OpenAI, DeepSeek, Kimi, local Ollama, etc.).

No osu! plugin, no game file modification, no injection.

> Existing community tools such as [osu-chatter](https://github.com/osu-chatter/osu-chatter) target osu!stable. This project is specifically for **osu!lazer**'s newer chat UI. If you play osu!stable, use Chatter instead.

![Translator panel demo](docs/screenshot.png)

## Features

- Detects new messages in the osu!lazer chat area and translates them (fuzzy dedup tolerates OCR jitter)
- Always-on-top, semi-transparent, draggable panel that remembers its position; auto-hides when osu!lazer is not in the foreground
- Toggle the English original text to compare with translations
- Translates the most recent messages at startup, then only new ones
- Exits automatically about one minute after osu!lazer closes
- Default Microsoft translation (free, no key); also configurable to OpenAI, DeepSeek, Kimi, OpenRouter, Ollama, LM Studio — anything exposing OpenAI Chat Completions

## Requirements

- Windows 10 / 11 x64
- Python 3.10+ (tested on Python 3.12)
- Windows English OCR language pack (`en-US`)
  - Settings → Time & language → Language & region → Add **English (United States)** → Language options → Optional language features → **Optical character recognition**
  - Or in an elevated PowerShell: `Add-WindowsCapability -Online -Name Language.OCR~~~en-US~0.0.1.0`
  - Without `en-US`, the engine falls back to the user's installed OCR languages, which may recognize English poorly
- Network access to `edge.microsoft.com` (default Microsoft translation), or an accessible OpenAI-compatible endpoint (can be a local model server)

## Install

```powershell
git clone https://github.com/Lan-xi-2027/osu-lazer-chat-translator.git
cd osu-lazer-chat-translator
python -m pip install -r requirements.txt
copy settings.example.json settings.json
```

The default `provider` is `"microsoft"` and needs no key at all. To use an LLM endpoint instead, set `provider` to `"openai"` and fill in `endpoint`, `model`, and `api_key` (local servers usually need no key).

## Configuration

| Key | Default | Description |
|---|---|---|
| `provider` | `microsoft` | Backend: `microsoft` = free Microsoft Edge key-less endpoint; `openai` = any OpenAI-compatible Chat Completions endpoint |
| `target_language` | `zh-Hans` | Target language code for the Microsoft endpoint (`zh-Hans` = Simplified Chinese) |
| `endpoint` | `https://api.openai.com/v1/chat/completions` | Full URL of the OpenAI-compatible Chat Completions endpoint |
| `model` | `gpt-4o-mini` | Model name supported by your endpoint |
| `api_key` | `""` | API key; if empty, the `LAZER_TRANSLATOR_API_KEY` environment variable is used |
| `poll_interval` | `1.2` | Polling interval in seconds |
| `ocr_scale` | `2.5` | Upscale factor before OCR; raise for tiny text, lower for speed |
| `panel_width` / `panel_height` | `560` / `470` | Overlay panel size in pixels |
| `panel_x` / `panel_y` | `null` | Panel position; `null` = top-right, remembered after closing |
| `show_original` | `true` | Show the English original under each translation |
| `translate_backlog` | `12` | Messages visible at startup to translate immediately; `0` = only new messages |
| `max_entries` | `120` | Maximum entries kept in the panel |
| `region` | `null` | Chat message-list crop `[x0, y0, x1, y1]` as fractions (0–1) of the whole window; `null` = built-in default |
| `time_col_max` | `0.136` | Right boundary of the time column (fraction of window width) |
| `user_col_max` | `0.242` | Right boundary of the username column; text to the right is the message body |

Endpoint examples:

```jsonc
// Default: Microsoft Edge key-less translation (no endpoint/model/api_key needed)
{ "provider": "microsoft", "target_language": "zh-Hans" }

// The following apply when provider = "openai"
// OpenAI
{ "endpoint": "https://api.openai.com/v1/chat/completions", "model": "gpt-4o-mini", "api_key": "sk-..." }
// DeepSeek
{ "endpoint": "https://api.deepseek.com/chat/completions", "model": "deepseek-chat", "api_key": "sk-..." }
// Local Ollama (run `ollama serve` and pull a model first)
{ "endpoint": "http://127.0.0.1:11434/v1/chat/completions", "model": "qwen2.5:7b", "api_key": "" }
// Local LM Studio
{ "endpoint": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model", "api_key": "" }
```

Only the fields you need have to be present; the rest use defaults.

> Note: the Microsoft endpoint is the unofficial endpoint used by Edge's front end
> (`POST https://edge.microsoft.com/translate/translatetext?from=&to=zh-Hans&isEnterpriseClient=false`,
> body = JSON array of strings). Its path or rate-limit policy may change at any time. This project retries in batches and falls back to per-message requests; if it stops working, set `provider` back to `"openai"` and configure an OpenAI-compatible endpoint.

## Usage

1. Start osu!lazer and open a chat channel or private chat; keep the message list visible.
2. Double-click `run.bat` (starts with `pyw` / `pythonw`, no console), or run:

   ```powershell
   pythonw lazer_translator.py
   ```

3. A top-most "osu! 聊天翻译" panel appears at the top-right and starts translating new messages.
4. Drag the title bar to move it; click "原文：开/关" to toggle the original text; `✕` or `Esc` closes it.
5. The panel hides automatically when another window is in front and reappears when you return to osu!lazer.

## Testing / troubleshooting

```powershell
python lazer_translator.py --once --debug            # print OCR'd messages
python lazer_translator.py --once --translate --debug  # also test the translation API
```

Logs go to `translator.log`.

## Calibrating the chat region

The default crop was measured on **1920×1080 at 100% scaling with the default osu!lazer UI layout**, then stored as fractions of the whole window (including the title bar):

```text
region = [0.1068, 0.6481, 0.9974, 0.9722]   # x0, y0, x1, y1
```

If your aspect ratio, DPI scaling, or layout differs and messages are missed or split into wrong columns:

1. Run `--once --debug` to see whether messages are detected and whether time/username/body columns are split correctly.
2. Measure the message-list rectangle on an osu!lazer screenshot relative to the whole window and set `region` to `[x0, y0, x1, y1]` (0–1).
3. If time or usernames leak into the message body, adjust `time_col_max` / `user_col_max`.
4. If small text is misrecognized, raise `ocr_scale` (e.g. 3.0).

## Known limitations

- **Windows only** (Win32 `PrintWindow`, Windows OCR, Tkinter).
- **osu!lazer only**; osu!stable is not supported.
- Verified on 1920×1080 at 100% scaling only; other setups may need region tuning.
- Text only: emotes, images, and audio are not translated; multi-line messages are joined but may misalign; OCR can misread usernames, links, and special characters.
- Does not send messages or modify the game; it only reads chat visible on screen and pauses while minimized.
- Chat content is sent to the configured translation endpoint (Microsoft by default, or your configured OpenAI-compatible endpoint). Use a local model for sensitive content and review your provider's privacy policy.
- Panel UI is currently Chinese.

## License

[MIT License](LICENSE) © 2026 Lan-xi-2027

Not affiliated with or endorsed by ppy Pty Ltd or osu!. osu! and related marks belong to their respective owners.
