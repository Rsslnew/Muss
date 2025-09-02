import asyncio
import os
import re
from typing import Tuple, Dict, Any, Optional, List

from async_lru import alru_cache
from py_yt import VideosSearch
from pyrogram.enums import MessageEntityType
from pyrogram.types import Message
from yt_dlp import YoutubeDL

import config
from config import cookies
from YukkiMusic.utils.database import is_on_off
from YukkiMusic.utils.decorators import asyncify
from YukkiMusic.utils.formatters import seconds_to_min, time_to_seconds

NOTHING = {"cookies_dead": None}

# ---------- Utils ----------

def _safe_get(d: Dict[str, Any], key: str, default=None):
    try:
        return d.get(key, default)
    except Exception:
        return default


async def _shell_cmd(cmd: List[str]) -> Tuple[str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out_b, err_b = await proc.communicate()
    out = (out_b or b"").decode("utf-8", "ignore")
    err = (err_b or b"").decode("utf-8", "ignore")
    # yt-dlp kadang taruh warning “unavailable videos are hidden” di stderr → kita tidak anggap error fatal
    if "unavailable videos are hidden" in err.lower():
        return out, ""
    return out, err


class YouTube:
    def __init__(self):
        self.base = "https://www.youtube.com/watch?v="
        self.regex = r"(?:youtube\.com|youtu\.be)"
        self.status = "https://www.youtube.com/oembed?url="
        self.listbase = "https://youtube.com/playlist?list="
        self.reg = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    async def exists(self, link: str, videoid: bool | str = None) -> bool:
        if videoid:
            link = self.base + link
        return bool(re.search(self.regex, link))

    @property
    def use_fallback(self) -> bool:
        return NOTHING["cookies_dead"] is True

    @use_fallback.setter
    def use_fallback(self, value: bool):
        # boleh di-set kapan pun; kalau mau “sekali set True, selalu True”, tinggal hapus if ini
        NOTHING["cookies_dead"] = bool(value)

    # --------- Ekstraksi URL dari pesan ----------
    @asyncify
    def url(self, message_1: Message) -> Optional[str]:
        messages = [message_1]
        if message_1.reply_to_message:
            messages.append(message_1.reply_to_message)

        for message in messages:
            # TEXT_LINK (url tertanam)
            if message.caption_entities:
                for entity in message.caption_entities:
                    if entity.type == MessageEntityType.TEXT_LINK and entity.url:
                        return entity.url

            # URL mentah
            if message.entities:
                text = message.text or message.caption or ""
                for entity in message.entities:
                    if entity.type == MessageEntityType.URL:
                        off, length = entity.offset, entity.length
                        try:
                            return text[off : off + length]
                        except Exception:
                            continue
        return None

    # --------- Metadata via py_yt ----------
    def _clean_link(self, link: str) -> str:
        if "&" in link:
            link = link.split("&")[0]
        return link

    async def _pyyt_first(self, link: str) -> Optional[Dict[str, Any]]:
        # kadang py_yt error → bungkus aman
        try:
            results = VideosSearch(link, limit=1)
            batch = await results.next()
            arr = batch.get("result") or []
            return arr[0] if arr else None
        except Exception:
            return None

    @alru_cache(maxsize=None)
    async def details(self, link: str, videoid: bool | str = None):
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        r0 = await self._pyyt_first(link)
        if not r0:
            # fallback minimal agar caller tidak crash
            title = "Unknown Title"
            duration_min = None
            duration_sec = 0
            thumbnail = "https://i.ytimg.com/img/no_thumbnail.jpg"
            vidid = link.replace(self.base, "")
            return title, duration_min, duration_sec, thumbnail, vidid

        title = _safe_get(r0, "title", "Unknown Title")
        duration_min = _safe_get(r0, "duration")
        thumbnail = _safe_get(r0, "thumbnails", [{}])[0].get("url", "").split("?")[0]
        vidid = _safe_get(r0, "id", link.replace(self.base, ""))

        if duration_min is None:
            duration_sec = 0
        else:
            try:
                duration_sec = int(time_to_seconds(duration_min))
            except Exception:
                duration_sec = 0
                duration_min = None

        if not thumbnail:
            thumbnail = "https://i.ytimg.com/img/no_thumbnail.jpg"

        return title, duration_min, duration_sec, thumbnail, vidid

    @alru_cache(maxsize=None)
    async def title(self, link: str, videoid: bool | str = None) -> str:
        if videoid:
            link = self.base + link
        link = self._clean_link(link)
        r0 = await self._pyyt_first(link)
        return _safe_get(r0 or {}, "title", "Unknown Title")

    @alru_cache(maxsize=None)
    async def duration(self, link: str, videoid: bool | str = None) -> Optional[str]:
        if videoid:
            link = self.base + link
        link = self._clean_link(link)
        r0 = await self._pyyt_first(link)
        return _safe_get(r0 or {}, "duration")

    @alru_cache(maxsize=None)
    async def thumbnail(self, link: str, videoid: bool | str = None) -> str:
        if videoid:
            link = self.base + link
        link = self._clean_link(link)
        r0 = await self._pyyt_first(link)
        if not r0:
            return "https://i.ytimg.com/img/no_thumbnail.jpg"
        thumb = _safe_get(r0, "thumbnails", [{}])[0].get("url", "")
        return (thumb.split("?")[0]) if thumb else "https://i.ytimg.com/img/no_thumbnail.jpg"

    # --------- LIVE direct URL (HLS) ----------
    async def video(self, link: str, videoid: bool | str = None) -> Tuple[int, str]:
        """
        Untuk LIVE: ambil URL HLS (m3u8) 720p kalau ada.
        Mengembalikan (1, url) kalau sukses, (0, err) kalau gagal.
        """
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        cmd = [
            "yt-dlp",
            "--cookies",
            cookies(),
            "-g",
            "-f",
            # untuk LIVE, best biasanya HLS; batasi 720p
            "best[protocol*=m3u8][height<=?720]/best[height<=?720][width<=?1280]",
            link,
        ]
        out, err = await _shell_cmd(cmd)
        if out.strip():
            lines = [l.strip() for l in out.splitlines() if l.strip()]
            # pilih m3u8 kalau ada
            for l in lines:
                if ".m3u8" in l:
                    return 1, l
            # kalau tidak ada, ambil baris terakhir (paling sering video track usable)
            return 1, lines[-1]
        return 0, (err or "Failed to get live url")

    # --------- PLAYLIST (ambil ID flat) ----------
    @alru_cache(maxsize=None)
    async def playlist(self, link: str, limit: int, videoid: bool | str = None) -> list:
        if videoid:
            link = self.listbase + link
        link = self._clean_link(link)

        cmd = [
            "yt-dlp",
            "-i",
            "--compat-options",
            "no-youtube-unavailable-videos",
            "--get-id",
            "--flat-playlist",
            "--playlist-end",
            str(limit),
            "--skip-download",
            link,
        ]
        out, _ = await _shell_cmd(cmd)
        try:
            result = [key for key in out.splitlines() if key.strip()]
        except Exception:
            result = []
        return result

    # --------- TRACK (single) ----------
    @alru_cache(maxsize=None)
    async def track(self, link: str, videoid: bool | str = None):
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        try:
            r0 = await self._pyyt_first(link)
            if r0:
                title = _safe_get(r0, "title", "Unknown Title")
                duration_min = _safe_get(r0, "duration")
                vidid = _safe_get(r0, "id", link.replace(self.base, ""))
                yturl = _safe_get(r0, "link", self.base + vidid)
                thumb = _safe_get(r0, "thumbnails", [{}])[0].get("url", "").split("?")[0]
                if not thumb:
                    thumb = "https://i.ytimg.com/img/no_thumbnail.jpg"
                return {
                    "title": title,
                    "link": yturl,
                    "vidid": vidid,
                    "duration_min": duration_min,
                    "thumb": thumb,
                }, vidid
        except Exception:
            pass
        # fallback pakai yt-dlp search
        return await self._track(link)

    @asyncify
    def _track(self, q: str):
        options = {
            "format": "best",
            "noplaylist": True,
            "quiet": True,
            "extract_flat": "in_playlist",
            "cookiefile": f"{cookies()}",
        }
        with YoutubeDL(options) as ydl:
            info_dict = ydl.extract_info(f"ytsearch: {q}", download=False)
            details = info_dict.get("entries")[0]
            duration_min = (
                seconds_to_min(details["duration"])
                if details.get("duration", 0) != 0
                else None
            )
            thumb = _safe_get(details, "thumbnails", [{}])[0].get("url", "")
            if not thumb:
                thumb = "https://i.ytimg.com/img/no_thumbnail.jpg"
            info = {
                "title": details["title"],
                "link": details["url"],
                "vidid": details["id"],
                "duration_min": duration_min,
                "thumb": thumb,
            }
            return info, details["id"]

    # --------- Format list ----------
    @alru_cache(maxsize=None)
    @asyncify
    def formats(self, link: str, videoid: bool | str = None):
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        ytdl_opts = {
            "quiet": True,
            "cookiefile": f"{cookies()}",
        }

        ydl = YoutubeDL(ytdl_opts)
        with ydl:
            formats_available = []
            r = ydl.extract_info(link, download=False)
            for f in r.get("formats", []):
                try:
                    str(f.get("format"))
                except Exception:
                    continue
                # hindari DASH murni (lebih ribet untuk direct)
                if "dash" in str(f.get("format", "")).lower():
                    continue
                try:
                    formats_available.append(
                        {
                            "format": f["format"],
                            "filesize": f.get("filesize"),
                            "format_id": f["format_id"],
                            "ext": f["ext"],
                            "format_note": f.get("format_note"),
                            "yturl": link,
                        }
                    )
                except KeyError:
                    continue
        return formats_available, link

    # --------- Slider (10 hasil) ----------
    @alru_cache(maxsize=None)
    async def slider(self, link: str, query_type: int, videoid: bool | str = None):
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        # Ambil maksimal 10 hasil
        try:
            search = VideosSearch(link, limit=10)
            batch = await search.next()
            result = batch.get("result") or []
        except Exception:
            result = []

        # Jika kosong, buat placeholder supaya tidak IndexError
        if not result:
            result = [{
                "title": "Tidak ada hasil ditemukan",
                "duration": None,
                "id": "unknown",
                "thumbnails": [{"url": "https://i.ytimg.com/img/no_thumbnail.jpg"}],
            }]

        # Pastikan query_type integer & dibungkus ke rentang hasil
        try:
            idx = int(query_type)
        except Exception:
            idx = 0
        idx = idx % len(result)

        row = result[idx]
        title = _safe_get(row, "title", "Unknown Title")
        duration_min = _safe_get(row, "duration")
        vidid = _safe_get(row, "id", "unknown")

        thumbs = _safe_get(row, "thumbnails", [{}])
        thumb_url = thumbs[0].get("url", "") if thumbs else ""
        thumbnail = thumb_url.split("?")[0] if thumb_url else "https://i.ytimg.com/img/no_thumbnail.jpg"

        return title, duration_min, thumbnail, vidid

    # --------- Download (audio / video merged) ----------
    async def download(
        self,
        link: str,
        mystic,
        video: bool | str = None,
        videoid: bool | str = None,
        songaudio: bool | str = None,
        songvideo: bool | str = None,
        format_id: bool | str = None,
        title: bool | str = None,
    ):
        if videoid:
            link = self.base + link
        link = self._clean_link(link)

        @asyncify
        def audio_dl():
            ydl_opts = {
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "outtmpl": "downloads/%(id)s.%(ext)s",
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "cookiefile": f"{cookies()}",
                "prefer_ffmpeg": True,
            }
            with YoutubeDL(ydl_opts) as y:
                info = y.extract_info(link, download=False)
                xyz = os.path.join("downloads", f"{info['id']}.{info['ext']}")
                if os.path.exists(xyz):
                    return xyz
                y.download([link])
                return xyz

        @asyncify
        def video_dl():
            # Merge aman (<=720p), keluaran biasanya mp4/webm; biarkan yt-dlp yang tentukan
            ydl_opts = {
                "format": "(bestvideo[height<=?720][width<=?1280][vcodec*=avc1]/bestvideo[height<=?720][width<=?1280])+(bestaudio[ext=m4a]/bestaudio)",
                "outtmpl": "downloads/%(id)s.%(ext)s",
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "cookiefile": f"{cookies()}",
                # Paksa hasil akhir mp4 kalau memungkinkan
                "merge_output_format": "mp4",
            }
            with YoutubeDL(ydl_opts) as y:
                info = y.extract_info(link, download=False)
                xyz = os.path.join("downloads", f"{info['id']}.mp4")
                if os.path.exists(xyz):
                    return xyz
                y.download([link])
                # Jika hasil bukan mp4 (misal webm), cari file yang ada
                if os.path.exists(xyz):
                    return xyz
                xyz_any = os.path.join("downloads", f"{info['id']}.{info['ext']}")
                return xyz_any if os.path.exists(xyz_any) else xyz

        @asyncify
        def song_video_dl():
            ydl_opts = {
                "format": f"{format_id}+140",
                "outtmpl": os.path.join("downloads", "%(id)s_%(format_id)s.%(ext)s"),
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "merge_output_format": "mp4",
                "cookiefile": f"{cookies()}",
            }
            with YoutubeDL(ydl_opts) as y:
                info = y.extract_info(link)
                filename = f"{info['id']}_{info.get('format_id', format_id)}.mp4"
                file_path = os.path.join("downloads", filename)
                return file_path

        @asyncify
        def song_audio_dl():
            ydl_opts = {
                "format": format_id,
                "outtmpl": os.path.join("downloads", "%(id)s_%(format_id)s.%(ext)s"),
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ],
                "cookiefile": f"{cookies()}",
            }
            with YoutubeDL(ydl_opts) as y:
                info = y.extract_info(link)
                filename = f"{info['id']}_{info.get('format_id', format_id)}.mp3"
                file_path = os.path.join("downloads", filename)
                return file_path

        if songvideo:
            return await song_video_dl(), True

        if songaudio:
            return await song_audio_dl(), True

        if video:
            # Untuk video playback PyTgCalls: sangat disarankan file lokal (merge),
            # supaya tidak kena masalah video-only/ffprobe.
            if await is_on_off(config.YTDOWNLOADER):
                downloaded_file = await video_dl()
                direct = True
            else:
                # Coba direct url dulu; kalau hasilnya lebih dari satu baris (video+audio),
                # kita tetap fallback ke unduh merge agar aman.
                command = [
                    "yt-dlp",
                    "--cookies",
                    cookies(),
                    "-g",
                    "-f",
                    "best[height<=?720][width<=?1280]",
                    link,
                ]
                out, err = await _shell_cmd(command)
                urls = [l.strip() for l in out.splitlines() if l.strip()]
                if len(urls) == 1 and urls[0]:
                    downloaded_file = urls[0]
                    direct = None
                else:
                    downloaded_file = await video_dl()
                    direct = True
        else:
            downloaded_file = await audio_dl()
            direct = True

        return downloaded_file, direct


# instance global
youtube = YouTube()