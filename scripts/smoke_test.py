#!/usr/bin/env python3
"""End-to-end smoke test against a running instance.

Usage:
    python3 scripts/smoke_test.py [BASE_URL] [case ...]

Each case is probed, downloaded, then checked with ffprobe: a real video needs
both a video and an audio stream (MP3 needs only audio). Prints one block per
case with the numbers it actually measured.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
OUT = Path("/tmp/smoke-out")
OUT.mkdir(parents=True, exist_ok=True)

CASES = {
    "facebook": ("https://www.facebook.com/AmrKhaled/videos/1639543416708035/", "best"),
    "x": ("https://x.com/SpaceX/status/1732824684683784516", "1080"),
    "archive": ("https://archive.org/details/BigBuckBunny_124", "720"),
    "streamable": ("https://streamable.com/moo", "best"),
    "youtube": ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "1080"),
    "bogus": ("https://example.com/definitely-not-a-video-page", "best"),
    "audio": ("https://streamable.com/moo", "audio"),
}


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read())


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as res:
        return res.read()


def ffprobe(path):
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,width,height",
        "-show_entries", "format=duration,size,bit_rate",
        "-of", "json", str(path),
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        return None
    return json.loads(out.stdout)


def run_case(name):
    url, quality = CASES[name]
    print(f"\n=== {name} :: {url} :: quality={quality}")
    started = time.time()

    info = post("/api/info", {"url": url})
    if not info.get("ok"):
        print(f"  probe FAILED: {info.get('error')}")
        if info.get("hint"):
            print(f"  hint: {info['hint']}")
        return

    video = info["video"]
    print(f"  title      : {video['title'][:70]}")
    print(f"  platform   : {video['platform']}  duration={video['duration']}s  max={video['max_height']}p")
    print(f"  qualities  : {[q['key'] for q in info['qualities']]}")

    job = post("/api/download", {"url": url, "quality": quality})
    if not job.get("ok"):
        print(f"  download FAILED: {job.get('error')}")
        return

    job_id = job["job_id"]
    status = {}
    deadline = time.time() + 600
    while time.time() < deadline:
        status = json.loads(get(f"/api/job/{job_id}"))["job"]
        if status["status"] in ("done", "error"):
            break
        time.sleep(1.5)

    if status.get("status") != "done":
        print(f"  job FAILED: {status.get('error')} / {status.get('hint')}")
        return

    target = OUT / f"{name}{Path(status['filename']).suffix}"
    target.write_bytes(get(f"/api/file/{job_id}"))
    meta = ffprobe(target)
    if not meta:
        print("  ffprobe could not read the file")
        return

    streams = meta.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = meta.get("format", {})
    print(f"  file       : {target.name}  {target.stat().st_size/1024/1024:.2f} MB")
    print(f"  duration   : {float(fmt.get('duration', 0)):.1f}s")
    if v:
        print(f"  video      : {v.get('codec_name')} {v.get('width')}x{v.get('height')}")
    else:
        print("  video      : NONE")
    if a:
        print(f"  audio      : {a.get('codec_name')}")
    else:
        print("  audio      : NONE")
    print(f"  took       : {time.time() - started:.0f}s")
    print(f"  verdict    : {'OK' if (a and (v or quality == 'audio')) else 'PROBLEM'}")


if __name__ == "__main__":
    names = sys.argv[2:] or list(CASES)
    for name in names:
        if name not in CASES:
            print(f"unknown case {name}")
            continue
        try:
            run_case(name)
        except Exception as exc:  # noqa: BLE001
            print(f"  EXCEPTION: {exc}")
