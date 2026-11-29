from __future__ import annotations

import base64
import ctypes
import io
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

DEBUG_DIR = Path("C:/OpenJarvis/workspace")


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def get_windows_by_monitor(monitors: list[dict[str, int]]) -> dict[int, list[str]]:
    """Возвращает точный список видимых окон с привязкой к номеру монитора (1..N)."""
    result: dict[int, list[str]] = {i: [] for i in range(1, len(monitors) + 1)}
    if os.name != "nt":
        return result

    user32 = ctypes.windll.user32
    fg_hwnd = user32.GetForegroundWindow()
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _match_monitor(cx: int, cy: int) -> int:
        for idx, m in enumerate(monitors, start=1):
            if (
                m["left"] <= cx < m["left"] + m["width"]
                and m["top"] <= cy < m["top"] + m["height"]
            ):
                return idx
        return 1

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in {
            "Program Manager",
            "Windows Input Experience",
            "Jarvis HUD",
        }:
            return True
        rect = _RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if (rect.right - rect.left) < 80 or (rect.bottom - rect.top) < 50:
                return True
            cx = (rect.left + rect.right) // 2
            cy = (rect.top + rect.bottom) // 2
            mon_idx = _match_monitor(cx, cy)
            prefix = "[АКТИВНОЕ ОКНО] " if hwnd == fg_hwnd else ""
            result.setdefault(mon_idx, []).append(f"{prefix}{title}")
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return result


def _encode_monitor_jpeg(img: Any, mon_idx: int, max_width: int = 1600) -> bytes:
    from PIL import Image

    rgb = img.convert("RGB")
    if rgb.width > max_width:
        ratio = max_width / float(rgb.width)
        rgb = rgb.resize((max_width, int(rgb.height * ratio)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=90)
    data = out.getvalue()
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        (DEBUG_DIR / f"last_screen_mon{mon_idx}.jpg").write_bytes(data)
    except Exception:
        pass
    return data


def capture_monitors(
    target_monitor: int = 0,
) -> tuple[list[tuple[int, dict[str, int], bytes]], dict[int, list[str]]]:
    """Захватывает указанный монитор (1, 2, 3) или все мониторы (0)."""
    import mss
    from PIL import Image

    max_w = 1920 if target_monitor > 0 else 1440
    captured: list[tuple[int, dict[str, int], bytes]] = []
    with mss.mss() as sct:
        phys_monitors = sct.monitors[1:] if len(sct.monitors) > 1 else [sct.monitors[0]]
        win_map = get_windows_by_monitor(phys_monitors)
        for idx, mon in enumerate(phys_monitors, start=1):
            if target_monitor > 0 and idx != target_monitor:
                continue
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            captured.append((idx, mon, _encode_monitor_jpeg(img, idx, max_width=max_w)))
    return captured, win_map


@ToolRegistry.register("inspect_screen")
class ScreenVisionTool(BaseTool):
    tool_id = "inspect_screen"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="inspect_screen",
            description=(
                "Capture high-resolution screenshots of all connected monitors (Monitor 1, 2, 3) "
                "or a specific monitor, read exact Win32 window titles per monitor, and analyze "
                "their contents using the local vision model."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Question or task about what is on the screen(s).",
                    },
                    "monitor": {
                        "type": "integer",
                        "description": "Monitor number (1, 2, 3) or 0 to inspect all connected monitors at once.",
                        "default": 0,
                    },
                },
                "required": ["prompt"],
            },
            category="vision",
            timeout_seconds=120.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        prompt = (
            params.get("prompt")
            or "Опиши точно, что открыто на мониторах, и дай практический совет."
        )
        target_monitor = int(params.get("monitor") or 0)
        try:
            model = "google/gemma-4-12b"
            try:
                from openjarvis.core.config import load_config

                cfg = load_config()
                model = getattr(cfg.intelligence, "default_model", model) or model
            except Exception:
                pass

            base_url = os.getenv(
                "LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1"
            ).rstrip("/")
            captured, win_map = capture_monitors(target_monitor=target_monitor)
            if not captured:
                return ToolResult(
                    tool_name="inspect_screen",
                    content=f"Монитор {target_monitor} не найден. Доступно мониторов: {len(win_map)}.",
                    success=False,
                )

            win_summary_lines = []
            for m_idx, titles in sorted(win_map.items()):
                joined = (
                    "; ".join(titles)
                    if titles
                    else "только рабочий стол (нет открытых окон)"
                )
                win_summary_lines.append(f"Монитор {m_idx}: {joined}")
            win_summary = "\n".join(win_summary_lines)

            user_content: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": (
                        f"Запрос пользователя: {prompt}\n\n"
                        f"Точная системная карта окон Windows по мониторам:\n{win_summary}\n\n"
                        f"Ниже приложены снимки экранов в строгом порядке мониторов."
                    ),
                }
            ]
            for idx, mon, jpeg_bytes in captured:
                b64 = base64.b64encode(jpeg_bytes).decode("ascii")
                user_content.append(
                    {
                        "type": "text",
                        "text": f"--- Снимок: Монитор {idx} ({mon['width']}x{mon['height']}) ---",
                    }
                )
                user_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    }
                )

            payload = {
                "model": model,
                "temperature": 0.1,
                "max_tokens": 700,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Ты голосовой и десктопный ассистент Джарвис с прямым доступом к экранам пользователя. "
                            "Отвечай на русском языке чётко, по делу и без Markdown-разметки (без звёздочек и решёток). "
                            "Опирайся одновременно на приложенные снимки мониторов и на точную карту окон Windows. "
                            "Если на мониторе открыт документ, код, браузер или терминал — назови точный заголовок окна, "
                            "прочитай ключевой текст/содержимое и дай конкретный ответ по запросу. "
                            "Если на мониторе открыт только рабочий стол — так и укажи. Никогда не говори, что ты не видишь экран."
                        ),
                    },
                    {"role": "user", "content": user_content},
                ],
            }

            with httpx.Client(timeout=90.0) as client:
                resp = client.post(f"{base_url}/chat/completions", json=payload)
                resp.raise_for_status()
                answer = resp.json()["choices"][0]["message"]["content"].strip()

            return ToolResult(tool_name="inspect_screen", content=answer, success=True)
        except Exception as exc:
            return ToolResult(
                tool_name="inspect_screen",
                content=f"Ошибка анализа мониторов: {exc}",
                success=False,
            )


__all__ = ["ScreenVisionTool", "capture_monitors", "get_windows_by_monitor"]
