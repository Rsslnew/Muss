# YukkiMusic/plugins/play/play.py
from __future__ import annotations

import random
import string
import traceback

from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, Message

import config
from config import BANNED_USERS, lyrical
from strings import command
from YukkiMusic import app
from YukkiMusic.platforms import apple, resso, saavn, soundcloud
from YukkiMusic.platforms import spotify as spotifyapi
from YukkiMusic.platforms import telegram, youtube
from YukkiMusic.utils import seconds_to_min, time_to_seconds
from YukkiMusic.utils.database import is_video_allowed
from YukkiMusic.utils.decorators.play import PlayWrapper
from YukkiMusic.utils.formatters import formats
from YukkiMusic.utils.inline.play import (
    livestream_markup,
    playlist_markup,
    slider_markup,
    track_markup,
)
from YukkiMusic.utils.inline.playlist import botplaylist_markup
from YukkiMusic.utils.logger import play_logs
from YukkiMusic.utils.stream.stream import stream


# ---------- Helpers ----------

def _os_hint(e: Exception) -> str:
    """Tambahkan hint khusus untuk OSError umum."""
    if not isinstance(e, OSError):
        return ""
    errno = getattr(e, "errno", None)
    if errno == 28:
        return " → Disk penuh (ENOSPC). Hapus file di 'downloads/' atau tambah ruang."
    if errno == 2:
        return " → File/dir tidak ditemukan (ENOENT). Pastikan path dan folder 'downloads/' ada."
    if errno == 13:
        return " → Permission denied (EACCES). Periksa izin folder/file."
    if errno == 24:
        return " → Terlalu banyak file terbuka (EMFILE). Naikkan `ulimit -n`."
    if errno == 32:
        return " → Broken pipe (EPIPE). Encoder mati/koneksi putus."
    if errno == 3:
        return " → No such process (ESRCH). Proses ffprobe/ffmpeg sudah mati."
    return ""


async def _reply_media_card(
    message: Message,
    photo_url: str | None,
    caption_text: str,
    buttons: list[list],
):
    """
    Kirim foto + caption + tombol.
    Jika gagal (URL gambar tidak valid/WEBPAGE_MEDIA_EMPTY), fallback ke reply_text.
    """
    photo = photo_url or config.YOUTUBE_IMG_URL or config.START_IMG_URL
    if not photo or not str(photo).startswith(("http://", "https://")):
        photo = "https://i.ytimg.com/img/no_thumbnail.jpg"

    try:
        return await message.reply_photo(
            photo=photo,
            caption=caption_text,
            reply_markup=InlineKeyboardMarkup(buttons),
        )
    except Exception:
        # Fallback aman (tanpa media)
        return await message.reply_text(
            caption_text,
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True,
        )


def _short_caption_title_duration(title: str, duration_min: str | None) -> str:
    """Caption singkat agar aman (hindari MEDIA_CAPTION_TOO_LONG)."""
    title = (title or "Unknown").strip()
    if len(title) > 80:
        title = title[:77] + "..."
    dm = duration_min or "-"
    return f"**{title}**\n🕒 {dm}"


# ---------- Command Handler ----------

