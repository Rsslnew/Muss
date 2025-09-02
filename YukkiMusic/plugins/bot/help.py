import logging
import traceback
from math import ceil

from pyrogram import filters, types
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BANNED_USERS, START_IMG_URL
from strings import command, get_string
from YukkiMusic import HELPABLE, app
from YukkiMusic.utils.database import get_lang, is_commanddelete_on
from YukkiMusic.utils.decorators.language import LanguageStart
from YukkiMusic.utils.inline.help import private_help_panel

COLUMN_SIZE = 3   # jumlah baris per halaman
NUM_COLUMNS = 3   # jumlah kolom per baris
CAPTION_MAX = 1024
TEXT_MAX = 4096

logger = logging.getLogger(__name__)


async def _safe_edit_or_send_help(msg: Message, text: str, buttons) -> None:
    """Edit caption bila pendek, kalau kepanjangan kirim pesan teks baru.
    Juga handle edit_text untuk pesan non-media (limit 4096).
    """
    markup = InlineKeyboardMarkup(buttons) if not isinstance(buttons, InlineKeyboardMarkup) else buttons
    try:
        is_media = any([msg.photo, msg.video, msg.document, msg.animation, msg.sticker])
        if is_media:
            if len(text) <= CAPTION_MAX:
                await msg.edit_caption(text, reply_markup=markup, disable_web_page_preview=True)
            else:
                # caption terlalu panjang → hapus media & kirim pesan teks biasa
                chat_id = msg.chat.id
                await msg.delete()
                await app.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True)
        else:
            if len(text) <= TEXT_MAX:
                await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
            else:
                # potong jadi beberapa pesan
                await msg.edit_text(text[:TEXT_MAX], reply_markup=markup, disable_web_page_preview=True)
                rest = text[TEXT_MAX:]
                while rest:
                    chunk = rest[:TEXT_MAX]
                    rest = rest[TEXT_MAX:]
                    await app.send_message(msg.chat.id, chunk, disable_web_page_preview=True)
    except Exception:
        # fallback terakhir
        await app.send_message(msg.chat.id, text, reply_markup=markup, disable_web_page_preview=True)


async def paginate_modules(page_n: int, chat_id: int, close: bool = False) -> InlineKeyboardMarkup:
    lang = await get_lang(chat_id)
    string = get_string(lang)

    # Tombol helper berasal dari *_HELPER di strings/langs
    helper_buttons = [
        InlineKeyboardButton(
            text=helper_key.replace("_HELPER", "").title(),
            callback_data=f"help_helper({helper_key}:{page_n}:{int(close)})",
        )
        for helper_key in sorted(string.keys())
        if helper_key.endswith("_HELPER")
    ]

    # Tombol module dari HELPABLE
    module_buttons = [
        InlineKeyboardButton(
            x.__MODULE__,
            callback_data=f"help_module({x.__MODULE__.lower()}:{page_n}:{int(close)})",
        )
        for x in sorted(HELPABLE.values(), key=lambda m: m.__MODULE__.lower())
    ]

    all_buttons = helper_buttons + module_buttons
    pairs = [all_buttons[i:i + NUM_COLUMNS] for i in range(0, len(all_buttons), NUM_COLUMNS)]
    max_num_pages = ceil(len(pairs) / COLUMN_SIZE) if pairs else 1
    modulo_page = page_n % max_num_pages

    navigation_buttons = [
        InlineKeyboardButton(
            "❮",
            callback_data=f"help_prev({(modulo_page - 1) if modulo_page > 0 else (max_num_pages - 1)}:{int(close)})",
        ),
        InlineKeyboardButton(
            "close" if close else "Back",
            # FIX: konsisten pakai settings_back_helper (dengan underscore)
            callback_data="close" if close else "settings_back_helper",
        ),
        InlineKeyboardButton(
            "❯",
            callback_data=f"help_next({modulo_page + 1}:{int(close)})",
        ),
    ]

    if len(pairs) > COLUMN_SIZE:
        page_slice = pairs[modulo_page * COLUMN_SIZE: COLUMN_SIZE * (modulo_page + 1)]
        page_slice.append(navigation_buttons)
        pairs = page_slice
    else:
        pairs.append(
            [
                InlineKeyboardButton(
                    "close" if close else "Back",
                    callback_data="close" if close else "settings_back_helper",
                )
            ]
        )

    return InlineKeyboardMarkup(pairs)


