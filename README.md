---
title: Video Downloader
emoji: 🎬
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 8080
pinned: false
license: mit
short_description: Arabic RTL video downloader (yt-dlp + ffmpeg)
---

# نزّل — موقع تحميل فيديوهات

موقع كامل وخفيف بيحمّل فيديوهات من كل المنصات اللي `yt-dlp` بيدعمها (يوتيوب، إنستجرام، تيك توك، فيسبوك، X، فيميو، ريديت، Streamable، archive.org وغيرها) بأعلى جودة متاحة، أو صوت MP3.

واجهة عربية RTL، متجاوبة مع الموبايل، بدون تسجيل وبدون قاعدة بيانات. الخلفية Python + yt-dlp + ffmpeg.

## المميزات

- **اختيار الجودة**: أعلى جودة متاحة (لحد 4K)، 1440p، 1080p، 720p، 480p، أو MP3 بـ192 كيلوبت.
- **دمج الصوت والصورة**: بيستخدم ffmpeg، فملف الـ1080p مش بيطلع صامت.
- **شريط تقدّم حقيقي**: النسبة والسرعة والوقت المتبقي، بتحديث كل ثانية تقريبًا.
- **أخطاء عربية واضحة**: رابط خاص، فيديو محذوف، فحص بوت، DRM، محتوى مقفول جغرافيًا.
- **رفض DRM**: المحتوى المشفّر بيترفض قبل ما يبدأ، مش بعد تحميل نصه.
- **حدود أمان**: مدة أقصى وحجم أقصى للفيديو الواحد، وعدد تحميلات متزامنة محدود.
- **تنظيف تلقائي**: الملفات بتتحذف بعد ساعة (قابل للتغيير)، وده بيمنع إن السيرفر يتملى.
- **حماية SSRF**: روابط localhost والشبكات الداخلية مرفوضة، فالسيرفر مش بيتحول لبروكسي.
- **حد للطلبات**: 12 طلب كل 10 دقايق لكل IP (قابل للتغيير).

## التشغيل السريع

### بـ Docker (الأسهل)

```bash
docker compose up --build
```

افتح <http://localhost:8080>.

### بدون Docker

محتاج Python 3.10+ و ffmpeg مثبّت على الجهاز (`apt install ffmpeg` أو `brew install ffmpeg`).

```bash
pip install -r requirements.txt && python3 app.py
```

## النشر أونلاين

### سيرفر VPS صغير + Docker

```bash
# على السيرفر (Ubuntu/Debian)
sudo apt update && sudo apt install -y docker.io docker-compose-plugin git
git clone <repo-url> && cd video-downloader
docker compose up -d --build
```

بعدين حط Caddy أو Nginx قدامه لـHTTPS. مثال Caddy (أسهل، SSL تلقائي):

