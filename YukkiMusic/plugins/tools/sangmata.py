# plugins/tools/sangmata.py
import time
from typing import Optional, Tuple, List

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import Message

from motor.motor_asyncio import AsyncIOMotorClient

from YukkiMusic import app
from config import MONGO_DB_URI, BANNED_USERS

# =========================
# Konfigurasi & konstanta
# =========================
DB_NAME = "AcXMusic"                # nama database di Mongo
COL_CHATS = "sangmata_chats"     # menyimpan status enable per chat
COL_USERS = "sangmata_users"     # menyimpan riwayat per user di chat

HISTORY_LIMIT = 25               # batasi panjang riwayat
CHANGE_COOLDOWN_SEC = 60          # cegah spam notifikasi perubahan

# =========================
# Koneksi Mongo & koleksi
# =========================
_client = AsyncIOMotorClient(MONGO_DB_URI)
_db = _client[DB_NAME]
_chats = _db[COL_CHATS]
_users = _db[COL_USERS]

# Buat index (sekali saja). Dipanggil malas di handler pertama.
_indexes_ready = False


async def _ensure_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    # chat_id unik di table status
    await _chats.create_index("chat_id", unique=True)
    # kombinasi chat_id + user_id unik
    await _users.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _indexes_ready = True


# =========================
# Helper permission & util
# =========================
async def _is_admin(chat_id: int, user_id: int) -> bool:
    try:
        m = await app.get_chat_member(chat_id, user_id)
        return m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


def _display_name(first: Optional[str], last: Optional[str], username: Optional[str]) -> str:
    name = (first or "") + (" " + last if last else "")
    name = name.strip() or "(tanpa nama)"
    if username:
        return f"{name} (@{username})"
    return name


async def _get_enabled(chat_id: int) -> bool:
    await _ensure_indexes()
    doc = await _chats.find_one({"chat_id": chat_id})
    if not doc:
        return True
    return bool(doc.get("enabled", True))


async def _set_enabled(chat_id: int, enabled: bool) -> None:
    await _ensure_indexes()
    await _chats.update_one(
        {"chat_id": chat_id},
        {"$set": {"enabled": enabled}},
        upsert=True,
    )


async def _get_user_doc(chat_id: int, user_id: int) -> dict:
    """Ambil atau inisialisasi doc user dalam chat."""
    await _ensure_indexes()
    doc = await _users.find_one({"chat_id": chat_id, "user_id": user_id})
    if doc:
        return doc
    base = {
        "chat_id": chat_id,
        "user_id": user_id,
        "first_name": None,
        "last_name": None,
        "username": None,
        "names": [],        # list str tampilan terakhir
        "usernames": [],    # list username tanpa '@'
        "last_announce_ts": 0.0,
    }
    await _users.insert_one(base)
    return base


async def _save_user_doc(doc: dict) -> None:
    """Simpan doc user (upsert by chat_id + user_id)."""
    await _ensure_indexes()
    doc = dict(doc)
    chat_id = doc.pop("chat_id")
    user_id = doc.pop("user_id")
    await _users.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": doc},
        upsert=True,
    )


def _compute_changes(old: dict, first: Optional[str], last: Optional[str], uname: Optional[str]) -> List[str]:
    changes = []
    if old.get("first_name") not in (None, first):
        changes.append(f"• **Nama Depan:** `{old.get('first_name') or '-'} ➜ {first or '-'}`")
    if old.get("last_name") not in (None, last):
        changes.append(f"• **Nama Belakang:** `{old.get('last_name') or '-'} ➜ {last or '-'}`")
    if old.get("username") not in (None, uname):
        changes.append(f"• **Username:** `@{old.get('username') or '-'} ➜ @{uname or '-'}`")
    return changes


def _push_unique_bounded(lst: list, value: str, limit: int) -> list:
    if not value:
        return lst
    if not lst or lst[-1] != value:
        lst.append(value)
        if len(lst) > limit:
            lst[:] = lst[-limit:]
    return lst


# =========================
# Commands
# =========================
@app.on_message(filters.command(["sangmata"]) & filters.group & ~BANNED_USERS)
async def sangmata_cmd(_, m: Message):
    chat_id = m.chat.id
    uid = (m.from_user.id if m.from_user else 0)

    if len(m.command) >= 2:
        arg = (m.command[1] or "").lower()
        if arg in ("on", "off"):
            if not await _is_admin(chat_id, uid):
                return await m.reply_text("❌ Hanya admin yang bisa mengubah status pelacakan.")
            await _set_enabled(chat_id, arg == "on")
            return await m.reply_text(f"✅ Sangmata: **{'ON' if arg == 'on' else 'OFF'}** untuk grup ini.")

    status = "ON" if await _get_enabled(chat_id) else "OFF"

    # Jika reply ke user, tampilkan ringkasan cepat
    if m.reply_to_message and m.reply_to_message.from_user:
        u = m.reply_to_message.from_user
        doc = await _get_user_doc(chat_id, u.id)
        curr = _display_name(u.first_name, u.last_name, u.username)
        names = doc.get("names", [])
        unames = doc.get("usernames", [])
        text = [
            f"🛰 **Sangmata Status:** {status}",
            f"👤 **User:** {curr} (`{u.id}`)",
            f"📝 **Riwayat Nama ({len(names)}):** " + (", ".join(names[-10:]) if names else "-"),
            f"🏷 **Riwayat Username ({len(unames)}):** " + (", ".join('@' + x for x in unames[-10:]) if unames else "-"),
        ]
        return await m.reply_text("\n".join(text), disable_web_page_preview=True)

    return await m.reply_text(
        f"🛰 **Sangmata** untuk grup ini: **{status}**.\n"
        f"• `/sangmata on` — aktifkan\n"
        f"• `/sangmata off` — nonaktifkan\n"
        f"• Balas user, lalu kirim `/sangmata` untuk ringkasan riwayat."
    )