@app.on_message(command("HELP_COMMAND") & filters.private & ~BANNED_USERS)
@app.on_callback_query(filters.regex("settings_back_helper") & ~BANNED_USERS)
async def helper_private(client: app, update: types.Message | types.CallbackQuery):
    is_callback = isinstance(update, types.CallbackQuery)
    if is_callback:
        try:
            await update.answer()
        except Exception:
            pass
        chat_id = update.message.chat.id
        language = await get_lang(chat_id)
        _ = get_string(language)
        keyboard = await paginate_modules(0, chat_id, close=False)
        # gunakan helper aman
        await _safe_edit_or_send_help(update.message, _["help_1"], keyboard)
    else:
        chat_id = update.chat.id
        if await is_commanddelete_on(chat_id):
            try:
                await update.delete()
            except Exception:
                pass
        language = await get_lang(chat_id)
        _ = get_string(language)
        keyboard = await paginate_modules(0, chat_id, close=True)
        if START_IMG_URL:
            await update.reply_photo(
                photo=START_IMG_URL,
                caption=_["help_1"],
                reply_markup=keyboard,
            )
        else:
            await update.reply_text(
                text=_["help_1"],
                reply_markup=keyboard,
            )


@app.on_message(command("HELP_COMMAND") & filters.group & ~BANNED_USERS)
@LanguageStart
async def help_com_group(client, message: Message, _):
    keyboard = private_help_panel(_)
    await message.reply_text(_["help_2"], reply_markup=InlineKeyboardMarkup(keyboard))


@app.on_callback_query(filters.regex(r"help_(\w+)\(([\w:]+)\)"))
async def help_button(client, query):
    pattern_match = query.matches[0]
    key = pattern_match.group(1).lower()
    language = await get_lang(query.message.chat.id)
    _ = get_string(language)
    top_text = _["help_1"]

    if key == "module":
        module, prev_page_num, close = pattern_match.group(2).split(":")
        prev_page_num = int(prev_page_num)
        close = bool(int(close))

        if module not in HELPABLE:
            await query.answer("Module not found.", show_alert=True)
            return

        text = HELPABLE[module].__HELP__
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="↪️ Back",
                        callback_data=f"help_prev({prev_page_num}:{int(close)})",
                    ),
                    InlineKeyboardButton(text="🔄 Close", callback_data="close"),
                ]
            ]
        )
        await _safe_edit_or_send_help(query.message, text, kb)

    elif key == "prev":
        curr_page, close = pattern_match.group(2).split(":")
        curr_page = int(curr_page)
        close = bool(int(close))
        kb = await paginate_modules(curr_page, query.message.chat.id, close=close)
        await _safe_edit_or_send_help(query.message, top_text, kb)

    elif key == "next":
        next_page, close = pattern_match.group(2).split(":")
        next_page = int(next_page)
        close = bool(int(close))
        kb = await paginate_modules(next_page, query.message.chat.id, close=close)
        await _safe_edit_or_send_help(query.message, top_text, kb)

    elif key == "helper":
        helper_key, page_n, close = pattern_match.group(2).split(":")
        page_n = int(page_n)
        close = bool(int(close))
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="↪️ Back",
                        callback_data=f"help_prev({page_n}:{int(close)})",
                    ),
                    InlineKeyboardButton(text="🔄 Close", callback_data="close"),
                ]
            ]
        )
        try:
            await _safe_edit_or_send_help(query.message, _[helper_key], kb)
        except Exception:
            traceback.print_exc()
            await query.answer("No help text found.", show_alert=True)

    try:
        await client.answer_callback_query(query.id)
    except Exception:
        pass