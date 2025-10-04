import asyncio
import os
import re
from typing import Tuple, Optional

from async_lru import alru_cache
from youtubesearchpython.__future__ import VideosSearch
from pyrogram.enums import MessageEntityType
from pyrogram.types import Message
from yt_dlp import YoutubeDL

import config
from config import cookies  # fungsi pengambil path cookies.txt jika ada
from YukkiMusic.utils.decorators import asyncify
from YukkiMusic.utils.formatters import seconds_to_min, time_to_seconds


# penanda state internal (mis. cookies mati)
NOTHING = {"cookies_dead": None}


async def shell_cmd(cmd: str) -> str:
    proc = await asyncio.create_subprocess_shell(
        cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    # yt-dlp kadang tulis “unavailable videos are hidden” ke stderr → bukan fatal
    if err and "unavailable videos are hidden" not in err.decode("utf-8").lower():
        return err.decode("utf-8")
    return out.decode("utf-8")


def _safe_get(d: dict, key: str, default=None):
    try:
        v = d.get(key, default)
        return default if v in (None, "", []) else v
    except Exception:
        return default


def _cookiefile_or_none() -> Optional[str]:
    """Ambil path cookies dari config; kembalikan None jika tidak ada/invalid."""
    try:
        path = cookies()
        if path and os.path.exists(path):
            return path
    except Exception:
        pass
    return None


class YouTube:
    def __init__(self):
        self.base = "https://www.youtube.com/watch?v="
        self.regex = r"(?:youtube\.com|youtu\.be)"
        self.listbase = "https://youtube.com/playlist?list="
        self.reg = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    # ====== util ======
    @staticmethod
    def _clean_link(link: str) -> str:
        if not link:
            return link
        link = link.strip()
        if "&" in link:
            link = link.split("&", 1)[0]
        # normalisasi youtu.be
        m = re.match(r"https?://youtu\.be/([^?&#]+)", link)
        if m:
            link = f"https://www.youtube.com/watch?v={m.group(1)}"
        return link

    async def exists(self, link: str, videoid: bool | str = None) -> bool:
        if videoid:
            link = self.base + str(link)
        return bool(re.search(self.regex, link or ""))

    # toggle fallback (akan dipakai oleh stream layer)
    @property
    def use_fallback(self) -> bool:
        return NOTHING["cookies_dead"] is True

    @use_fallback.setter
    def use_fallback(self, val: bool):
        # sekali set ke True sudah cukup
        NOTHING["cookies_dead"] = True if val else NOTHING["cookies_dead"]

    # ====== extractor ringan (py_yt) ======
    @asyncify
    def url(self, message_1: Message) -> Optional[str]:
        """Ambil URL dari message / reply (entity URL atau TEXT_LINK)."""
        for m in (message_1, getattr(message_1, "reply_to_message", None)):
            if not m:
                continue
            # TEXT_LINK (caption)
            if m.caption_entities:
                for ent in m.caption_entities:
                    if ent.type == MessageEntityType.TEXT_LINK and ent.url:
                        return ent.url
            # URL entity
            text = m.text or m.caption or ""
            if not m.entities:
                continue
            for ent in m.entities:
                if ent.type == MessageEntityType.URL:
                    return text[ent.offset : ent.offset + ent.length]
        return None

    @alru_cache(maxsize=None)
    async def details(self, link: str, videoid: bool | str = None):
        if videoid:
            vid = str(link).strip()
            url = f"{self.base}{vid}"
            @asyncify
            def _probe():
                opts = {
                    "quiet": True,
                    "noplaylist": True,
                    "nocheckcertificate": True,
                    "geo_bypass": True,
                }
                cookiefile = _cookiefile_or_none()
                if cookiefile:
                    opts["cookiefile"] = cookiefile
                with YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=False)
            info = await _probe()
            title = info.get("title") or "Unknown"
            dur_s = info.get("duration") or 0
            dur_m = seconds_to_min(dur_s) if dur_s else None
            vidid = info.get("id") or vid
            thumb = f"https://i.ytimg.com/vi/{vidid}/hqdefault.jpg"
            return title, dur_m, dur_s, thumb, vidid

        link = self._clean_link(link)
        res = VideosSearch(link, limit=1)
        batch = await res.next()
        result = (batch or {}).get("result") or []
        if not result:
            return "Unknown", None, 0, "https://i.ytimg.com/img/no_thumbnail.jpg", "unknown"
        row = result[0]
        title = _safe_get(row, "title", "Unknown")
        duration_min = _safe_get(row, "duration", None)
        thumbnail = _safe_get(row, "thumbnails", [{"url": ""}])[0].get("url", "")
        thumbnail = thumbnail.split("?")[0] if thumbnail else "https://i.ytimg.com/img/no_thumbnail.jpg"
        vidid = _safe_get(row, "id", "unknown")
        duration_sec = 0 if duration_min in (None, "None") else int(time_to_seconds(duration_min))
        return title, duration_min, duration_sec, thumbnail, vidid
    async def title(self, link: str, videoid: bool | str = None):
        t, *_ = await self.details(link, videoid)
        return t

    @alru_cache(maxsize=None)
    async def duration(self, link: str, videoid: bool | str = None):
        _, d, *_ = await self.details(link, videoid)
        return d

    @alru_cache(maxsize=None)
    async def thumbnail(self, link: str, videoid: bool | str = None):
        *_, thumb, __ = await self.details(link, videoid)
        return thumb

    # ====== playlist ======
    @alru_cache(maxsize=None)
    async def playlist(self, link: str, limit: int, videoid: bool | str = None):
        if videoid:
            link = self.listbase + str(link)
        link = self._clean_link(link)
        cmd = (
            "yt-dlp -i --compat-options no-youtube-unavailable-videos "
            f'--get-id --flat-playlist --playlist-end {int(limit)} --skip-download "{link}" 2>/dev/null'
        )
        out = await shell_cmd(cmd)
        try:
            return [x for x in out.splitlines() if x.strip()]
        except Exception:
            return []

    # ====== track (hasil tunggal) ======
    @alru_cache(maxsize=None)
    async def track(self, link: str, videoid: bool | str = None):
        if videoid:
            vid = str(link).strip()
            url = f"{self.base}{vid}"
            @asyncify
            def _probe():
                opts = {
                    "quiet": True,
                    "noplaylist": True,
                    "nocheckcertificate": True,
                    "geo_bypass": True,
                }
                cookiefile = _cookiefile_or_none()
                if cookiefile:
                    opts["cookiefile"] = cookiefile
                with YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=False)
            info = await _probe()
            details = {
                "title": info.get("title") or "Unknown",
                "link": url,
                "vidid": info.get("id") or vid,
                "duration_min": seconds_to_min(info.get("duration") or 0) if info.get("duration") else None,
                "thumb": f"https://i.ytimg.com/vi/{info.get('id', vid)}/hqdefault.jpg",
            }
            return details, details["vidid"]

        link = self._clean_link(link)
        try:
            res = VideosSearch(link, limit=1)
            batch = await res.next()
            row = (batch or {}).get("result") or []
            if not row:
                raise RuntimeError("No result")
            row = row[0]
            info = {
                "title": _safe_get(row, "title", "Unknown"),
                "link": _safe_get(row, "link", link),
                "vidid": _safe_get(row, "id", "unknown"),
                "duration_min": _safe_get(row, "duration", None),
                "thumb": (_safe_get(row, "thumbnails", [{"url": ""}])[0].get("url", "").split("?")[0]),
            }
            return info, info["vidid"]
        except Exception:
            return await self._track(link)
    def _track(self, q: str):
        opts = {
            "format": "best",
            "noplaylist": True,
            "quiet": True,
            "extract_flat": "in_playlist",
        }
        cookiefile = _cookiefile_or_none()
        if cookiefile:
            opts["cookiefile"] = cookiefile
        with YoutubeDL(opts) as ydl:
            info_dict = ydl.extract_info(f"ytsearch: {q}", download=False)
            details = info_dict.get("entries")[0]
            info = {
                "title": details["title"],
                "link": details["url"],
                "vidid": details["id"],
                "duration_min": (seconds_to_min(details["duration"]) if details["duration"] else None),
                "thumb": details["thumbnails"][0]["url"],
            }
            return info, details["id"]

    # ====== formats (untuk /song kualitas) ======
    @alru_cache(maxsize=None)
    @asyncify
    def formats(self, link: str, videoid: bool | str = None):
        if videoid:
            link = self.base + str(link)
        link = self._clean_link(link)
        opts = {"quiet": True}
        cookiefile = _cookiefile_or_none()
        if cookiefile:
            opts["cookiefile"] = cookiefile
        ydl = YoutubeDL(opts)
        with ydl:
            formats_available = []
            r = ydl.extract_info(link, download=False)
            for fmt in r.get("formats", []):
                try:
                    _ = str(fmt["format"])
                except Exception:
                    continue
                if "dash" in str(fmt.get("format", "")).lower():
                    continue
                need = ("format", "filesize", "format_id", "ext", "format_note")
                if not all(k in fmt for k in need):
                    continue
                formats_available.append(
                    {
                        "format": fmt["format"],
                        "filesize": fmt["filesize"],
                        "format_id": fmt["format_id"],
                        "ext": fmt["ext"],
                        "format_note": fmt["format_note"],
                        "yturl": link,
                    }
                )
        return formats_available, link

    # ====== slider (anti IndexError) ======
    @alru_cache(maxsize=None)
    async def slider(self, link: str, query_type: int, videoid: bool | str = None):
        if videoid:
            link = self.base + str(link)
        link = self._clean_link(link)
        try:
            search = VideosSearch(link, limit=10)
            batch = await search.next()
            result = (batch or {}).get("result") or []
        except Exception:
            result = []

        if not result:
            # placeholder agar tak IndexError
            result = [{
                "title": "Tidak ada hasil ditemukan",
                "duration": None,
                "id": "unknown",
                "thumbnails": [{"url": "https://i.ytimg.com/img/no_thumbnail.jpg"}],
            }]

        try:
            idx = int(query_type)
        except Exception:
            idx = 0
        idx = idx % len(result)

        row = result[idx]
        title = _safe_get(row, "title", "Unknown Title")
        duration_min = _safe_get(row, "duration", None)
        vidid = _safe_get(row, "id", "unknown")
        thumbs = _safe_get(row, "thumbnails", [{"url": ""}])
        thumb_url = thumbs[0].get("url", "") if thumbs else ""
        thumbnail = thumb_url.split("?")[0] if thumb_url else "https://i.ytimg.com/img/no_thumbnail.jpg"
        return title, duration_min, thumbnail, vidid

    # ====== direct video URL (kalau dipakai) ======
    async def video(self, link: str, videoid: bool | str = None) -> Tuple[int, str]:
        if videoid:
            link = self.base + str(link)
        link = self._clean_link(link)
        cmd = ["yt-dlp"]
        cookiefile = _cookiefile_or_none()
        if cookiefile:
            cmd += ["--cookies", cookiefile]
        else:
            # cookies tidak tersedia → sering 403, tandai fallback
            self.use_fallback = True
        cmd += ["-g", "-f", "best[height<=?720][width<=?1280]", link]

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await proc.communicate()
        if stdout:
            return 1, stdout.decode().splitlines()[0]
        self.use_fallback = True
        return 0, (stderr.decode() or "yt-dlp failed")

    # ====== unduh file (lebih stabil untuk VC) ======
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
            link = self.base + str(link)
        link = self._clean_link(link)

        cookiefile = _cookiefile_or_none()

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
                "prefer_ffmpeg": True,
            }
            if cookiefile:
                ydl_opts["cookiefile"] = cookiefile
            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link, download=False)
                out = os.path.join("downloads", f"{info['id']}.{info['ext']}")
                if not os.path.exists(out):
                    ydl.download([link])
                return out

        @asyncify
        def video_dl():
            # gabung best video (<=720p) + m4a → mp4 (stabil)
            ydl_opts = {
                "format": "(bestvideo[height<=?720][width<=?1280][ext=mp4])+(bestaudio[ext=m4a])",
                "outtmpl": "downloads/%(id)s.%(ext)s",
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "merge_output_format": "mp4",
            }
            if cookiefile:
                ydl_opts["cookiefile"] = cookiefile
            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link, download=False)
                out = os.path.join("downloads", f"{info['id']}.{info['ext']}")
                if not os.path.exists(out):
                    ydl.download([link])
                return out

        @asyncify
        def song_video_dl():
            ydl_opts = {
                "format": f"{format_id}+140",
                "outtmpl": os.path.join("downloads", f"%(id)s_{format_id}.%(ext)s"),
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "merge_output_format": "mp4",
            }
            if cookiefile:
                ydl_opts["cookiefile"] = cookiefile
            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link)
                return os.path.join("downloads", f"{info['id']}_{format_id}.mp4")

        @asyncify
        def song_audio_dl():
            ydl_opts = {
                "format": format_id,
                "outtmpl": os.path.join("downloads", f"%(id)s_{format_id}.%(ext)s"),
                "geo_bypass": True,
                "noplaylist": True,
                "nocheckcertificate": True,
                "quiet": True,
                "no_warnings": True,
                "prefer_ffmpeg": True,
                "postprocessors": [
                    {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
                ],
            }
            if cookiefile:
                ydl_opts["cookiefile"] = cookiefile
            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link)
                return os.path.join("downloads", f"{info['id']}_{format_id}.mp3")

        # ==== cabang unduhan ====
        if songvideo:
            return await song_video_dl(), True
        if songaudio:
            return await song_audio_dl(), True

        if video:
            # Gunakan unduh-lokal untuk stabilitas jika diaktifkan di config
            if config.YTDOWNLOADER:
                return await video_dl(), True
            # Coba direct URL dulu, lalu fallback unduh
            cmd = ["yt-dlp"]
            if cookiefile:
                cmd += ["--cookies", cookiefile]
            else:
                self.use_fallback = True
            cmd += ["-g", "-f", "best", link]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            if stdout:
                return stdout.decode().splitlines()[0], None
            # fallback unduh
            self.use_fallback = True
            return await video_dl(), True

        # audio default
        return await audio_dl(), True


# instance yang dipakai import lain
youtube = YouTube()