@app.on_message(
    command("PLAY_COMMAND", prefixes=["/", "!", "%", ",", "@", "#"])
    & filters.group
    & ~BANNED_USERS
)
@PlayWrapper
async def play_commnd(
    client,
    message: Message,
    _,
    chat_id,
    video,
    channel,
    playmode,
    url,
    fplay,
):
    mystic = await message.reply_text(
        _["play_2"].format(channel) if channel else _["play_1"]
    )

    plist_id = None
    slider = None
    plist_type = None
    spotify = None
    user_id = message.from_user.id
    user_name = message.from_user.mention

    audio_telegram = (
        (message.reply_to_message.audio or message.reply_to_message.voice)
        if message.reply_to_message
        else None
    )
    video_telegram = (
        (message.reply_to_message.video or message.reply_to_message.document)
        if message.reply_to_message
        else None
    )

    # ----- Reply: AUDIO -----
    if audio_telegram:
        try:
            if audio_telegram.file_size > config.TG_AUDIO_FILESIZE_LIMIT:
                return await mystic.edit_text(_["play_5"])
            duration_min = seconds_to_min(audio_telegram.duration)
            if audio_telegram.duration > config.DURATION_LIMIT:
                return await mystic.edit_text(
                    _["play_6"].format(config.DURATION_LIMIT_MIN, duration_min)
                )
            file_path = await telegram.get_filepath(audio=audio_telegram)
            if await telegram.download(_, message, mystic, file_path):
                message_link = await telegram.get_link(message)
                file_name = await telegram.get_filename(audio_telegram, audio=True)
                dur = await telegram.get_duration(audio_telegram)
                details = {
                    "title": file_name,
                    "link": message_link,
                    "path": file_path,
                    "dur": dur,
                }
                await stream(
                    _,
                    mystic,
                    user_id,
                    details,
                    chat_id,
                    user_name,
                    message.chat.id,
                    streamtype="telegram",
                    forceplay=fplay,
                )
                await mystic.delete()
            return
        except Exception as e:
            err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
            return await mystic.edit_text(err)

    # ----- Reply: VIDEO -----
    if video_telegram:
        try:
            if not await is_video_allowed(message.chat.id):
                return await mystic.edit_text(_["play_3"])
            if message.reply_to_message.document:
                try:
                    ext = (video_telegram.file_name or "").split(".")[-1]
                    if ext.lower() not in formats:
                        return await mystic.edit_text(
                            _["play_8"].format(" | ".join(formats))
                        )
                except Exception:
                    return await mystic.edit_text(
                        _["play_8"].format(" | ".join(formats))
                    )
            if video_telegram.file_size > config.TG_VIDEO_FILESIZE_LIMIT:
                return await mystic.edit_text(_["play_9"])

            file_path = await telegram.get_filepath(video=video_telegram)
            if await telegram.download(_, message, mystic, file_path):
                message_link = await telegram.get_link(message)
                file_name = await telegram.get_filename(video_telegram)
                dur = await telegram.get_duration(video_telegram)
                details = {
                    "title": file_name,
                    "link": message_link,
                    "path": file_path,
                    "dur": dur,
                }
                await stream(
                    _,
                    mystic,
                    user_id,
                    details,
                    chat_id,
                    user_name,
                    message.chat.id,
                    video=True,
                    streamtype="telegram",
                    forceplay=fplay,
                )
                await mystic.delete()
            return
        except Exception as e:
            err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
            return await mystic.edit_text(err)

    # ----- URL or Query -----
    try:
        if url:
            # --- YOUTUBE URL ---
            if await youtube.exists(url):
                if "playlist" in url:
                    try:
                        details = await youtube.playlist(
                            url,
                            config.PLAYLIST_FETCH_LIMIT,
                        )
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "playlist"
                    plist_type = "yt"
                    if "&" in url:
                        plist_id = (url.split("=")[1]).split("&")[0]
                    else:
                        plist_id = url.split("=")[1]
                    img = config.PLAYLIST_IMG_URL
                    cap = _["play_10"]
                elif "https://youtu.be" in url:
                    videoid = url.split("/")[-1].split("?")[0]
                    details, track_id = await youtube.track(
                        f"https://www.youtube.com/watch?v={videoid}"
                    )
                    streamtype = "youtube"
                    img = details.get("thumb")
                    cap = _short_caption_title_duration(
                        details.get("title", ""), details.get("duration_min")
                    )
                else:
                    try:
                        details, track_id = await youtube.track(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "youtube"
                    img = details.get("thumb")
                    cap = _short_caption_title_duration(
                        details.get("title", ""), details.get("duration_min")
                    )

            # --- SPOTIFY URL ---
            elif await spotifyapi.valid(url):
                spotify = True
                if not config.SPOTIFY_CLIENT_ID and not config.SPOTIFY_CLIENT_SECRET:
                    return await mystic.edit_text(
                        "This Bot can't play spotify tracks and playlist, please contact my owner and ask him to add Spotify player."
                    )
                if "track" in url:
                    try:
                        details, track_id = await spotifyapi.track(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "youtube"
                    img = details.get("thumb")
                    cap = _short_caption_title_duration(
                        details.get("title", ""), details.get("duration_min")
                    )
                elif "playlist" in url:
                    try:
                        details, plist_id = await spotifyapi.playlist(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "playlist"
                    plist_type = "spplay"
                    img = config.SPOTIFY_PLAYLIST_IMG_URL
                    cap = _["play_12"].format(message.from_user.first_name)
                elif "album" in url:
                    try:
                        details, plist_id = await spotifyapi.album(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "playlist"
                    plist_type = "spalbum"
                    img = config.SPOTIFY_ALBUM_IMG_URL
                    cap = _["play_12"].format(message.from_user.first_name)
                elif "artist" in url:
                    try:
                        details, plist_id = await spotifyapi.artist(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "playlist"
                    plist_type = "spartist"
                    img = config.SPOTIFY_ARTIST_IMG_URL
                    cap = _["play_12"].format(message.from_user.first_name)
                else:
                    return await mystic.edit_text(_["play_17"])

            # --- APPLE MUSIC URL ---
            elif await apple.valid(url):
                if "album" in url:
                    try:
                        details, track_id = await apple.track(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "youtube"
                    img = details.get("thumb")
                    cap = _short_caption_title_duration(
                        details.get("title", ""), details.get("duration_min")
                    )
                elif "playlist" in url:
                    spotify = True
                    try:
                        details, plist_id = await apple.playlist(url)
                    except Exception:
                        return await mystic.edit_text(_["play_3"])
                    streamtype = "playlist"
                    plist_type = "apple"
                    # Jangan pakai 'img = url' (bikin WEBPAGE_MEDIA_EMPTY), pakai gambar aman:
                    img = config.SPOTIFY_PLAYLIST_IMG_URL or config.PLAYLIST_IMG_URL
                    cap = _["play_13"].format(message.from_user.first_name)
                else:
                    return await mystic.edit_text(_["play_16"])

            # --- RESSO URL ---
            elif await resso.valid(url):
                try:
                    details, track_id = await resso.track(url)
                except Exception:
                    return await mystic.edit_text(_["play_3"])
                streamtype = "youtube"
                img = details.get("thumb")
                cap = _short_caption_title_duration(
                    details.get("title", ""), details.get("duration_min")
                )

            # --- SAAVN URL ---
            elif await saavn.valid(url):
                if "shows" in url:
                    return await mystic.edit_text(_["saavn_1"])

                elif await saavn.is_song(url):
                    try:
                        file_path, details = await saavn.download(url)
                    except Exception:
                        traceback.print_exc()
                        return await mystic.edit_text(_["play_3"])
                    duration_sec = details["duration_sec"]
                    streamtype = "saavn_track"
                    if duration_sec > config.DURATION_LIMIT:
                        return await mystic.edit_text(
                            _["play_6"].format(
                                config.DURATION_LIMIT_MIN,
                                details["duration_min"],
                            )
                        )
                elif await saavn.is_playlist(url):
                    try:
                        details = await saavn.playlist(
                            url, limit=config.PLAYLIST_FETCH_LIMIT
                        )
                        streamtype = "saavn_playlist"
                    except Exception:
                        traceback.print_exc()
                        return await mystic.edit_text(_["play_3"])
                    if len(details) == 0:
                        return await mystic.edit_text(_["play_3"])

                # langsung stream untuk Saavn (track/playlist)
                try:
                    await stream(
                        _,
                        mystic,
                        user_id,
                        details,
                        chat_id,
                        user_name,
                        message.chat.id,
                        streamtype=streamtype,
                        forceplay=fplay,
                    )
                except Exception as e:
                    err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
                    return await mystic.edit_text(err)
                await mystic.delete()
                return

            # --- SOUNDCLOUD URL ---
            elif await soundcloud.valid(url):
                try:
                    details, track_path = await soundcloud.download(url)
                except Exception:
                    return await mystic.edit_text(_["play_3"])
                duration_sec = details["duration_sec"]
                if duration_sec > config.DURATION_LIMIT:
                    return await mystic.edit_text(
                        _["play_6"].format(
                            config.DURATION_LIMIT_MIN,
                            details["duration_min"],
                        )
                    )
                try:
                    await stream(
                        _,
                        mystic,
                        user_id,
                        details,
                        chat_id,
                        user_name,
                        message.chat.id,
                        streamtype="soundcloud",
                        forceplay=fplay,
                    )
                except Exception as e:
                    err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
                    return await mystic.edit_text(err)
                await mystic.delete()
                return

            # --- M3U8 / INDEX URL ---
            else:
                if not await telegram.is_streamable_url(url):
                    return await mystic.edit_text(_["play_19"])

                await mystic.edit_text(_["str_2"])
                try:
                    await stream(
                        _,
                        mystic,
                        message.from_user.id,
                        url,
                        chat_id,
                        message.from_user.first_name,
                        message.chat.id,
                        video=video,
                        streamtype="index",
                        forceplay=fplay,
                    )
                except Exception as e:
                    err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
                    return await mystic.edit_text(err)
                await play_logs(message, streamtype="M3u8 or Index Link")
                return

        # --- TANPA URL: Query teks ---
        else:
            if len(message.command) < 2:
                buttons = botplaylist_markup(_)
                return await mystic.edit_text(
                    _["playlist_1"],
                    reply_markup=InlineKeyboardMarkup(buttons),
                )
            slider = True
            query = message.text.split(None, 1)[1]
            if "-v" in query:
                query = query.replace("-v", "")
            try:
                details, track_id = await youtube.track(query)
            except Exception:
                return await mystic.edit_text(_["play_3"])
            streamtype = "youtube"

        # ================== Direct Play Mode ==================
        if str(playmode) == "Direct" and not plist_type:
            # live?
            if not details.get("duration_min"):
                buttons = livestream_markup(
                    _,
                    track_id,
                    user_id,
                    "v" if video else "a",
                    "c" if channel else "g",
                    "f" if fplay else "d",
                )
                return await mystic.edit_text(
                    _["play_15"], reply_markup=InlineKeyboardMarkup(buttons)
                )

            # duration check
            duration_sec = time_to_seconds(details["duration_min"])
            if duration_sec > config.DURATION_LIMIT:
                return await mystic.edit_text(
                    _["play_6"].format(
                        config.DURATION_LIMIT_MIN,
                        details["duration_min"],
                    )
                )

            # jalankan stream langsung
            try:
                await stream(
                    _,
                    mystic,
                    user_id,
                    details,
                    chat_id,
                    user_name,
                    message.chat.id,
                    video=video,
                    streamtype=streamtype,
                    spotify=spotify,
                    forceplay=fplay,
                )
            except Exception as e:
                err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
                return await mystic.edit_text(err)
            await mystic.delete()
            return await play_logs(message, streamtype=streamtype)

        # ================== Bukan Direct (Slider / Playlist Card) ==================
        else:
            if plist_type:
                ran_hash = "".join(
                    random.choices(string.ascii_uppercase + string.digits, k=10)
                )
                lyrical[ran_hash] = plist_id
                buttons = playlist_markup(
                    _,
                    ran_hash,
                    message.from_user.id,
                    plist_type,
                    "c" if channel else "g",
                    "f" if fplay else "d",
                )
                await mystic.delete()
                await _reply_media_card(
                    message,
                    img,
                    cap,
                    buttons,
                )
                return await play_logs(message, streamtype=f"Playlist : {plist_type}")
            else:
                if slider:
                    buttons = slider_markup(
                        _,
                        track_id,
                        message.from_user.id,
                        query,
                        0,
                        "c" if channel else "g",
                        "f" if fplay else "d",
                    )
                    await mystic.delete()
                    cap = _short_caption_title_duration(
                        details.get("title", ""), details.get("duration_min")
                    )
                    await _reply_media_card(
                        message,
                        details.get("thumb"),
                        cap,
                        buttons,
                    )
                    return await play_logs(message, streamtype="Searched on Youtube")
                else:
                    buttons = track_markup(
                        _,
                        track_id,
                        message.from_user.id,
                        "c" if channel else "g",
                        "f" if fplay else "d",
                    )
                    await mystic.delete()
                    await _reply_media_card(
                        message,
                        img,
                        cap,
                        buttons,
                    )
                    return await play_logs(message, streamtype="URL Searched Inline")

    except Exception as e:
        traceback.print_exc()
        err = _["general_3"].format(f"{type(e).__name__}: {e}{_os_hint(e)}")
        return await mystic.edit_text(err)