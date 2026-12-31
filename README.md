# osu!lazer 聊天中文翻译器

简体中文 | [English](README.en.md)

一个外挂式的 osu!lazer 聊天实时中文翻译小窗：**截取 osu!lazer 窗口画面 → Windows 自带 OCR 识别聊天文字 → 调用翻译接口翻译成简体中文 → 显示在置顶面板里**。

默认使用微软 Edge 的免密钥翻译接口（**免费、不需要 API key、不需要注册**）；也可以在 `settings.json` 里把 `provider` 改成 `"openai"`，切换成任意 OpenAI 兼容的 Chat Completions 接口（OpenAI、DeepSeek、Kimi、本地 Ollama 等）。

不需要 osu! 插件，不修改游戏文件，也不向游戏注入任何东西。

> 社区里现有的翻译工具（如 [osu-chatter](https://github.com/osu-chatter/osu-chatter)）主要面向 osu!stable。这个项目专门针对 **osu!lazer** 的新版聊天界面。如果你玩的是 osu!stable，请直接用 Chatter 或其它稳定版工具。

![翻译面板演示](docs/screenshot.png)

## 功能

- 自动识别 osu!lazer 聊天区的**新消息**并翻译（带模糊去重，OCR 抖动不会造成重复翻译）
- 置顶半透明小窗，可拖动、记住位置；切出 osu!lazer 时自动隐藏，回来时自动出现
- 可开关显示英文原文，译文/原文对照查看
- 启动时翻译当前最近若干条消息，之后只翻译新出现的消息
- 关闭 osu!lazer 约 1 分钟后自动退出，不后台常驻
- 默认微软翻译（免费免 key）；也可切换 OpenAI、DeepSeek、Kimi、OpenRouter、Ollama、LM Studio……只要兼容 OpenAI Chat Completions（`/chat/completions`）

## 环境要求

- Windows 10 / 11 x64
- Python 3.10 及以上（在 Python 3.12 上测试过）
- Windows 英文 OCR 语言包（`en-US`）
  - 设置 → 时间和语言 → 语言和区域 → 添加 **English (United States)** → 语言选项 → 可选语言功能 → **光学字符识别（OCR）**
  - 或用管理员 PowerShell：`Add-WindowsCapability -Online -Name Language.OCR~~~en-US~0.0.1.0`
  - 缺 en-US 时会退回系统用户语言里的 OCR 引擎，但英文识别率会差一些
- 能访问 `edge.microsoft.com` 的网络（默认微软翻译）；或者一个 OpenAI 兼容接口（也可以是完全本地的模型服务）

## 安装

```powershell
git clone https://github.com/Lan-xi-2027/osu-lazer-chat-translator.git
cd osu-lazer-chat-translator
python -m pip install -r requirements.txt
copy settings.example.json settings.json
```

默认的 `provider` 是 `"microsoft"`，**不需要填任何 key 就能直接用**。如果想改用大模型接口，把 `provider` 改成 `"openai"`，并填好 `endpoint`、`model`、`api_key`（本地服务通常不需要 key）。

## 配置 `settings.json`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `provider` | `microsoft` | 翻译方式：`microsoft` = 微软 Edge 免密钥接口（免费）；`openai` = 任意 OpenAI 兼容 Chat Completions 接口 |
| `target_language` | `zh-Hans` | 目标语言代码（微软接口用，`zh-Hans` 为简体中文） |
| `endpoint` | `https://api.openai.com/v1/chat/completions` | OpenAI 兼容 Chat Completions 的**完整 URL** |
| `model` | `gpt-4o-mini` | 模型名，填你接口支持的模型 |
| `api_key` | `""` | API Key；留空时也可以用环境变量 `LAZER_TRANSLATOR_API_KEY` |
| `poll_interval` | `1.2` | 轮询间隔（秒） |
| `ocr_scale` | `2.5` | OCR 前把聊天区域放大的倍数；字太小时可调高，太高会变慢 |
| `panel_width` / `panel_height` | `560` / `470` | 翻译面板宽高（像素） |
| `panel_x` / `panel_y` | `null` | 面板位置；`null` 表示右上角，关闭时会记住当前位置 |
| `show_original` | `true` | 是否同时显示英文原文 |
| `translate_backlog` | `12` | 启动时把当前屏幕上最近多少条消息也翻译掉；`0` 表示只翻新消息 |
| `max_entries` | `120` | 面板最多保留多少条记录 |
| `region` | `null` | 聊天消息列表区域的裁剪范围 `[x0, y0, x1, y1]`，比例 0~1，相对整个窗口；`null` 用内置默认值 |
| `time_col_max` | `0.136` | 时间列右边界（窗口宽度的比例） |
| `user_col_max` | `0.242` | 用户名列右边界（窗口宽度的比例），再往右是正文 |

### 接口配置示例

```jsonc
// 默认：微软 Edge 免密钥翻译（无需 endpoint / model / api_key）
{ "provider": "microsoft", "target_language": "zh-Hans" }

// 以下为 provider = "openai" 时使用
// OpenAI
{ "endpoint": "https://api.openai.com/v1/chat/completions", "model": "gpt-4o-mini", "api_key": "sk-..." }

// DeepSeek
{ "endpoint": "https://api.deepseek.com/chat/completions", "model": "deepseek-chat", "api_key": "sk-..." }

// 本地 Ollama（先 ollama serve，并确保已 pull 模型）
{ "endpoint": "http://127.0.0.1:11434/v1/chat/completions", "model": "qwen2.5:7b", "api_key": "" }

// 本地 LM Studio
{ "endpoint": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model", "api_key": "" }
```

只写其中需要的字段到 `settings.json` 即可，其余字段会使用默认值。
任何暴露了 OpenAI 兼容 `/chat/completions` 端点的本机代理或桌面端代理都可以直接填进去。

> 说明：微软接口是 Edge 浏览器前端使用的非公开端点
> （`POST https://edge.microsoft.com/translate/translatetext?from=&to=zh-Hans&isEnterpriseClient=false`，
> 请求体为 JSON 字符串数组），路径或风控策略可能随时调整。本项目已实现失败重试与逐条降级；
> 如果该接口以后失效，把 `provider` 改回 `"openai"` 并配置一个 OpenAI 兼容接口即可。

## 使用

1. 启动 osu!lazer，打开一个聊天频道（或私聊），**保持聊天消息列表可见**。
2. 双击 `run.bat`（自动使用 `pyw` / `pythonw` 无控制台启动），或手动运行：

   ```powershell
   pythonw lazer_translator.py
   ```

3. 启动后屏幕右上角出现「osu! 聊天翻译」置顶面板，开始自动识别并翻译新消息。
4. 拖动标题栏可移动面板；左下角「原文：开/关」切换是否显示英文原文；右上角 `✕` 或 `Esc` 关闭（关闭后重开记得先启动 osu!lazer）。
5. 切到浏览器等其它窗口时，面板会自动隐藏；切回 osu!lazer 后自动出现。

## 单次测试 / 调试

不想开界面，想确认 OCR 有没有识别到聊天内容时：

```powershell
python lazer_translator.py --once --debug
```

会打印识别到的每条消息（时间 / 用户名 / 正文）。想顺便测试翻译接口：

```powershell
python lazer_translator.py --once --translate --debug
```

运行时日志写在 `translator.log`。

## 校准聊天区域

默认的裁剪范围是按 **1920×1080、100% 缩放、osu!lazer 默认 UI 布局** 实测后换算成窗口比例的：

```text
region = [0.1068, 0.6481, 0.9974, 0.9722]   # x0, y0, x1, y1，相对整个窗口（含标题栏）
```

如果你的分辨率比例、DPI 缩放或界面布局不同，识别不到消息或串行时，可以调这三个字段：

1. 先跑 `python lazer_translator.py --once --debug`，看能不能识别到消息、时间/用户名/正文有没有被切错列。
2. 打开一张 osu!lazer 窗口截图，量出聊天**消息列表**区域相对整窗的比例，把 `region` 改成 `[x0, y0, x1, y1]`（0~1，包含所有消息行）。
3. 若时间或用户名跑进正文，调 `time_col_max`、`user_col_max`。
4. 字太小识别不准时，调高 `ocr_scale`（例如 3.0）。

## 常见问题

**提示「OCR 引擎不可用」**：没装 Windows 英文 OCR 语言包，按上面的「环境要求」安装。

**提示「翻译失败（检查网络或翻译接口）」**：先用 `--once --translate --debug` 测试。使用默认微软接口时，确认能访问 `edge.microsoft.com`（被拦截时可改用 `"provider": "openai"`）；使用 OpenAI 兼容接口时，检查 `endpoint` 是否为完整 URL、`model` 是否在接口的模型列表里、`api_key` 是否正确、接口是否要求额外请求头（例如 OpenRouter 的 `HTTP-Referer`；本项目只发 `Authorization`，因此部分需要特殊头的服务可能不适用）。错误详情见 `translator.log`。

**完全没反应 / 没有面板**：确认 osu!lazer 窗口在前台、聊天列表可见且窗口没有最小化；用 `--once` 测试能找到窗口并识别到消息。`run.bat` 用 `pythonw` 启动时看不到报错，可以改用 `python lazer_translator.py` 在前台运行查看输出。

**面板挡不住也想从头看**：关掉再开即可；启动时会翻译最近 `translate_backlog` 条。

**同一句话发了两遍只翻一次**：去重是按正文做模糊匹配的，500 条内重复的相同消息会被认为已经翻过。这是为了对抗 OCR 抖动做的取舍。

**性能**：每轮默认 1.2 秒一次截图 + OCR，其中 OCR 是主要耗时；可以调 `poll_interval`（不建议低于 1 秒）与 `ocr_scale`。

## 已知限制

- **仅 Windows**：依赖 Win32 `PrintWindow`、Windows OCR 和 Tkinter。
- **仅 osu!lazer**：不支持 osu!stable。
- **只在 1920×1080 / 100% 缩放下验证过**；其它分辨率或 UI 缩放可能需要调整 `region` 等字段。
- 只处理**纯文本**：表情、图片、音效等无法翻译；多行消息能拼接但可能错位；OCR 本身会误识别用户名、链接、特殊字符。
- 不发送消息、不修改游戏，只读取你屏幕上看得到的聊天文字；窗口最小化时会暂停。
- 发送给翻译接口的聊天内容会离开本机（默认发往微软，OpenAI 模式下发往你配置的接口）；涉及隐私或敏感聊天时请改接本地模型，并自行查看所配置服务的隐私政策。
- 面板界面目前是中文。

## 项目结构

```text
lazer_translator.py      主程序：截图、OCR、消息解析、翻译与 Tk 面板
settings.example.json    配置示例（复制为 settings.json 后修改）
requirements.txt         Python 依赖
run.bat                  Windows 启动脚本
docs/screenshot.png      README 演示图（示例数据）
```

## 开发与测试

没有单元测试套件，主要靠 `--once` 模式验证识别链路。改动 `parse_messages` / `rows_from_words` 等纯函数时可以自己写小脚本喂假数据测试。欢迎 issue 和 PR。

提交前请确保不要把 `settings.json`、`translator.log` 或任何 API Key 提交进仓库（`.gitignore` 已忽略这些文件）。

## 许可证

[MIT License](LICENSE) © 2026 Lan-xi-2027

本项目与 ppy Pty Ltd 及 osu! 官方无关，未获其背书。osu! 名称及相关商标归其权利人所有。