```
download.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

سيرفر 2GB RAM و2 vCPU كفاية للاستخدام الشخصي.

### Render / Railway

الاتنين بيقروا `Dockerfile` لوحدهم:

1. اعمل Push للمشروع على GitHub.
2. من لوحة التحكم: **New Web Service** (Render) أو **New Project → Deploy from repo** (Railway) واختار الريبو.
3. المنصة هتكتشف Dockerfile وتبني الصورة. لو سألت عن البورت، حطه `8080`.
4. ضيف متغيرات البيئة اللي تحت لو عايز تغيّر الإعدادات.

ملاحظتين مهمين: القرص في الباقات المجانية **مؤقت**، فكل الملفات بتتمسح مع إعادة التشغيل (وده مش مشكلة لأن الملفات بتتحذف أصلًا بعد ساعة). والخدمة المجانية بتنام بعد فترة خمول، فأول طلب بياخد وقت أطول.

## الإعدادات (متغيرات البيئة)

| المتغير | الافتراضي | الوظيفة |
| --- | --- | --- |
| `PORT` | `8080` | البورت |
| `DOWNLOAD_DIR` | `./downloads` | مكان الملفات المؤقتة |
| `MAX_DURATION_SECONDS` | `7200` | أقصى مدة فيديو (ثانية) |
| `MAX_FILESIZE_MB` | `1024` | أقصى حجم ملف (ميجا) |
| `MAX_HEIGHT` | `2160` | أقصى دقة (بكسل) |
| `MAX_CONCURRENT_JOBS` | `2` | عدد التحميلات المتزامنة |
| `FILE_TTL_MINUTES` | `60` | عمر الملف قبل الحذف التلقائي |
| `JOB_TTL_MINUTES` | `120` | عمر الطلب في الذاكرة |
| `RATE_LIMIT_PER_10MIN` | `12` | حد الطلبات لكل IP |
| `COOKIES_FILE` | فاضي | مسار ملف كوكيز (Netscape format) |
| `BLOCK_PRIVATE_HOSTS` | `1` | منع روابط الشبكات الداخلية |

### الكوكيز (للفيديوهات اللي محتاجة تسجيل دخول)

بعض المنصات (يوتيوب أحيانًا، إنستجرام، فيديوهات +18) بترفض التحميل من غير جلسة مسجّلة:

1. سجّل دخول في المتصفح، ونزّل إضافة زي **Get cookies.txt LOCALLY**.
2. صدّر الكوكيز للموقع المطلوب بصيغة Netscape.
3. حط الملف على السيرفر وحدد `COOKIES_FILE=/data/cookies.txt`.

**ملف الكوكيز سرّ.** متحطّهوش على GitHub، وهو مستثنى في `.gitignore` أصلًا.

## الحدود المعروفة

- **يوتيوب بيعمل فحص بوت لسيرفرات الاستضافة.** من IP سيرفر (datacenter) بيرجع: "Sign in to confirm you're not a bot". الموقع بيعرض الرسالة دي بالعربي بوضوح، مش بيفضل يحاول. الحل: كوكيز من متصفح مسجّل، أو سيرفر بـIP بيتقبل.
- **تيك توك وإنستجرام** بقوا بيطلّعوا محتاجين تسجيل دخول في أغلب الحالات، فمحتاجين كوكيز.
- **المحتوى المشفّر بـDRM** (نتفليكس، برايم، شاهد) مرفوض بالتصميم.
- **قوائم التشغيل** مش مدعومة: فيديو واحد في المرة.
- **البث المباشر** مرفوض (لازم يتحفظ الأول).
- **yt-dlp بيتكسر كل فترة** لما المنصات تغيّر حاجة. الحل: `pip install -U yt-dlp` أو `docker compose build --no-cache`.
- **بدون تسجيل دخول ولا قاعدة بيانات**، فالطلبات في الذاكرة: إعادة تشغيل السيرفر بتلغي التحميلات الجارية. عشان كده الـDockerfile بيشغّل worker واحد بـthreads.
- **الاستخدام القانوني مسؤوليتك.** نزّل بس المحتوى اللي عندك حق تحميله.

## الاختبارات

```bash
python3 scripts/unit_checks.py          # فحص الأمان والحدود والتنظيف (بدون إنترنت)
python3 scripts/smoke_test.py http://127.0.0.1:8080   # تحميل حقيقي من منصات
```

نتايج آخر تشغيل (ديسمبر 2026):

| المنصة | الجودة المطلوبة | الناتج | الحجم | المدة |
| --- | --- | --- | --- | --- |
| Facebook | أعلى جودة | AV1 2560×1440 + AAC (mp4) | 23.1 ميجا | 223.9 ث |
| X (Twitter) | 1080p | H.264 1920×1080 + AAC | 20.2 ميجا | 114.4 ث |
| archive.org | 720p | MPEG-4 1280×720 + AC3 (اتعملها remux لـmp4) | 316.6 ميجا | 596.5 ث |
| Streamable | أعلى جودة | H.264 852×480 + AAC | 2.9 ميجا | 12.0 ث |
| Streamable | MP3 | mp3 192k | 0.28 ميجا | 12.0 ث |
| YouTube | 1080p | **مرفوض: فحص بوت** | — | — |

---

# Video Downloader (English)

A small, self-hostable video downloader: Arabic-first RTL web UI, `yt-dlp` backend, `ffmpeg` merging. No accounts, no database, no API keys.

Paste a link, see the title, thumbnail and duration, pick a quality, download. Works for anything `yt-dlp` supports: YouTube, Instagram, TikTok, Facebook, X, Vimeo, Reddit, Streamable, archive.org and more.

## Features

- **Quality choice**: best available (capped at 4K), 1440p, 1080p, 720p, 480p, or audio-only MP3 at 192 kbps.
- **Merged with ffmpeg**, so high-quality files are never silent.
- **Real progress**: percentage, speed and ETA streamed from the download job.
- **Honest errors in Arabic**: private video, deleted video, bot check, DRM, geo-blocked, unsupported link.
- **DRM refused up front**, not after a half-download.
- **Guard rails**: max duration, max file size, limited concurrent jobs, per-IP rate limit.
- **Automatic cleanup**: files expire after an hour (configurable) and are deleted on a timer.
- **SSRF protection**: localhost and private ranges are rejected, so the box cannot be used as a proxy.

## Run it

With Docker (recommended):

```bash
docker compose up --build
# http://localhost:8080
```

Without Docker (needs Python 3.10+ and ffmpeg on PATH):

```bash
pip install -r requirements.txt && python3 app.py
```

## Deploy

**Small VPS (2 GB RAM is plenty):**

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin git
git clone <repo-url> && cd video-downloader
docker compose up -d --build
```

