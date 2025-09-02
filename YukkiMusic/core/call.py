import asyncio
import json
import logging
import os
import traceback

from ntgcalls import TelegramServerError
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    ChannelsTooMuch,
    ChatAdminRequired,
    FloodWait,
    InviteRequestSent,
    UserAlreadyParticipant,
    UserNotParticipant,
)
from pyrogram.types import InlineKeyboardMarkup
from pytgcalls import PyTgCalls, filters
from pytgcalls.exceptions import NoActiveGroupCall
from pytgcalls.types import (
    ChatUpdate,
    GroupCallConfig,
    MediaStream,
    StreamEnded,
)

import config
from strings import get_string
from YukkiMusic import app, userbot
from YukkiMusic.core.userbot import assistants
from YukkiMusic.misc import db
from YukkiMusic.platforms import saavn, youtube
from YukkiMusic.utils import fallback
from YukkiMusic.utils.database import (
    add_active_chat,
    add_active_video_chat,
    get_active_chats,
    get_assistant,
    get_audio_bitrate,
    get_lang,
    get_loop,
    get_video_bitrate,
    group_assistant,
    music_on,
    remove_active_chat,
    remove_active_video_chat,
    set_assistant,
    set_loop,
)
from YukkiMusic.utils.exceptions import AssistantErr
from YukkiMusic.utils.inline.play import stream_markup, telegram_markup
from YukkiMusic.utils.stream.autoclear import auto_clean
from YukkiMusic.utils.thumbnails import gen_thumb

logger = logging.getLogger(__name__)
links = {}  # cache invite link per chat_id


async def _clear_(chat_id: int):
    popped = db.pop(chat_id, None)
    if popped:
        await auto_clean(popped)
    db[chat_id] = []
    await remove_active_video_chat(chat_id)
    await remove_active_chat(chat_id)
    await set_loop(chat_id, 0)


def _media_stream_audio(path: str, ap=None, ffmpeg_parameters: str | None = None) -> MediaStream:
    """Bangun MediaStream audio-only; jangan set audio_parameters kalau None."""
    kwargs = {}
    if ap is not None:
        kwargs["audio_parameters"] = ap
    if ffmpeg_parameters:
        kwargs["ffmpeg_parameters"] = ffmpeg_parameters
    kwargs["video_flags"] = MediaStream.Flags.IGNORE
    return MediaStream(path, **kwargs)


def _media_stream_video(path: str, ap=None, vp=None, ffmpeg_parameters: str | None = None) -> MediaStream:
    """Bangun MediaStream video; parameter opsional jika None."""
    kwargs = {}
    if ap is not None:
        kwargs["audio_parameters"] = ap
    if vp is not None:
        kwargs["video_parameters"] = vp
    if ffmpeg_parameters:
        kwargs["ffmpeg_parameters"] = ffmpeg_parameters
    return MediaStream(path, **kwargs)


def _media_stream_image_audio(image: str, audio_path: str, ap=None, vp=None) -> MediaStream:
    """Bangun MediaStream gambar+audio (untuk PRIVATE_BOT_MODE)."""
    kwargs = {}
    if ap is not None:
        kwargs["audio_parameters"] = ap
    if vp is not None:
        kwargs["video_parameters"] = vp
    return MediaStream(image, audio_path=audio_path, **kwargs)


