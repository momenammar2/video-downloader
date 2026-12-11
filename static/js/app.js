/* نزّل — client logic: probe a link, pick a quality, poll the job, hand over the file. */

(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  const el = {
    form: $("#form"),
    url: $("#url"),
    paste: $("#paste"),
    submit: $("#submit"),
    alert: $("#alert"),
    alertTitle: $("#alert-title"),
    alertHint: $("#alert-hint"),
    videoCard: $("#video-card"),
    thumb: $("#thumb"),
    duration: $("#duration"),
    platform: $("#platform"),
    title: $("#title"),
    uploader: $("#uploader"),
    qualities: $("#qualities"),
    download: $("#download"),
    progressCard: $("#progress-card"),
    stage: $("#stage"),
    pct: $("#pct"),
    bar: $("#bar"),
    speed: $("#speed"),
    eta: $("#eta"),
    progressTitle: $("#progress-title"),
    doneCard: $("#done-card"),
    doneName: $("#done-name"),
    doneSub: $("#done-sub"),
    save: $("#save"),
    again: $("#again"),
    features: $("#features"),
  };

  const state = {
    video: null,
    quality: "best",
    jobId: null,
    timer: null,
    busy: false,
  };

  // ---------- helpers ----------

  function setBusy(btn, busy) {
    if (!btn) return;
    btn.classList.toggle("is-busy", busy);
    btn.disabled = busy;
  }

  function showAlert(title, hint) {
    el.alertTitle.textContent = title || "حصل خطأ.";
    el.alertHint.textContent = hint || "";
    el.alert.hidden = false;
  }

  function clearAlert() {
    el.alert.hidden = true;
    el.alertTitle.textContent = "";
    el.alertHint.textContent = "";
  }

  function fmtDuration(seconds) {
    if (!seconds && seconds !== 0) return "";
    const s = Math.max(0, Math.round(seconds));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
  }

  function fmtSize(bytes) {
    if (!bytes) return "";
    const units = ["بايت", "كيلو", "ميجا", "جيجا"];
    let n = bytes;
    let i = 0;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i++;
    }
    return i === 0 ? `${Math.round(n)} ${units[i]}` : `${n.toFixed(1)} ${units[i]}`;
  }

  function fmtSpeed(bytesPerSec) {
    if (!bytesPerSec) return "";
    const mb = bytesPerSec / (1024 * 1024);
    if (mb >= 1) return `${mb.toFixed(1)} ميجا/ث`;
    return `${Math.max(1, Math.round(bytesPerSec / 1024))} كيلو/ث`;
  }

  function fmtEta(seconds) {
    if (seconds === null || seconds === undefined) return "";
    if (seconds < 60) return `باقي ${Math.max(1, Math.round(seconds))} ثانية`;
    const m = Math.floor(seconds / 60);
    const s = Math.round(seconds % 60);
    return s ? `باقي ${m} د ${s} ث` : `باقي ${m} دقيقة`;
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    let data = null;
    try {
      data = await res.json();
    } catch (err) {
      data = null;
    }
    if (!data) {
      throw { error: "السيرفر مش بيرد بشكل صحيح.", hint: "جرّب تاني بعد شوية." };
    }
    if (!res.ok || data.ok === false) {
      throw { error: data.error || "حصل خطأ.", hint: data.hint || "" };
    }
    return data;
  }

  // ---------- rendering ----------

  function resetViews({ keepUrl = true } = {}) {
    clearAlert();
    el.videoCard.hidden = true;
    el.progressCard.hidden = true;
    el.doneCard.hidden = true;
    el.features.hidden = false;
    el.qualities.innerHTML = "";
    state.video = null;
    state.jobId = null;
    if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
    setBusy(el.submit, false);
    setBusy(el.download, false);
    if (!keepUrl) el.url.value = "";
  }

  function renderVideo(video, qualities) {
    state.video = video;
    el.thumb.src = video.thumbnail || "";
    el.thumb.alt = video.title || "";
    el.thumb.onerror = () => {
      el.thumb.removeAttribute("src");
    };
    el.duration.textContent = fmtDuration(video.duration);
    el.duration.hidden = !video.duration;
    el.platform.textContent = video.platform || "video";
    el.platform.hidden = !video.platform;
    el.title.textContent = video.title || "";
    el.uploader.textContent = video.uploader || "";

    el.qualities.innerHTML = "";
    const first = qualities[0] ? qualities[0].key : "best";
    state.quality = first;

    qualities.forEach((q) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "q";
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", String(q.key === first));
      btn.dataset.key = q.key;

      const label = document.createElement("span");
      label.textContent = q.label;
      btn.appendChild(label);

      const note = q.size ? fmtSize(q.size) : q.note;
      if (note) {
        const size = document.createElement("span");
        size.className = "q-size";
        size.textContent = note;
        btn.appendChild(size);
      }

      btn.addEventListener("click", () => {
        state.quality = q.key;
        el.qualities.querySelectorAll(".q").forEach((other) => {
          other.setAttribute("aria-checked", String(other === btn));
        });
      });

      el.qualities.appendChild(btn);
    });

    el.videoCard.hidden = false;
    el.features.hidden = true;
    el.doneCard.hidden = true;
    el.progressCard.hidden = true;
  }

  const STAGE_TEXT = {
    queued: "في انتظار الدور...",
    starting: "بنبدأ التحميل...",
    downloading: "بننزّل الفيديو...",
    processing: "بندمج الصوت والصورة...",
    done: "خلصنا.",
    error: "حصل خطأ.",
  };

  function renderJob(job) {
    if (job.status === "error") {
      if (state.timer) {
        clearInterval(state.timer);
        state.timer = null;
      }
      el.progressCard.hidden = true;
      el.videoCard.hidden = false;
      setBusy(el.download, false);
      showAlert(job.error || "التحميل فشل.", job.hint || "");
      return;
    }

    if (job.status === "done") {
      if (state.timer) {
        clearInterval(state.timer);
        state.timer = null;
      }
      el.progressCard.hidden = true;
      el.videoCard.hidden = true;
      el.doneCard.hidden = false;
      const ext = (job.filename || "").split(".").pop().toUpperCase();
      el.doneName.textContent = (state.video && state.video.title) || job.filename || "";
      el.doneSub.textContent = [fmtSize(job.filesize), ext].filter(Boolean).join(" · ");
      el.save.href = `/api/file/${job.id}`;
      el.save.setAttribute("download", job.filename || "");
      return;
    }

    el.progressCard.hidden = false;
    const pct = Math.max(0, Math.min(100, job.progress || 0));
    el.bar.style.width = `${pct}%`;
    el.pct.textContent = `${Math.round(pct)}%`;

    let stage = STAGE_TEXT[job.stage] || STAGE_TEXT[job.status] || "شغال...";
    if (job.stage === "downloading" && state.quality === "audio") {
      stage = "بننزّل الصوت...";
    }
    el.stage.textContent = stage;
    el.speed.textContent = fmtSpeed(job.speed);
    el.eta.textContent = job.stage === "downloading" ? fmtEta(job.eta) : "";
    el.progressTitle.textContent = state.video ? state.video.title : "";
  }

  // ---------- actions ----------

  async function probe() {
    const url = el.url.value.trim();
    if (!url) {
      showAlert("مفيش رابط.", "الصق رابط الفيديو الأول.");
      el.url.focus();
      return;
    }
    resetViews();
    setBusy(el.submit, true);
    try {
      const data = await postJSON("/api/info", { url });
      renderVideo(data.video, data.qualities);
    } catch (err) {
      showAlert(err.error, err.hint);
    } finally {
      setBusy(el.submit, false);
    }
  }

  async function startDownload() {
    if (!state.video) return;
    clearAlert();
    setBusy(el.download, true);
    try {
      const data = await postJSON("/api/download", {
        url: state.video.webpage_url || el.url.value.trim(),
        quality: state.quality,
        title: state.video.title,
      });
      state.jobId = data.job_id;
      el.videoCard.hidden = true;
      el.progressCard.hidden = false;
      el.bar.style.width = "0%";
      el.pct.textContent = "0%";
      el.stage.textContent = STAGE_TEXT.queued;
      el.speed.textContent = "";
      el.eta.textContent = "";
      el.progressTitle.textContent = state.video.title || "";
      poll();
    } catch (err) {
      setBusy(el.download, false);
      showAlert(err.error, err.hint);
    }
  }

  function poll() {
    if (state.timer) clearInterval(state.timer);
    let failures = 0;

    const tick = async () => {
      if (!state.jobId) return;
      try {
        const res = await fetch(`/api/job/${state.jobId}`);
        if (!res.ok) throw new Error("bad status");
        const data = await res.json();
        failures = 0;
        renderJob(data.job);
      } catch (err) {
        failures += 1;
        if (failures >= 8) {
          clearInterval(state.timer);
          state.timer = null;
          el.progressCard.hidden = true;
          el.videoCard.hidden = false;
          setBusy(el.download, false);
          showAlert("الاتصال بالسيرفر اتقطع.", "جرّب تاني.");
        }
      }
    };

    state.timer = setInterval(tick, 900);
    tick();
  }

  async function pasteFromClipboard() {
    try {
      if (!navigator.clipboard || !navigator.clipboard.readText) {
        throw new Error("unsupported");
      }
      const text = await navigator.clipboard.readText();
      if (text) {
        el.url.value = text.trim();
        probe();
      }
    } catch (err) {
      // Clipboard needs https or localhost, and a user gesture on some browsers.
      el.url.focus();
      showAlert("مش قادر أقرا من الحافظة.", "الصق الرابط في الخانة بـ Ctrl+V أو ضغطة طويلة.");
    }
  }

  // ---------- wiring ----------

  el.form.addEventListener("submit", (event) => {
    event.preventDefault();
    probe();
  });

  el.paste.addEventListener("click", pasteFromClipboard);
  el.download.addEventListener("click", startDownload);

  el.again.addEventListener("click", () => {
    resetViews({ keepUrl: false });
    el.url.focus();
  });

  el.url.addEventListener("input", () => {
    if (!el.alert.hidden) clearAlert();
  });
})();
