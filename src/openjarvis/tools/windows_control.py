"""Windows OS control tool — structured desktop actions without raw PowerShell."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

APP_ALIASES: dict[str, str] = {
    # Системные приложения и утилиты
    "блокнот": "notepad.exe",
    "блокнота": "notepad.exe",
    "notepad": "notepad.exe",
    "калькулятор": "calc.exe",
    "калькулятора": "calc.exe",
    "кальк": "calc.exe",
    "calc": "calc.exe",
    "проводник": "explorer.exe",
    "проводника": "explorer.exe",
    "эксплорер": "explorer.exe",
    "explorer": "explorer.exe",
    "терминал": "wt.exe",
    "терминала": "wt.exe",
    "windows terminal": "wt.exe",
    "виндовс терминал": "wt.exe",
    "terminal": "wt.exe",
    "cmd": "cmd.exe",
    "цмд": "cmd.exe",
    "кмд": "cmd.exe",
    "командная строка": "cmd.exe",
    "командную строку": "cmd.exe",
    "powershell": "powershell.exe",
    "power shell": "powershell.exe",
    "пауэршелл": "powershell.exe",
    "пауэр шелл": "powershell.exe",
    "павершелл": "powershell.exe",
    "павер шелл": "powershell.exe",
    "повершелл": "powershell.exe",
    "диспетчер задач": "taskmgr.exe",
    "диспетчера задач": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "настройки": "ms-settings:",
    "параметры": "ms-settings:",
    "настройки windows": "ms-settings:",
    "настройки виндовс": "ms-settings:",
    "settings": "ms-settings:",
    "камера": "microsoft.windows.camera:",
    "камеру": "microsoft.windows.camera:",
    "вебкамера": "microsoft.windows.camera:",
    "вебкамеру": "microsoft.windows.camera:",
    "веб-камера": "microsoft.windows.camera:",
    "веб-камеру": "microsoft.windows.camera:",
    "camera": "microsoft.windows.camera:",
    # Браузеры (включая частые опечатки распознавания речи)
    "браузер": "https://www.google.com",
    "браутер": "https://www.google.com",
    "браузера": "https://www.google.com",
    "chrome": "chrome.exe",
    "хром": "chrome.exe",
    "гугл хром": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "эдж": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "яндекс браузер": "__YANDEX_BROWSER__",
    "яндекс-браузер": "__YANDEX_BROWSER__",
    "яндекс.браузер": "__YANDEX_BROWSER__",
    "яндекс браузера": "__YANDEX_BROWSER__",
    "яндекс браутер": "__YANDEX_BROWSER__",
    "yandex browser": "__YANDEX_BROWSER__",
    "yandex": "__YANDEX_BROWSER__",
    # Популярные веб-сервисы и сайты
    "youtube": "https://www.youtube.com",
    "you tube": "https://www.youtube.com",
    "ютуб": "https://www.youtube.com",
    "ю-туб": "https://www.youtube.com",
    "ю туб": "https://www.youtube.com",
    "ютьюб": "https://www.youtube.com",
    "ютубчик": "https://www.youtube.com",
    "github": "https://github.com",
    "git hub": "https://github.com",
    "гитхаб": "https://github.com",
    "гит-хаб": "https://github.com",
    "гит хаб": "https://github.com",
    "google": "https://www.google.com",
    "гугл": "https://www.google.com",
    "яндекс": "https://ya.ru",
    "почта": "https://mail.google.com",
    "почту": "https://mail.google.com",
    "gmail": "https://mail.google.com",
    "джимейл": "https://mail.google.com",
    "гмейл": "https://mail.google.com",
    "гугл диск": "https://drive.google.com",
    "гугл драйв": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "вк": "https://vk.com",
    "вконтакте": "https://vk.com",
    "в контакте": "https://vk.com",
    "vk": "https://vk.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "чат гпт": "https://chatgpt.com",
    "чат-гпт": "https://chatgpt.com",
    "чат джипити": "https://chatgpt.com",
    "чат gpt": "https://chatgpt.com",
    # Инструменты разработки и мессенджеры
    "vscode": "__VSCODE__",
    "vs code": "__VSCODE__",
    "вс код": "__VSCODE__",
    "в с код": "__VSCODE__",
    "код": "__VSCODE__",
    "вижуал студио код": "__VSCODE__",
    "визуал студио код": "__VSCODE__",
    "visual studio code": "__VSCODE__",
    "telegram": "__TELEGRAM__",
    "телеграм": "__TELEGRAM__",
    "телеграмм": "__TELEGRAM__",
    "телегу": "__TELEGRAM__",
    "телега": "__TELEGRAM__",
    "тг": "__TELEGRAM__",
    "word": "winword.exe",
    "ворд": "winword.exe",
    "excel": "excel.exe",
    "эксель": "excel.exe",
    "эксел": "excel.exe",
}

CLOSE_PROCESS_MAP: dict[str, list[str]] = {
    "notepad.exe": ["Notepad.exe", "notepad.exe"],
    "calc.exe": ["CalculatorApp.exe", "calc.exe"],
    "wt.exe": ["WindowsTerminal.exe", "wt.exe"],
    "cmd.exe": ["cmd.exe"],
    "powershell.exe": ["powershell.exe", "pwsh.exe"],
    "taskmgr.exe": ["Taskmgr.exe"],
    "ms-settings:": ["SystemSettings.exe"],
    "microsoft.windows.camera:": ["WindowsCamera.exe"],
    "chrome.exe": ["chrome.exe"],
    "msedge.exe": ["msedge.exe"],
    "__YANDEX_BROWSER__": ["browser.exe"],
    "__VSCODE__": ["Code.exe"],
    "__TELEGRAM__": ["Telegram.exe"],
    "winword.exe": ["WINWORD.EXE"],
    "excel.exe": ["EXCEL.EXE"],
}

PROTECTED_PROCESSES: frozenset[str] = frozenset(
    {
        "explorer.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "lsass.exe",
        "services.exe",
        "smss.exe",
        "svchost.exe",
        "dwm.exe",
        "system",
    }
)


def _first_existing(paths: list[Path]) -> str | None:
    for path in paths:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


def _find_special_app(token: str) -> str | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    roaming_app = Path(os.environ.get("APPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))

    if token == "__YANDEX_BROWSER__":
        return _first_existing(
            [
                local_app / "Yandex/YandexBrowser/Application/browser.exe",
                prog_files_x86 / "Yandex/YandexBrowser/Application/browser.exe",
                prog_files / "Yandex/YandexBrowser/Application/browser.exe",
            ]
        ) or shutil.which("browser.exe")

    if token == "__TELEGRAM__":
        return _first_existing(
            [
                roaming_app / "Telegram Desktop/Telegram.exe",
                local_app / "Programs/Telegram Desktop/Telegram.exe",
                local_app / "Telegram Desktop/Telegram.exe",
                prog_files / "Telegram Desktop/Telegram.exe",
            ]
        ) or shutil.which("Telegram.exe")

    if token == "__VSCODE__":
        return (
            _first_existing(
                [
                    local_app / "Programs/Microsoft VS Code/Code.exe",
                    prog_files / "Microsoft VS Code/Code.exe",
                    prog_files_x86 / "Microsoft VS Code/Code.exe",
                ]
            )
            or shutil.which("Code.exe")
            or shutil.which("code")
        )

    return None


def _find_app_path_in_registry(exe_name: str) -> str | None:
    if winreg is None or os.name != "nt":
        return None
    subkey = f"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{exe_name}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, None)
                if val:
                    cleaned = str(val).strip().strip('"')
                    if Path(cleaned).is_file():
                        return cleaned
        except OSError:
            continue
    return None


def _find_start_menu_shortcut(query: str) -> str | None:
    q = query.strip().lower()
    if len(q) < 2:
        return None
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
        / "Microsoft/Windows/Start Menu/Programs",
    ]
    partial_match: str | None = None
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                stem = lnk.stem.lower()
                if stem == q:
                    return str(lnk)
                if partial_match is None and q in stem:
                    partial_match = str(lnk)
        except OSError:
            continue
    return partial_match


def _normalize_target(raw: str) -> str:
    cleaned = raw.strip().strip("\"'«».,!?")
    low = cleaned.lower()
    resolved = APP_ALIASES.get(low, cleaned)
    if resolved.startswith("__") and resolved.endswith("__"):
        found = _find_special_app(resolved)
        if found:
            return found
        if resolved == "__YANDEX_BROWSER__":
            return "https://ya.ru"
        if resolved == "__TELEGRAM__":
            return "https://web.telegram.org"
    return resolved


def _shell_open_no_ui(target: str, params: str | None = None) -> tuple[bool, str]:
    """Launch file/URI/app via ShellExecuteW without modal Windows error dialogs."""
    if os.name != "nt":
        return False, f"Объект не найден: {target}"
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, params, None, 1)
    if rc > 32:
        return True, f"Запущено: {target}"
    return False, f"Не удалось открыть «{target}» (код Windows {rc})."


def _close_explorer_windows() -> tuple[bool, str]:
    """Close open File Explorer folder windows without terminating desktop shell."""
    if os.name != "nt":
        return False, "Поддерживается только в Windows."
    ps_cmd = (
        "$shell = New-Object -ComObject Shell.Application; "
        "$wins = @($shell.Windows()); "
        "foreach ($w in $wins) { try { $w.Quit() } catch {} }; "
        "Write-Output $wins.Count"
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        creationflags=0x08000000,
    )
    count = (res.stdout or "").strip() or "0"
    return True, f"Закрыты окна проводника ({count})."


def open_app(target: str, args: list[str] | None = None) -> tuple[bool, str]:
    """Launch an application, URI scheme, URL, shortcut, or file path safely on Windows."""
    if not target or not target.strip():
        return False, "Не указано имя приложения или путь."

    raw_clean = target.strip().strip("\"'«».,!?")
    resolved = _normalize_target(raw_clean)
    extra_args = [str(a) for a in (args or []) if str(a).strip()]
    arg_str = subprocess.list2cmdline(extra_args) if extra_args else None

    try:
        if resolved.startswith(("http://", "https://")):
            if os.name == "nt":
                ok, _ = _shell_open_no_ui(resolved)
                if ok:
                    return True, f"Открываю в браузере: {resolved}"
            webbrowser.open(resolved, new=2)
            return True, f"Открываю в браузере: {resolved}"

        if resolved.endswith(":") and not Path(resolved).drive:
            return _shell_open_no_ui(resolved)

        candidate_path = Path(resolved)
        if candidate_path.exists():
            ok, _ = _shell_open_no_ui(str(candidate_path), arg_str)
            if ok:
                return True, f"Запущено: {candidate_path.name}"

        if resolved.lower().endswith(".exe"):
            reg_path = _find_app_path_in_registry(Path(resolved).name)
            if reg_path:
                ok, _ = _shell_open_no_ui(reg_path, arg_str)
                if ok:
                    return True, f"Запущено: {Path(reg_path).name}"

        which_bin = shutil.which(resolved)
        if which_bin:
            ok, _ = _shell_open_no_ui(which_bin, arg_str)
            if ok:
                return True, f"Запущено приложение: {Path(which_bin).name}"

        if os.name == "nt":
            ok, _ = _shell_open_no_ui(resolved, arg_str)
            if ok:
                return True, f"Запущено приложение: {resolved}"

            shortcut = _find_start_menu_shortcut(
                raw_clean
            ) or _find_start_menu_shortcut(Path(resolved).stem)
            if shortcut:
                ok, _ = _shell_open_no_ui(shortcut, arg_str)
                if ok:
                    return True, f"Запущено: {Path(shortcut).stem}"

        if resolved.lower() == "wt.exe":
            return _shell_open_no_ui("cmd.exe")

        return False, f"Не удалось найти приложение или сайт «{raw_clean}», сэр."
    except Exception as exc:
        return False, f"Ошибка запуска «{raw_clean}»: {exc}"


def close_app(target: str, force: bool = False) -> tuple[bool, str]:
    """Close a running Windows process by alias or executable name."""
    if not target or not target.strip():
        return False, "Не указано имя приложения для закрытия."

    raw_clean = target.strip().strip("\"'«».,!?")
    low = raw_clean.lower()
    canonical = APP_ALIASES.get(low, raw_clean)

    if canonical == "explorer.exe":
        return _close_explorer_windows()

    if canonical.startswith(("http://", "https://")):
        return (
            False,
            f"«{raw_clean}» открыт как вкладка в браузере; скажите «закрой браузер», если нужно закрыть всё окно.",
        )

    if os.name != "nt":
        return False, "close_app поддерживается только в Windows."

    candidates = CLOSE_PROCESS_MAP.get(canonical)
    if not candidates:
        resolved = _normalize_target(raw_clean)
        proc_name = Path(resolved).name
        if not proc_name.lower().endswith(".exe"):
            proc_name = f"{proc_name}.exe"
        candidates = [proc_name]

    closed_any: list[str] = []
    for proc_name in candidates:
        if proc_name.lower() in PROTECTED_PROCESSES:
            return False, f"Заблокировано закрытие системного процесса: {proc_name}"
        cmd = ["taskkill", "/IM", proc_name]
        if force:
            cmd.append("/F")
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="cp866",
            errors="replace",
            creationflags=0x08000000,
        )
        if res.returncode == 0:
            closed_any.append(proc_name)

    if closed_any:
        return True, f"Закрыто: {', '.join(closed_any)}."
    return False, f"Приложение «{raw_clean}» сейчас не запущено."


def focus_window(target: str) -> tuple[bool, str]:
    """Find a visible window by partial title, restore it, and bring it to foreground."""
    if not target or not target.strip():
        return False, "Не указан заголовок окна для поиска."

    if os.name != "nt":
        return False, "focus_window поддерживается только в Windows."

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    matches: list[tuple[int, str]] = []
    query = target.strip().lower()

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if query in title.lower():
            matches.append((hwnd, title))
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    if not matches:
        return False, f"Окно «{target}» не найдено среди открытых."

    hwnd, title = matches[0]
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE

    fg_hwnd = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    if fg_tid and fg_tid != cur_tid:
        user32.AttachThreadInput(fg_tid, cur_tid, True)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(fg_tid, cur_tid, False)
    else:
        user32.SetForegroundWindow(hwnd)

    return True, f"Переключил фокус на окно: {title}"


def open_url(url: str) -> tuple[bool, str]:
    """Validate and open an HTTP/HTTPS URL in the default browser."""
    raw = (url or "").strip()
    if not raw:
        return False, "Не передан адрес URL."

    resolved = _normalize_target(raw)
    if not resolved.startswith(("http://", "https://")):
        if "://" not in resolved:
            resolved = f"https://{resolved}"

    parsed = urlparse(resolved)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, f"Недопустимый URL: {url}"

    if os.name == "nt":
        ok, _ = _shell_open_no_ui(resolved)
        if ok:
            return True, f"Открываю в браузере: {resolved}"
    webbrowser.open(resolved, new=2)
    return True, f"Открываю в браузере: {resolved}"


def run_project(project_path: str, command: str | None = None) -> tuple[bool, str]:
    """Start a local project or dev server in a detached console window."""
    if not project_path or not project_path.strip():
        return False, "Не указан путь к проекту (project_path)."

    proj = Path(project_path.strip()).expanduser()
    if not proj.exists() or not proj.is_dir():
        return False, f"Директория проекта не найдена: {proj}"

    cmd_str = (command or "").strip()
    if not cmd_str:
        if (proj / "pyproject.toml").exists():
            cmd_str = "uv run python main.py"
        elif (proj / "app" / "main.py").exists():
            cmd_str = "uvicorn app.main:app --reload"
        elif (proj / "main.py").exists():
            cmd_str = "python main.py"
        elif (proj / "package.json").exists():
            cmd_str = "npm run dev"
        else:
            return (
                False,
                f"Не удалось автоопределить команду запуска в {proj}; передайте параметр command.",
            )

    creation_flags = 0x00000010 if os.name == "nt" else 0  # CREATE_NEW_CONSOLE
    try:
        if os.name == "nt":
            proc = subprocess.Popen(
                ["cmd.exe", "/k", cmd_str],
                cwd=str(proj),
                creationflags=creation_flags,
            )
        else:
            proc = subprocess.Popen(cmd_str, cwd=str(proj), shell=True)
        return True, f"Проект запущен в отдельном окне (PID={proc.pid})."
    except Exception as exc:
        return False, f"Ошибка запуска проекта «{proj}»: {exc}"


@ToolRegistry.register("windows_control")
class WindowsControlTool(BaseTool):
    """Typed Windows desktop automation tool for local LLMs."""

    tool_id = "windows_control"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="windows_control",
            description=(
                "Manage Windows applications, windows, URLs, and local projects without raw PowerShell. "
                "Actions: open_app, close_app, focus_window, open_url, run_project."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "open_app",
                            "close_app",
                            "focus_window",
                            "open_url",
                            "run_project",
                        ],
                        "description": "Operation to perform on Windows.",
                    },
                    "target": {
                        "type": "string",
                        "description": "App alias/executable/path or partial window title.",
                    },
                    "url": {
                        "type": "string",
                        "description": "HTTP/HTTPS URL for open_url.",
                    },
                    "project_path": {
                        "type": "string",
                        "description": "Directory path of the project for run_project.",
                    },
                    "command": {
                        "type": "string",
                        "description": "Optional startup command for run_project.",
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional CLI arguments for open_app.",
                    },
                    "force": {
                        "type": "boolean",
                        "description": "Force-terminate process in close_app if true.",
                    },
                },
                "required": ["action"],
            },
            category="system",
            cost_estimate=0.0,
            latency_estimate=0.1,
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action", "")).strip()
        target = str(params.get("target", "") or "")
        url = str(params.get("url", "") or "")
        project_path = str(params.get("project_path", "") or "")
        command = str(params.get("command", "") or "")
        raw_args = params.get("args")
        args = [str(x) for x in raw_args] if isinstance(raw_args, list) else None
        force = bool(params.get("force", False))

        if action == "open_app":
            ok, msg = open_app(target=target, args=args)
        elif action == "close_app":
            ok, msg = close_app(target=target, force=force)
        elif action == "focus_window":
            ok, msg = focus_window(target=target)
        elif action == "open_url":
            ok, msg = open_url(url=url or target)
        elif action == "run_project":
            ok, msg = run_project(
                project_path=project_path or target, command=command or None
            )
        else:
            ok, msg = False, f"Неизвестное действие '{action}'."

        return ToolResult(
            tool_name="windows_control",
            content=msg,
            success=ok,
        )


__all__ = [
    "WindowsControlTool",
    "open_app",
    "close_app",
    "focus_window",
    "open_url",
    "run_project",
]