class Call:
    def __init__(self):
        self.calls = []
        for client in userbot.clients:
            self.calls.append(PyTgCalls(client, cache_duration=100))
        # set untuk menandai sesi yang baru saja memainkan silence fallback
        self.silence_sessions = set()

    # =========================
    # Helpers: safe ffprobe play
    # =========================
    async def _ensure_silence_file(self) -> str:
        """
        Pastikan ada file audio hening (8 detik) untuk fallback ffprobe.
        """
        path = os.path.join("cache", "silence.ogg")
        os.makedirs("cache", exist_ok=True)
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-f", "lavfi",
                "-i", "anullsrc=cl=mono:r=48000",
                "-t", "8",  # sedikit lebih lama agar tidak 'kedip'
                "-acodec", "libopus",
                "-b:a", "64k",
                "-y", path,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        return path

    async def _safe_play(
        self,
        assistant_or_client,
        chat_id: int,
        stream: MediaStream,
        call_config: GroupCallConfig,
        audio_params=None,
        alt_audio_path: str | None = None,
    ):
        """
        Coba play stream. Jika ffprobe error:
          1) Jika alt_audio_path ada (kasus stream video), auto-downgrade ke AUDIO-only.
          2) Jika masih gagal, play SILENCE dan tandai agar stream_end pertama diabaikan.
        """
        try:
            return await assistant_or_client.play(chat_id, stream, config=call_config)
        except (json.JSONDecodeError, ProcessLookupError):
            # diam saja; lanjut ke fallback
            pass

        # 1) Downgrade ke AUDIO kalau disediakan (biasanya untuk stream video)
        if alt_audio_path:
            try:
                if audio_params is not None:
                    alt_stream = MediaStream(
                        alt_audio_path,
                        audio_parameters=audio_params,
                        video_flags=MediaStream.Flags.IGNORE,
                    )
                else:
                    alt_stream = MediaStream(
                        alt_audio_path,
                        video_flags=MediaStream.Flags.IGNORE,
                    )
                return await assistant_or_client.play(chat_id, alt_stream, config=call_config)
            except Exception:
                # lanjut ke silence
                pass

        # 2) Fallback ke silence
        try:
            fallback_path = await self._ensure_silence_file()
            if audio_params is not None:
                silent_stream = MediaStream(
                    fallback_path,
                    audio_parameters=audio_params,
                    video_flags=MediaStream.Flags.IGNORE,
                )
            else:
                silent_stream = MediaStream(
                    fallback_path,
                    video_flags=MediaStream.Flags.IGNORE,
                )
            # tandai: abaikan stream_end pertama dari silence
            self.silence_sessions.add(chat_id)
            return await assistant_or_client.play(chat_id, silent_stream, config=call_config)
        except Exception:
            traceback.print_exc()
            raise

    # ==============
    # Basic controls
    # ==============
    async def pause_stream(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        await assistant.pause(chat_id)

    async def resume_stream(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        await assistant.resume(chat_id)

    async def mute_stream(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        await assistant.mute(chat_id)

    async def unmute_stream(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        await assistant.unmute(chat_id)

    async def leave_call(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        await assistant.leave_call(chat_id)

    async def stop_stream(self, chat_id: int):
        try:
            await _clear_(chat_id)
            await self.leave_call(chat_id)
        except Exception:
            pass

    async def force_stop_stream(self, chat_id: int):
        assistant = await group_assistant(self, chat_id)
        try:
            check = db.get(chat_id)
            check.pop(0)
        except Exception:
            pass
        await remove_active_video_chat(chat_id)
        await remove_active_chat(chat_id)
        try:
            await assistant.leave_call(chat_id)
        except Exception:
            pass

    async def skip_stream(
        self,
        chat_id: int,
        link: str,
        video: bool | str = None,
        image: bool | str = None,
    ):
        assistant = await group_assistant(self, chat_id)
        ap = await get_audio_bitrate(chat_id)
        vp = await get_video_bitrate(chat_id)
        call_config = GroupCallConfig(auto_start=False)

        if video:
            stream = _media_stream_video(link, ap=ap, vp=vp)
            await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap, alt_audio_path=link)
        elif image and config.PRIVATE_BOT_MODE:
            stream = _media_stream_image_audio(image, audio_path=link, ap=ap, vp=vp)
            await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)
        else:
            stream = _media_stream_audio(link, ap=ap)
            await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)

    async def seek_stream(self, chat_id, file_path, to_seek, duration, mode):
        assistant = await group_assistant(self, chat_id)
        ap = await get_audio_bitrate(chat_id)
        vp = await get_video_bitrate(chat_id)
        call_config = GroupCallConfig(auto_start=False)
        if mode == "video":
            stream = _media_stream_video(
                file_path, ap=ap, vp=vp, ffmpeg_parameters=f"-ss {to_seek} -to {duration}"
            )
            await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap, alt_audio_path=file_path)
        else:
            stream = _media_stream_audio(
                file_path, ap=ap, ffmpeg_parameters=f"-ss {to_seek} -to {duration}"
            )
            await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)

    async def stream_call(self, link: str):
        assistant = await group_assistant(self, config.LOG_GROUP_ID)
        call_config = GroupCallConfig(auto_start=False)
        ap = await get_audio_bitrate(config.LOG_GROUP_ID)
        await self._safe_play(
            assistant,
            config.LOG_GROUP_ID,
            MediaStream(link),
            call_config,
            audio_params=ap,
        )
        await asyncio.sleep(0.5)
        await assistant.leave_call(config.LOG_GROUP_ID)

    # ===========
    # Join helper
    # ===========
    async def join_chat(self, chat_id: int, attempts: int = 1):
        max_attempts = len(assistants) - 1
        ub_client = await get_assistant(chat_id)
        try:
            language = await get_lang(chat_id)
            _ = get_string(language)
        except Exception:
            _ = get_string("en")
        try:
            try:
                get = await app.get_chat_member(chat_id, ub_client.id)
            except ChatAdminRequired:
                raise AssistantErr(_["call_1"])
            if get.status in [ChatMemberStatus.BANNED, ChatMemberStatus.RESTRICTED]:
                try:
                    await app.unban_chat_member(chat_id, ub_client.id)
                except Exception:
                    raise AssistantErr(_["call_2"].format(ub_client.username, ub_client.id))
        except UserNotParticipant:
            pass
        try:
            chat = await app.get_chat(chat_id)
        except ChatAdminRequired:
            raise AssistantErr(_["call_1"])
        except Exception as e:
            raise AssistantErr(_["call_3"].format(app.mention, type(e).__name__))

        if chat_id in links:
            invitelink = links[chat_id]
        else:
            if chat.username:
                invitelink = chat.username
                try:
                    await ub_client.resolve_peer(invitelink)
                except Exception:
                    pass
            else:
                try:
                    invitelink = await app.export_chat_invite_link(chat_id)
                except ChatAdminRequired:
                    raise AssistantErr(_["call_1"])
                except Exception as e:
                    raise AssistantErr(_["call_3"].format(app.mention, type(e).__name__))
            if invitelink.startswith("https://t.me/+"):
                invitelink = invitelink.replace("https://t.me/+", "https://t.me/joinchat/")
            links[chat_id] = invitelink

        try:
            await asyncio.sleep(1)
            await ub_client.join_chat(invitelink)
        except InviteRequestSent:
            try:
                await app.approve_chat_join_request(chat_id, ub_client.id)
            except Exception as e:
                raise AssistantErr(_["call_3"].format(type(e).__name__))
            await asyncio.sleep(1)
        except UserAlreadyParticipant:
            pass
        except ChannelsTooMuch:
            if attempts <= max_attempts:
                attempts += 1
                ub_client = await set_assistant(chat_id)
                return await self.join_chat(chat_id, attempts)
            else:
                raise AssistantErr(_["call_9"].format(config.SUPPORT_GROUP))
        except FloodWait as e:
            time = e.value
            if time < 20:
                await asyncio.sleep(time)
                attempts += 1
                return await self.join_chat(chat_id, attempts)
            else:
                if attempts <= max_attempts:
                    attempts += 1
                    ub_client = await set_assistant(chat_id)
                    return await self.join_chat(chat_id, attempts)
                raise AssistantErr(_["call_10"].format(time))
        except Exception as e:
            raise AssistantErr(_["call_3"].format(type(e).__name__))

    async def join_call(
        self,
        chat_id: int,
        original_chat_id: int,
        link,
        video: bool | str = None,
        image: bool | str = None,
    ):
        assistant = await group_assistant(self, chat_id)
        ap = await get_audio_bitrate(chat_id)
        vp = await get_video_bitrate(chat_id)
        call_config = GroupCallConfig(auto_start=False)

        if video:
            stream = _media_stream_video(link, ap=ap, vp=vp)
            try:
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap, alt_audio_path=link)
            except Exception:
                traceback.print_exc()
                await self.join_chat(chat_id)
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap, alt_audio_path=link)
        elif image and config.PRIVATE_BOT_MODE:
            stream = _media_stream_image_audio(image, audio_path=link, ap=ap, vp=vp)
            try:
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)
            except Exception:
                traceback.print_exc()
                await self.join_chat(chat_id)
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)
        else:
            stream = _media_stream_audio(link, ap=ap)
            try:
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)
            except Exception:
                traceback.print_exc()
                await self.join_chat(chat_id)
                await self._safe_play(assistant, chat_id, stream, call_config, audio_params=ap)

        await add_active_chat(chat_id)
        await music_on(chat_id)
        if video:
            await add_active_video_chat(chat_id)

    # ============
    # Change track
    # ============
    async def change_stream(self, client, chat_id: int):
        check = db.get(chat_id)
        popped = None
        loop = await get_loop(chat_id)
        try:
            if loop == 0:
                popped = check.pop(0)
            else:
                loop = loop - 1
                await set_loop(chat_id, loop)
            if popped:
                await auto_clean(popped)
                if popped.get("mystic"):
                    try:
                        await popped.get("mystic").delete()
                    except Exception:
                        pass
            if not check:
                await _clear_(chat_id)
                return await client.leave_call(chat_id)
        except Exception:
            try:
                await _clear_(chat_id)
                return await client.leave_call(chat_id)
            except Exception:
                return
        else:
            queued = check[0]["file"]
            language = await get_lang(chat_id)
            _ = get_string(language)
            title = (check[0]["title"]).title()
            user = check[0]["by"]
            original_chat_id = check[0]["chat_id"]
            streamtype = check[0]["streamtype"]
            ap = await get_audio_bitrate(chat_id)
            vp = await get_video_bitrate(chat_id)
            videoid = check[0]["vidid"]
            check[0].get("user_id")
            check[0]["played"] = 0
            is_video = True if str(streamtype) == "video" else False
            call_config = GroupCallConfig(auto_start=False)

            if "live_" in queued:
                n, link = await youtube.video(videoid, True)
                if n == 0:
                    return await app.send_message(original_chat_id, text=_["call_7"])
                if is_video:
                    stream = _media_stream_video(link, ap=ap, vp=vp)
                    try:
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap, alt_audio_path=link)
                    except Exception:
                        return await app.send_message(original_chat_id, text=_["call_7"])
                else:
                    try:
                        image = await youtube.thumbnail(videoid, True)
                    except Exception:
                        image = None
                    if image and config.PRIVATE_BOT_MODE:
                        stream = _media_stream_image_audio(image, audio_path=link, ap=ap, vp=vp)
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                    else:
                        stream = _media_stream_audio(link, ap=ap)
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                img = await gen_thumb(videoid)
                button = telegram_markup(_, chat_id)
                run = await app.send_photo(
                    original_chat_id,
                    photo=img,
                    caption=_["stream_1"].format(
                        title[:27],
                        f"https://t.me/{app.username}?start=info_{videoid}",
                        check[0]["dur"],
                        user,
                    ),
                    reply_markup=InlineKeyboardMarkup(button),
                )
                db[chat_id][0]["mystic"] = run
                db[chat_id][0]["markup"] = "tg"

            elif "vid_" in queued:
                mystic = await app.send_message(original_chat_id, _["call_8"])
                flink = f"https://t.me/{app.username}?start=info_{videoid}"
                thumbnail = None
                try:
                    if youtube.use_fallback:
                        # FIX: gunakan url/id pasti, bukan title[:12]
                        url_or_id = check[0].get("url") or videoid
                        file_path, _data, is_video = await fallback.download(
                            url_or_id,
                            video=is_video,
                        )
                        direct = None
                        title = _data.get("title", title)
                        thumbnail = _data.get("thumb")
                        flink = _data.get("url", flink)
                        check[0]["dur"] = _data.get("duration_min", check[0]["dur"])
                    else:
                        try:
                            file_path, direct = await youtube.download(
                                videoid,
                                mystic,
                                videoid=True,
                                video=is_video,
                            )
                        except Exception:
                            youtube.use_fallback = True
                            url_or_id = check[0].get("url") or videoid
                            file_path, _data, is_video = await fallback.download(
                                url_or_id,
                                video=(True if str(streamtype) == "video" else False),
                            )
                            title = _data.get("title", title)
                            thumbnail = _data.get("thumb")
                            flink = _data.get("url", flink)
                            check[0]["dur"] = _data.get("duration_min", check[0]["dur"])
                except Exception:
                    return await mystic.edit_text(_["call_7"], disable_web_page_preview=True)

                if is_video:
                    stream = _media_stream_video(file_path, ap=ap, vp=vp)
                    try:
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap, alt_audio_path=file_path)
                    except Exception:
                        return await app.send_message(original_chat_id, text=_["call_7"])
                else:
                    try:
                        image = await youtube.thumbnail(videoid, True)
                    except Exception:
                        image = None
                    if image and config.PRIVATE_BOT_MODE:
                        stream = _media_stream_image_audio(image, audio_path=file_path, ap=ap, vp=vp)
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                    else:
                        stream = _media_stream_audio(file_path, ap=ap)
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                img = await gen_thumb(videoid, thumbnail)
                button = stream_markup(_, videoid, chat_id)
                await mystic.delete()
                run = await app.send_photo(
                    original_chat_id,
                    photo=img,
                    caption=_["stream_1"].format(
                        title[:27],
                        flink,
                        check[0]["dur"],
                        user,
                    ),
                    reply_markup=InlineKeyboardMarkup(button),
                )
                db[chat_id][0]["mystic"] = run
                db[chat_id][0]["markup"] = "stream"

            elif "index_" in queued:
                if is_video:
                    stream = _media_stream_video(videoid, ap=ap, vp=vp)
                    try:
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap, alt_audio_path=videoid)
                    except Exception:
                        return await app.send_message(original_chat_id, text=_["call_7"])
                else:
                    stream = _media_stream_audio(videoid, ap=ap)
                    try:
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                    except Exception:
                        return await app.send_message(original_chat_id, text=_["call_7"])
                button = telegram_markup(_, chat_id)
                run = await app.send_photo(
                    original_chat_id,
                    photo=config.STREAM_IMG_URL,
                    caption=_["stream_2"].format(user),
                    reply_markup=InlineKeyboardMarkup(button),
                )
                db[chat_id][0]["mystic"] = run
                db[chat_id][0]["markup"] = "tg"

            else:
                url = check[0].get("url")
                if videoid == "telegram":
                    image = None
                elif videoid == "soundcloud":
                    image = None
                elif "saavn" in videoid:
                    url = check[0].get("url")
                    details = await saavn.info(url)
                    image = details["thumb"]
                else:
                    try:
                        image = await youtube.thumbnail(videoid, True)
                    except Exception:
                        image = None

                if is_video:
                    stream = _media_stream_video(queued, ap=ap, vp=vp)
                    try:
                        await self._safe_play(client, chat_id, stream, call_config, audio_params=ap, alt_audio_path=queued)
                    except Exception:
                        return await app.send_message(original_chat_id, text=_["call_7"])
                else:
                    if image and config.PRIVATE_BOT_MODE:
                        stream = _media_stream_image_audio(image, audio_path=queued, ap=ap, vp=vp)
                        try:
                            await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                        except Exception:
                            return await app.send_message(original_chat_id, text=_["call_7"])
                    else:
                        stream = _media_stream_audio(queued, ap=ap)
                        try:
                            await self._safe_play(client, chat_id, stream, call_config, audio_params=ap)
                        except Exception:
                            return await app.send_message(original_chat_id, text=_["call_7"])

                if videoid == "telegram":
                    button = telegram_markup(_, chat_id)
                    run = await app.send_photo(
                        original_chat_id,
                        photo=(
                            config.TELEGRAM_AUDIO_URL
                            if str(streamtype) == "audio"
                            else config.TELEGRAM_VIDEO_URL
                        ),
                        caption=_["stream_1"].format(
                            title, config.SUPPORT_GROUP, check[0]["dur"], user
                        ),
                        reply_markup=InlineKeyboardMarkup(button),
                    )
                    db[chat_id][0]["mystic"] = run
                    db[chat_id][0]["markup"] = "tg"
                elif videoid == "soundcloud":
                    button = telegram_markup(_, chat_id)
                    run = await app.send_photo(
                        original_chat_id,
                        photo=config.SOUNCLOUD_IMG_URL,
                        caption=_["stream_1"].format(
                            title, config.SUPPORT_GROUP, check[0]["dur"], user
                        ),
                        reply_markup=InlineKeyboardMarkup(button),
                    )
                    db[chat_id][0]["mystic"] = run
                    db[chat_id][0]["markup"] = "tg"
                elif "saavn" in videoid:
                    button = telegram_markup(_, chat_id)
                    run = await app.send_photo(
                        original_chat_id,
                        photo=image,
                        caption=_["stream_1"].format(title, url, check[0]["dur"], user),
                        reply_markup=InlineKeyboardMarkup(button),
                    )
                    db[chat_id][0]["mystic"] = run
                    db[chat_id][0]["markup"] = "tg"
                else:
                    img = await gen_thumb(videoid)
                    button = stream_markup(_, videoid, chat_id)
                    run = await app.send_photo(
                        original_chat_id,
                        photo=img,
                        caption=_["stream_1"].format(
                            title[:27],
                            f"https://t.me/{app.username}?start=info_{videoid}",
                            check[0]["dur"],
                            user,
                        ),
                        reply_markup=InlineKeyboardMarkup(button),
                    )
                    db[chat_id][0]["mystic"] = run
                    db[chat_id][0]["markup"] = "stream"

    # =========
    # Utilities
    # =========
    async def ping(self):
        pings = [c.ping for c in self.calls]
        if pings:
            return str(round(sum(pings) / len(pings), 3))
        else:
            logger.error("No active clients for ping calculation.")
            return "No active clients"

    async def start(self):
        logger.info("Starting PyTgCall Clients")
        await asyncio.gather(*[c.start() for c in self.calls])

    async def stop(self):
        tasks = []
        for x in await get_active_chats():
            tasks.append(self.leave_call(x))
        await asyncio.gather(*tasks, return_exceptions=True)

    async def decorators(self):
        for call in self.calls:

            @call.on_update(filters.chat_update(ChatUpdate.Status.LEFT_CALL))
            async def stream_services_handler(client, update: ChatUpdate):
                await self.stop_stream(update.chat_id)

            @call.on_update(filters.stream_end())
            async def stream_end_handler(client, update: StreamEnded):
                if not update.stream_type == StreamEnded.Type.AUDIO:
                    return
                # Jika baru saja mainkan silence sebagai fallback, abaikan 1x agar tidak auto-leave
                if update.chat_id in self.silence_sessions:
                    self.silence_sessions.discard(update.chat_id)
                    return
                await self.change_stream(client, update.chat_id)

    def __getattr__(self, name):
        if not self.calls:
            raise AttributeError(
                f"'{type(self).__name__}' object has no attribute '{name}'"
            )
        first_call = self.calls[0]
        if hasattr(first_call, name):
            return getattr(first_call, name)
        raise AttributeError(
            f"'{type(first_call).__name__}' object has no attribute '{name}'"
        )


Yukki = Call()