Put Caddy or Nginx in front for HTTPS. Caddy is one line:

```
download.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

**Render / Railway:** push to GitHub, create a web service from the repo, and the platform builds the `Dockerfile`. Set the port to `8080` if asked. Note that free tiers have ephemeral disks (fine here, files are temporary anyway) and sleep when idle.

## Configuration

Same environment variables as the Arabic table above: `PORT`, `DOWNLOAD_DIR`, `MAX_DURATION_SECONDS`, `MAX_FILESIZE_MB`, `MAX_HEIGHT`, `MAX_CONCURRENT_JOBS`, `FILE_TTL_MINUTES`, `JOB_TTL_MINUTES`, `RATE_LIMIT_PER_10MIN`, `COOKIES_FILE`, `BLOCK_PRIVATE_HOSTS`.

### Cookies for gated content

Export cookies for the site from a logged-in browser (Netscape format, e.g. the "Get cookies.txt LOCALLY" extension), place the file on the server, and set `COOKIES_FILE=/data/cookies.txt`. Treat that file as a secret: it is a live session. It is gitignored.

## Known limits

- **YouTube bot-checks datacenter IPs.** From a VPS you get "Sign in to confirm you're not a bot"; the UI shows that clearly in Arabic instead of retrying forever. Cookies or a friendlier IP fix it.
- **TikTok and Instagram** increasingly require a logged-in session, so they need cookies.
- **DRM-protected content** (Netflix, Prime, etc.) is refused by design.
- **Playlists** are not supported: one video per request.
- **Live streams** are refused; wait until they are saved.
- **yt-dlp breaks periodically** when platforms change. Update with `pip install -U yt-dlp` or rebuild the image.
- **No persistence**: jobs are in memory, so restarting cancels in-flight downloads. The image runs a single gunicorn worker with threads for that reason.
- **Legal use is your responsibility.** Only download what you have the right to download.

## Tests

```bash
python3 scripts/unit_checks.py                          # safety, limits, cleanup (offline)
python3 scripts/smoke_test.py http://127.0.0.1:8080     # real downloads, verified with ffprobe
```

The results table above is from an actual run on a datacenter IP in December 2026, including the YouTube failure. Your results depend on your server's IP reputation.

## Project layout

```
app.py              Flask routes, job bookkeeping, cleanup timer
downloader.py       yt-dlp wrapper: probe, format choice, progress, error translation
templates/          index.html (Arabic RTL)
static/             CSS, JS, bundled Cairo webfont (works offline)
scripts/            unit_checks.py, smoke_test.py
Dockerfile          python:3.12-slim + ffmpeg, single gunicorn worker
docker-compose.yml  ports, env, volume, memory limit
```
