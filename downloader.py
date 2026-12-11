"""yt-dlp wrapper: metadata probing, format selection and downloads with progress.

The module keeps all yt-dlp specifics in one place so app.py stays about HTTP
and job bookkeeping. Every user-facing failure is raised as UserError carrying
an Arabic message the UI can show as-is.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

import yt_dlp
from yt_dlp.utils import DownloadError

# Height cap for "best available". Anything above is ignored on purpose: 8K
# transcodes are huge, slow and rarely what someone wants from a phone.
MAX_HEIGHT = int(os.environ.get("MAX_HEIGHT", "2160"))

# Quality keys the API accepts, in the order the UI shows them.
QUALITIES: dict[str, dict[str, Any]] = {
    "best": {"label": "أعلى جودة", "height": None, "audio": False},
    "2160": {"label": "4K", "height": 2160, "audio": False},
    "1440": {"label": "2K", "height": 1440, "audio": False},
    "1080": {"label": "1080p", "height": 1080, "audio": False},
    "720": {"label": "720p", "height": 720, "audio": False},
    "480": {"label": "480p", "height": 480, "audio": False},
    "audio": {"label": "MP3 صوت", "height": None, "audio": True},
}

AUDIO_BITRATE = "192"


class UserError(Exception):
    """A failure worth showing the visitor, already phrased in Arabic."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


# --------------------------------------------------------------------------
# yt-dlp options
# --------------------------------------------------------------------------

def _base_opts(cookies_file: Optional[str] = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "geo_bypass": True,
        "cachedir": False,
        # Keep titles readable but safe on every filesystem.
        "windowsfilenames": True,
        "trim_file_name": 110,
        "ignoreerrors": False,
    }
    if cookies_file and os.path.isfile(cookies_file):
        opts["cookiefile"] = cookies_file
    return opts


def format_selector(quality: str) -> str:
    """Build a yt-dlp format string for one of the UI quality keys."""
    if quality not in QUALITIES:
        raise UserError("جودة غير معروفة.")

    if QUALITIES[quality]["audio"]:
        return "bestaudio/best"

    height = QUALITIES[quality]["height"] or MAX_HEIGHT
    height = min(height, MAX_HEIGHT)
    # Prefer H.264 + AAC so the merged MP4 plays everywhere (phones, WhatsApp,
    # Windows). Fall back to whatever single stream exists.
    return (
        f"bv*[height<={height}][vcodec^=avc1]+ba[ext=m4a]/"
        f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
        f"bv*[height<={height}]+ba/"
        f"b[height<={height}]/b"
    )


# --------------------------------------------------------------------------
# Error translation
# --------------------------------------------------------------------------

_BOT_PATTERNS = (
    "sign in to confirm",
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "bot check",
    "captcha",
)

_PRIVATE_PATTERNS = (
    "private video",
    "this video is private",
    "login required",
    "requires authentication",
    "account authentication",
    "sign in to view",
    "members-only",
    "join this channel",
    "subscription",
    "cookies",
)

_UNAVAILABLE_PATTERNS = (
    "video unavailable",
    "not available",
    "does not exist",
    "has been removed",
    "no video formats found",
    "unable to extract",
    "unsupported url",
    "is not a valid url",
)

_GEO_PATTERNS = ("not available in your country", "geo restricted", "geo-restricted")


