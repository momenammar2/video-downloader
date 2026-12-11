"""Video downloader web app: Flask routes, job bookkeeping and file cleanup.

Deliberately small: no database, no accounts. Jobs live in memory and files on
disk with a time-to-live, so a restart only loses in-flight downloads.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

import downloader

# --------------------------------------------------------------------------
# Configuration (environment driven, sane defaults for local use)
# --------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", BASE_DIR / "downloads")).resolve()
MAX_DURATION_SECONDS = int(os.environ.get("MAX_DURATION_SECONDS", 7200))  # 2 hours
MAX_FILESIZE_MB = int(os.environ.get("MAX_FILESIZE_MB", 1024))  # 1 GB
MAX_CONCURRENT_JOBS = int(os.environ.get("MAX_CONCURRENT_JOBS", 2))
FILE_TTL_MINUTES = int(os.environ.get("FILE_TTL_MINUTES", 60))
JOB_TTL_MINUTES = int(os.environ.get("JOB_TTL_MINUTES", 120))
COOKIES_FILE = os.environ.get("COOKIES_FILE", "")
RATE_LIMIT_PER_10MIN = int(os.environ.get("RATE_LIMIT_PER_10MIN", 12))
BLOCK_PRIVATE_HOSTS = os.environ.get("BLOCK_PRIVATE_HOSTS", "1") not in ("0", "false", "False")

DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024  # the API only ever receives JSON with a URL
app.config["JSON_AS_ASCII"] = False

# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
job_slots = threading.Semaphore(MAX_CONCURRENT_JOBS)
rate_buckets: dict[str, deque] = {}
rate_lock = threading.Lock()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, message: str, hint: str = "", status: int = 400):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.status = status


def _is_private_host(host: str) -> bool:
    """Reject localhost and private ranges so the app cannot be used as an SSRF proxy."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return True
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return True
    return False


def validate_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise ApiError("مفيش رابط.", "الصق رابط الفيديو الأول.")
    if len(raw) > 2048:
        raise ApiError("الرابط طويل جدًا.", "اتأكد إنك باعت الرابط لوحده.")
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise ApiError("الرابط لازم يبدأ بـ http أو https.")
    if not parsed.hostname:
        raise ApiError("الرابط مش مفهوم.", "اتأكد إنك باعت رابط كامل.")
    if "." not in parsed.hostname and parsed.hostname != "localhost":
        raise ApiError("الرابط مش مفهوم.", "اتأكد إنك باعت رابط كامل.")
    if BLOCK_PRIVATE_HOSTS and _is_private_host(parsed.hostname):
        raise ApiError("الرابط ده مش مسموح.", "الموقع بيحمّل من منصات الفيديو بس.")
    return raw


def _client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def check_rate_limit() -> None:
    if RATE_LIMIT_PER_10MIN <= 0:
        return
    ip = _client_ip()
    now = time.time()
    with rate_lock:
        bucket = rate_buckets.setdefault(ip, deque())
        while bucket and now - bucket[0] > 600:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_10MIN:
            raise ApiError(
                "عملت طلبات كتير في وقت قصير.",
                "استنى شوية وجرّب تاني.",
                status=429,
            )
        bucket.append(now)


def _clean_name(name: str, fallback: str = "video.mp4") -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "").strip(" .")
    name = re.sub(r"\s+", " ", name)
    return name[:120] or fallback


def _public_job(job: dict) -> dict:
    return {
        "id": job["id"],
        "status": job["status"],
        "stage": job.get("stage", ""),
        "progress": job.get("progress", 0),
        "speed": job.get("speed"),
        "eta": job.get("eta"),
        "downloaded": job.get("downloaded"),
        "total": job.get("total"),
        "title": job.get("title", ""),
        "quality_label": job.get("quality_label", ""),
        "error": job.get("error"),
        "hint": job.get("hint"),
        "filename": job.get("download_name"),
        "filesize": job.get("filesize"),
        "expires_in": max(0, int(job.get("expires_at", 0) - time.time())),
    }


# --------------------------------------------------------------------------
# Download worker
# --------------------------------------------------------------------------

