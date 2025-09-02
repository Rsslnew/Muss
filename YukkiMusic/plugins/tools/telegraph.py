# plugins/tools/telegraph_uploader.py
import json
import os
import tempfile
import httpx
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from YukkiMusic import app

ENDPOINTS = [
    "https://graph.org/upload",
    "https://telegra.ph/upload",
]

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

async def _upload_to_telegraph(path: str) -> tuple[bool, str, str]:
    """
    return (ok, url_or_reason, raw_json)
    """
    for ep in ENDPOINTS:
        try:
            async with httpx.AsyncClient(
                timeout=30,
                http2=False,                      # paksa HTTP/1.1 (kadang HTTP/2 bikin 400)
                headers={"User-Agent": UA},
                follow_redirects=True,
            ) as client:
                files = {"file": (os.path.basename(path), open(path, "rb"), "image/jpeg")}
                r = await client.post(ep, files=files)
                text = r.text
                # Telegraph/Graph selalu balas JSON array ketika oke
                try:
                    data = r.json()
                except Exception:
                    data = None

                if r.status_code == 413 or "Request Entity Too Large" in text:
                    return False, "File terlalu besar (> 5MB untuk foto, > 1MB untuk gif).", text

                if r.status_code == 200 and isinstance(data, list) and data and "src" in data[0]:
                    src = data[0]["src"]
                    # graph/telegraph sama-sama melayani lewat telegra.ph/file
                    if src.startswith("/"):
                        return True, f"https://telegra.ph{src}", json.dumps(data)
                    return True, src, json.dumps(data)

                # 400 Unknown error → sering karena IP diblok
                if r.status_code == 400:
                    reason = "HTTP 400 (Unknown error). Kemungkinan IP VPS dibatasi/kena rate-limit."
                    return False, reason, text

                # Lainnya
                return False, f"HTTP {r.status_code}: {text[:200]}", text

        except Exception as e:
            last_err = str(e)

    return False, f"Gagal koneksi ke telegraph/graph: {last_err}", last_err

@app.on_message(filters.command(["tgm", "tgt", "telegraph", "tl"]))
async def telegraph_cmd(client, message):
    if not message.reply_to_message:
        return await message.reply_text("Reply ke foto/video (≤5MB) lalu kirim /tgm")

    m = await message.reply_text("⬇️ Mengunduh media…")
    tmpdir = tempfile.mkdtemp(prefix="tgraph_")
    file_path = os.path.join(tmpdir, "media")
    try:
        # download
        file_path = await message.reply_to_message.download(file_path)
        await m.edit("⬆️ Mengunggah ke telegra.ph…")

        ok, result, raw = await _upload_to_telegraph(file_path)
        if ok:
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🌐 Buka Link", url=result)]]
            )
            await m.edit(f"✅ Berhasil!\n{result}", reply_markup=kb, disable_web_page_preview=True)
        else:
            # simpan raw json biar bisa dilihat
            raw_path = os.path.join(tmpdir, "upload.json")
            try:
                with open(raw_path, "w") as f:
                    f.write(raw if isinstance(raw, str) else json.dumps(raw))
                await message.reply_document(raw_path, caption="Log balasan server (upload.json)")
            except Exception:
                pass
            await m.edit(
                "❌ Gagal upload.\n\n"
                f"• telegra.ph/graph.org: {result}\n"
                "Tips: coba lagi beberapa menit, atau pakai jaringan/IPv4 berbeda (IP VPS sering dibatasi)."
            )
    finally:
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
            # hapus folder tmp
            if os.path.isdir(tmpdir):
                for n in os.listdir(tmpdir):
                    try:
                        os.remove(os.path.join(tmpdir, n))
                    except Exception:
                        pass
                os.rmdir(tmpdir)
        except Exception:
            pass

__MODULE__ = "Telegraph"
__HELP__ = """
/tgm — Upload media (foto ≤5MB, gif ≤1MB) ke telegra.ph.
Balas perintah ke media yang ingin diunggah.
"""