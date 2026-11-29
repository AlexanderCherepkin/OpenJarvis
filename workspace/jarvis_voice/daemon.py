import json
import os
import re
import string
import sys
import tempfile
import threading
import time
import wave
import winsound
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO, Optional

os.environ.setdefault("PYTHONUTF8", "1")

import subprocess as _subprocess

if os.name == "nt":
    _orig_popen = _subprocess.Popen

    class _NoWindowPopen(_orig_popen):
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x08000000
            super().__init__(*args, **kwargs)

    _subprocess.Popen = _NoWindowPopen


import espeakng_loader
import numpy as np
import sherpa_onnx
import sounddevice as sd
from faster_whisper import WhisperModel
from phonemizer import phonemize
from phonemizer.backend.espeak.wrapper import EspeakWrapper

import openjarvis.tools  # noqa: F401
from openjarvis.core.config import load_config
from openjarvis.system.builder import SystemBuilder

EspeakWrapper.set_library(espeakng_loader.get_library_path())
EspeakWrapper.set_data_path(espeakng_loader.get_data_path())

SAMPLE_RATE = 16000
BLOCK_SIZE = 1600  # 100 ms
HUD_HOST = "127.0.0.1"
HUD_PORT = 8765

# Кодовое слово «Квантум» в начале фразы (с учётом возможных фонетических вариантов STT)
WAKE_RE = re.compile(
    r"^\s*(?:эй[\s,]+|слушай[\s,]+)?(квантум|квантом|квантун|quantum)\b",
    re.I,
)
SILENCE_CMD_RE = re.compile(
    r"^(?:режим\s+тишины|тишина|не\s+слушай|замолчи|отключи\s+микрофон|выключи\s+микрофон|спать|в\s+сон)\b",
    re.I,
)
RESUME_CMD_RE = re.compile(
    r"^(?:вернись|работаем|проснись|включись|включи\s+микрофон|выход\s+из\s+тишины|на\s+связь|голос|активация|слушай)\b",
    re.I,
)

NOISE_PHRASES = {
    "thank you",
    "thanks for watching",
    "you",
    "go",
    "work",
    "bye",
    "продолжение следует",
}
_PUNCT_TABLE = str.maketrans("", "", string.punctuation + "«»—–…")

BASE_DIR = Path(__file__).resolve().parent
PERSONA_PATH = BASE_DIR / "voice_persona.md"
MODEL_DIR = BASE_DIR / "tts_model_ruslan"

SILENCE_MODE = threading.Event()
MIC_HW_OFF = threading.Event()


