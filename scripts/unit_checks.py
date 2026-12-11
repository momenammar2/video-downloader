#!/usr/bin/env python3
"""Checks for the parts that are easy to get wrong: URL safety, DRM refusal,
duration/size caps, unknown ids, and file cleanup.

Runs without network access or a live server (Flask test client + a stubbed
probe), so it is safe to run anywhere:

    python3 scripts/unit_checks.py
"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("DOWNLOAD_DIR", tempfile.mkdtemp(prefix="vd-test-"))

import app as appmod  # noqa: E402
import downloader  # noqa: E402

client = appmod.app.test_client()
failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ok    {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        failures.append(name)


print("\n== URL validation")
bad_urls = [
    "",
    "ftp://example.com/video",
    "javascript:alert(1)",
    "http://127.0.0.1:8080/admin",
    "http://localhost/video",
    "http://192.168.1.10/video",
    "http://169.254.169.254/latest/meta-data",
]
for url in bad_urls:
    try:
        appmod.validate_url(url)
        check(f"rejects {url!r}", False, "was accepted")
    except appmod.ApiError:
        check(f"rejects {url!r}", True)

try:
    ok = appmod.validate_url("https://www.youtube.com/watch?v=abc")
    check("accepts a normal https link", ok.startswith("https://"))
    bare = appmod.validate_url("youtube.com/watch?v=abc")
    check("adds https to a bare domain", bare == "https://youtube.com/watch?v=abc")
except appmod.ApiError as exc:
    check("accepts a normal https link", False, exc.message)


print("\n== error translation")
cases = [
    ("ERROR: [youtube] x: Sign in to confirm you're not a bot", "فحص بوت"),
    ("ERROR: This video is DRM protected", "DRM"),
    ("ERROR: Private video. Sign in if you've been granted access", "خاص"),
    ("ERROR: unable to download webpage: HTTP Error 404: Not Found", "مش لاقي"),
    ("ERROR: Unsupported URL: https://example.com", "غير مدعوم"),
]
for raw, expected in cases:
    message, hint = downloader.translate_error(raw)
    check(f"{raw[:38]!r} -> {expected}", expected in message or expected in hint, message)

msg, hint = downloader.translate_error("ERROR: [youtube] x: Sign in to confirm you're not a bot")
check("bot errors mention cookies in the hint", "COOKIES_FILE" in hint, hint)


print("\n== format selection")
for key, needle in [("2160", "height<=2160"), ("1080", "height<=1080"), ("720", "height<=720")]:
    selector = downloader.format_selector(key)
    check(f"{key} selector caps height", needle in selector, selector)
check("audio selector asks for audio only", "bestaudio" in downloader.format_selector("audio"))
check("'best' is capped at 4K", "height<=2160" in downloader.format_selector("best"))


print("\n== quality list")
meta = {"max_height": 1080, "has_audio": True, "drm": False, "size_hint": None}
keys = [q["key"] for q in downloader.available_qualities(meta)]
check("1080p source offers best + lower + mp3", keys == ["best", "720", "480", "audio"], str(keys))
check("no DRM source offers nothing", downloader.available_qualities({"drm": True}) == [])
unknown = [q["key"] for q in downloader.available_qualities(
    {"max_height": None, "has_audio": True, "drm": False})]
check("unknown resolution still offers 'best'", unknown[0] == "best", str(unknown))


print("\n== API guard rails")


def stub_probe(payload):
    appmod.downloader.probe = lambda url, cookies_file=None: payload


stub_probe({"drm": True, "duration": 10, "is_live": False, "max_height": 1080,
            "has_audio": True, "title": "t", "thumbnail": None, "uploader": "",
            "webpage_url": "https://x/1", "platform": "test", "size_hint": None})
res = client.post("/api/info", json={"url": "https://example.com/v/1"})
body = res.get_json()
check("DRM is refused with 422", res.status_code == 422, str(res.status_code))
check("DRM message mentions DRM", "DRM" in body.get("error", ""), body.get("error"))

stub_probe({"drm": False, "duration": 10, "is_live": True, "max_height": 1080,
            "has_audio": True, "title": "t", "thumbnail": None, "uploader": "",
            "webpage_url": "https://x/1", "platform": "test", "size_hint": None})
res = client.post("/api/info", json={"url": "https://example.com/v/1"})
check("live streams are refused", res.status_code == 422, str(res.status_code))
check("live message says بث مباشر", "بث" in res.get_json().get("error", ""))

stub_probe({"drm": False, "duration": appmod.MAX_DURATION_SECONDS + 60, "is_live": False,
            "max_height": 1080, "has_audio": True, "title": "t", "thumbnail": None,
            "uploader": "", "webpage_url": "https://x/1", "platform": "test",
            "size_hint": None})
res = client.post("/api/info", json={"url": "https://example.com/v/1"})
check("over-long video is refused", res.status_code == 422, str(res.status_code))

stub_probe({"drm": False, "duration": 10, "is_live": False, "max_height": 1080,
            "has_audio": True, "title": "t", "thumbnail": None, "uploader": "",
            "webpage_url": "https://x/1", "platform": "test",
            "size_hint": (appmod.MAX_FILESIZE_MB + 50) * 1024 * 1024})
res = client.post("/api/info", json={"url": "https://example.com/v/1"})
check("over-size video is refused", res.status_code == 422, str(res.status_code))

res = client.post("/api/info", json={"url": "http://127.0.0.1/v"})
check("SSRF target refused at the API", res.status_code == 400, str(res.status_code))

res = client.post("/api/download", json={"url": "https://example.com/v/1", "quality": "8k"})
check("unknown quality refused", res.status_code == 400, str(res.status_code))

res = client.get("/api/job/deadbeef")
check("unknown job id -> 404", res.status_code == 404, str(res.status_code))

res = client.get("/api/file/deadbeef")
check("unknown file id -> 404", res.status_code == 404, str(res.status_code))


print("\n== cleanup")
tmp = Path(appmod.DOWNLOAD_DIR)
old_file = tmp / "old.mp4"
old_file.write_bytes(b"x" * 1024)
past = time.time() - 3600
os.utime(old_file, (past, past))

job_id = "expiredjob"
appmod.jobs[job_id] = {
    "id": job_id, "status": "done", "stage": "done", "progress": 100,
    "file_path": str(old_file), "download_name": "old.mp4",
    "expires_at": time.time() - 5, "created_at": past,
}
appmod._cleanup_once()
check("expired job removed from memory", job_id not in appmod.jobs)
check("expired file removed from disk", not old_file.exists())

fresh = tmp / "fresh.mp4"
fresh.write_bytes(b"y" * 1024)
appmod.jobs["freshjob"] = {
    "id": "freshjob", "status": "done", "stage": "done", "progress": 100,
    "file_path": str(fresh), "download_name": "fresh.mp4",
    "expires_at": time.time() + 600, "created_at": time.time(),
}
appmod._cleanup_once()
check("unexpired file kept", fresh.exists())
check("unexpired job kept", "freshjob" in appmod.jobs)


print("\n== page")
res = client.get("/")
check("index renders", res.status_code == 200)
check("index is RTL Arabic", 'dir="rtl"' in res.get_data(as_text=True))
res = client.get("/healthz")
check("healthz ok", res.status_code == 200 and res.get_json().get("ok") is True)

print()
if failures:
    print(f"{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("all checks passed")
