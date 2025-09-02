# YukkiMusic/plugins/tools/telegraph.py

import os
import aiohttp
from typing import Optional

from pyrogram import filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton

from YukkiMusic import app
from config import BANNED_USERS

# === Metadata biar muncul di /help ===
__MODULE__ = "telegraph"
__HELP__ = (
    "Upload media ke telegra.ph\n\n"
    "• Balas foto / GIF / video (≤ 5MB) dengan:\n"
    "  └ `/telegraph` atau `/tgupload` atau `/tgraph`\n\n"
    "Bot akan kirimkan URL telegra.ph siap pakai."
)

TELEGRAPH_UPLOAD = "https://telegra.ph/upload"
MAX_SIZE = 5 * 1024 * 1024  # 5MB


def _pick_media(msg: Message):
    """Ambil media yang valid dari pesan atau balasannya."""
    src = msg.reply_to_message or msg

    # urutan prioritas: photo, animation (gif/mp4), video, document bergambar
    if src.photo:
        return src, "photo"
    if src.animation:
        return src, "animation"
    if src.video:
        return src, "video"
    if src.document:
        # hanya izinkan tipe gambar/video kecil
        mime = (src.document.mime_type or "").lower()
        if mime.startswith(("image/",)) or mime in ("video/mp4",):
            return src, "document"
    return None, None


async def _upload_to_telegraph(path: str) -> Optional[str]:
    """Upload file ke telegra.ph dan balikan URL-nya."""
    async with aiohttp.ClientSession() as session:
        with open(path, "rb") as f:
            data = aiohttp.FormData()
            data.add_field("file", f, filename=os.path.basename(path))
            async with session.post(TELEGRAPH_UPLOAD, data=data) as resp:
                if resp.status != 200:
                    return None
                js = await resp.json()
                # contoh: [{"src":"/file/xxxx.jpg"}]
                if isinstance(js, list) and js and "src" in js[0]:
                    return "https://telegra.ph" + js[0]["src"]
    return None


@app.on_message(
    filters.command(["telegraph", "tgupload", "tgraph"], prefixes=["/", "!"]) & ~BANNED_USERS
)
async def telegraph_cmd(_, m: Message):
    target, kind = _pick_media(m)
    if not target:
        return await m.reply_text(
            "Balas **foto / GIF / video (≤ 5MB)** dengan perintah:\n"
            "`/telegraph`"
        )

    # Download media ke file sementara
    downloading = await m.reply_text("⬇️ Mengunduh media...")
    try:
        path = await target.download()
    except Exception as e:
        await downloading.edit_text(f"❌ Gagal mengunduh media.\n`{e}`")
        return

    try:
        size = os.path.getsize(path)
        if size > MAX_SIZE:
            await downloading.edit_text(
                f"⚠️ Ukuran file **{size/1024/1024:.2f}MB** > batas 5MB.\n"
                "Kompres/kecilkan dulu lalu coba lagi."
            )
            return

        await downloading.edit_text("🚀 Mengunggah ke telegra.ph...")
        url = await _upload_to_telegraph(path)
        if not url:
            await downloading.edit_text("❌ Gagal upload ke telegra.ph.")
            return

        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔗 Buka", url=url)]]
        )
        await downloading.edit_text(
            f"✅ **Selesai!**\n{url}",
            reply_markup=kb,
            disable_web_page_preview=False,
        )
    finally:
        try:
            os.remove(path)
        except Exception:
            pass