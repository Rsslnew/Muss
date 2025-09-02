# plugins/tools/telegraph.py
import os
import tempfile
from pathlib import Path

from pyrogram import filters
from pyrogram.types import Message
from telegraph import upload_file
from requests.exceptions import HTTPError

from YukkiMusic import app

MAX_SIZE = 5 * 1024 * 1024  # 5 MB
ALLOWED_MIME_PREFIX = ("image/",)  # image/*
ALLOWED_VIDEO = ("video/mp4",)      # hanya mp4 yang diterima telegraph


def _is_supported(message: Message) -> tuple[bool, str | None]:
    m = message
    media = m.photo or m.animation or m.video or m.document
    if not media:
        return False, "Balas ke foto/gif/video (mp4) atau dokumen gambar."
    mime = getattr(media, "mime_type", None)
    size = getattr(media, "file_size", 0)

    if size and size > MAX_SIZE:
        return False, f"File kebesaran ({size//1024//1024} MB). Maks 5 MB."

    # photo selalu OK
    if m.photo:
        return True, "image/jpeg"

    # video/gif
    if m.animation:
        # animation biasanya image/gif → telegraph terima gif
        return True, "image/gif"
    if m.video:
        if mime in ALLOWED_VIDEO:
            return True, mime
        return False, f"Video harus .mp4 (mime: {mime})."

    # dokumen gambar (png/jpg/webp)
    if m.document and mime:
        if mime.startswith(ALLOWED_MIME_PREFIX) or mime in ("image/gif",):
            return True, mime
        return False, f"Tipe tidak didukung oleh telegra.ph: {mime}"

    return False, "Media tidak dikenali."


def _maybe_convert_webp(src_path: str) -> str:
    """
    Kalau file .webp (sticker/foto), convert ke .png supaya telegraph terima.
    Perlu pillow: pip install pillow
    """
    if not src_path.lower().endswith(".webp"):
        return src_path
    try:
        from PIL import Image
        im = Image.open(src_path).convert("RGBA")
        out = src_path[:-5] + ".png"
        im.save(out, "PNG")
        return out
    except Exception:
        # kalau Pillow tidak ada / gagal convert, tetap kirim file asli—telegraph kemungkinan akan nolak
        return src_path


@app.on_message(filters.command(["telegraph", "tgraph"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("Balas ke foto/gif/video (≤ 5 MB) dengan perintah ini.")

    ok, why = _is_supported(message.reply_to_message)
    if not ok:
        return await message.reply_text(f"❌ {why}")

    # download
    downloading = await message.reply_text("⬇️ Mengunduh media…")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dl_path = await app.download_media(message.reply_to_message, file_name=tmp)
            if not dl_path or not Path(dl_path).exists():
                return await downloading.edit("❌ Gagal mengunduh media dari Telegram.")

            # convert webp → png kalau perlu
            up_path = _maybe_convert_webp(dl_path)

            # coba upload ke telegra.ph
            try:
                paths = upload_file(up_path)  # return list of paths
                url = "https://telegra.ph" + paths[0]
                return await downloading.edit(f"✅ Berhasil: {url}")
            except HTTPError as e:
                # fallback ke graph.org
                try:
                    paths = upload_file(up_path, api_url="https://graph.org")
                    url = "https://graph.org" + paths[0]
                    return await downloading.edit(f"✅ Berhasil (fallback): {url}")
                except Exception:
                    err = getattr(e, "response", None)
                    status = err.status_code if err else "unknown"
                    text = err.text[:200] if err and hasattr(err, "text") else str(e)
                    return await downloading.edit(
                        f"❌ Gagal upload ke telegra.ph (HTTP {status}).\n{text}"
                    )
            except Exception as e:
                return await downloading.edit(f"❌ Gagal upload ke telegra.ph.\n{e}")
    finally:
        try:
            await message.delete()  # opsional: bersihkan command
        except Exception:
            pass