class HudBroadcaster:
    """Локальный SSE/HTTP-мост для трансляции состояний, субтитров и управления микрофоном."""

    def __init__(self, host: str = HUD_HOST, port: int = HUD_PORT) -> None:
        self.host = host
        self.port = port
        self._lock = threading.Lock()
        self._clients: set[BinaryIO] = set()
        self._latest: dict[str, object] = {
            "state": "idle",
            "subtitle": "",
            "audioLevel": 0.0,
        }
        self._server: Optional[ThreadingHTTPServer] = None

    def emit(
        self,
        state: str,
        subtitle: Optional[str] = None,
        audio_level: Optional[float] = None,
        label: str = "",
    ) -> None:
        with self._lock:
            payload: dict[str, object] = dict(self._latest)
            payload["state"] = state
            if label:
                payload["label"] = label
            else:
                payload.pop("label", None)
            if subtitle is not None:
                payload["subtitle"] = subtitle
            if audio_level is not None:
                payload["audioLevel"] = max(0.0, min(1.0, float(audio_level)))
            elif state != "speaking":
                payload["audioLevel"] = 0.0
            self._latest = payload
            raw_msg = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode(
                "utf-8"
            )
            dead: list[BinaryIO] = []
            for wfile in self._clients:
                try:
                    wfile.write(raw_msg)
                    wfile.flush()
                except Exception:
                    dead.append(wfile)
            for wfile in dead:
                self._clients.discard(wfile)

    def start(self) -> None:
        broadcaster = self

        class Handler(BaseHTTPRequestHandler):
            wfile: BinaryIO

            def log_message(self, format: str, *args: object) -> None:
                return

            def _send_cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def _send_json(self, code: int, data: dict[str, object]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self._send_cors_headers()
                self.end_headers()

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/mic/toggle":
                    self._handle_mic_toggle()
                    return
                self.send_response(404)
                self._send_cors_headers()
                self.end_headers()

            def _handle_mic_toggle(self) -> None:
                if MIC_HW_OFF.is_set() or SILENCE_MODE.is_set():
                    MIC_HW_OFF.clear()
                    SILENCE_MODE.clear()
                    broadcaster.emit("idle", subtitle="", label="Ожидание")
                    print("[Jarvis Voice] Микрофон включён вручную.")
                    self._send_json(200, {"muted": False, "hwOff": False})
                else:
                    SILENCE_MODE.set()
                    MIC_HW_OFF.set()
                    broadcaster.emit(
                        "muted",
                        subtitle="Микрофон аппаратно отключён. Нажмите на реактор для включения.",
                        label="Микрофон выключен",
                    )
                    print("[Jarvis Voice] Микрофон аппаратно отключён.")
                    self._send_json(200, {"muted": True, "hwOff": True})

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/mic/toggle":
                    self._handle_mic_toggle()
                    return

                if path == "/state":
                    with broadcaster._lock:
                        snapshot = dict(broadcaster._latest)
                    self._send_json(200, snapshot)
                    return

                if path == "/events":
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()

                    with broadcaster._lock:
                        init_payload = json.dumps(
                            broadcaster._latest, ensure_ascii=False
                        )
                        broadcaster._clients.add(self.wfile)

                    try:
                        self.wfile.write(f"data: {init_payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        while True:
                            time.sleep(15)
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except Exception:
                                break
                    finally:
                        with broadcaster._lock:
                            broadcaster._clients.discard(self.wfile)
                    return

                self.send_response(404)
                self._send_cors_headers()
                self.end_headers()

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), Handler)
            self._server.daemon_threads = True
            threading.Thread(
                target=self._server.serve_forever, name="hud-sse", daemon=True
            ).start()
            print(f"[Jarvis HUD] Мост запущен: http://{self.host}:{self.port}/events")
        except OSError as exc:
            print(
                f"[Jarvis HUD] Не удалось поднять мост на {self.host}:{self.port}: {exc}"
            )


HUD = HudBroadcaster()


def _to_phoneme_text(value: object) -> str:
    """Преобразует результат phonemize (str, list или tuple) в единую строку."""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        parts = [_to_phoneme_text(item) for item in value]
        return " ".join(part for part in parts if part)
    return str(value) if value is not None else ""