def _run_job(job_id: str) -> None:
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return

    def update(**fields):
        with jobs_lock:
            job.update(fields)

    tracker = downloader.ProgressTracker(
        lambda fields: update(
            stage=fields.get("stage", job.get("stage", "")),
            progress=fields.get("progress", job.get("progress", 0)),
            speed=fields.get("speed"),
            eta=fields.get("eta"),
            downloaded=fields.get("downloaded"),
            total=fields.get("total"),
        )
    )

    try:
        update(status="running", stage="starting")
        path = downloader.download(
            url=job["url"],
            quality=job["quality"],
            dest_dir=DOWNLOAD_DIR,
            tracker=tracker,
            cookies_file=COOKIES_FILE or None,
            max_filesize_mb=MAX_FILESIZE_MB,
            max_duration=MAX_DURATION_SECONDS,
        )
        size = path.stat().st_size
        with jobs_lock:
            job.update(
                status="done",
                stage="done",
                progress=100,
                speed=None,
                eta=None,
                file_path=str(path),
                filesize=size,
                download_name=_clean_name(path.name),
                expires_at=time.time() + FILE_TTL_MINUTES * 60,
            )
    except downloader.UserError as exc:
        with jobs_lock:
            job.update(status="error", stage="error", error=exc.message, hint=exc.hint)
    except Exception as exc:  # noqa: BLE001
        message, hint = downloader.translate_error(str(exc))
        with jobs_lock:
            job.update(status="error", stage="error", error=message, hint=hint)
    finally:
        job_slots.release()


# --------------------------------------------------------------------------
# Cleanup
# --------------------------------------------------------------------------

def _cleanup_once() -> None:
    now = time.time()
    with jobs_lock:
        stale = [
            jid
            for jid, job in jobs.items()
            if job.get("expires_at") and job["expires_at"] < now
        ]
        for jid in stale:
            job = jobs.pop(jid, None)
            path = (job or {}).get("file_path")
            if path:
                try:
                    Path(path).unlink(missing_ok=True)
                except OSError:
                    pass

    # Anything left on disk past the TTL (orphans from crashed runs, partials).
    cutoff = now - FILE_TTL_MINUTES * 60
    for entry in DOWNLOAD_DIR.iterdir():
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError:
            pass


def _cleanup_loop() -> None:
    while True:
        time.sleep(60)
        try:
            _cleanup_once()
        except Exception:  # noqa: BLE001 - the loop must survive
            pass


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

def _size_label(mb: int) -> str:
    if mb >= 1024 and mb % 1024 == 0:
        return f"{mb // 1024} جيجا"
    return f"{mb} ميجا"


@app.route("/")
def index():
    return render_template(
        "index.html",
        max_duration_minutes=MAX_DURATION_SECONDS // 60,
        max_filesize_mb=MAX_FILESIZE_MB,
        max_filesize_label=_size_label(MAX_FILESIZE_MB),
        file_ttl_minutes=FILE_TTL_MINUTES,
    )


@app.route("/healthz")
def healthz():
    return jsonify(
        {
            "ok": True,
            "ffmpeg": downloader.check_ffmpeg(),
            "jobs_running": sum(1 for j in jobs.values() if j["status"] in ("queued", "running")),
        }
    )


@app.route("/api/info", methods=["POST"])
def api_info():
    payload = request.get_json(silent=True) or {}
    try:
        check_rate_limit()
        url = validate_url(payload.get("url", ""))
        meta = downloader.probe(url, cookies_file=COOKIES_FILE or None)

        if meta.get("drm"):
            raise ApiError(
                "الفيديو محمي بـ DRM، ومش ممكن تنزيله.",
                "المحتوى المشفّر مش بيسمح بالتنزيل، ومش هنحاول نكسره.",
                status=422,
            )
        if meta.get("is_live"):
            raise ApiError(
                "ده بث مباشر، مش فيديو محفوظ.",
                "استنى البث يخلص ويتحفظ، وبعدين ابعت الرابط تاني.",
                status=422,
            )

        duration = meta.get("duration")
        if duration and duration > MAX_DURATION_SECONDS:
            raise ApiError(
                f"الفيديو أطول من الحد ({MAX_DURATION_SECONDS // 60} دقيقة).",
                "جرّب فيديو أقصر، أو ارفع الحد من إعدادات الموقع.",
                status=422,
            )

        size_hint = meta.get("size_hint")
        if size_hint and size_hint > MAX_FILESIZE_MB * 1024 * 1024:
            raise ApiError(
                f"حجم الفيديو أكبر من الحد ({MAX_FILESIZE_MB} ميجا).",
                "جرّب جودة أقل، أو ارفع الحد من إعدادات الموقع.",
                status=422,
            )

        qualities = downloader.available_qualities(meta)
        if not qualities:
            raise ApiError(
                "مفيش صيغة متاحة للتحميل من الرابط ده.",
                "جرّب رابط تاني.",
                status=422,
            )

        return jsonify(
            {
                "ok": True,
                "video": {
                    "title": meta["title"],
                    "thumbnail": meta["thumbnail"],
                    "duration": meta["duration"],
                    "uploader": meta["uploader"],
                    "platform": meta["platform"],
                    "webpage_url": meta["webpage_url"],
                    "max_height": meta["max_height"],
                },
                "qualities": qualities,
                "limits": {
                    "max_duration_minutes": MAX_DURATION_SECONDS // 60,
                    "max_filesize_mb": MAX_FILESIZE_MB,
                    "file_ttl_minutes": FILE_TTL_MINUTES,
                },
            }
        )
    except ApiError as exc:
        return jsonify({"ok": False, "error": exc.message, "hint": exc.hint}), exc.status
    except downloader.UserError as exc:
        return jsonify({"ok": False, "error": exc.message, "hint": exc.hint}), 422
    except Exception as exc:  # noqa: BLE001
        message, hint = downloader.translate_error(str(exc))
        return jsonify({"ok": False, "error": message, "hint": hint}), 500


