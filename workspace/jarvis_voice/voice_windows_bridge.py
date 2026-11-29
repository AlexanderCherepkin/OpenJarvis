import datetime
import re
import sys
from pathlib import Path
from typing import Optional

_SRC_DIR = Path("C:/OpenJarvis/src")
if _SRC_DIR.exists() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from openjarvis.tools.windows_control import (  # noqa: E402
    close_app,
    focus_window,
    open_app,
    open_url,
    run_project,
)

_LOG_PATH = Path(__file__).resolve().parent / "voice_bridge.log"

_LEAD_NOISE_RE = re.compile(
    r"^(?:(?:квантум|джарвис|jarvis|quantum|пожалуйста|можешь|сможешь|давай|ну|а|слышишь|послушай|будь\s+добр)[\s,!.-]+)+",
    re.I,
)
_FILLER_RE = re.compile(
    r"\b(?:пожалуйста|мне|сейчас|быстро|сразу|программу|приложение|сайт|страницу|вкладку|окно|в\s+браузере)\b",
    re.I,
)
_DOMAIN_RE = re.compile(
    r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/.*)?$",
    re.I,
)

_PROJECT_RE = re.compile(
    r"^(?:запусти|запустить|подними|поднять|стартани)\s+проект\s+(.+)$",
    re.I,
)
_FOCUS_RE = re.compile(
    r"^(?:переключи(?:сь)?\s+(?:фокус\s+)?на|покажи\s+окно|активируй\s+окно|разверни(?:\s+окно)?)\s+(.+)$",
    re.I,
)
_CLOSE_RE = re.compile(
    r"^(?:закрой(?:-ка)?|закрыть|выключи(?:-ка)?|выключить|заверши|завершить|убей|выруби)\s+(.+)$",
    re.I,
)
_OPEN_RE = re.compile(
    r"^(?:открой(?:-ка)?|открыть|откроешь|открывай|запусти(?:-ка)?|запустить|запускай|включи(?:-ка)?|включить|включай|перейди\s+на|зайди\s+на)\s+(.+)$",
    re.I,
)


def _log(msg: str) -> None:
    try:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        with _LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def _normalize_utterance(cmd: str) -> str:
    text = str(cmd or "").strip()
    text = _LEAD_NOISE_RE.sub("", text).strip(" .,!?\"'«»")
    return text


def _clean_target(raw: str) -> str:
    cleaned = _FILLER_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,!?\"'«»")
    return cleaned


def try_direct_windows_control(cmd: str, hud=None) -> Optional[str]:
    text = _normalize_utterance(cmd)
    if not text:
        return None

    m_proj = _PROJECT_RE.match(text)
    if m_proj:
        target = _clean_target(m_proj.group(1))
        if target.lower() in ("openjarvis", "джарвис", "опенджарвис"):
            target = "C:/OpenJarvis"
        _, msg = run_project(target)
        _log(f"CMD='{cmd}' -> run_project('{target}') -> '{msg}'")
        return msg

    m_focus = _FOCUS_RE.match(text)
    if m_focus:
        target = _clean_target(m_focus.group(1))
        if target:
            _, msg = focus_window(target)
            _log(f"CMD='{cmd}' -> focus_window('{target}') -> '{msg}'")
            return msg

    m_close = _CLOSE_RE.match(text)
    if m_close:
        raw_target = m_close.group(1).strip()
        if re.search(r"\b(?:веб[\s-]*)?(?:камер\w*|вебк\w*)\b", raw_target, re.I):
            return None
        target = _clean_target(raw_target)
        if target:
            _, msg = close_app(target, force=True)
            _log(f"CMD='{cmd}' -> close_app('{target}') -> '{msg}'")
            return msg

    m_open = _OPEN_RE.match(text)
    if m_open:
        raw_target = m_open.group(1).strip()
        if re.search(r"\b(?:веб[\s-]*)?(?:камер\w*|вебк\w*)\b", raw_target, re.I):
            return None
        target = _clean_target(raw_target)
        if not target:
            return None
        if _DOMAIN_RE.match(target):
            _, msg = open_url(target)
        else:
            _, msg = open_app(target)
        _log(f"CMD='{cmd}' -> open('{target}') -> '{msg}'")
        return msg

    return None