def translate_error(raw: str) -> tuple[str, str]:
    """Map a yt-dlp error string to (arabic message, arabic hint)."""
    text = (raw or "").lower()

    if any(p in text for p in _BOT_PATTERNS):
        return (
            "المنصة رفضت الطلب من سيرفر الموقع (فحص بوت).",
            "يوتيوب بيعمل كده مع سيرفرات الاستضافة. الحل: شغّل الموقع على سيرفر تاني، "
            "أو ضيف ملف كوكيز (COOKIES_FILE) من متصفح مسجّل دخول.",
        )
    if "drm" in text:
        return (
            "الفيديو محمي بـ DRM، ومش ممكن تنزيله.",
            "المحتوى المشفّر (زي نتفليكس وبرايم) مش بيسمح بالتنزيل، ومش هنحاول نكسره.",
        )
    if any(p in text for p in _PRIVATE_PATTERNS):
        return (
            "الفيديو خاص أو محتاج تسجيل دخول.",
            "لو الفيديو بتاعك، ضيف ملف كوكيز للموقع عشان يقدر يشوفه.",
        )
    if any(p in text for p in _GEO_PATTERNS):
        return (
            "الفيديو مقفول في بلد السيرفر.",
            "المحتوى ده متاح في دول معينة بس، ومكان السيرفر مش منها.",
        )
    if "unsupported url" in text or "no suitable" in text:
        return ("الرابط غير مدعوم.", "اتأكد إنك باعت رابط فيديو من المنصة نفسها.")
    if "404" in text or "not found" in text or "unable to download webpage" in text:
        return (
            "مش لاقي فيديو في الصفحة دي.",
            "اتأكد إن الرابط بيودّي على فيديو فعلاً، مش على صفحة عادية أو رابط قديم.",
        )
    if any(p in text for p in _UNAVAILABLE_PATTERNS):
        return (
            "مش لاقي الفيديو ده. يمكن اتحذف أو الرابط غلط.",
            "افتح الرابط في المتصفح الأول، ولو شغال ابعتلنا اللينك اللي في شريط العنوان.",
        )
    if "timed out" in text or "timeout" in text or "connection" in text:
        return ("السيرفر مش قادر يوصل للمنصة دلوقتي.", "جرّب تاني بعد شوية.")

    # Last resort: keep the technical reason short and visible.
    short = re.sub(r"\s+", " ", raw or "").strip()
    short = re.sub(r"^ERROR:\s*", "", short, flags=re.I)
    if len(short) > 220:
        short = short[:217] + "..."
    return ("حصل خطأ وأنا بنزّل الفيديو.", short)


# --------------------------------------------------------------------------
# Probing
# --------------------------------------------------------------------------

def _pick_thumbnail(info: dict[str, Any]) -> Optional[str]:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = info.get("thumbnails") or []
    best = None
    for t in thumbs:
        if not t.get("url"):
            continue
        width = t.get("width") or 0
        if best is None or width > (best.get("width") or 0):
            best = t
    return (best or {}).get("url")


def _estimate_size(formats: list[dict[str, Any]], height: int) -> Optional[int]:
    """Rough byte size of the best video at <= height plus its audio."""
    video = None
    for f in formats:
        if f.get("vcodec") == "none":
            continue
        fh = f.get("height") or 0
        if fh > height:
            continue
        size = f.get("filesize") or f.get("filesize_approx")
        if not size:
            continue
        if video is None or fh > (video.get("height") or 0):
            video = {**f, "filesize": size}
    if video is None:
        return None
    audio = 0
    for f in formats:
        if f.get("acodec") in (None, "none"):
            continue
        if f.get("vcodec") != "none":
            continue
        audio = max(audio, f.get("filesize") or f.get("filesize_approx") or 0)
    return int(video["filesize"] + audio) if video["filesize"] else None


