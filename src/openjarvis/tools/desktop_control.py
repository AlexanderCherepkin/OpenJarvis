from __future__ import annotations

import ctypes
import os
import subprocess
from ctypes import wintypes
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

APP_ALIASES = {
    "word": "winword.exe",
    "ворд": "winword.exe",
    "excel": "excel.exe",
    "эксель": "excel.exe",
    "блокнот": "notepad.exe",
    "notepad": "notepad.exe",
    "проводник": "explorer.exe",
    "explorer": "explorer.exe",
    "терминал": "wt.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "браузер": "https://www.google.com",
    "chrome": "chrome.exe",
    "хром": "chrome.exe",
    "vscode": "code",
    "код": "code",
}


def _focus_window_by_title(query: str) -> str | None:
    if os.name != "nt":
        return None
    user32 = ctypes.windll.user32
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    matched: list[tuple[int, str]] = []
    q = query.lower().strip()

    def _cb(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if q in title.lower():
            matched.append((hwnd, title))
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    if not matched:
        return None
    hwnd, title = matched[0]
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return title


def _copy_to_clipboard(text: str) -> None:
    subprocess.run(
        ["clip.exe"],
        input=text.encode("utf-16le"),
        creationflags=0x08000000 if os.name == "nt" else 0,
        check=True,
    )


@ToolRegistry.register("desktop_control")
class DesktopControlTool(BaseTool):
    tool_id = "desktop_control"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_control",
            description=(
                "Control Windows desktop: open applications, files, folders or URLs (action='open'), "
                "bring an open window to front across any monitor (action='focus'), "
                "copy prepared text to clipboard (action='clipboard'), or list open windows (action='list')."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["open", "focus", "clipboard", "list"],
                        "description": "Desktop action to perform.",
                    },
                    "target": {
                        "type": "string",
                        "description": "App name, file path, URL, window title substring, or text for clipboard.",
                    },
                },
                "required": ["action"],
            },
            category="desktop",
            timeout_seconds=20.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "list").lower().strip()
        target = str(params.get("target") or "").strip()
        try:
            if action == "list":
                import mss

                from openjarvis.tools.screen_vision import get_windows_by_monitor

                with mss.mss() as sct:
                    mons = (
                        sct.monitors[1:] if len(sct.monitors) > 1 else [sct.monitors[0]]
                    )
                    wmap = get_windows_by_monitor(mons)
                lines = [
                    f"Монитор {k}: {', '.join(v) if v else 'рабочий стол'}"
                    for k, v in sorted(wmap.items())
                ]
                return ToolResult(
                    tool_name="desktop_control", content="\n".join(lines), success=True
                )

            if action == "focus":
                title = _focus_window_by_title(target)
                if title:
                    return ToolResult(
                        tool_name="desktop_control",
                        content=f"Переключил фокус на окно: {title}",
                        success=True,
                    )
                return ToolResult(
                    tool_name="desktop_control",
                    content=f"Окно с названием «{target}» не найдено.",
                    success=False,
                )

            if action == "clipboard":
                _copy_to_clipboard(target)
                return ToolResult(
                    tool_name="desktop_control",
                    content="Текст скопирован в буфер обмена.",
                    success=True,
                )

            if action == "open":
                resolved = APP_ALIASES.get(target.lower(), target)
                if os.path.exists(resolved) or resolved.startswith(
                    ("http://", "https://")
                ):
                    os.startfile(resolved)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(
                        ["cmd.exe", "/c", "start", "", resolved],
                        creationflags=0x08000000 if os.name == "nt" else 0,
                    )
                return ToolResult(
                    tool_name="desktop_control",
                    content=f"Открываю: {target}",
                    success=True,
                )

            return ToolResult(
                tool_name="desktop_control",
                content=f"Неизвестное действие: {action}",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="desktop_control",
                content=f"Ошибка управления рабочим столом: {exc}",
                success=False,
            )


__all__ = ["DesktopControlTool"]
