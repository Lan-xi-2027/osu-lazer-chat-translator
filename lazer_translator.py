# -*- coding: utf-8 -*-
"""osu!lazer 聊天中文翻译器

原理：
  1. 每 1.2 秒用 PrintWindow 截取 osu!lazer 窗口（不受其他窗口遮挡影响）
  2. 裁剪出聊天消息列表区域，用 Windows OCR 识别聊天文字
  3. 按列解析出「时间 / 用户名 / 正文」，识别新消息（去重）
  4. 把新消息批量交给微软翻译（Edge 免密钥接口，默认）或任意 OpenAI 兼容的
     Chat Completions 接口翻译成简体中文
  5. 在置顶面板中显示中文译文（可切换显示原文）

用法：
  pythonw lazer_translator.py      启动翻译器（置顶面板）
  python  lazer_translator.py --once [--translate] [--debug]   单次识别测试，不启动界面

配置见同目录 settings.json（可从 settings.example.json 复制后修改）。
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wt
import difflib
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import urllib.request
import urllib.parse
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "settings.json"
LOG_PATH = APP_DIR / "translator.log"
MUTEX_NAME = "Local\\osu_lazer_translator_singleton_v1"

DEFAULT_CONFIG = {
    "provider": "microsoft",
    "target_language": "zh-Hans",
    "endpoint": "https://api.openai.com/v1/chat/completions",
    "model": "gpt-4o-mini",
    "api_key": "",
    "poll_interval": 1.2,
    "ocr_scale": 2.5,
    "panel_width": 560,
    "panel_height": 470,
    "panel_x": None,
    "panel_y": None,
    "show_original": True,
    "translate_backlog": 12,
    "max_entries": 120,
    "region": None,
    "time_col_max": 0.136,
    "user_col_max": 0.242,
}

# 聊天消息列表区域（按 osu!lazer 窗口 1920x1080 的实测位置换算成比例）
REGION = (0.1068, 0.6481, 0.9974, 0.9722)  # x0, y0, x1, y1
TIME_COL_MAX = 0.136   # 时间列右边界（窗口宽度的比例，实测 261/1920）
USER_COL_MAX = 0.242   # 用户名列右边界（实测 464/1920），其右为正文

# ----------------------------------------------------------------------------
# Win32
# ----------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.GetWindowDC.argtypes = [wt.HWND]
user32.GetWindowDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM), wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD

gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


gdi32.GetDIBits.argtypes = [
    wt.HDC,
    wt.HBITMAP,
    wt.UINT,
    wt.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(BITMAPINFOHEADER),
    wt.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int


def window_pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def process_path_of(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = kernel32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(h)
    return ""


def find_osu_window():
    """找 osu!lazer 的窗口：标题以 osu! 开头，优先进程路径含 osulazer 的。"""
    hwnds = []
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def cb(hwnd, _lp):
        hwnds.append(hwnd)
        return True

    user32.EnumWindows(proc_type(cb), 0)
    fallback = None
    for hwnd in hwnds:
        if not user32.IsWindowVisible(hwnd):
            continue
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            continue
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if not title.lower().startswith("osu!"):
            continue
        path = process_path_of(hwnd).lower()
        if "osulazer" in path or "osu!lazer" in path:
            return hwnd
        if fallback is None:
            fallback = hwnd
    return fallback


def capture_window(hwnd):
    """PrintWindow 截取整个窗口（PW_RENDERFULLCONTENT），返回 PIL.Image。"""
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0 or user32.IsIconic(hwnd):
        return None
    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        return None
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    img = None
    try:
        ok = user32.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT
        if not ok:
            ok = user32.PrintWindow(hwnd, mdc, 0)
        if ok:
            bi = BITMAPINFOHEADER()
            bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bi.biWidth = w
            bi.biHeight = -h  # 顶向下
            bi.biPlanes = 1
            bi.biBitCount = 32
            bi.biCompression = 0  # BI_RGB
            buf = ctypes.create_string_buffer(w * h * 4)
            lines = gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
            if lines:
                img = Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)
                img.load()
                img = img.copy()
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, hdc)
    return img


def get_region(cfg):
    """读取 settings.json 里自定义的聊天区域比例；非法或缺省时回退到默认值。"""
    region = cfg.get("region") if isinstance(cfg, dict) else None
    if isinstance(region, (list, tuple)) and len(region) == 4:
        try:
            vals = tuple(float(v) for v in region)
        except (TypeError, ValueError):
            return REGION
        if 0.0 <= vals[0] < vals[2] <= 1.0 and 0.0 <= vals[1] < vals[3] <= 1.0:
            return vals
    return REGION


def get_columns(cfg):
    """读取时间列 / 用户名列的右边界比例。"""
    try:
        time_max = float(cfg.get("time_col_max", TIME_COL_MAX))
        user_max = float(cfg.get("user_col_max", USER_COL_MAX))
        if 0.0 < time_max < user_max <= 1.0:
            return time_max, user_max
    except (TypeError, ValueError):
        pass
    return TIME_COL_MAX, USER_COL_MAX


def region_box(width, height, region=REGION):
    rx0, ry0, rx1, ry1 = region
    return (
        int(round(rx0 * width)),
        int(round(ry0 * height)),
        int(round(rx1 * width)),
        int(round(ry1 * height)),
    )


# ----------------------------------------------------------------------------
# OCR
# ----------------------------------------------------------------------------

class OcrEngineWrapper:
    def __init__(self, scale):
        self.scale = float(scale)
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.engine = None
        self.error = None
        try:
            self.engine = OcrEngine.try_create_from_language(Language("en-US"))
            if self.engine is None:
                self.engine = OcrEngine.try_create_from_user_profile_languages()
            if self.engine is None:
                self.error = "系统没有可用的 OCR 语言包"
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)

    def recognize(self, crop):
        """crop: PIL 图像，返回 [(text, x, y, w, h), ...]（缩放大图坐标系）。"""
        if self.engine is None:
            raise RuntimeError("OCR 引擎不可用: %s" % self.error)
        return self.loop.run_until_complete(self._recognize(crop))

    async def _recognize(self, crop):
        scale = self.scale
        w = int(crop.width * scale)
        h = int(crop.height * scale)
        big = crop.resize((w, h), Image.LANCZOS)
        arr = np.asarray(big.convert("RGBA"))
        bgra = np.ascontiguousarray(arr[..., [2, 1, 0, 3]])
        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(),
            BitmapPixelFormat.BGRA8,
            w,
            h,
            BitmapAlphaMode.PREMULTIPLIED,
        )
        result = await self.engine.recognize_async(bitmap)
        words = []
        for line in result.lines:
            for wd in line.words:
                r = wd.bounding_rect
                words.append((wd.text, r.x, r.y, r.width, r.height))
        return words


def rows_from_words(words, scale, x0, y0):
    """把 OCR 词按行聚类，坐标换算回窗口坐标系。"""
    items = []
    for text, rx, ry, rw, rh in words:
        x = x0 + rx / scale
        y = y0 + ry / scale
        w = rw / scale
        h = rh / scale
        items.append({
            "text": text,
            "left": x,
            "right": x + w,
            "cy": y + h / 2,
            "height": h,
        })
    items.sort(key=lambda t: t["cy"])
    rows = []
    for it in items:
        if rows and abs(it["cy"] - rows[-1]["cy"]) <= max(4.0, it["height"] * 0.55):
            rows[-1]["words"].append(it)
            rows[-1]["cy"] = sum(w["cy"] for w in rows[-1]["words"]) / len(rows[-1]["words"])
        else:
            rows.append({"cy": it["cy"], "words": [it]})
    return rows


def normalize_time(raw):
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) >= 4:
        d = digits[-4:]
        return "%s:%s" % (d[:2], d[2:])
    if len(digits) == 3:
        d = "0" + digits
        return "%s:%s" % (d[:2], d[2:])
    return (raw or "").strip()


def parse_messages(rows, win_w, time_col_max=TIME_COL_MAX, user_col_max=USER_COL_MAX):
    """把行解析成消息列表 [{time,user,text}]，续行拼到上一条消息。"""
    time_max = time_col_max * win_w
    user_max = user_col_max * win_w
    msgs = []
    for row in rows:
        words = sorted(row["words"], key=lambda t: t["left"])
        time_parts = [w["text"] for w in words if w["right"] <= time_max]
        user_parts = [w["text"] for w in words if time_max < w["right"] <= user_max]
        body_parts = [w["text"] for w in words if w["right"] > user_max]
        body = " ".join(body_parts).strip()
        user = "".join(user_parts).strip()
        if user:
            if body:
                msgs.append({
                    "time": normalize_time("".join(time_parts)),
                    "user": user,
                    "text": body,
                })
        elif body and msgs:
            msgs[-1]["text"] = (msgs[-1]["text"] + " " + body).strip()
    return msgs


# ----------------------------------------------------------------------------
# 翻译
# ----------------------------------------------------------------------------

SYS_BATCH = (
    "你是一个实时聊天翻译器。用户会给出带编号的 osu! 游戏聊天消息，"
    "请把每条消息翻译成自然、口语化的简体中文。"
    "严格保持编号和行数：每条输入对应一行输出，格式为「编号. 译文」。"
    "只输出译文本身，不要解释、不要加引号、不要重复原文。"
    "游戏术语 osu!、lazer、pp、FC、DT、HD、HR、beatmap、Bancho 等保留原样；"
    "用户名、链接、表情符号保留；已经是中文的消息原样输出。"
)

SYS_SINGLE = (
    "你是一个翻译引擎。把用户发来的 osu! 聊天消息翻译成自然、口语化的简体中文。"
    "只输出译文，不要解释、不要加引号。"
    "游戏术语 osu!、lazer、pp、FC、DT、HD、HR、beatmap 等保留原样；用户名和表情保留。"
)


def http_translate(endpoint, model, messages, api_key="", timeout=60):
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 1024,
        "stream": False,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("桥接返回格式异常: %s" % str(data)[:200])


MS_TRANSLATE_URL = "https://edge.microsoft.com/translate/translatetext"
MS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)


def microsoft_translate(texts, target="zh-Hans", timeout=25):
    """微软 Edge 免密钥翻译接口（非公开，无需 API key），返回与输入等长的译文列表。"""
    if not texts:
        return []
    query = urllib.parse.urlencode({"from": "", "to": target, "isEnterpriseClient": "false"})
    body = json.dumps(list(texts), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        MS_TRANSLATE_URL + "?" + query,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": MS_UA,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if not isinstance(data, list) or len(data) != len(texts):
        raise RuntimeError("微软翻译返回格式异常: %s" % str(data)[:200])
    out = []
    for item in data:
        try:
            out.append(str(item["translations"][0]["text"] or "").strip())
        except (KeyError, IndexError, TypeError):
            out.append("")
    return out


def parse_numbered(text, count):
    out = {}
    cur = None
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(\d+)\s*[\.、\):：\-]\s*(.*)$", line)
        if m:
            n = int(m.group(1)) - 1
            if 0 <= n < count:
                out[n] = m.group(2).strip()
                cur = n
            else:
                cur = None
        elif cur is not None and line.strip():
            out[cur] = (out.get(cur, "") + " " + line.strip()).strip()
    return out


def cjk_ratio(text):
    chars = [ch for ch in (text or "") if not ch.isspace()]
    if not chars:
        return 1.0
    cjk = sum(1 for ch in chars if "\u4e00" <= ch <= "\u9fff")
    return cjk / len(chars)


def translate_texts(
    texts, endpoint=None, model=None, log=None, api_key="", provider="openai", target="zh-Hans"
):
    """批量翻译，返回与输入等长的列表；None 表示这条翻译失败。"""
    result = [None] * len(texts)
    todo = []
    for i, t in enumerate(texts):
        t = (t or "").strip()
        if not t or cjk_ratio(t) >= 0.25 or not re.search(r"[A-Za-z]", t):
            result[i] = t
        else:
            todo.append(i)
    if provider == "microsoft":
        # 微软接口按批提交，控制单批条数与总字符数，失败时逐条重试
        pos = 0
        while pos < len(todo):
            chunk = []
            chars = 0
            while pos < len(todo) and len(chunk) < 10:
                idx = todo[pos]
                length = len(texts[idx] or "")
                if chunk and chars + length > 3000:
                    break
                chunk.append(idx)
                chars += length
                pos += 1
            try:
                outs = microsoft_translate([texts[i] for i in chunk], target=target)
                for i, val in zip(chunk, outs):
                    if val:
                        result[i] = val
            except Exception as exc:  # noqa: BLE001
                if log:
                    log("微软翻译批量失败: %s" % exc)
            for i in chunk:
                if result[i] is None:
                    try:
                        val = microsoft_translate([texts[i]], target=target)[0]
                        result[i] = val or None
                    except Exception as exc:  # noqa: BLE001
                        if log:
                            log("微软翻译单条失败: %s | %s" % (exc, texts[i][:60]))
        return result
    for start in range(0, len(todo), 8):
        idxs = todo[start:start + 8]
        numbered = "\n".join("%d. %s" % (n + 1, texts[i]) for n, i in enumerate(idxs))
        try:
            out = http_translate(endpoint, model, [
                {"role": "system", "content": SYS_BATCH},
                {"role": "user", "content": numbered},
            ], api_key=api_key)
            parsed = parse_numbered(out, len(idxs))
            for n, i in enumerate(idxs):
                val = parsed.get(n, "").strip()
                if val:
                    result[i] = val
        except Exception as exc:  # noqa: BLE001
            if log:
                log("批量翻译失败: %s" % exc)
        for n, i in enumerate(idxs):
            if result[i] is None:
                try:
                    out = http_translate(endpoint, model, [
                        {"role": "system", "content": SYS_SINGLE},
                        {"role": "user", "content": texts[i]},
                    ], api_key=api_key)
                    result[i] = out.strip() or texts[i]
                except Exception as exc:  # noqa: BLE001
                    if log:
                        log("单条翻译失败: %s | %s" % (exc, texts[i][:60]))
                    result[i] = None
    return result


# ----------------------------------------------------------------------------
# 去重
# ----------------------------------------------------------------------------

def norm_text(text):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (text or "").lower())


def is_new_message(tracker, text):
    """按消息正文去重（OCR 可能把用户名/时间认错，所以只比正文；模糊匹配容忍 OCR 抖动）。"""
    n = norm_text(text)
    if not n:
        return False
    for en in tracker:
        if en == n:
            return False
    for en in list(tracker)[-300:]:
        if abs(len(en) - len(n)) > max(2, len(n) // 4):
            continue
        if difflib.SequenceMatcher(None, en, n).ratio() >= 0.88:
            return False
    return True


# ----------------------------------------------------------------------------
# 日志与配置
# ----------------------------------------------------------------------------

_DEBUG = False


def log(msg):
    line = "[%s] %s" % (time.strftime("%m-%d %H:%M:%S"), msg)
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 512 * 1024:
            old = LOG_PATH.with_suffix(".log.old")
            try:
                old.unlink()
            except OSError:
                pass
            LOG_PATH.rename(old)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    if _DEBUG:
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001
            pass


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in cfg:
                    if k in data:
                        cfg[k] = data[k]
    except Exception as exc:  # noqa: BLE001
        log("读取配置失败: %s" % exc)
    env_key = os.environ.get("LAZER_TRANSLATOR_API_KEY", "").strip()
    if env_key and not str(cfg.get("api_key") or "").strip():
        cfg["api_key"] = env_key
    return cfg


def save_config(updates):
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in cfg})
    except Exception:  # noqa: BLE001
        pass
    cfg.update(updates)
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        log("保存配置失败: %s" % exc)


# ----------------------------------------------------------------------------
# 工作线程：截图 -> OCR -> 翻译
# ----------------------------------------------------------------------------

class TranslatorWorker(threading.Thread):
    def __init__(self, events, cfg, stop_event):
        super().__init__(daemon=True, name="lazer-ocr")
        self.events = events
        self.cfg = cfg
        self.stop_event = stop_event
        self.tracker = deque(maxlen=500)
        self.attempts = {}
        self.started = False
        self.translated_count = 0
        self.last_status = None
        self.last_visible = True
        self.missing_polls = 0

    def emit(self, ev):
        self.events.put(ev)

    def status(self, text, level="info"):
        if text != self.last_status:
            self.last_status = text
            self.emit({"type": "status", "text": text, "level": level})

    def set_visible(self, visible):
        if visible != self.last_visible:
            self.last_visible = visible
            self.emit({"type": "visible", "value": visible})

    def run(self):
        try:
            self._run()
        except Exception:  # noqa: BLE001
            log("工作线程异常:\n" + traceback.format_exc())

    def _run(self):
        ocr = OcrEngineWrapper(self.cfg.get("ocr_scale", 2.5))
        if ocr.error:
            log("OCR 初始化: %s" % ocr.error)
            if ocr.engine is None:
                self.status("OCR 引擎不可用", "error")
                return
        self.status("监听中…")
        while not self.stop_event.is_set():
            t0 = time.time()
            try:
                self.poll_once(ocr)
            except Exception:  # noqa: BLE001
                log("轮询异常:\n" + traceback.format_exc())
                self.status("轮询出错，详见日志", "error")
            delay = float(self.cfg.get("poll_interval", 1.2))
            remain = delay - (time.time() - t0)
            if remain > 0:
                self.stop_event.wait(remain)

    def poll_once(self, ocr):
        hwnd = find_osu_window()
        if not hwnd:
            self.status("未找到 osu!lazer 窗口")
            self.set_visible(False)
            # osu! 关掉一段时间后自动退出，避免后台常驻
            self.missing_polls += 1
            if self.missing_polls >= 60:
                self.emit({"type": "quit"})
            return
        self.missing_polls = 0
        osu_pid = window_pid(hwnd)
        fg = user32.GetForegroundWindow()
        fg_pid = window_pid(fg) if fg else 0
        # 只有 osu!lazer（或翻译面板自己）在前台时显示面板
        self.set_visible(bool(fg) and (fg == hwnd or fg_pid == osu_pid or fg_pid == os.getpid()))
        if user32.IsIconic(hwnd):
            self.status("osu!lazer 已最小化")
            return
        img = capture_window(hwnd)
        if img is None:
            self.status("截取 osu! 窗口失败")
            return
        win_w, win_h = img.size
        box = region_box(win_w, win_h, get_region(self.cfg))
        if box[2] <= box[0] or box[3] <= box[1]:
            self.status("窗口太小")
            return
        crop = img.crop(box)
        # 稳定性检查：等画面不再滚动/过渡再识别，避免把残帧 OCR 成乱码
        try:
            sig1 = np.asarray(crop.convert("L").resize((171, 35), Image.BILINEAR), dtype=np.float32)
            time.sleep(0.12)
            img2 = capture_window(hwnd)
            if img2 is None:
                return
            crop2 = img2.crop(box)
            sig2 = np.asarray(crop2.convert("L").resize((171, 35), Image.BILINEAR), dtype=np.float32)
            if float(np.mean(np.abs(sig1 - sig2))) > 0.35:
                return
            crop = crop2
        except Exception:  # noqa: BLE001
            pass
        scale = float(self.cfg.get("ocr_scale", 2.5))
        try:
            words = ocr.recognize(crop)
        except Exception as exc:  # noqa: BLE001
            log("OCR 失败: %s" % exc)
            self.status("OCR 失败", "error")
            return
        rows = rows_from_words(words, scale, box[0], box[1])
        msgs = parse_messages(rows, win_w, *get_columns(self.cfg))
        if _DEBUG:
            for m in msgs:
                log("行 %s %s: %s" % (m["time"], m["user"], m["text"]))

        if not self.started:
            self.started = True
            backlog = int(self.cfg.get("translate_backlog", 12))
            seed = msgs[-backlog:] if backlog > 0 else []
            for m in msgs:
                if m not in seed:
                    self.tracker.append(norm_text(m["text"]))
            if seed:
                self.handle_new(seed, seed_mode=True)
            return

        fresh = []
        for m in msgs:
            if is_new_message(self.tracker, m["text"]):
                # 同一批里避免重复
                if any(norm_text(x["text"]) == norm_text(m["text"]) for x in fresh):
                    continue
                fresh.append(m)
        if fresh:
            self.handle_new(fresh, seed_mode=False)
        else:
            self.status("监听中 · 已翻译 %d 条" % self.translated_count)

    def handle_new(self, messages, seed_mode):
        endpoint = self.cfg.get("endpoint")
        model = self.cfg.get("model")
        api_key = self.cfg.get("api_key", "")
        provider = self.cfg.get("provider", "microsoft")
        target = self.cfg.get("target_language", "zh-Hans")
        self.status("正在翻译 %d 条…" % len(messages))
        texts = [m["text"] for m in messages]
        results = translate_texts(
            texts, endpoint, model, log=log, api_key=api_key, provider=provider, target=target
        )
        ok_any = False
        for m, zh in zip(messages, results):
            key = norm_text(m["text"])
            if zh is None:
                attempts = self.attempts.get(key, 0) + 1
                self.attempts[key] = attempts
                if attempts >= 3:
                    # 多次失败后也显示，避免新消息一直卡着
                    self.emit({
                        "type": "entry",
                        "time": m["time"],
                        "user": m["user"],
                        "text": m["text"],
                        "zh": "（翻译失败，请查看原文）",
                        "ok": False,
                    })
                    self.tracker.append(key)
                    self.attempts.pop(key, None)
                continue
            self.attempts.pop(key, None)
            self.tracker.append(key)
            self.translated_count += 1
            ok_any = True
            self.emit({
                "type": "entry",
                "time": m["time"],
                "user": m["user"],
                "text": m["text"],
                "zh": zh,
                "ok": True,
            })
        if ok_any:
            self.status("监听中 · 已翻译 %d 条" % self.translated_count)
        else:
            self.status("翻译失败（检查网络或翻译接口）", "error")


# ----------------------------------------------------------------------------
# 界面
# ----------------------------------------------------------------------------

FONT = "Microsoft YaHei UI"
BG = "#14161b"
HEADER_BG = "#1f222a"
BORDER = "#2d313b"
TEXT = "#f2f4f7"
SUBTEXT = "#8d94a1"
ACCENT = "#ff86ad"
USER_COLORS = ["#9ecbff", "#ffb3c7", "#ffd28a", "#a7e3b5", "#d6b3ff", "#8fd9d9", "#ffb38a", "#c9d1ff"]


class TranslatorApp:
    def __init__(self):
        import tkinter as tk

        self.tk = tk
        self.cfg = load_config()
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.entries = deque(maxlen=int(self.cfg.get("max_entries", 120)))
        self.worker = None
        self.text = None

        w = int(self.cfg.get("panel_width", 560))
        h = int(self.cfg.get("panel_height", 470))
        self.root = tk.Tk()
        self.root.title("osu! 聊天翻译")
        self.root.configure(bg=BORDER)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.97)
        except Exception:  # noqa: BLE001
            pass

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = self.cfg.get("panel_x")
        y = self.cfg.get("panel_y")
        if x is None or y is None:
            x = sw - w - 16
            y = 48
        x = max(0, min(int(x), sw - 80))
        y = max(0, min(int(y), sh - 40))
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))

        outer = tk.Frame(self.root, bg=BORDER)
        outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg=BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(inner, bg=HEADER_BG, height=34)
        header.pack(fill="x")
        header.pack_propagate(False)
        self.header = header

        title = tk.Label(
            header, text="osu! 聊天翻译", bg=HEADER_BG, fg=TEXT,
            font=(FONT, 10, "bold"),
        )
        title.pack(side="left", padx=12)
        self.title_label = title

        close_btn = tk.Label(
            header, text="✕", bg=HEADER_BG, fg=SUBTEXT, font=(FONT, 10),
            cursor="hand2", padx=10,
        )
        close_btn.pack(side="right", fill="y")
        close_btn.bind("<Button-1>", lambda _e: self.close())
        close_btn.bind("<Enter>", lambda _e: close_btn.configure(fg="#ff6b81"))
        close_btn.bind("<Leave>", lambda _e: close_btn.configure(fg=SUBTEXT))

        for widget in (header, title):
            widget.bind("<Button-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

        # 先放底部栏，再放会扩展的消息区（Tk pack：先 pack 的优先拿空间）
        footer = tk.Frame(inner, bg=BG, height=30)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)

        self.show_original = tk.BooleanVar(value=bool(self.cfg.get("show_original", True)))
        self.orig_label = tk.Label(
            footer, text="原文：开", bg=BG, fg=SUBTEXT, font=(FONT, 9), cursor="hand2",
        )
        self.orig_label.pack(side="left", padx=10)
        self.orig_label.bind("<Button-1>", self._toggle_original)

        self.status_label = tk.Label(
            footer, text="启动中…", bg=BG, fg=SUBTEXT, font=(FONT, 9), anchor="e",
        )
        self.status_label.pack(side="right", padx=10)

        body = tk.Frame(inner, bg=BG)
        body.pack(side="top", fill="both", expand=True)

        from tkinter import ttk

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure(
            "Dark.Vertical.TScrollbar",
            troughcolor=BG, background="#343a46", bordercolor=BG,
            darkcolor="#343a46", lightcolor="#343a46", arrowcolor=SUBTEXT,
            gripcount=0, arrowsize=12,
        )
        style.map("Dark.Vertical.TScrollbar", background=[("active", "#454d5c")])
        scrollbar = ttk.Scrollbar(body, orient="vertical", style="Dark.Vertical.TScrollbar")
        scrollbar.pack(side="right", fill="y")

        self.text = tk.Text(
            body, bg=BG, fg=TEXT, bd=0, highlightthickness=0, wrap="word",
            font=(FONT, 10), state="disabled", padx=12, pady=8,
            insertwidth=0, selectbackground="#3a4150", cursor="arrow",
            yscrollcommand=scrollbar.set,
        )
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=self.text.yview)

        self.text.tag_configure("user", font=(FONT, 9, "bold"), spacing1=4)
        self.text.tag_configure("time", font=(FONT, 8), foreground=SUBTEXT)
        self.text.tag_configure("zh", font=(FONT, 11), foreground=TEXT, spacing1=1)
        self.text.tag_configure("orig", font=(FONT, 8), foreground=SUBTEXT, spacing1=1)
        self.text.tag_configure("gap", font=(FONT, 4))
        self.text.tag_configure("ok", font=(FONT, 8), foreground="#7f8794")
        for i, color in enumerate(USER_COLORS):
            self.text.tag_configure("ucolor%d" % i, foreground=color)

        self.root.bind("<Escape>", lambda _e: self.close())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self._drag_dx = 0
        self._drag_dy = 0
        self._visible = True
        self._last_xy = (x, y)
        self._update_orig_label()
        self.render()
        self.root.after(120, self._poll_events)

    # 拖动
    def _drag_start(self, event):
        self._drag_dx = event.x_root - self.root.winfo_x()
        self._drag_dy = event.y_root - self.root.winfo_y()

    def _drag_move(self, event):
        nx = event.x_root - self._drag_dx
        ny = event.y_root - self._drag_dy
        self._last_xy = (nx, ny)
        self.root.geometry("+%d+%d" % (nx, ny))

    def set_visible(self, visible):
        if visible == self._visible:
            return
        self._visible = visible
        try:
            if visible:
                self.root.deiconify()
                self.root.attributes("-topmost", True)
            else:
                self.root.withdraw()
        except Exception:  # noqa: BLE001
            pass

    def _toggle_original(self, _event=None):
        self.show_original.set(not self.show_original.get())
        self._update_orig_label()
        self.render()

    def _update_orig_label(self):
        on = bool(self.show_original.get())
        self.orig_label.configure(
            text="原文：开" if on else "原文：关",
            fg=SUBTEXT if on else "#5c6370",
        )

    # 事件轮询
    def _poll_events(self):
        changed = False
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev.get("type") == "entry":
                self.entries.append(ev)
                changed = True
            elif ev.get("type") == "status":
                self.set_status(ev.get("text", ""), ev.get("level", "info"))
            elif ev.get("type") == "visible":
                self.set_visible(bool(ev.get("value")))
            elif ev.get("type") == "quit":
                self.close()
                return
        if changed:
            self.render()
        try:
            self.root.after(120, self._poll_events)
        except Exception:  # noqa: BLE001
            pass

    def set_status(self, text, level="info"):
        color = SUBTEXT
        if level == "error":
            color = "#ff8a8a"
        elif level == "ok":
            color = "#8fd18f"
        try:
            self.status_label.configure(text=text, fg=color)
        except Exception:  # noqa: BLE001
            pass

    def render(self):
        if self.text is None:
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for e in self.entries:
            user = e.get("user") or "?"
            color_idx = (sum(ord(c) for c in user) % len(USER_COLORS))
            self.text.insert("end", user, ("user", "ucolor%d" % color_idx))
            tm = e.get("time") or ""
            if tm:
                self.text.insert("end", "  " + tm, ("time",))
            self.text.insert("end", "\n")
            self.text.insert("end", (e.get("zh") or "") + "\n", ("zh",))
            if self.show_original.get():
                self.text.insert("end", (e.get("text") or "") + "\n", ("orig",))
            self.text.insert("end", "\n", ("gap",))
        self.text.configure(state="disabled")
        self.text.see("end")

    def close(self):
        try:
            x, y = self._last_xy
            save_config({
                "panel_x": x,
                "panel_y": y,
                "show_original": bool(self.show_original.get()),
            })
        except Exception:  # noqa: BLE001
            pass
        self.stop_event.set()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def start_worker(self):
        self.worker = TranslatorWorker(self.events, self.cfg, self.stop_event)
        self.worker.start()

    def run(self):
        self.start_worker()
        self.root.mainloop()


# ----------------------------------------------------------------------------
# 单次测试
# ----------------------------------------------------------------------------

def run_once(do_translate):
    cfg = load_config()
    hwnd = find_osu_window()
    if not hwnd:
        print("未找到 osu!lazer 窗口")
        return 1
    t0 = time.time()
    img = capture_window(hwnd)
    if img is None:
        print("截取窗口失败")
        return 1
    t_cap = time.time() - t0
    win_w, win_h = img.size
    box = region_box(win_w, win_h, get_region(cfg))
    crop = img.crop(box)
    ocr = OcrEngineWrapper(cfg.get("ocr_scale", 2.5))
    if ocr.engine is None:
        print("OCR 不可用:", ocr.error)
        return 1
    t1 = time.time()
    words = ocr.recognize(crop)
    t_ocr = time.time() - t1
    rows = rows_from_words(words, float(cfg.get("ocr_scale", 2.5)), box[0], box[1])
    msgs = parse_messages(rows, win_w, *get_columns(cfg))
    print("capture %.2fs ocr %.2fs region=%s msgs=%d" % (t_cap, t_ocr, box, len(msgs)))
    zh_list = [None] * len(msgs)
    if do_translate and msgs:
        t2 = time.time()
        zh_list = translate_texts(
            [m["text"] for m in msgs], cfg["endpoint"], cfg["model"],
            log=print, api_key=cfg.get("api_key", ""),
            provider=cfg.get("provider", "microsoft"),
            target=cfg.get("target_language", "zh-Hans"),
        )
        print("translate %.2fs" % (time.time() - t2))
    for m, zh in zip(msgs, zh_list):
        print("%s\t%s\t%s" % (m["time"] or "--:--", m["user"], m["text"]))
        if do_translate:
            print("\t=> %s" % (zh if zh is not None else "(翻译失败)"))
    return 0


def main():
    global _DEBUG
    args = set(sys.argv[1:])
    _DEBUG = "--debug" in args or "--once" in args
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass
    if "--once" in args:
        sys.exit(run_once("--translate" in args))
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:
        user32.MessageBoxW(0, "osu! 聊天翻译器已经在运行了。", "osu! 聊天翻译", 0x40)
        return
    log("启动翻译器")
    app = TranslatorApp()
    app.run()
    log("翻译器退出")


if __name__ == "__main__":
    main()
