# plugins/tools/telegraph.py
import io
import os
import mimetypes
from pathlib import Path

import requests
from PIL import Image, UnidentifiedImageError
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from YukkiMusic import app

MAX_SIZE = 5 * 1024 * 1024  # 5 MB hard limit by Telegraph


def _guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def _ensure_image_ok(path: str) -> str:
    """
    Pastikan gambar bisa diupload ke Telegraph:
    - convert ke JPEG bila format aneh
    - kompres agar <= 5 MB
    """
    try:
        img = Image.open(path)
    except UnidentifiedImageError:
        return path  # bukan image yang bisa dibuka PIL, kirim apa adanya

    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    out_path = path
    if not path.lower().endswith((".jpg", ".jpeg", ".png")):
        out_path = str(Path(path).with_suffix(".jpg"))

    quality = 90
    for _ in range(8):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_SIZE or quality <= 50:
            with open(out_path, "wb") as f:
                f.write(data)
            break
        quality -= 10

    return out_path


def _upload_raw(endpoint: str, file_path: str) -> str:
    """
    Upload langsung via HTTP. Return path '/file/...'
    Raise RuntimeError bila gagal.
    """
    with open(file_path, "rb") as f:
        files = {"file": (os.path.basename(file_path), f, _guess_mime(file_path))}
        r = requests.post(endpoint, files=files, timeout=30)
    # Telegraph balas list JSON: [{"src": "/file/..."}] atau ["/file/..."]
    try:
        data = r.json()
    except Exception as e:
        raise RuntimeError(f"{endpoint} -> non-JSON: {r.status_code} {r.text}") from e

    if r.status_code != 200:
        raise RuntimeError(f"{endpoint} HTTP {r.status_code}: {data}")

    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "src" in first:
            return first["src"]
        if isinstance(first, str):
            return first
    if isinstance(data, dict) and "src" in data:
        return data["src"]

    raise RuntimeError(f"{endpoint} respons tak terduga: {data}")


def _upload_telegraph(file_path: str) -> str:
    # coba telegra.ph lalu fallback ke graph.org
    try:
        return _upload_raw("https://telegra.ph/upload", file_path)
    except Exception as e1:
        try:
            return _upload_raw("https://graph.org/upload", file_path)
        except Exception as e2:
            raise RuntimeError(f"telegra.ph: {e1}; graph.org: {e2}") from e2


@app.on_message(filters.command(["tgm", "tgt", "telegraph", "tl"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Balas perintah ini ke foto / GIF / video MP4 (≤ 5 MB) atau dokumen gambar."
        )

    note = await message.reply_text("📥 Mengunduh…")
    local_path = None
    temp_path = None

    try:
        local_path = await message.reply_to_message.download()
        if not local_path:
            return await note.edit_text("❌ Gagal mengunduh media dari Telegram.")

        # Deteksi jenis
        mime = getattr(message.reply_to_message, "mime_type", "") or ""
        is_image = (
            message.reply_to_message.photo
            or mime.startswith("image/")
            or local_path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic"))
        )
        is_video = (
            message.reply_to_message.video
            or mime == "video/mp4"
            or local_path.lower().endswith(".mp4")
        )

        # Telegraph hanya terima image dan mp4 kecil.
        if not (is_image or is_video):
            return await note.edit_text("❌ Tipe file tidak didukung oleh telegra.ph.")

        # Jika image → kompres/convert agar <= 5MB
        path_to_send = local_path
        if is_image:
            temp_path = _ensure_image_ok(local_path)
            path_to_send = temp_path

        # Cek ukuran
        if os.path.getsize(path_to_send) > MAX_SIZE:
            return await note.edit_text("❌ File masih lebih dari 5 MB. Perkecil dulu.")

        await note.edit_text("📤 Mengunggah…")
        src = _upload_telegraph(path_to_send)
        url = f"https://telegra.ph{src}"

        await note.edit_text(
            f"✅ Berhasil!\n{url}",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Buka", url=url)]]
            ),
            disable_web_page_preview=False,
        )

    except Exception as e:
        await note.edit_text(f"❌ Gagal upload.\n\n{e}")
    finally:
        # bersihkan file lokal (download & hasil kompres)
        try:
            if local_path and os.path.exists(local_path):
                os.remove(local_path)
            if temp_path and temp_path != local_path and os.path.exists(temp_path):
                os.remove(temp_path)
        except Exception:
            pass


# Help (agar muncul di /help jika sistem help kamu memuat __MODULE__/__HELP__)
__MODULE__ = "Telegraph"
__HELP__ = """
Balas ke foto/GIF/video MP4 (≤5MB) dengan:
/tgm, /tgt, /telegraph, /tl
→ Bot mengunggah ke telegra.ph dan memberi tautan.
"""