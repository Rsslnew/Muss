from pyrogram.types import InlineKeyboardButton

# GITHUB_REPO DIHAPUS: tak dipakai lagi di start panel
from config import SUPPORT_CHANNEL, SUPPORT_GROUP
from YukkiMusic import app


def start_pannel(_):
    """Keyboard untuk /start di grup/PM (tanpa tombol Repo)."""
    buttons = [
        [
            InlineKeyboardButton(
                text=_["S_B_1"],  # Panduan & Perintah
                url=f"https://t.me/{app.username}?start=help",
            ),
            InlineKeyboardButton(
                text=_["S_B_2"],  # Pengaturan
                callback_data="settings_helper",
            ),
        ],
    ]

    # Baris tombol Support (opsional, kalau diset di config)
    if SUPPORT_CHANNEL and SUPPORT_GROUP:
        buttons.append([InlineKeyboardButton(text=_["S_B_4"],
                                             url=f"{SUPPORT_CHANNEL}"),
                        InlineKeyboardButton(text=_["S_B_3"],
                                             url=f"{SUPPORT_GROUP}"),
                        ])
    else:
        if SUPPORT_CHANNEL:
            buttons.append([InlineKeyboardButton(
                text=_["S_B_4"], url=f"{SUPPORT_CHANNEL}")])
        if SUPPORT_GROUP:
            buttons.append(
                [InlineKeyboardButton(text=_["S_B_3"], url=f"{SUPPORT_GROUP}")]
            )

    return buttons


def private_panel(_, BOT_USERNAME, OWNER: int | None = None):
    """Keyboard untuk /start di PM (tanpa tombol Repo)."""
    buttons = [[InlineKeyboardButton(
        text=_["S_B_8"], callback_data="settings_back_helper")], ]

    # Baris tombol Support (opsional)
    if SUPPORT_CHANNEL and SUPPORT_GROUP:
        buttons.append([InlineKeyboardButton(text=_["S_B_4"],
                                             url=f"{SUPPORT_CHANNEL}"),
                        InlineKeyboardButton(text=_["S_B_3"],
                                             url=f"{SUPPORT_GROUP}"),
                        ])
    else:
        if SUPPORT_CHANNEL:
            buttons.append([InlineKeyboardButton(
                text=_["S_B_4"], url=f"{SUPPORT_CHANNEL}")])
        if SUPPORT_GROUP:
            buttons.append(
                [InlineKeyboardButton(text=_["S_B_3"], url=f"{SUPPORT_GROUP}")]
            )

    # Tambahkan ke grup
    buttons.append(
        [
            InlineKeyboardButton(
                text=_["S_B_5"],
                url=f"https://t.me/{BOT_USERNAME}?startgroup=true",
            )
        ]
    )

    # Tombol Pembuat (jika OWNER tersedia)
    if OWNER:
        buttons.append([InlineKeyboardButton(text=_["S_B_7"], user_id=OWNER)])

    # Tombol Bahasa
    buttons.append([InlineKeyboardButton(
        text=_["ST_B_6"], callback_data="LG")])

    return buttons
