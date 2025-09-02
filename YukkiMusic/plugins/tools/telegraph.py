# plugins/tools/telegraph.py
import os
import io
import tempfile
from pathlib import Path
from typing import Tuple

import requests
from PIL import Image, UnidentifiedImageError
from pyrogram import filters
from pyrogram.types import Message

from YukkiMusic import app

MAX_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_PIXELS = 40_000_000     # batas telegraph (40 MP)
ALLOWED_VIDEO = ("video/mp4",)

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

ENDPOINTS = ("https://telegra.ph", "https://graph.org", "https://te.legra.ph")


def _resolve_downloaded_path(path_str: str) -> str:
    p = Path(path_str)
    if p.is_file():
        return str(p)
    if p.is_dir():
        files = [f for f in p.iterdir() if f.is_file()]
        if not files:
            raise FileNotFoundError("Folder unduhan kosong.")
        files.sort(key=lambda x: x.stat().st_size, reverse=True)
        return str(files[0])
    raise FileNotFoundError("Path unduhan tidak ditemukan.")


def _is_supported(m: Message) -> Tuple[bool, str]:
    media = m.photo or m.animation or m.video or m.document
    if not media:
        return False, "Balas ke foto/gif/video mp4/dokumen gambar."

    mime = getattr(media, "mime_type", None)
    size = getattr(media, "file_size", 0)

    if size and size > MAX_SIZE:
        return False, f"File terlalu besar ({size // 1024 // 1024} MB). Batas 5 MB."

    if m.video and mime not in ALLOWED_VIDEO:
        return False, f"Video harus MP4. Diterima: {ALLOWED_VIDEO}"

    if m.document and mime and not (mime.startswith("image/") or mime in ALLOWED_VIDEO or mime == "image/gif"):
        return False, f"Tipe tak didukung: {mime}"

    return True, mime or ""


def _image_safe_bytes(src_path: str) -> Tuple[bytes, str, str]:
    """
    Buka gambar dengan Pillow, pastikan tidak melebihi 40MP,
    kompres ke <=5MB, dan kembalikan (bytes, filename, mimetype).
    """
    try:
        im = Image.open(src_path)
    except UnidentifiedImageError:
        # kadang foto Telegram sudah JPG valid tetapi PIL error—fallback kirim apa adanya
        with open(src_path, "rb") as f:
            data = f.read()
        # tebak mimetype dari ekstensi
        ext = os.path.splitext(src_path)[1].lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        name = os.path.basename(src_path) or "file" + ext
        return data, name, mime

    # batasi pixel
    if (im.width * im.height) > MAX_PIXELS:
        scale = (MAX_PIXELS / (im.width * im.height)) ** 0.5
        new_size = (max(1, int(im.width * scale)), max(1, int(im.height * scale)))
        im = im.resize(new_size, Image.LANCZOS)

    # konversi mode kalau perlu
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")

    # kalau sumber WEBP/HEIC dll → simpan ke JPEG
    target_ext = ".jpg"
    mime = "image/jpeg"

    # compress loop sampai < 5MB
    quality = 90
    for _ in range(8):
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_SIZE:
            break
        quality = max(40, quality - 10)
    name = (os.path.splitext(os.path.basename(src_path))[0] or "image") + target_ext
    return data, name, mime


def _upload(endpoint: str, file_bytes: bytes, filename: str, mimetype: str) -> str:
    url = endpoint.rstrip("/") + "/upload"
    files = {"file": (filename, io.BytesIO(file_bytes), mimetype)}
    r = requests.post(url, files=files, timeout=60, headers={"User-Agent": UA})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Respons bukan JSON: {r.text[:200]}")
    item = data[0] if isinstance(data, list) and data else data
    if isinstance(item, dict) and "src" in item:
        return endpoint.rstrip("/") + item["src"]
    if isinstance(item, dict) and "error" in item:
        raise RuntimeError(item["error"])
    raise RuntimeError(f"Respons tak terduga: {data}")


@app.on_message(filters.command(["telegraph", "tgraph"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("Balas perintah ini ke foto / gif / video (mp4 ≤ 5 MB) / dokumen gambar.")

    ok, why = _is_supported(message.reply_to_message)
    if not ok:
        return await message.reply_text(f"❌ {why}")

    note = await message.reply_text("⬇️ Mengunduh media…")
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            downloaded = await app.download_media(message.reply_to_message, file_name=tmpdir)
            if not downloaded:
                return await note.edit("❌ Gagal mengunduh media dari Telegram.")
            local_path = _resolve_downloaded_path(downloaded)

            # siapkan bytes & mimetype
            mime_guess = ""
            if message.reply_to_message.video:
                # kirim MP4 apa adanya
                with open(local_path, "rb") as f:
                    file_bytes = f.read()
                filename = os.path.basename(local_path) or "video.mp4"
                mime_guess = "video/mp4"
            else:
                # pastikan gambar valid untuk telegraph
                file_bytes, filename, mime_guess = _image_safe_bytes(local_path)

            if len(file_bytes) > MAX_SIZE:
                return await note.edit("❌ File masih > 5 MB meski sudah dikompresi. Perkecil dulu.")

            # coba upload ke beberapa endpoint
            last_err = None
            for ep in ENDPOINTS:
                try:
                    await note.edit(f"☁️ Mengunggah ke {ep.replace('https://','')}…")
                    url = _upload(ep, file_bytes, filename, mime_guess)
                    return await note.edit(f"✅ Berhasil: {url}")
                except Exception as e:
                    last_err = e
                    continue

            return await note.edit(f"❌ Gagal upload. Alasan: {last_err}")
    finally:
        try:
            await message.delete()
        except Exception:
            pass