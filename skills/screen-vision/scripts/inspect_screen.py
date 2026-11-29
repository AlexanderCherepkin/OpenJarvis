import base64
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
import tomllib


def capture_screen_bytes() -> bytes:
    """Захват активного монитора: Windows .NET -> mss -> Pillow."""
    if os.name == "nt":
        tmp_png = Path(tempfile.gettempdir()) / "jarvis_screen_capture.png"
        ps_cmd = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
            f"$bmp.Save('{tmp_png}', [System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
        )
        if res.returncode == 0 and tmp_png.exists():
            data = tmp_png.read_bytes()
            tmp_png.unlink(missing_ok=True)
            return _compress_image(data)

    try:
        import mss
        import mss.tools

        with mss.mss() as sct:
            monitor = sct.monitors[1]
            raw = sct.grab(monitor)
            png_bytes = mss.tools.to_png(raw.rgb, raw.size)
            if png_bytes is None:
                # По сигнатуре mss возвращает bytes | None (None — при записи в файл).
                # Без output всегда bytes, но проверим явно и уйдём в fallback на Pillow.
                raise RuntimeError("mss.tools.to_png вернул None вместо PNG-данных")
            return _compress_image(png_bytes)
    except Exception:
        pass

    from PIL import ImageGrab

    img = ImageGrab.grab()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return _compress_image(buf.getvalue())


def _compress_image(raw_bytes: bytes, max_width: int = 1600) -> bytes:
    """Масштабирует и сжимает кадр в JPEG под локальную vision-модель."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        if img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize(
                (max_width, int(img.height * ratio)), Image.Resampling.LANCZOS
            )
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return raw_bytes


def get_vision_config() -> tuple[str, str]:
    cfg_path = Path.home() / ".openjarvis" / "config.toml"
    model = "google/gemma-4-12b"
    if cfg_path.exists():
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        model = data.get("intelligence", {}).get("default_model", model)
    base_url = os.getenv("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1").rstrip("/")
    return base_url, model


def inspect_screen(prompt: str) -> str:
    img_bytes = capture_screen_bytes()
    b64 = base64.b64encode(img_bytes).decode("ascii")
    base_url, model = get_vision_config()

    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 512,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты голосовой ассистент Джарвис. Проанализируй снимок экрана пользователя "
                    "и ответь на русском языке кратко, по делу, без Markdown-разметки и списков со звёздочками, "
                    "чтобы текст естественно звучал при озвучивании."
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            },
        ],
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(f"{base_url}/chat/completions", json=payload)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()


if __name__ == "__main__":
    user_query = (
        " ".join(sys.argv[1:]).strip()
        or "Посмотри на экран и посоветуй, что сделать дальше."
    )
    print(inspect_screen(user_query))
