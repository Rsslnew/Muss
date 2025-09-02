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

MAX_SIZE = 5 * 1024 * 1024  # 5 MB limit telegraph
UA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/118.0 Safari/537.36"
    ),
    "Referer": "https://telegra.ph/",
}

ALLOWED_IMG_EXT = (".jpg", ".jpeg", ".png", ".gif")
ALLOWED_VIDEO_EXT = (".mp4",)


def _guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def _ensure_image_ok(path: str) -> str:
    """
    Buka gambar, buang EXIF, convert ke JPEG, resize & kompres sampai <=5MB.
    Kalau bukan gambar yang bisa dibuka PIL, kembalikan path asli.
    """
    try:
        img = Image.open(path)
    except UnidentifiedImageError:
        return path

    # Buang alpha & EXIF
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if hasattr(img, "getexif"):
        try:
            img.info.pop("exif", None)
        except Exception:
            pass

    # Downscale bila terlalu besar supaya kompresi efektif
    max_w = 2000
    max_h = 2000
    w, h = img.size
    if w > max_w or h > max_h:
        img.thumbnail((max_w, max_h))

    out_path = str(Path(path).with_suffix(".jpg"))
    quality = 90
    for _ in range(10):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_SIZE or quality <= 50:
            with open(out_path, "wb") as f:
                f.write(data)
            break
        quality -= 8
    return out_path


def _upload_raw(endpoint: str, file_path: str) -> str:
    with open(file_path, "rb") as f:
        files = {
            "file": (os.path.basename(file_path), f, _guess_mime(file_path)),
        }
        r = requests.post(endpoint, files=files, headers=UA_HEADERS, timeout=60)
    # Respons telegraph biasanya list: [{"src": "/file/..."}] atau ["/file/..."]
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"{endpoint} -> non-JSON {r.status_code}: {r.text[:200]}")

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
    try:
        return _upload_raw("https://telegra.ph/upload", file_path)
    except Exception as e1:
        # fallback ke graph.org
        try:
            return _upload_raw("https://graph.org/upload", file_path)
        except Exception as e2:
            raise RuntimeError(f"telegra.ph: {e1}; graph.org: {e2}") from e2


@app.on_message(filters.command(["tgm", "tgt", "telegraph", "tl"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Balas perintah ini ke foto/GIF/video MP4 (≤ 5 MB) atau dokumen gambar."
        )

    status = await message.reply_text("📥 Mengunduh…")
    local_path = None
    work_path = None
    try:
        local_path = await message.reply_to_message.download()
        if not local_path:
            return await status.edit_text("❌ Tidak bisa mengunduh media dari Telegram.")

        # Deteksi tipe file
        mime = getattr(message.reply_to_message, "mime_type", "") or ""
        name = os.path.basename(local_path).lower()
        is_image = (
            message.reply_to_message.photo
            or mime.startswith("image/")
            or name.endswith(ALLOWED_IMG_EXT)
        )
        is_video = (
            message.reply_to_message.video
            or mime == "video/mp4"
            or name.endswith(ALLOWED_VIDEO_EXT)
        )

        if not (is_image or is_video):
            return await status.edit_text(
                "❌ Tipe file tidak didukung.\n"
                "Telegraph hanya menerima: JPG/PNG/GIF/MP4."
            )

        # Siapkan file yang akan diupload
        path_to_send = local_path
        if is_image:
            # pastikan jadi JPEG kecil tanpa EXIF
            path_to_send = work_path = _ensure_image_ok(local_path)

        if os.path.getsize(path_to_send) > MAX_SIZE:
            return await status.edit_text("❌ File > 5 MB. Perkecil dulu ya.")

        await status.edit_text("📤 Mengunggah…")
        src = _upload_telegraph(path_to_send)
        url = f"https://telegra.ph{src}"

        await status.edit_text(
            f"✅ Berhasil!\n{url}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka", url=url)]]),
            disable_web_page_preview=False,
        )
    except Exception as e:
        # Tampilkan error jelas (termasuk endpoint & status)
        await status.edit_text(f"❌ Gagal upload.\n\n{e}")
    finally:
        # Bersihkan file lokal
        try:
            if local_path and os.path.exists(local_path):
                os.remove(local_path)
            if work_path and work_path != local_path and os.path.exists(work_path):
                os.remove(work_path)
        except Exception:
            pass


__MODULE__ = "Telegraph"
__HELP__ = """
Balas ke foto/GIF/video MP4 (≤5 MB) dengan salah satu:
/tgm, /tgt, /telegraph, /tl
→ Bot unggah ke telegra.ph dan kirim link.
"""