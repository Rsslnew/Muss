# plugins/tools/sangmata.py
import time
from typing import Optional, List, Tuple

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import Message
from motor.motor_asyncio import AsyncIOMotorClient

from YukkiMusic import app
from config import MONGO_DB_URI, BANNED_USERS

# =========================
# Konfigurasi
# =========================
DB_NAME = "AcXMusic"
COL_CHATS = "sangmata_chats"
COL_USERS = "sangmata_users"

HISTORY_LIMIT = 25
CHANGE_COOLDOWN_SEC = 180
RUN_GROUP = 100  # jalankan PALING BELAKANG

# =========================
# Mongo
# =========================
_client = AsyncIOMotorClient(MONGO_DB_URI)
_db = _client[DB_NAME]
_chats = _db[COL_CHATS]
_users = _db[COL_USERS]
_indexes_ready = False

async def _ensure_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    await _chats.create_index("chat_id", unique=True)
    await _users.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _indexes_ready = True

# =========================
# Helpers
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
    return f"{name} (@{username})" if username else name

async def _get_enabled(chat_id: int) -> bool:
    await _ensure_indexes()
    doc = await _chats.find_one({"chat_id": chat_id})
    return bool(doc.get("enabled", True)) if doc else True  # default ON

async def _set_enabled(chat_id: int, enabled: bool) -> None:
    await _ensure_indexes()
    await _chats.update_one({"chat_id": chat_id}, {"$set": {"enabled": enabled}}, upsert=True)

async def _get_user_doc(chat_id: int, user_id: int) -> dict:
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
        "names": [],
        "usernames": [],
        "last_announce_ts": 0.0,
    }
    await _users.insert_one(base)
    return base

async def _save_user_doc(doc: dict) -> None:
    await _ensure_indexes()
    doc = dict(doc)
    chat_id = doc.pop("chat_id")
    user_id = doc.pop("user_id")
    await _users.update_one({"chat_id": chat_id, "user_id": user_id}, {"$set": doc}, upsert=True)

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
    if value and (not lst or lst[-1] != value):
        lst.append(value)
        if len(lst) > limit:
            lst[:] = lst[-limit:]
    return lst

# Cache ringan untuk menghindari I/O Mongo tiap pesan
_cache: dict[Tuple[int, int], Tuple[Optional[str], Optional[str], Optional[str]]] = {}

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
    target = m.reply_to_message.from_user if (m.reply_to_message and m.reply_to_message.from_user) else None
    if not target:
        return await m.reply_text("Balas pesan user lalu kirim `/names`.", quote=True)
    doc = await _get_user_doc(chat_id, target.id)
    hist = doc.get("names", [])
    if not hist:
        return await m.reply_text("Tidak ada riwayat nama yang tersimpan.")
    lines = "\n".join(f"{i+1}. {n}" for i, n in enumerate(hist[-50:]))
    return await m.reply_text(f"**Riwayat Nama ({len(hist)}):**\n{lines}")

@app.on_message(filters.command(["usernames"]) & filters.group & ~BANNED_USERS)
async def usernames_cmd(_, m: Message):
    chat_id = m.chat.id
    target = m.reply_to_message.from_user if (m.reply_to_message and m.reply_to_message.from_user) else None
    if not target:
        return await m.reply_text("Balas pesan user lalu kirim `/usernames`.", quote=True)
    doc = await _get_user_doc(chat_id, target.id)
    hist = doc.get("usernames", [])
    if not hist:
        return await m.reply_text("Tidak ada riwayat username yang tersimpan.")
    lines = "\n".join(f"{i+1}. @{u}" for i, u in enumerate(hist[-50:]))
    return await m.reply_text(f"**Riwayat Username ({len(hist)}):**\n{lines}")

# =========================
# Detector – aman (tidak ganggu command)
# =========================
@app.on_message(
    filters.group
    & ~filters.service
    & ~filters.via_bot
    & ~filters.command("")   # <<< JANGAN proses /command
    & ~BANNED_USERS,
    group=RUN_GROUP
)
async def sangmata_detector(_, m: Message):
    try:
        if not m.from_user or m.from_user.is_bot:
            return
        chat_id = m.chat.id
        if not await _get_enabled(chat_id):
            return

        u = m.from_user
        first, last, uname = (u.first_name or None), (u.last_name or None), (u.username or None)

        # short-circuit pakai cache
        k = (chat_id, u.id)
        triple = (first, last, uname)
        if _cache.get(k) == triple:
            return
        _cache[k] = triple

        doc = await _get_user_doc(chat_id, u.id)
        changes = _compute_changes(doc, first, last, uname)

        # update doc
        curr_display = _display_name(first, last, uname)
        doc["first_name"], doc["last_name"], doc["username"] = first, last, uname
        doc["names"] = _push_unique_bounded(doc.get("names", []), curr_display, HISTORY_LIMIT)
        if uname:
            doc["usernames"] = _push_unique_bounded(doc.get("usernames", []), uname, HISTORY_LIMIT)

        now = time.time()
        should_announce = bool(changes) and (now - float(doc.get("last_announce_ts") or 0)) >= CHANGE_COOLDOWN_SEC
        if should_announce:
            doc["last_announce_ts"] = now

        # simpan hanya bila ada perubahan atau pertama kali
        if changes or not doc.get("_id"):
            await _save_user_doc(doc)

        if should_announce:
            text = ["🛰 **Sangmata:** Perubahan terdeteksi",
                    f"👤 {_display_name(first, last, uname)} (`{u.id}`)"]
            text += changes
            await m.reply_text("\n".join(text), disable_web_page_preview=True)
    except Exception:
        # jangan biarkan error memutus handler lain
        return

__MODULE__ = "Sangmata"
__HELP__ = f"""
Pantau perubahan nama & username ala SangMata (per-grup, tersimpan di MongoDB):

• `/sangmata on` / `/sangmata off` — aktif/nonaktifkan (admin)
• `/sangmata` — lihat status; balas user untuk ringkasan riwayat
• `/names` — riwayat nama (balas user)
• `/usernames` — riwayat username (balas user)

Catatan:
• CodeBY : @K69661
• Perubahan terdeteksi saat user mengirim pesan setelah ganti data.
• Anti-spam notifikasi: cooldown {CHANGE_COOLDOWN_SEC}s.
"""