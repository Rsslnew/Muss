# YukkiMusic/utils/fallback.py — robust YouTube fallback via yt-dlp
import asyncio
import os
import tempfile
from datetime import timedelta
from typing import Any, Dict, Tuple

import yt_dlp


def _ydl_opts(video: bool, outdir: str, cookies: str | None) -> dict:
    # Output template
    ext = "mp4" if video else "m4a"
    tmpl = os.path.join(outdir, f"%(id)s-%(title).80s.{ext}")

    opts: Dict[str, Any] = {
        "outtmpl": tmpl,
        "restrictfilenames": True,
        "noplaylist": True,
        "quiet": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
        "http_headers": {"User-Agent": "Mozilla/5.0"},
        # Trik SABR (2024/2025): pakai client 'android'
        "extractor_args": {"youtube": {"player_client": ["android"]}},
        "concurrent_fragment_downloads": 4,
        "retries": 3,
    }
    if cookies and os.path.exists(cookies):
        opts["cookiefile"] = cookies

    if video:
        opts["format"] = "bv*+ba/best"
    else:
        opts["format"] = "bestaudio/best"
        # Convert ke audio via ffmpeg
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "opus",
                "preferredquality": "128",
            }
        ]
    return opts


async def download(
        query: str, video: bool = False) -> Tuple[str, Dict[str, Any], bool]:
    """
    Fallback unduhan:
      - Jika query sudah URL YouTube: pakai langsung.
      - Jika tidak, pakai pencarian ytsearch (1 hasil).
    Return: (file_path, metadata, video_flag)
    Raise: ValueError dengan pesan jelas jika tetap gagal.
    """
    url = (
        query if query.startswith(
            ("http",
             "www.youtube.com",
             "youtu.be",
             "youtube.com")) else f"ytsearch1:{query}")
    # Cari cookies dari ENV atau file lokal
    cookies_env = os.getenv("YTDLP_COOKIES")
    cookies_guess = (
        cookies_env
        if cookies_env
        else ("cookies.txt" if os.path.exists("cookies.txt") else None)
    )
    outdir = tempfile.gettempdir()

    def _run_blocking():
        opts = _ydl_opts(video=video, outdir=outdir, cookies=cookies_guess)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if "entries" in info:
                info = info["entries"][0]
            file_path = ydl.prepare_filename(info)

            # Postprocessor kadang ganti ekstensi -> coba variasi umum
            if not video and file_path.endswith(".webm"):
                base, _ = os.path.splitext(file_path)
                for ext in (".opus", ".m4a", ".mp3"):
                    alt = base + ext
                    if os.path.exists(alt):
                        file_path = alt
                        break

            duration = info.get("duration")
            duration_min = (
                str(timedelta(seconds=int(duration)))[:-3]
                if isinstance(duration, (int, float)) and duration > 0
                else "0:00"
            )
            meta = {
                "title": info.get("title"),
                "thumb": info.get("thumbnail"),
                "url": info.get("webpage_url"),
                "duration_min": duration_min,
            }
            return file_path, meta, video

    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _run_blocking)
    except Exception as e:
        # Kasih pesan jelas cara memperbaiki (cookies / update yt-dlp)
        raise ValueError(
            f"Failed to download from YouTube: {e}. "
            f"Tambahkan cookies.txt (export dari browser) dan set ENV YTDLP_COOKIES, atau perbarui yt-dlp."
        ) from e