@app.on_message(filters.command(["names"]) & filters.group & ~BANNED_USERS)
async def names_cmd(_, m: Message):
    chat_id = m.chat.id
    target = None
    if m.reply_to_message and m.reply_to_message.from_user:
        target = m.reply_to_message.from_user
    elif len(m.command) >= 2:
        q = m.text.split(None, 1)[1].strip()
        if q.startswith("@"):
            q = q[1:]
        try:
            target = await app.get_users(q)
        except Exception:
            target = None
    if not target:
        return await m.reply_text("Balas pesan user atau sebut @username.\nContoh: `/names @someone`", quote=True)
    doc = await _get_user_doc(chat_id, target.id)
    hist = doc.get("names", [])
    if not hist:
        return await m.reply_text("Tidak ada riwayat nama yang tersimpan untuk user ini.")
    lines = "\n".join(f"{i+1}. {n}" for i, n in enumerate(hist[-50:]))
    return await m.reply_text(f"**Riwayat Nama ({len(hist)}):**\n{lines}")


@app.on_message(filters.command(["usernames"]) & filters.group & ~BANNED_USERS)
async def usernames_cmd(_, m: Message):
    chat_id = m.chat.id
    target = None
    if m.reply_to_message and m.reply_to_message.from_user:
        target = m.reply_to_message.from_user
    elif len(m.command) >= 2:
        q = m.text.split(None, 1)[1].strip()
        if q.startswith("@"):
            q = q[1:]
        try:
            target = await app.get_users(q)
        except Exception:
            target = None
    if not target:
        return await m.reply_text("Balas pesan user atau sebut @username.\nContoh: `/usernames @someone`", quote=True)
    doc = await _get_user_doc(chat_id, target.id)
    hist = doc.get("usernames", [])
    if not hist:
        return await m.reply_text("Tidak ada riwayat username yang tersimpan untuk user ini.")
    lines = "\n".join(f"{i+1}. @{u}" for i, u in enumerate(hist[-50:]))
    return await m.reply_text(f"**Riwayat Username ({len(hist)}):**\n{lines}")


# =========================
# Detector: jalan di semua pesan
# =========================
@app.on_message(filters.group & ~filters.service & ~BANNED_USERS)
async def sangmata_detector(_, m: Message):
    if not m.from_user or m.from_user.is_bot:
        return

    chat_id = m.chat.id
    if not await _get_enabled(chat_id):
        return

    u = m.from_user
    doc = await _get_user_doc(chat_id, u.id)

    first = u.first_name or None
    last = u.last_name or None
    uname = u.username or None

    # hitung perubahan
    changes = _compute_changes(doc, first, last, uname)

    # perbarui cache & history
    curr_display = _display_name(first, last, uname)
    doc["first_name"] = first
    doc["last_name"] = last
    doc["username"] = uname

    # riwayat tampilan nama
    doc["names"] = _push_unique_bounded(doc.get("names", []), curr_display, HISTORY_LIMIT)
    # riwayat username (tanpa @)
    if uname:
        doc["usernames"] = _push_unique_bounded(doc.get("usernames", []), uname, HISTORY_LIMIT)

    now = time.time()
    should_announce = (
        bool(changes) and (now - float(doc.get("last_announce_ts") or 0)) >= CHANGE_COOLDOWN_SEC
    )
    if should_announce:
        doc["last_announce_ts"] = now

    await _save_user_doc(doc)

    if should_announce:
        text = [
            "🛰 **Sangmata:** Perubahan terdeteksi",
            f"👤 {_display_name(first, last, uname)} (`{u.id}`)",
            *changes,
        ]
        try:
            await m.reply_text("\n".join(text), disable_web_page_preview=True)
        except Exception:
            pass


# Integrasi ke /help
__MODULE__ = "Sangmata"
__HELP__ = """
Pantau perubahan nama & username ala SangMata (per-grup, tersimpan di MongoDB codeBy:@K69661):

• `/sangmata on` / `/sangmata off` — aktif/nonaktifkan (admin)
• `/sangmata` — lihat status; balas user untuk ringkasan riwayat
• `/names` — riwayat nama (balas/mention)
• `/usernames` — riwayat username (balas/mention)

Catatan:
• Perubahan terdeteksi saat user KIRIM PESAN setelah mengganti data.
• Anti-spam notifikasi: cooldown {cooldown}s.
""".replace("{cooldown}", str(CHANGE_COOLDOWN_SEC))