import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Optional

LMSTUDIO_BASE_URL = os.environ.get("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1")
PREVIEW_FRAME_PATH = Path(tempfile.gettempdir()) / "jarvis_cam_latest.jpg"
PREVIEW_STOP_FLAG = Path(tempfile.gettempdir()) / "jarvis_cam_stop.flag"

_CAM_NOUN = r"(?:веб[\s-]*)?(?:камер\w*|вебк\w*)"
_OPEN_VERB = r"(?:откр\w*|включ\w*|запуст\w*|покаж\w*|активир\w*|вывед\w*)"
_CLOSE_VERB = r"(?:закр\w*|выключ\w*|отключ\w*|убер\w*|останов\w*|сверн\w*)"

CAMERA_CLOSE_RE = re.compile(
    rf"(?:\b{_CLOSE_VERB}\b.*\b{_CAM_NOUN}\b|\b{_CAM_NOUN}\b.*\b{_CLOSE_VERB}\b)",
    re.I,
)
CAMERA_OPEN_RE = re.compile(
    rf"(?:"
    rf"\b{_OPEN_VERB}\b.*\b{_CAM_NOUN}\b|"
    rf"\b{_CAM_NOUN}\b.*\b{_OPEN_VERB}\b|"
    rf"\bпокаж\w*\s+меня\b|"
    rf"\bхочу\s+(?:себя\s+видеть|увидеть\s+себя)\b"
    rf")",
    re.I,
)
CAMERA_ANALYZE_RE = re.compile(
    r"(?:"
    r"(?:посмотр\w*|глян\w*|взглян\w*)\s+(?:в\s+камер\w*|на\s+меня|сюда)|"
    r"что\s+я\s+(?:сейчас\s+)?(?:делаю|показываю|держу)|"
    r"какой\s+жест\b|"
    r"что\s+(?:у\s+меня\s+в\s+руках|перед\s+камер\w*|видно\s+(?:в|на)\s+камер\w*)|"
    r"опиши\s+(?:мои\s+действия|что\s+(?:в|на)\s+камер\w*)|"
    r"ты\s+меня\s+видишь"
    r")",
    re.I,
)

_PREVIEW_WORKER_SCRIPT = r"""
import ctypes
import os
import sys
import time
from pathlib import Path
import cv2

frame_out = Path(sys.argv[1])
stop_flag = Path(sys.argv[2])
win_name = "Jarvis Vision - Camera"

def _open_working_camera():
    backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
    for idx in (0, 1, 2):
        for be in backends:
            cap = cv2.VideoCapture(idx, be)
            if cap.isOpened():
                ok, test_frame = cap.read()
                if ok and test_frame is not None and test_frame.size > 0:
                    return cap
                cap.release()
    return None

cap = _open_working_camera()
if cap is None:
    sys.exit(2)

cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
cv2.resizeWindow(win_name, 720, 420)
try:
    cv2.setWindowProperty(win_name, cv2.WND_PROP_TOPMOST, 1)
except Exception:
    pass

if os.name == "nt":
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, win_name)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 5)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass

last_save = 0.0
try:
    while not stop_flag.exists():
        ok, frame = cap.read()
        if ok and frame is not None:
            mirror_frame = cv2.flip(frame, 1)
            cv2.imshow(win_name, mirror_frame)
            now = time.monotonic()
            if now - last_save >= 0.15:
                tmp = frame_out.with_suffix(".tmp.jpg")
                if cv2.imwrite(str(tmp), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85]):
                    os.replace(tmp, frame_out)
                last_save = now
        key = cv2.waitKey(20) & 0xFF
        if key in (27, ord("q"), ord("Q")):
            break
        if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
            break
finally:
    cap.release()
    cv2.destroyAllWindows()
    try:
        frame_out.unlink(missing_ok=True)
    except Exception:
        pass
"""


