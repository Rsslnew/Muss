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
ALLOWED_VIDEO = ("video/mp4",)      # telegraph support mp4 saja untuk video


def _is_supported(m: Message) -> tuple[bool, str | None]:
    media = m.photo or m.animation or m.video or m.document
    if not media:
        return False, "Balas ke foto/gif/video (mp4) atau dokumen gambar."

    mime = getattr(media, "mime_type", None)
    size = getattr(media, "file_size", 0)

    if size and size > MAX_SIZE:
        return False, f"File kebesaran ({size//1024//1024} MB). Maks 5 MB."

    if m.photo:
        return True, "image/jpeg"

    if m.animation:
        return True, "image/gif"

    if m.video:
        if mime in ALLOWED_VIDEO:
            return True, mime
        return False, f"Video harus .mp4 (mime: {mime})."

    if m.document and mime:
        if mime.startswith("image/") or mime == "image/gif":
            return True, mime
        return False, f"Tipe tidak didukung: {mime}"

    return False, "Media tidak dikenali."


def _maybe_convert_webp(src_path: str) -> str:
    # convert .webp -> .png agar diterima telegraph
    if not src_path.lower().endswith(".webp"):
        return src_path
    try:
        from PIL import Image
        out = src_path[:-5] + ".png"
        Image.open(src_path).convert("RGBA").save(out, "PNG")
        return out
    except Exception:
        return src_path


def _resolve_downloaded_path(path_str: str) -> str:
    """
    Pyrogram kadang mengembalikan path folder ketika file_name=tmpdir.
    Ambil file pertama di dalam folder itu.
    """
    p = Path(path_str)
    if p.is_file():
        return str(p)
    if p.is_dir():
        # ambil file yang ukurannya paling besar (paling masuk akal media utama)
        files = [f for f in p.iterdir() if f.is_file()]
        if not files:
            raise FileNotFoundError("Folder download kosong.")
        files.sort(key=lambda x: x.stat().st_size, reverse=True)
        return str(files[0])
    raise FileNotFoundError("Path hasil unduhan tidak ditemukan.")


@app.on_message(filters.command(["telegraph", "tgraph"]))
async def telegraph_cmd(_, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("Balas ke foto/gif/video (≤ 5 MB) dengan perintah ini.")

    ok, why = _is_supported(message.reply_to_message)
    if not ok:
        return await message.reply_text(f"❌ {why}")

    note = await message.reply_text("⬇️ Mengunduh media…")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            # simpan di folder tmp; Pyrogram bisa balikin file atau folder
            downloaded = await app.download_media(message.reply_to_message, file_name=tmp)
            if not downloaded:
                return await note.edit("❌ Gagal mengunduh media dari Telegram.")

            try:
                file_path = _resolve_downloaded_path(downloaded)
            except Exception as e:
                return await note.edit(f"❌ Unduhan tidak valid: {e}")

            # convert webp -> png bila perlu
            file_path = _maybe_convert_webp(file_path)

            # cek ukuran lagi setelah konversi
            try:
                if os.path.getsize(file_path) > MAX_SIZE:
                    return await note.edit("❌ File > 5 MB setelah konversi. Tolong perkecil terlebih dulu.")
            except Exception:
                pass

            # coba upload ke telegra.ph
            try:
                paths = upload_file(file_path)  # → ['/file/xxxx.jpg']
                url = "https://telegra.ph" + paths[0]
                return await note.edit(f"✅ Berhasil: {url}")
            except HTTPError as e:
                # fallback ke graph.org
                try:
                    paths = upload_file(file_path, api_url="https://graph.org")
                    url = "https://graph.org" + paths[0]
                    return await note.edit(f"✅ Berhasil (fallback): {url}")
                except Exception:
                    resp = getattr(e, "response", None)
                    status = resp.status_code if resp else "unknown"
                    text = resp.text[:200] if resp and hasattr(resp, "text") else str(e)
                    return await note.edit(f"❌ Gagal upload ke telegra.ph (HTTP {status}).\n{text}")
            except Exception as e:
                return await note.edit(f"❌ Gagal upload ke telegra.ph.\n{e}")
    finally:
        # opsional: hapus command
        try:
            await message.delete()
        except Exception:
            pass