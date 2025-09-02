# plugins/tools/telegraph.py
import os
import tempfile
from pathlib import Path

import requests
from pyrogram import filters
from pyrogram.types import Message

from YukkiMusic import app

MAX_SIZE = 5 * 1024 * 1024  # 5 MB
ALLOWED_VIDEO = ("video/mp4",)  # Telegraph hanya terima mp4 untuk video


def _is_supported(m: Message) -> tuple[bool, str]:
    media = m.photo or m.animation or m.video or m.document
    if not media:
        return False, "Balas ke foto/gif/video (mp4) atau dokumen gambar."

    mime = getattr(media, "mime_type", None)
    size = getattr(media, "file_size", 0)

    if size and size > MAX_SIZE:
        return False, f"File kebesaran ({size // 1024 // 1024} MB). Maks 5 MB."

    if m.photo:
        return True, "image/jpeg"

    if m.animation:
        # kebanyakan animation = gif/webm; Telegraph hanya terima gif statis kecil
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


def _resolve_downloaded_path(path_str: str) -> str:
    """
    Pyrogram kadang mengembalikan path folder bila file_name=tmpdir.
    Ambil file utama di dalamnya (paling besar).
    """
    p = Path(path_str)
    if p.is_file():
        return str(p)
    if p.is_dir():
        files = [f for f in p.iterdir() if f.is_file()]
        if not files:
            raise FileNotFoundError("Folder download kosong.")
        files.sort(key=lambda x: x.stat().st_size, reverse=True)
        return str(files[0])
    raise FileNotFoundError("Path unduhan tidak ditemukan.")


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


def _upload_to(endpoint: str, file_path: str, timeout: int = 30) -> str:
    """
    Upload langsung ke endpoint /upload (tanpa lib telegraph).
    Return: full URL (https://.../file/xxxx.ext)
    """
    url = endpoint.rstrip("/") + "/upload"
    with open(file_path, "rb") as f:
        files = {"file": ("file", f, "application/octet-stream")}
        r = requests.post(url, files=files, timeout=timeout)

    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")

    # Respons normal: [{"src":"/file/xxxx.ext"}] atau {"error":"..."}
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Respons bukan JSON: {r.text[:200]}")

    # normalisasi ke dict tunggal
    item = data[0] if isinstance(data, list) and data else data
    if isinstance(item, dict):
        if "src" in item:
            return endpoint.rstrip("/") + item["src"]
        if "error" in item:
            raise RuntimeError(f"API error: {item['error']}")

    raise RuntimeError(f"Respons tak terduga: {data}")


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
            downloaded = await app.download_media(message.reply_to_message, file_name=tmp)
            if not downloaded:
                return await note.edit("❌ Gagal mengunduh media dari Telegram.")

            try:
                file_path = _resolve_downloaded_path(downloaded)
            except Exception as e:
                return await note.edit(f"❌ Unduhan tidak valid: {e}")

            file_path = _maybe_convert_webp(file_path)

            try:
                if os.path.getsize(file_path) > MAX_SIZE:
                    return await note.edit("❌ File > 5 MB setelah konversi. Tolong perkecil terlebih dulu.")
            except Exception:
                pass

            # Upload: telegra.ph → fallback graph.org
            await note.edit("☁️ Mengunggah ke telegra.ph…")
            try:
                url = _upload_to("https://telegra.ph", file_path)
                return await note.edit(f"✅ Berhasil: {url}")
            except Exception as e1:
                try:
                    await note.edit("☁️ telegra.ph gagal, mencoba graph.org…")
                    url = _upload_to("https://graph.org", file_path)
                    return await note.edit(f"✅ Berhasil (fallback): {url}")
                except Exception as e2:
                    return await note.edit(f"❌ Gagal upload.\n• telegra.ph: {e1}\n• graph.org: {e2}")
    finally:
        # opsional: hapus command user biar chat bersih
        try:
            await message.delete()
        except Exception:
            pass