@app.route("/api/download", methods=["POST"])
def api_download():
    payload = request.get_json(silent=True) or {}
    try:
        check_rate_limit()
        url = validate_url(payload.get("url", ""))
        quality = str(payload.get("quality", "best"))
        if quality not in downloader.QUALITIES:
            raise ApiError("جودة غير معروفة.", "اختار جودة من القائمة.")

        job_id = uuid.uuid4().hex
        with jobs_lock:
            active = sum(1 for j in jobs.values() if j["status"] in ("queued", "running"))
            if active >= MAX_CONCURRENT_JOBS * 4:
                raise ApiError(
                    "السيرفر مشغول دلوقتي.",
                    "استنى دقيقة وجرّب تاني.",
                    status=429,
                )
            jobs[job_id] = {
                "id": job_id,
                "url": url,
                "quality": quality,
                "quality_label": downloader.QUALITIES[quality]["label"],
                "status": "queued",
                "stage": "queued",
                "progress": 0,
                "created_at": time.time(),
                "expires_at": 0,
                "title": str(payload.get("title", ""))[:200],
            }

        # Each job takes a slot; the worker thread releases it when finished.
        job_slots.acquire()
        threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()

        return jsonify({"ok": True, "job_id": job_id})
    except ApiError as exc:
        return jsonify({"ok": False, "error": exc.message, "hint": exc.hint}), exc.status
    except downloader.UserError as exc:
        return jsonify({"ok": False, "error": exc.message, "hint": exc.hint}), 422
    except Exception as exc:  # noqa: BLE001
        message, hint = downloader.translate_error(str(exc))
        return jsonify({"ok": False, "error": message, "hint": hint}), 500


@app.route("/api/job/<job_id>")
def api_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"ok": False, "error": "الطلب ده مش موجود.", "hint": "ابدأ من الأول."}), 404
        return jsonify({"ok": True, "job": _public_job(job)})


@app.route("/api/file/<job_id>")
def api_file(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job["status"] != "done" or not job.get("file_path"):
            abort(404)
        path = Path(job["file_path"])
        name = job.get("download_name") or path.name

    if not path.exists():
        abort(410)
    return send_file(path, as_attachment=True, download_name=name, max_age=0)


@app.errorhandler(RequestEntityTooLarge)
def too_large(_exc):
    return jsonify({"ok": False, "error": "الطلب كبير أوي.", "hint": ""}), 413


@app.errorhandler(404)
def not_found(_exc):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "الصفحة مش موجودة.", "hint": ""}), 404
    return render_template("index.html", max_duration_minutes=MAX_DURATION_SECONDS // 60,
                           max_filesize_mb=MAX_FILESIZE_MB,
                           max_filesize_label=_size_label(MAX_FILESIZE_MB),
                           file_ttl_minutes=FILE_TTL_MINUTES), 404


def _start_background() -> None:
    thread = threading.Thread(target=_cleanup_loop, daemon=True)
    thread.start()


_start_background()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "0") in ("1", "true", "True")
    app.run(host="0.0.0.0", port=port, debug=debug, threaded=True)
