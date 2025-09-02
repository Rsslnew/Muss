# plugins/tools/telegraph.py
import os
import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegraph import upload_file as tgh_upload

from YukkiMusic import app

MAX_SIZE = 5 * 1024 * 1024  # 5 MB


def _ensure_image_ok(path: str) -> str:
    """
    Pastikan file gambar bisa diterima telegraph:
    - convert ke JPEG bila bukan jpg/png
    - kompres supaya <= 5MB (turunkan quality bertahap)
    Mengembalikan path file (bisa sama atau file baru .jpg).
    """
    try:
        img = Image.open(path)
    except UnidentifiedImageError:
        # Kalau gagal dibuka oleh PIL, kirim apa adanya saja.
        return path

    # convert ke RGB untuk format aneh (RGBA/P/CMYK)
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


def _extract_src(resp):
    """
    Terima berbagai bentuk hasil upload_file:
    - ["\/file\/..."]
    - [{"src": "\/file\/..."}]
    - {"src": "\/file\/..."}
    Kembalikan string path "/file/...".
    """
    if isinstance(resp, list) and resp:
        first = resp[0]
        if isinstance(first, dict):
            return first.get("src")
        return first  # string
    if isinstance(resp, dict):
        return resp.get("src")
    return None


@app.on_message(filters.command(["tgm", "tgt", "telegraph", "tl"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Balas perintah ini ke foto / gif / video MP4 (≤ 5MB) / dokumen gambar."
        )

    status = await message.reply_text("📥 Mengunduh…")

    try:
        local_path = await message.reply_to_message.download()
        if not local_path:
            return await status.edit_text("❌ Gagal mengunduh media dari Telegram.")

        # Jika gambar → pastikan format & ukuran aman
        mime = getattr(message.reply_to_message, "mime_type", "") or ""
        is_image = (
            message.reply_to_message.photo
            or (mime.startswith("image/"))
            or (isinstance(local_path, str) and local_path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")))
        )

        path_to_send = local_path
        if is_image:
            path_to_send = _ensure_image_ok(local_path)

        # Cek ukuran akhir
        if os.path.getsize(path_to_send) > MAX_SIZE:
            return await status.edit_text("❌ File masih > 5MB. Perkecil gambar/video dulu.")

        await status.edit_text("📤 Mengunggah ke telegra.ph…")

        # upload_file dari library telegraph bersifat sinkron
        result = tgh_upload(path_to_send)
        src = _extract_src(result)
        if not src or not src.startswith("/"):
            raise RuntimeError(f"Respons tak terduga: {result}")

        url = f"https://telegra.ph{src}"
        await status.edit_text(
            f"✅ | [Telegraph Link]({url})",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Buka", url=url)]]
            ),
            disable_web_page_preview=False,
        )

    except Exception as e:
        await status.edit_text(f"❌ | File upload gagal\n\n<i>Alasan: {e}</i>")
    finally:
        # bersihkan file lokal
        try:
            if local_path and os.path.exists(local_path):
                os.remove(local_path)
            # jika kita buat file .jpg baru, hapus juga
            if path_to_send and path_to_send != local_path and os.path.exists(path_to_send):
                os.remove(path_to_send)
        except Exception:
            pass


# Help text (opsional, agar muncul di /help)
__MODULE__ = "Telegraph"
__HELP__ = """
• Balas ke foto/gif/video MP4 (≤5MB) atau dokumen gambar lalu kirim:
/tgm | /tgt | /telegraph | /tl
→ Bot akan mengunggahnya ke telegra.ph dan mengirimkan tautan.
"""