def normalize_phrase(text: str) -> str:
    cleaned = text.lower().translate(_PUNCT_TABLE)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_for_speech(raw: str) -> str:
    txt = re.sub(r"```[\s\S]*?```", " Код записан в файл. ", raw)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"[#*_~>|{}\[\]]+", " ", txt)
    txt = re.sub(r"https?://\S+", "ссылка", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def extract_reply_text(result: object) -> str:
    if isinstance(result, dict):
        return str(result.get("content") or result.get("response") or "").strip()
    for attr in ("content", "response"):
        val = getattr(result, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return str(result).strip()


class RuslanSpeaker:
    def __init__(self, model_dir: Path = MODEL_DIR) -> None:
        self.speaking = threading.Event()
        model_path = (model_dir / "ru_RU-ruslan-medium.onnx").resolve()
        tokens_path = (model_dir / "tokens.txt").resolve()
        if not model_path.is_file() or not tokens_path.is_file():
            raise FileNotFoundError(
                f"Не найдены файлы модели TTS в {model_dir}: "
                f"model={model_path.exists()}, tokens={tokens_path.exists()}"
            )

        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(model_path),
                    tokens=str(tokens_path),
                ),
                provider="cpu",
                num_threads=4,
            )
        )
        self.tts = sherpa_onnx.OfflineTts(cfg)

    def _play_with_hud_pulse(self, wav_path: Path, subtitle: str) -> None:
        done = threading.Event()

        def _pulse() -> None:
            t = 0.0
            while not done.is_set():
                level = 0.35 + 0.45 * abs(np.sin(t))
                HUD.emit("speaking", subtitle=subtitle, audio_level=float(level))
                time.sleep(0.08)
                t += 0.45
            HUD.emit("speaking", subtitle=subtitle, audio_level=0.0)

        pulse_thread = threading.Thread(target=_pulse, daemon=True)
        pulse_thread.start()
        try:
            winsound.PlaySound(str(wav_path.resolve()), winsound.SND_FILENAME)
        finally:
            done.set()
            pulse_thread.join(timeout=0.3)

    def speak(
        self,
        raw: str,
        subtitle_text: Optional[str] = None,
        end_state: str = "idle",
        end_label: str = "",
        end_subtitle: Optional[str] = None,
    ) -> None:
        spoken = clean_for_speech(raw)
        if not spoken:
            return
        display_sub = (subtitle_text if subtitle_text is not None else spoken).strip()
        self.speaking.set()
        HUD.emit("speaking", subtitle=display_sub, audio_level=0.45)
        try:
            ipa_raw = phonemize(
                spoken,
                language="ru",
                backend="espeak",
                strip=True,
                preserve_punctuation=True,
                with_stress=True,
            )
            ipa_text = _to_phoneme_text(ipa_raw)
            if not ipa_text:
                return

            gen_cfg = sherpa_onnx.GenerationConfig()
            gen_cfg.sid = 0
            gen_cfg.speed = 1.02
            gen_cfg.phoneme_codepoints = [[ord(ch) for ch in ipa_text]]

            audio = self.tts.generate("ok", config=gen_cfg)
            if not audio.samples or audio.sample_rate <= 0:
                return

            samples = np.clip(np.array(audio.samples, dtype=np.float32), -1.0, 1.0)
            lead_pad = np.zeros(int(audio.sample_rate * 0.30), dtype=np.float32)
            tail_pad = np.zeros(int(audio.sample_rate * 0.45), dtype=np.float32)
            samples = np.concatenate([lead_pad, samples, tail_pad])
            pcm16 = (samples * 32767).astype(np.int16)

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                wav_path = Path(tmp.name)
            try:
                with wave.open(str(wav_path), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(audio.sample_rate)
                    wf.writeframes(pcm16.tobytes())
                self._play_with_hud_pulse(wav_path, display_sub)
            finally:
                wav_path.unlink(missing_ok=True)
        finally:
            self.speaking.clear()
            HUD.emit(
                end_state,
                subtitle=end_subtitle,
                audio_level=0.0,
                label=end_label,
            )


def measure_noise_threshold(sample_rate: int, block_size: int) -> float:
    with sd.InputStream(
        samplerate=sample_rate, channels=1, dtype="float32", blocksize=block_size
    ) as stream:
        levels = [
            float(np.sqrt(np.mean(stream.read(block_size)[0] ** 2))) for _ in range(10)
        ]
    noise = float(np.mean(levels)) if levels else 0.0
    return max(noise * 4.0, 0.025)


def sanitize_utf8(value: str) -> str:
    if not value:
        return ""
    return value.encode("utf-8", errors="replace").decode("utf-8", errors="replace")


def clean_for_tts(text: str) -> str:
    cleaned = re.sub(r"[#*_`]+", "", text)
    cleaned = re.sub(r"^\s*[-*•]+\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*\d+\.\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def build_voice_turn(cmd: str, base_prompt: str) -> tuple[str, str]:
    now = datetime.now().astimezone()
    now_str = now.strftime("%d.%m.%Y, %H:%M (%Z)")
    sys_p = (
        f"{base_prompt.strip()}\n\n"
        "Ты — Джарвис, личный ИИ-ассистент пользователя на базе OpenJarvis (LM Studio, google/gemma-4-12b, голос Ruslan). "
        "Твоё голосовое кодовое слово активации — «Квантум». "
        "Команда «Квантум, режим тишины» отключает прослушивание, а «Квантум, вернись» возвращает тебя в работу. Если пользователь просит посмотреть на экран, проверить окно или дать совет по экрану — обязательно вызови инструмент inspect_screen. "
        f"Сейчас на компьютере пользователя: {now_str}. "
        "В конфигурации MCP-серверов пользователя настроены: time, git, filesystem, memory, sequential-thinking, fetch, context7, tavily, duckduckgo-search, geolocator, code-sandbox, github, vercel, opendesign (на 127.0.0.1:3100 запускается отдельно). "
        "Отвечай кратко, по делу и живо, в 1-3 предложениях, как для озвучки голосом. "
        "Не говори, что у тебя нет доступа к системным часам — называй актуальное время из контекста. "
        "Не читай лекций об архитектуре MCP — сразу перечисляй релевантные серверы/возможности из своего контура. "
        "Не используй Markdown, списки, заголовки и эмодзи."
    ).strip()
    wrapped_cmd = f"[Текущее время на ПК: {now_str}] Запрос пользователя: {cmd}"
    return wrapped_cmd, sys_p


WEEKDAYS_RU = {
    0: "понедельник",
    1: "вторник",
    2: "среда",
    3: "четверг",
    4: "пятница",
    5: "суббота",
    6: "воскресенье",
}

MONTHS_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def try_direct_clock_answer(cmd: str) -> str | None:
    q = cmd.lower().strip()
    now = datetime.now().astimezone()
    wd = WEEKDAYS_RU.get(now.weekday(), "")
    month = MONTHS_RU.get(now.month, "")
    asks_weekday = "день недели" in q or "какой день" in q
    asks_date = "какое число" in q or "какая дата" in q or "число" in q or "дата" in q
    asks_time = "который час" in q or "сколько времени" in q or "какое время" in q

    if asks_weekday and asks_date:
        return f"Сегодня {wd}, {now.day} {month} {now.year} года."
    if asks_weekday:
        return f"Сегодня {wd}, {now.day} {month}."
    if asks_date:
        return f"Сегодня {now.day} {month} {now.year} года."
    if asks_time:
        return f"Сейчас {now.strftime('%H:%M')}."
    return None


try:
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from camera_vision import try_direct_camera_answer
except Exception as _cam_imp_err:
    print(f"[Jarvis Vision] Модуль камеры отключён: {_cam_imp_err}")

    def try_direct_camera_answer(cmd: str, hud=None):
        return None


SCREEN_CMD_RE = re.compile(
    r"(?:посмотри|глянь|взгляни|проверь|оцени|опиши|подскажи|посоветуй|прочитай|разбери|что\s+(?:там|сейчас|у\s+меня|открыто|написано))"
    r".{0,35}(?:экран\w*|монитор\w*|рабоч\w+\s+стол\w*|окн\w+|интерфейс\w*|документ\w*|письм\w+|скриншот\w*)"
    r"|(?:на|со|с)\s+(?:перв\w+|втор\w+|треть\w+|всех|тр[её]х|\d+[- ]?[мй]?)?\s*(?:экран\w*|монитор\w*)",
    re.I,
)

OPEN_CMD_RE = re.compile(
    r"^(?:открой|запусти|переключи(?:сь)?\s+на|покажи\s+окно)\s+(.+)$", re.I
)


def _detect_monitor_number(cmd: str) -> int:
    low = cmd.lower()
    if re.search(r"\b(?:перв\w+|1[- ]?[йм]?)\s*монитор", low):
        return 1
    if re.search(r"\b(?:втор\w+|2[- ]?[йм]?)\s*монитор", low):
        return 2
    if re.search(r"\b(?:треть\w+|3[- ]?[йм]?)\s*монитор", low):
        return 3
    return 0  # все 3 монитора


def try_direct_screen_answer(cmd: str) -> str | None:
    m_open = OPEN_CMD_RE.match(cmd.strip().rstrip(".!?"))
    if m_open:
        target = m_open.group(1).strip()
        from openjarvis.core.registry import ToolRegistry

        if not ToolRegistry.contains("desktop_control"):
            import openjarvis.tools.desktop_control  # noqa: F401
        tool = ToolRegistry.get("desktop_control")()
        focus_res = tool.execute(action="focus", target=target)
        if getattr(focus_res, "success", False):
            return str(focus_res.content)
        open_res = tool.execute(action="open", target=target)
        return str(open_res.content)

    if not SCREEN_CMD_RE.search(cmd):
        return None
    mon_num = _detect_monitor_number(cmd)
    label = f"монитор {mon_num}" if mon_num > 0 else "все три монитора"
    HUD.emit("thinking", subtitle=f"Сканирую {label} и анализирую содержимое...")
    from openjarvis.core.registry import ToolRegistry

    if not ToolRegistry.contains("inspect_screen"):
        import openjarvis.tools.screen_vision  # noqa: F401
    res = ToolRegistry.get("inspect_screen")().execute(prompt=cmd, monitor=mon_num)
    if getattr(res, "success", False) and getattr(res, "content", ""):
        return str(res.content).strip()
    return f"Не удалось проанализировать экран: {getattr(res, 'content', 'неизвестная ошибка')}"


def main() -> None:
    HUD.start()
    HUD.emit("thinking", subtitle="Загрузка голоса Ruslan и STT...", label="Загрузка")
    print("[Jarvis Voice] Загрузка мужского голоса Ruslan и STT small...")
    speaker = RuslanSpeaker()
    stt = WhisperModel("small", device="cpu", compute_type="int8")

    cfg = load_config()
    cfg.tools.mcp.enabled = False
    system = (
        SystemBuilder(cfg)
        .engine("lmstudio")
        .model("google/gemma-4-12b")
        .agent("orchestrator")
        .tools(["file_read", "file_write", "shell_exec", "think", "inspect_screen"])
        .build()
    )
    voice_prompt = (
        PERSONA_PATH.read_text(encoding="utf-8") if PERSONA_PATH.exists() else ""
    )

    thresh = measure_noise_threshold(SAMPLE_RATE, BLOCK_SIZE)
    print(
        f"[Jarvis Voice] Готов (порог={thresh:.4f}). "
        "Кодовое слово: «Квантум, ...» | Тишина: «Квантум, режим тишины» (Ctrl+C — выход)"
    )
    HUD.emit("idle", subtitle="")
    speaker.speak("Все системы в сети, сэр. Активация по кодовому слову Квантум.")

    step_sec = BLOCK_SIZE / SAMPLE_RATE

    try:
        while True:
            # Если микрофон аппаратно выключен (кликом по реактору) — не открываем InputStream
            if MIC_HW_OFF.is_set():
                time.sleep(0.15)
                continue

            pre_roll: deque[np.ndarray] = deque(maxlen=4)
            frames: list[np.ndarray] = []
            recording = False
            silence_sec = 0.0

            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SIZE,
            ) as stream:
                while not MIC_HW_OFF.is_set():
                    data, _ = stream.read(BLOCK_SIZE)
                    chunk = data[:, 0].copy()

                    if speaker.speaking.is_set():
                        pre_roll.clear()
                        frames.clear()
                        recording = False
                        silence_sec = 0.0
                        continue

                    rms = float(np.sqrt(np.mean(chunk**2)))
                    if not recording:
                        pre_roll.append(chunk)
                        if rms > thresh:
                            recording = True
                            frames = list(pre_roll)
                            silence_sec = 0.0
                    else:
                        frames.append(chunk)
                        if rms > thresh:
                            silence_sec = 0.0
                        else:
                            silence_sec += step_sec

                        dur = len(frames) * step_sec
                        if silence_sec >= 1.0 or dur >= 20.0:
                            audio = np.concatenate(frames)
                            frames.clear()
                            pre_roll.clear()
                            recording = False
                            silence_sec = 0.0

                            if dur < 0.7:
                                continue

                            segs, _ = stt.transcribe(
                                audio,
                                language="ru",
                                beam_size=2,
                                vad_filter=True,
                                vad_parameters={
                                    "min_silence_duration_ms": 450,
                                    "threshold": 0.65,
                                },
                                condition_on_previous_text=False,
                                initial_prompt="Квантум, режим тишины, вернись, работаем, который час, посмотри на экран и посоветуй.",
                            )
                            segments = list(segs)
                            text = " ".join(
                                s.text.strip()
                                for s in segments
                                if getattr(s, "no_speech_prob", 0.0) <= 0.35
                                and getattr(s, "avg_logprob", 0.0) >= -0.95
                            ).strip()
                            if not text or normalize_phrase(text) in NOISE_PHRASES:
                                continue

                            match = WAKE_RE.search(text)
                            if not match:
                                # Без кодового слова «Квантум» в начале фразы полностью игнорируем
                                continue

                            cmd = text[match.end() :].lstrip(" ,.!?:;-")
                            print(f"[Кодовое слово распознано]: {text}")

                            # Проверяем команду возврата из режима тишины
                            if SILENCE_MODE.is_set():
                                resume_match = RESUME_CMD_RE.search(cmd)
                                if not resume_match:
                                    continue

                                SILENCE_MODE.clear()
                                trailing_cmd = cmd[resume_match.end() :].lstrip(
                                    " ,.!?:;-"
                                )
                                print("[Jarvis Voice] Выход из режима тишины.")
                                if not trailing_cmd:
                                    speaker.speak("Я снова на связи, сэр.")
                                    continue
                                cmd = trailing_cmd

                            # Проверяем команду перехода в режим тишины
                            if SILENCE_CMD_RE.search(cmd):
                                SILENCE_MODE.set()
                                print("[Jarvis Voice] Включён режим тишины.")
                                speaker.speak(
                                    "Режим тишины активирован, сэр.",
                                    subtitle_text="Режим тишины активирован. Для возврата скажите: «Квантум, вернись».",
                                    end_state="muted",
                                    end_label="Микрофон выключен",
                                    end_subtitle="Режим тишины · Скажите «Квантум, вернись»",
                                )
                                continue

                            if not cmd:
                                cmd = (
                                    "Коротко подтверди готовность в одном предложении."
                                )

                            print(f"[Команда]: {cmd}")
                            from voice_windows_bridge import try_direct_windows_control

                            _win_res = try_direct_windows_control(cmd, hud=HUD)
                            if _win_res:
                                print(f"[WindowsControl] {_win_res}", flush=True)
                                _sp = locals().get("speaker") or globals().get(
                                    "speaker"
                                )
                                if _sp is not None:
                                    _sp.speak(_win_res)
                                continue
                            _cam_direct = try_direct_camera_answer(cmd, hud=HUD)
                            if _cam_direct is not None:
                                _cam_tts = sanitize_utf8(clean_for_tts(_cam_direct))
                                print(f"[Джарвис]: {_cam_tts}")
                                speaker.speak(_cam_tts)
                                continue
                            HUD.emit("listening", subtitle=f"Квантум: {cmd}")
                            direct_reply = try_direct_clock_answer(cmd)
                            if direct_reply is None:
                                direct_reply = try_direct_screen_answer(cmd)
                            if direct_reply is not None:
                                reply = sanitize_utf8(clean_for_tts(direct_reply))
                            else:
                                HUD.emit(
                                    "thinking", subtitle=f"Думаю над запросом: {cmd}"
                                )
                                try:
                                    turn_cmd, turn_sys = build_voice_turn(
                                        sanitize_utf8(cmd), sanitize_utf8(voice_prompt)
                                    )
                                    turn_cmd, turn_sys = (
                                        sanitize_utf8(turn_cmd),
                                        sanitize_utf8(turn_sys),
                                    )
                                    raw_res = system.ask(
                                        turn_cmd, system_prompt=turn_sys
                                    )
                                except Exception as exc:
                                    print(f"[Jarvis Voice] Ошибка агента: {exc}")
                                    speaker.speak(
                                        "Извините, произошла ошибка при обработке.",
                                        subtitle_text="Ошибка при обработке запроса.",
                                    )
                                    continue

                                reply = sanitize_utf8(
                                    clean_for_tts(
                                        extract_reply_text(raw_res) or "Готово, сэр."
                                    )
                                )
                            print(f"[Джарвис]: {reply}")
                            speaker.speak(reply)
    except KeyboardInterrupt:
        HUD.emit("idle", subtitle="", audio_level=0.0)
        print("\n[Jarvis Voice] Остановка голосового контура.")


if __name__ == "__main__":
    main()