def probe(url: str, cookies_file: Optional[str] = None) -> dict[str, Any]:
    """Fetch metadata without downloading. Raises UserError on failure."""
    opts = _base_opts(cookies_file)
    opts["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        message, hint = translate_error(str(exc))
        raise UserError(message, hint) from exc
    except Exception as exc:  # noqa: BLE001 - anything else is still a visitor-facing failure
        message, hint = translate_error(str(exc))
        raise UserError(message, hint) from exc

    if not info:
        raise UserError("مش قادر أقرا الفيديو ده.", "جرّب رابط تاني.")

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise UserError("الرابط ده قائمة تشغيل فاضية.", "ابعت رابط فيديو واحد.")
        raise UserError(
            "الرابط ده قائمة تشغيل، وأنا بنزّل فيديو واحد بس.",
            "افتح الفيديو اللي عايزه وابعت رابطه لوحده.",
        )

    formats = info.get("formats") or []
    # Some sites (Streamable, direct MP4 pages) report a single format with no
    # codec metadata at all. Unknown is not "absent": only an explicit "none"
    # rules a stream out.
    video_formats = [f for f in formats if f.get("vcodec") != "none"]
    heights = sorted({int(f["height"]) for f in video_formats if f.get("height")})
    has_audio = any(f.get("acodec") != "none" for f in formats) if formats else False

    drm = bool(info.get("_has_drm")) or (
        bool(formats) and all(f.get("has_drm") for f in formats)
    )

    duration = info.get("duration")
    duration = int(duration) if duration else None

    return {
        "title": info.get("title") or "فيديو بدون عنوان",
        "thumbnail": _pick_thumbnail(info),
        "duration": duration,
        "uploader": info.get("uploader") or info.get("channel") or info.get("creator") or "",
        "webpage_url": info.get("webpage_url") or url,
        "platform": (info.get("extractor_key") or info.get("extractor") or "").lower(),
        "is_live": bool(info.get("is_live")) or info.get("live_status") == "is_live",
        "max_height": max(heights) if heights else None,
        "heights": heights,
        "has_audio": has_audio,
        "drm": drm,
        "size_hint": _estimate_size(formats, min(MAX_HEIGHT, max(heights) if heights else 0) or MAX_HEIGHT),
    }


def available_qualities(meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Which quality chips make sense for this video."""
    out: list[dict[str, Any]] = []
    if meta.get("drm"):
        return out

    max_height = meta.get("max_height") or 0
    if max_height:
        out.append(
            {
                "key": "best",
                "label": "أعلى جودة",
                "note": f"{min(max_height, MAX_HEIGHT)}p",
                "size": meta.get("size_hint"),
            }
        )
    else:
        # Unknown resolution still means "give me the best you have".
        out.append({"key": "best", "label": "أعلى جودة", "size": meta.get("size_hint")})
    for key in ("2160", "1440", "1080", "720", "480"):
        height = QUALITIES[key]["height"]
        if max_height and height <= max_height and height < min(max_height, MAX_HEIGHT):
            out.append({"key": key, "label": QUALITIES[key]["label"], "size": None})
    if meta.get("has_audio"):
        out.append({"key": "audio", "label": "MP3 صوت", "size": None})
    return out


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------

class ProgressTracker:
    """Turn yt-dlp progress events into one smooth 0-100 figure.

    yt-dlp reports each stream separately (video, then audio). Summing the
    requested formats' sizes keeps the bar monotonic instead of jumping back
    to zero when the audio phase starts.
    """

    def __init__(self, callback: Callable[[dict[str, Any]], None]):
        self.callback = callback
        self.completed = 0
        self.total: Optional[int] = None
        self.last_pct = 0.0

    def _emit(self, **fields: Any) -> None:
        self.callback(fields)

    def progress_hook(self, d: dict[str, Any]) -> None:
        info = d.get("info_dict") or {}
        status = d.get("status")

        if self.total is None:
            requested = info.get("requested_formats") or []
            sizes = [f.get("filesize") or f.get("filesize_approx") for f in requested]
            if len(requested) > 1 and all(sizes):
                self.total = int(sum(sizes))
            elif len(requested) <= 1:
                self.total = d.get("total_bytes") or d.get("total_bytes_estimate")

        if status == "downloading":
            downloaded = d.get("downloaded_bytes") or 0
            pct: Optional[float] = None
            if self.total:
                pct = min(99.5, (self.completed + downloaded) / self.total * 100)
            else:
                file_total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if file_total:
                    pct = min(99.5, downloaded / file_total * 100)
            if pct is not None:
                self.last_pct = max(self.last_pct, pct)
            self._emit(
                stage="downloading",
                progress=round(self.last_pct, 1),
                speed=d.get("speed"),
                eta=d.get("eta"),
                downloaded=self.completed + downloaded,
                total=self.total,
            )
        elif status == "finished":
            self.completed += d.get("total_bytes") or d.get("downloaded_bytes") or 0
            self._emit(
                stage="processing",
                progress=round(max(self.last_pct, 99.0), 1),
                speed=None,
                eta=None,
                downloaded=self.completed,
                total=self.total,
            )
        elif status == "error":
            self._emit(stage="error")

    def postprocessor_hook(self, d: dict[str, Any]) -> None:
        if d.get("status") == "started":
            self._emit(stage="processing", progress=99.0)


def _find_output(dest_dir: Path, info: dict[str, Any], ydl: yt_dlp.YoutubeDL) -> Optional[Path]:
    """Locate the finished file, whatever extension the postprocessors chose."""
    for req in info.get("requested_downloads") or []:
        path = req.get("filepath") or req.get("_filename")
        if path and Path(path).exists():
            return Path(path)

    try:
        prepared = Path(ydl.prepare_filename(info))
    except Exception:  # noqa: BLE001
        prepared = None

    if prepared:
        if prepared.exists():
            return prepared
        stem = prepared.with_suffix("")
        matches = sorted(
            (p for p in dest_dir.glob(stem.name + ".*") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if matches:
            return matches[0]
    return None


def download(
    url: str,
    quality: str,
    dest_dir: Path,
    tracker: ProgressTracker,
    cookies_file: Optional[str] = None,
    max_filesize_mb: Optional[int] = None,
    max_duration: Optional[int] = None,
) -> Path:
    """Download one video. Returns the path of the finished file."""
    if quality not in QUALITIES:
        raise UserError("جودة غير معروفة.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    opts = _base_opts(cookies_file)
    opts.update(
        {
            "format": format_selector(quality),
            "outtmpl": str(dest_dir / "%(title).100B [%(id)s].%(ext)s"),
            "merge_output_format": "mp4",
            "progress_hooks": [tracker.progress_hook],
            "postprocessor_hooks": [tracker.postprocessor_hook],
            "overwrites": True,
            "continuedl": True,
        }
    )

    if max_filesize_mb:
        opts["max_filesize"] = int(max_filesize_mb) * 1024 * 1024

    if QUALITIES[quality]["audio"]:
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": AUDIO_BITRATE,
            }
        ]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                raise UserError("التحميل وقف من غير ما يخلّص.", "جرّب تاني.")

            if info.get("_type") == "playlist":
                entries = [e for e in (info.get("entries") or []) if e]
                if not entries:
                    raise UserError("مفيش فيديو في الرابط ده.", "ابعت رابط فيديو واحد.")
                info = entries[0]

            if max_duration and info.get("duration") and info["duration"] > max_duration:
                raise UserError(
                    f"الفيديو أطول من الحد المسموح ({max_duration // 60} دقيقة).",
                    "جرّب فيديو أقصر.",
                )

            path = _find_output(dest_dir, info, ydl)
    except DownloadError as exc:
        raw = str(exc)
        if "max-filesize" in raw.lower() or "larger than max" in raw.lower():
            raise UserError(
                f"حجم الملف أكبر من الحد المسموح ({max_filesize_mb} ميجا).",
                "جرّب جودة أقل.",
            ) from exc
        message, hint = translate_error(raw)
        raise UserError(message, hint) from exc
    except UserError:
        raise
    except Exception as exc:  # noqa: BLE001
        message, hint = translate_error(str(exc))
        raise UserError(message, hint) from exc

    if not path or not path.exists() or path.stat().st_size == 0:
        raise UserError(
            "التحميل خلص بس الملف مش موجود.",
            "جرّب تاني، ولو بتتكرر جرّب جودة تانية.",
        )

    # Some sources only offer odd containers (archive.org serves AVI, older
    # sites serve FLV). Remux to MP4 without re-encoding so the file plays on
    # phones. If ffmpeg refuses, keep the original: a playable file beats a
    # pretty error.
    if not QUALITIES[quality]["audio"]:
        path = _remux_to_mp4(path)

    return path


_REMUXABLE = {".avi", ".flv", ".mov", ".mpeg", ".mpg", ".3gp", ".ts", ".wmv"}


def _remux_to_mp4(path: Path) -> Path:
    if path.suffix.lower() not in _REMUXABLE or not shutil.which("ffmpeg"):
        return path

    target = path.with_suffix(".mp4")
    cmd = [
        "ffmpeg", "-nostdin", "-y", "-loglevel", "error",
        "-i", str(path),
        "-c", "copy", "-movflags", "+faststart",
        str(target),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        return path

    if result.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        return path

    path.unlink(missing_ok=True)
    return target


def human_size(num: Optional[float]) -> str:
    if not num:
        return ""
    for unit in ("بايت", "كيلو", "ميجا", "جيجا"):
        if num < 1024 or unit == "جيجا":
            return f"{num:.0f} {unit}" if unit == "بايت" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} جيجا"


def check_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg"))
