# YukkiMusic/utils/fallback.py
import os
import re
from typing import Tuple, Dict, Any

from yt_dlp import YoutubeDL

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def _fmt(video: bool) -> str:
    # format stabil; sesuaikan kalau perlu
    return "bestvideo+bestaudio/best" if video else "bestaudio/best"


def _outtmpl(video: bool) -> str:
    # nama file unik per-ID agar tidak ketuker cache
    return os.path.join(DOWNLOAD_DIR, "%(id)s.%(ext)s")


async def download(query_or_url: str, video: bool = False) -> Tuple[str, Dict[str, Any], bool]:
    """
    Download dari URL/ID/teks.
    - Kalau URL/ID diberi → ambil tepat video itu
    - Kalau teks search → ambil entri pertama
    Return: (file_path, meta, is_video)
    """
    ydl_opts = {
        "format": _fmt(video),
        "outtmpl": _outtmpl(video),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4" if video else "m4a",
    }

    # Kalau hanya ID 11 char → jadikan URL penuh
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", query_or_url or ""):
        query_or_url = f"https://www.youtube.com/watch?v={query_or_url}"

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(query_or_url, download=True)
        if "entries" in info:  # hasil pencarian
            info = info["entries"][0]
        out_path = ydl.prepare_filename(info)

    meta = {
        "title": info.get("title"),
        "thumb": info.get("thumbnail"),
        "url": info.get("webpage_url"),
        "duration_min": int((info.get("duration") or 0) / 60),
    }
    return out_path, meta, video