class CameraVisionManager:
    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> tuple[bool, str]:
        if self.is_running():
            return True, "Камера уже открыта, сэр."

        try:
            PREVIEW_STOP_FLAG.unlink(missing_ok=True)
            PREVIEW_FRAME_PATH.unlink(missing_ok=True)
        except Exception:
            pass

        self._proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _PREVIEW_WORKER_SCRIPT,
                str(PREVIEW_FRAME_PATH),
                str(PREVIEW_STOP_FLAG),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(25):
            time.sleep(0.1)
            if PREVIEW_FRAME_PATH.exists():
                return True, "Камера открыта, сэр. Теперь вы видите себя на экране."
            if not self.is_running():
                break
        if self.is_running():
            return True, "Камера открыта, сэр. Показывайте ваши действия."
        return (
            False,
            "Не удалось получить видеопоток с веб-камеры, сэр. Проверьте, не закрыта ли шторка.",
        )

    def stop(self) -> str:
        if not self.is_running():
            return "Камера уже выключена, сэр."
        try:
            PREVIEW_STOP_FLAG.write_text("1", encoding="utf-8")
        except Exception:
            pass
        try:
            self._proc.wait(timeout=2.0)
        except Exception:
            self._proc.kill()
        self._proc = None
        try:
            PREVIEW_STOP_FLAG.unlink(missing_ok=True)
            PREVIEW_FRAME_PATH.unlink(missing_ok=True)
        except Exception:
            pass
        return "Камера закрыта, сэр."

    def capture_action_burst(
        self, num_frames: int = 3, interval: float = 0.35
    ) -> tuple[list[str], str]:
        import cv2

        encoded: list[str] = []

        if self.is_running():
            for idx in range(num_frames):
                if PREVIEW_FRAME_PATH.exists():
                    try:
                        raw_bytes = PREVIEW_FRAME_PATH.read_bytes()
                        if raw_bytes:
                            encoded.append(base64.b64encode(raw_bytes).decode("ascii"))
                    except Exception:
                        pass
                if idx < num_frames - 1:
                    time.sleep(interval)
            if encoded:
                return encoded, ""

        cap = None
        backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
        for idx in (0, 1, 2):
            for be in backends:
                c = cv2.VideoCapture(idx, be)
                if c.isOpened():
                    ok, f = c.read()
                    if ok and f is not None and f.size > 0:
                        cap = c
                        break
                    c.release()
            if cap is not None:
                break

        if cap is None:
            return [], "Веб-камера не обнаружена или занята другим приложением, сэр."

        try:
            for _ in range(4):
                cap.read()
                time.sleep(0.05)

            for idx in range(num_frames):
                ok, frame = cap.read()
                if ok and frame is not None:
                    h, w = frame.shape[:2]
                    max_side = max(h, w)
                    if max_side > 768:
                        scale = 768.0 / float(max_side)
                        frame = cv2.resize(
                            frame,
                            (int(w * scale), int(h * scale)),
                            interpolation=cv2.INTER_AREA,
                        )
                    ok_enc, buf = cv2.imencode(
                        ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85]
                    )
                    if ok_enc:
                        encoded.append(base64.b64encode(buf.tobytes()).decode("ascii"))
                if idx < num_frames - 1:
                    time.sleep(interval)
        finally:
            cap.release()

        if not encoded:
            return [], "Не удалось получить кадры с веб-камеры, сэр."
        return encoded, ""


CAMERA = CameraVisionManager()


def _resolve_vision_model() -> str:
    try:
        req = urllib.request.Request(f"{LMSTUDIO_BASE_URL}/models", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = [m.get("id", "") for m in payload.get("data", []) if m.get("id")]
        for m_id in models:
            low = m_id.lower()
            if "gemma-4" in low or "gemma" in low or "vl" in low or "vision" in low:
                return m_id
        if models:
            return models[0]
    except Exception:
        pass
    return "google/gemma-4-12b"


def _ask_vlm_about_frames(user_query: str, frames_b64: list[str]) -> str:
    model_id = _resolve_vision_model()
    prompt = (
        f"Запрос пользователя: «{user_query}».\n"
        f"Тебе переданы {len(frames_b64)} последовательных кадра с веб-камеры (интервал 0.35 сек). "
        "Ответь на русском языке кратко и по делу (1–2 предложения, без Markdown, звёздочек и списков), "
        "какое действие выполняет человек или что он показывает в камеру."
    )
    content: list[dict] = [{"type": "text", "text": prompt}]
    for b64 in frames_b64:
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
        )

    body = json.dumps(
        {
            "model": model_id,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.2,
            "max_tokens": 180,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{LMSTUDIO_BASE_URL}/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    raw_answer = data["choices"][0]["message"]["content"].strip()
    cleaned = re.sub(r"[*#`]+", "", raw_answer)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return (
        cleaned
        or "Я вижу вас в кадре, сэр, но действие не удалось однозначно распознать."
    )


def try_direct_camera_answer(cmd: str, hud=None) -> Optional[str]:
    clean = str(cmd or "").strip()
    if not clean:
        return None

    if CAMERA_CLOSE_RE.search(clean):
        return CAMERA.stop()

    if CAMERA_OPEN_RE.search(clean):
        _, msg = CAMERA.start()
        return msg

    if CAMERA_ANALYZE_RE.search(clean):
        if hud is not None:
            try:
                hud.emit(
                    "thinking", subtitle="Смотрю в камеру и анализирую действие..."
                )
            except Exception:
                pass
        frames, err = CAMERA.capture_action_burst(num_frames=3, interval=0.35)
        if err:
            return err
        try:
            return _ask_vlm_about_frames(clean, frames)
        except Exception as exc:
            return f"Не удалось проанализировать изображение с камеры через LM Studio: {exc}"

    return None
