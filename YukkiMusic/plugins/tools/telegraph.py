# plugins/tools/telegraph.py
import io, os, mimetypes, socket
from pathlib import Path

import requests
from PIL import Image, UnidentifiedImageError
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from YukkiMusic import app

# ---- Paksa IPv4 (hindari error CF/400 saat via IPv6) ----
_old_gai = socket.getaddrinfo
def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return _old_gai(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_only

MAX_SIZE = 5 * 1024 * 1024   # 5 MB
UA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0 Safari/537.36"
    ),
    "Referer": "https://telegra.ph/",
}
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif")
VID_EXT = (".mp4",)

def _mime(p: str) -> str:
    return mimetypes.guess_type(p)[0] or "application/octet-stream"

def _clean_image(path: str) -> str:
    """Convert ke JPEG, buang EXIF, kompres < 5MB. Kalau bukan gambar → balikin path asli."""
    try:
        img = Image.open(path)
    except UnidentifiedImageError:
        return path
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    # resize ringan biar kompresi efektif
    img.thumbnail((2000, 2000))
    out = str(Path(path).with_suffix(".jpg"))
    q = 90
    for _ in range(10):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_SIZE or q <= 50:
            with open(out, "wb") as f:
                f.write(data)
            break
        q -= 8
    return out

def _upload(endpoint: str, file_path: str) -> str:
    with open(file_path, "rb") as f:
        files = {"file": (os.path.basename(file_path), f, _mime(file_path))}
        r = requests.post(endpoint, files=files, headers=UA_HEADERS, timeout=60)
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"{endpoint} → non-JSON {r.status_code}: {r.text[:200]}")
    if r.status_code != 200:
        raise RuntimeError(f"{endpoint} → HTTP {r.status_code}: {data}")
    # bentuk respons bisa list[{'src': '/file/...'}] atau list['/file/...']
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "src" in first:
            return first["src"]
        if isinstance(first, str):
            return first
    if isinstance(data, dict) and "src" in data:
        return data["src"]
    raise RuntimeError(f"{endpoint} → respons tak terduga: {data}")

def _upload_any(file_path: str) -> str:
    try:
        return _upload("https://telegra.ph/upload", file_path)
    except Exception as e1:
        # fallback ke graph.org
        try:
            return _upload("https://graph.org/upload", file_path)
        except Exception as e2:
            raise RuntimeError(f"telegra.ph: {e1}; graph.org: {e2}")

@app.on_message(filters.command(["tgm","tgt","telegraph","tl"]))
async def telegraph_cmd(_, m: Message):
    if not m.reply_to_message:
        return await m.reply_text("Balas perintah ini ke **foto/GIF/video MP4 (≤5 MB)**.")
    msg = await m.reply_text("📥 Mengunduh…")
    src_path = work_path = None
    try:
        src_path = await m.reply_to_message.download()
        if not src_path:
            return await msg.edit_text("❌ Gagal mengunduh dari Telegram.")
        name = os.path.basename(src_path).lower()
        mime = getattr(m.reply_to_message, "mime_type", "") or ""
        is_image = m.reply_to_message.photo or mime.startswith("image/") or name.endswith(IMG_EXT)
        is_video = m.reply_to_message.video or mime == "video/mp4" or name.endswith(VID_EXT)
        if not (is_image or is_video):
            return await msg.edit_text("❌ Hanya mendukung **JPG/PNG/GIF/MP4**.")
        if is_image:
            work_path = _clean_image(src_path)
            path = work_path
        else:
            path = src_path
        if os.path.getsize(path) > MAX_SIZE:
            return await msg.edit_text("❌ File > 5 MB. Perkecil dulu ya.")
        await msg.edit_text("📤 Mengunggah…")
        src = _upload_any(path)
        url = f"https://telegra.ph{src}"
        await msg.edit_text(
            f"✅ Berhasil!\n{url}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka", url=url)]]),
        )
    except Exception as e:
        await msg.edit_text(f"❌ Gagal upload.\n\n{e}")
    finally:
        for p in (src_path, work_path):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except:  # noqa: E722
                pass

__MODULE__ = "Telegraph"
__HELP__ = "Balas ke foto/GIF/video MP4 (≤5 MB): /tgm /tgt /telegraph /tl → dapat link telegra.ph"