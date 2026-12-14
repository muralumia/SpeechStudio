"use strict";
const $ = (id) => document.getElementById(id);
const states = {
  queued: "В очереди",
  validating: "Проверка файла",
  extracting: "Извлечение звука",
  transcribing: "Распознавание",
  postprocessing: "Подготовка текста",
  completed: "Готово",
  failed: "Ошибка",
  cancelled: "Отменено",
  interrupted: "Прервано",
};
const errors = {
  tracks_empty: "Нет текста для перевода.",
  tracks_limit: "Слишком длинная запись. Разделите на части.",
  tracks_changed: "Текст изменился. Запустите перевод заново.",
  tracks_conflict: "Задание уже запущено или текст изменился. Обновите страницу.",
  tracks_invalid: "Модель вернула неполный перевод. Попробуйте другую модель.",
  preview_busy: "Уже готовится видео. Повторно откройте запись чуть позже.",
  preview_size: "Копия превышает лимит размера файла.",
  preview_failed: "Не удалось подготовить видео. Проверьте FFmpeg с libvpx и libopus.",
  notes_conflict:
    "Запись изменилась или задание уже запущено. Скопируйте правки и обновите страницу.",
  notes_missing: "Установите llama.cpp и выбранную модель через InstallNotes.ps1.",
  notes_gpu:
    "Не подтверждена загрузка модели на выбранный Vulkan GPU. Проверьте драйвер и номер GPU.",
  notes_changed: "Расшифровка изменилась. Создайте конспект заново.",
  notes_oom: "Недостаточно памяти. Освободите видеопамять или выберите 4B.",
  notes_engine: "Ошибка llama.cpp. Проверьте модель и установку движка.",
  notes_invalid: "Модель вернула некорректный ответ. Попробуйте другую модель.",
  notes_limit: "Запись требует более 512 частей. Разделите её перед обработкой.",
  notes_empty: "Нет текста для конспекта.",
  notes_incomplete: "Модель не завершила раздел. Попробуйте другую модель.",
  youtube_audio: "Не удалось получить подходящий звук. Проверьте доступность аудиодорожки.",
  link_busy: "Сейчас загружается другая ссылка. Дождитесь завершения или отмените загрузку.",
  link_missing: "Это задание уже недоступно. Откройте историю.",
  state_conflict: "Состояние задания изменилось. Проверьте текущий этап.",
  youtube_link: "Вставьте ссылку youtube.com/watch?v=… или youtu.be/… без плейлиста.",
  youtube_network: "Не удалось связаться с YouTube. Проверьте интернет и повторите попытку.",
  youtube_access:
    "YouTube не предоставил доступ. Выберите доступное публичное видео без ограничений.",
  video_format: "Нет подходящего MP4 со звуком. Попробуйте другое видео или качество.",
  video_tools: "Проверьте установку yt-dlp, Deno и FFmpeg по инструкции 1.2.0.",
  video_merge: "Не удалось собрать MP4. Проверьте FFmpeg и повторите загрузку.",
  youtube_failed: "Скачать не удалось. Проверьте доступность видео и версию yt-dlp.",
  video_io: "Проверьте свободное место и права на папку данных.",
  video_busy: "Уже есть загрузка или файл сохраняется. Проверьте её состояние.",
  video_missing: "Копия уже удалена. Обновите страницу.",
  invalid_name_or_extension: "Проверьте имя и формат файла.",
  empty_file: "В файле нет данных.",
  probe_unavailable: "Не найден FFprobe. Проверьте установку.",
  ffmpeg_unavailable: "Не найден FFmpeg. Проверьте установку.",
  extraction_failed: "Не удалось извлечь звук. Проверьте файл и выбранную дорожку.",
  engine_failed: "Распознавание прервалось. Проверьте модель и повторите задачу.",
  invalid_media: "FFprobe не распознал содержимое файла.",
  audio_track_missing: "Выбранной аудиодорожки нет.",
  duration_limit: "Длительность превышает лимит.",
  duration_unknown: "Длительность не определена.",
  decoded_duration_limit: "Декодированный звук превышает лимит.",
  model_changed:
    "Модель изменилась. Добавьте файл заново или верните прежнюю модель и повторите задачу.",
  engine_or_model_missing: "Проверьте путь к модели и whisper-cli.",
  vulkan_unavailable: "Использование Vulkan не подтверждено. Проверьте устройство и сборку.",
  vulkan_failed: "Задача Vulkan завершилась ошибкой.",
  out_of_memory: "Движку не хватило памяти.",
  upload_limit: "Файл превышает лимит.",
  history_limit: "Достигнут лимит истории.",
  upload_busy: "Сейчас идёт другая загрузка. Повторите позже.",
  disk_reserve: "Недостаточно свободного места.",
  edit_conflict: "Текст уже изменён в другой вкладке. Откройте запись заново.",
  timeout: "Истекло время операции.",
};
const icons = {
  filter: "M3 6h18M6 12h12M9 18h6",
  silent: "M3 9h4l5-5v16l-5-5H3ZM16 9l6 6m0-6-6 6",
  volume: "M3 9h4l5-5v16l-5-5H3ZM16 8q4 4 0 8M19 5q7 7 0 14",
  wave: "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  plus: "M5 12h14M12 5v14",
  tune: "M3 6h6m4 0h8M3 12h12m4 0h2M3 18h2m4 0h12M9 4h4v4H9zM15 10h4v4h-4zM5 16h4v4H5z",
  moon: "M20.6 14A9 9 0 0 1 10 3.4 9 9 0 1 0 20.6 14Z",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM15 15l6 6",
  library: "M4 6h6l2 2h8a1 1 0 0 1 1 1v10H3V6zM6 3h6l2 2h5",
  left: "m14 6-6 6 6 6",
  right: "m10 6 6 6-6 6",
  up: "m6 15 6-6 6 6",
  down: "m6 9 6 6 6-6",
  close: "M6 6l12 12M6 18 18 6",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM8 12l3 3 5-6",
  upload: "M12 16V3M6 9l6-6 6 6M4 16v5h16v-5",
  download: "M12 3v12M6 9l6 6 6-6M4 16v5h16v-5",
  info: "M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0M12 11v5m0-9v.5",
  trash: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  play: "M7 4v16l13-8Z",
  pause: "M8 5v14m8-14v14",
  video: "M4 5h16q1 0 1 1v12q0 1-1 1H4q-1 0-1-1V6q0-1 1-1M10 9l5 3-5 3Z",
  save: "M4 3h12l5 5v13H3V3zM7 3v6h9V3M7 21v-8h10v8",
  copy: "M8 8h12v13H8zM4 16V3h11",
  undo: "m8 5-5 5 5 5M3 10h12a6 6 0 0 1 0 12",
  clock: "M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0M12 6v6l4 2",
};
function icon(el, name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"),
    path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", icons[name]);
  svg.append(path);
  el.replaceChildren(svg);
}
document.querySelectorAll("[data-i]").forEach((el) => icon(el, el.dataset.i));
function theme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  icon($("theme"), dark ? "sun" : "moon");
  $("theme").title = dark ? "Светлая тема" : "Тёмная тема";
}
let preferred = matchMedia("(prefers-color-scheme:dark)").matches;
try {
  preferred = JSON.parse(localStorage.getItem("studioDark")) ?? preferred;
} catch {}
// Only the decoration animates. Keep the live controls and media clock
// available throughout, including rapid reversals of the theme switch.
function bloom(dark) {
  const root = document.documentElement;
  root.classList.remove("bloom-in", "bloom-out");
  if (!matchMedia("(prefers-reduced-motion: no-preference)").matches) return;
  if (!root.style.getPropertyValue("--petals")) {
    const points = Array.from({ length: 256 }, (_, i) => {
      const a = (i * Math.PI) / 128;
      const radius = 44 + 5.5 * Math.cos(8 * a);
      return [Math.cos(a), Math.sin(a)].map((v) => (50 + v * radius).toFixed(3) + "%").join(" ");
    });
    root.style.setProperty("--petals", `polygon(${points.join(",")})`);
  }
  root.classList.add(dark ? "bloom-in" : "bloom-out");
}
document.body.addEventListener("animationend", (event) => {
  if (event.animationName === "bloom" || event.animationName === "fold") {
    document.documentElement.classList.remove("bloom-in", "bloom-out");
  }
});
theme(preferred);
$("theme").onclick = () => {
  const dark = !document.documentElement.classList.contains("dark");
  theme(dark);
  bloom(dark);
  try {
    localStorage.setItem("studioDark", JSON.stringify(dark));
  } catch {}
};
let token = "",
  files = [],
  current = null,
  dirty = false,
  saving = false,
  editing = 0,
  selection = 0;
let offset = 0,
  group = "all",
  pages = 0,
  rows = [],
  lastList = "",
  lastTarget = null;
const terminal = new Set(["failed", "cancelled", "interrupted", "completed"]);
const category = (j) =>
  j.state === "completed" ? "done" : terminal.has(j.state) ? "other" : "active";
const show = (id, value) => {
  $(id).textContent = value;
};
let toast;
function notify(msg) {
  if ($("notice").textContent === msg) return;
  clearTimeout(toast);
  show("notice", msg);
  toast = setTimeout(() => show("notice", ""), 4500);
}
async function safe(fn) {
  try {
    await fn();
  } catch (e) {
    notify(e.message);
  }
}
async function api(path, options = {}) {
  const response = await fetch("/api/v1/" + path, {
    ...options,
    headers: { "X-Studio-Token": token, ...options.headers },
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw Error(
      errors[detail] ||
        (response.status === 403
          ? "Обновите страницу для нового сеанса."
          : "Запрос не выполнен (" +
            response.status +
            "). " +
            (typeof detail === "string" ? detail : "")),
    );
  }
  return response.json();
}
document
  .querySelectorAll("[data-close]")
  .forEach((el) => (el.onclick = () => el.closest("dialog").close()));
function ask(title, explain, accept) {
  const dialog = $("confirm");
  show("question", title);
  show("explain", explain);
  show("accept", accept);
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => (dialog.onclose = () => resolve(dialog.returnValue === "yes")));
}
function choose(list) {
  files = Array.from(list);
  show("chosen", files.map((f) => f.name).join(", "));
  show("uploadstatus", "");
  $("files").value = "";
  if (!$("add").open) $("add").showModal();
}
$("new").onclick = $("pick").onclick = () => choose([]);
$("files").onchange = (e) => choose(e.target.files);
$("add").oncancel = (e) => {
  if ($("upload").disabled) e.preventDefault();
};
window.ondragover = (e) => {
  e.preventDefault();
  if (e.dataTransfer.types.includes("Files") && !document.querySelector("dialog[open]"))
    $("dropOverlay").hidden = false;
};
window.ondragleave = (e) => {
  if (!e.relatedTarget) $("dropOverlay").hidden = true;
};
window.ondrop = (e) => {
  e.preventDefault();
  $("dropOverlay").hidden = true;
  if (
    e.dataTransfer.files.length &&
    !$("upload").disabled &&
    !document.querySelector("#monitor[open],#confirm[open]")
  )
    choose(e.dataTransfer.files);
};
$("upload").onclick = async () => {
  const track = Number($("track").value);
  if (!files.length || !Number.isInteger(track) || track < 1 || track > 64) {
    show("uploadstatus", "Выберите файл и дорожку от 1 до 64.");
    return;
  }
  const controls = $("add").querySelectorAll("button,input,select");
  controls.forEach((el) => (el.disabled = true));
  let accepted = 0,
    duplicates = 0,
    last;
  try {
    while (files.length) {
      const f = files[0];
      show("uploadstatus", "Загрузка · " + f.name);
      const q = new URLSearchParams({ name: f.name, lang: $("lang").value, track: track - 1 });
      const j = await api("jobs?" + q, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: f,
      });
      if (j.duplicate) duplicates++;
      accepted++;
      last = j.id;
      files.shift();
      show("chosen", files.map((x) => x.name).join(", "));
    }
    $("add").close();
    notify("Принято файлов · " + accepted + (duplicates ? " · Уже в истории · " + duplicates : ""));
    clearFilters();
    if (!dirty && !saving) await selectJob(last);
    await refresh();
  } catch (e) {
    const msg = e.message + " Уже принято файлов · " + accepted;
    if ($("add").open) show("uploadstatus", msg);
    else notify(msg);
  } finally {
    controls.forEach((el) => (el.disabled = false));
  }
};
const date = (t) =>
  new Date(t * 1000).toLocaleString("ru", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
function clock(seconds) {
  const n = Math.floor(seconds || 0);
  const parts = [Math.floor(n / 60) % 60, n % 60].map((x) => String(x).padStart(2, "0"));
  return (n >= 3600 ? Math.floor(n / 3600) + ":" : "") + parts.join(":");
}
function markSelected() {
  for (const btn of $("jobs").children)
    btn.setAttribute("aria-current", String(btn.dataset.id === current?.id));
}
function list() {
  const host = $("jobs"),
    sig = JSON.stringify(rows);
  if (sig === lastList) return;
  lastList = sig;
  const saved = host.scrollTop,
    focus = document.activeElement?.dataset.id;
  const fragment = document.createDocumentFragment();
  for (const job of rows) {
    const btn = document.createElement("button"),
      i = document.createElement("i"),
      body = document.createElement("span"),
      title = document.createElement("strong"),
      meta = document.createElement("small");
    btn.className = "jobrow " + category(job);
    btn.dataset.id = job.id;
    btn.title = job.name;
    btn.onclick = () => safe(() => selectJob(job.id));
    const video = /\.(webm|mp4|mkv|mov|avi)$/i.test(job.name);
    if (video) i.className = "video";
    icon(i, video ? "video" : "wave");
    body.className = "grow";
    title.textContent = job.name;
    meta.textContent = states[job.state] + " · " + date(job.created);
    body.append(title, meta);
    btn.append(i, body);
    fragment.append(btn);
  }
  host.replaceChildren(fragment);
  markSelected();
  host.scrollTop = saved;
  if (focus)
    Array.from(host.children)
      .find((b) => b.dataset.id === focus)
      ?.focus({ preventScroll: true });
}
function clearFilters() {
  offset = 0;
  group = "all";
  $("filter").value = "";
  setGroup();
}
function setGroup() {
  for (const chip of $("groups").children)
    chip.setAttribute("aria-pressed", String(group === chip.dataset.group));
}
let debounce;
$("filter").oninput = () => {
  pages++;
  offset = 0;
  clearTimeout(debounce);
  debounce = setTimeout(() => safe(() => refresh(true)), 170);
};
for (const chip of $("groups").children)
  chip.onclick = () => {
    group = chip.dataset.group;
    setGroup();
    offset = 0;
    safe(() => refresh(true));
  };
$("reset").onclick = () => {
  clearFilters();
  safe(() => refresh(true));
};
$("prev").onclick = () => {
  offset = Math.max(0, offset - 50);
  safe(() => refresh(true));
};
$("next").onclick = () => {
  offset += 50;
  safe(() => refresh(true));
};
async function refresh(scroll = false) {
  const seq = ++pages;
  const q = $("filter").value.trim();
  const incoming = await api("jobs?" + new URLSearchParams({ limit: 51, offset, q, group }));
  if (seq !== pages) return;
  if (!incoming.length && offset) {
    offset = Math.max(0, offset - 50);
    return refresh(true);
  }
  rows = incoming.slice(0, 50);
  list();
  if (scroll) $("jobs").scrollTop = 0;
  $("jobs").hidden = !!(rows.length === 0);
  $("noRows").hidden = !!rows.length;
  const filtered = !!q || group !== "all";
  $("reset").hidden = !filtered;
  show("noTitle", filtered ? "Ничего не найдено" : "История пуста");
  show(
    "noHint",
    filtered ? "Попробуйте другое название или статус" : "Здесь появятся добавленные записи",
  );
  $("pager").hidden = offset === 0 && incoming.length <= 50;
  $("prev").disabled = offset === 0;
  $("next").disabled = incoming.length <= 50;
  show("count", offset + 1 + "–" + (offset + rows.length));
  const empty = !current && !filtered && !rows.length;
  $("detail").classList.toggle("empty", empty);
  document.querySelector("aside").classList.toggle("start", empty);
  if (!current && rows.length && !filtered) await selectJob(rows[0].id, false);
  else if (current && !terminal.has(current.state)) {
    const id = current.id,
      n = selection;
    const fresh = await api("jobs/" + id);
    if (current?.id === id && selection === n && !dirty && seq === pages) {
      current = fresh;
      draw();
    }
  }
}
function openDetail() {
  document.body.classList.add("viewing");
  $("name").focus({ preventScroll: true });
}
$("back").onclick = () => {
  $("player").pause();
  document.body.classList.remove("viewing");
  ($("jobs").querySelector("[aria-current=true]") || $("filter")).focus();
};
async function selectJob(id, explicit = true) {
  if (saving) return;
  if (id === current?.id) {
    if (explicit) openDetail();
    return;
  }
  const seq = ++selection;
  const edit = editing;
  if (
    dirty &&
    !(await ask(
      "Закрыть без сохранения?",
      "Несохранённые правки текущей записи будут потеряны.",
      "Закрыть",
    ))
  )
    return;
  const j = await api("jobs/" + id);
  if (seq !== selection || edit !== editing || saving) return;
  current = j;
  dirty = false;
  $("detail").classList.remove("empty");
  document.querySelector("aside").classList.remove("start");
  draw();
  if (explicit) openDetail();
  markSelected();
}
const videoStages = {
  checking: "Проверяем доступ и форматы",
  downloading: "Загружаем видео и звук",
  merging: "Собираем MP4",
  verifying: "Проверяем файл",
  cancelling: "Отменяем загрузку",
  cancelled: "Загрузка отменена",
  failed: "Не удалось скачать видео",
  completed: "MP4 готов к сохранению",
};
let videoJob = { state: "idle" },
  videoVersion = 0,
  videoTimeout,
  videoPending = false;
function renderVideo(job) {
  const ready = job.state === "completed";
  const running = !["idle", "failed", "completed", "cancelled"].includes(job.state);
  const form = !running && !ready;
  $("videoForm").hidden = $("startVideo").hidden = !form;
  $("stopVideo").hidden = $("videoWorking").hidden = !running;
  $("stopVideo").disabled = job.state === "cancelling";
  $("clearVideo").hidden = $("saveVideo").hidden = !ready;
  if (ready) $("saveVideo").href = "/api/v1/video/" + job.id + "/file";
  else $("saveVideo").removeAttribute("href");
  $("videos").classList.toggle("working", running);
  $("videos").classList.toggle("available", ready);
  $("videos").querySelector("span").textContent = ready
    ? "MP4 готов"
    : running
      ? "Загрузка"
      : "YouTube";
  show("videoStage", videoStages[job.state] || "");
  show(
    "videoHelp",
    ready
      ? "Сохраните файл до остановки студии. Временную копию можно удалить после сохранения."
      : running
        ? "Окно можно закрыть. Оставьте студию запущенной."
        : job.state === "failed"
          ? errors[job.error] || errors.youtube_failed
          : "",
  );
  if (job.state === "failed" && !$("videoLink").value && job.video) {
    $("videoLink").value = "https://youtu.be/" + job.video;
    $("videoHeight").value = String(job.height);
  }
  if (
    job.id === videoJob.id &&
    job.state !== videoJob.state &&
    (!$("videoDialog").open || $("videoPane").hidden) &&
    (ready || job.state === "failed")
  )
    notify(videoStages[job.state]);
  videoJob = job;
  if (ready) showMovie();
  else detachMovie();
}
async function videoRequest(path = "video", options) {
  if (videoPending && !options) return;
  const version = ++videoVersion;
  clearTimeout(videoTimeout);
  if (options) videoPending = $("startVideo").disabled = true;
  let retry = false;
  try {
    const job = await api(path, options);
    if (version === videoVersion) renderVideo(job);
  } catch (e) {
    if (version !== videoVersion) return;
    show("videoHelp", e.message);
    retry = !options;
    if (options && e.message === errors.video_busy) retry = true;
  } finally {
    if (options) videoPending = $("startVideo").disabled = false;
    if (version === videoVersion && (retry || !$("videoWorking").hidden))
      videoTimeout = setTimeout(() => videoRequest(), retry ? 3000 : 850);
  }
}
function sourceMode(link) {
  if (link) detachMovie();
  $("videoPane").hidden = link;
  $("linkPane").hidden = !link;
  $("linkMode").setAttribute("aria-pressed", String(link));
  $("videoMode").setAttribute("aria-pressed", String(!link));
  if (link) updateLink();
  else videoRequest();
}
$("videoMode").onclick = () => sourceMode(false);
$("linkMode").onclick = () => sourceMode(true);
$("videos").onclick = () => {
  sourceMode(
    $("videos").classList.contains("importing") &&
      $("videoWorking").hidden &&
      $("saveVideo").hidden,
  );
  $("videoDialog").showModal();
  showMovie();
};
$("fromLink").onclick = () => {
  $("add").close();
  sourceMode(true);
  $("videoDialog").showModal();
  showMovie();
};
$("linkLang").replaceChildren(...Array.from($("lang").options, (opt) => opt.cloneNode(true)));
const linkStages = {
  checking: "Проверяем ссылку и форматы",
  downloading: "Загружаем аудиодорожку",
  downloading_muxed: "Загружаем видео со звуком",
  preparing_audio: "Подготавливаем звук",
  registering: "Передаём звук в очередь",
  cancelling: "Отменяем загрузку",
};
let linkJob = { state: "idle" },
  linkSeq = 0,
  linkTimer,
  linkSending = false,
  dismissed = null;
function renderLink(job) {
  const linked = !!job.job_id;
  const active = job.state !== "idle" && !terminal.has(job.state);
  const edit = job.id === dismissed || job.state === "idle" || (!active && !linked);
  $("videos").classList.toggle("importing", active && !linked);
  $("linkForm").hidden = !edit;
  $("linkActions").hidden = edit;
  $("stopLink").hidden = !active || job.duplicate === true;
  $("stopLink").disabled = !!job.cancel || job.state === "cancelling";
  $("anotherLink").hidden = $("openLinkJob").hidden = !linked;
  $("linkProgress").hidden = !active || edit;
  show(
    "linkStage",
    job.id === dismissed
      ? ""
      : job.cancel && active
        ? "Отменяем задание"
        : linkStages[job.state] || states[job.state] || "",
  );
  let detail = "";
  if (!edit) {
    if (linked) {
      detail =
        (job.duplicate
          ? "Такая запись уже есть в истории. "
          : job.audio_only
            ? "Загружен только звук. "
            : "Звук извлечён из видео. ") +
        "YouTube · " +
        job.video;
    } else detail = "YouTube · " + job.video + " · Можно закрыть окно, оставив студию запущенной.";
  }
  show("linkDetail", detail);
  show(
    "linkError",
    job.state === "failed" && job.id !== dismissed
      ? errors[job.error] ||
          "Не удалось обработать запись. Проверьте параметры и повторите попытку."
      : "",
  );
  if (!linked && terminal.has(job.state) && !$("linkUrl").value && job.video) {
    $("linkUrl").value = "https://youtu.be/" + job.video;
    $("linkLang").value = job.lang;
  }
  if (job.id && job.id === linkJob.id && (!$("videoDialog").open || $("linkPane").hidden)) {
    if (linked && !linkJob.job_id)
      notify(job.duplicate ? "Запись уже в истории" : "Звук передан в очередь");
    if (!linked && job.state === "failed" && linkJob.state !== "failed")
      notify("Не удалось загрузить звук. Откройте YouTube.");
  }
  linkJob = job;
  return active;
}
async function updateLink(path = "youtube", options) {
  if (linkSending) return;
  const seq = ++linkSeq;
  clearTimeout(linkTimer);
  linkSending = !!options;
  $("startLink").disabled = linkSending;
  let again = false;
  try {
    const job = await api(path, options);
    if (seq !== linkSeq) return;
    again = renderLink(job);
  } catch (e) {
    if (seq !== linkSeq) return;
    show("linkError", e.message);
    again =
      !options ||
      e.message === errors.link_busy ||
      e.message === errors.state_conflict ||
      e.message === errors.link_missing;
  } finally {
    if (seq === linkSeq) {
      $("startLink").disabled = linkSending = false;
      if (again) linkTimer = setTimeout(() => updateLink(), 950);
    }
  }
}
$("linkUrl").oninput = () => {
  $("linkAllowed").checked = false;
  show("linkError", "");
};
$("linkForm").onsubmit = (e) => {
  e.preventDefault();
  if (!linkSending)
    updateLink("youtube", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: $("linkUrl").value.trim(),
        lang: $("linkLang").value,
        permitted: $("linkAllowed").checked,
      }),
    });
};
$("stopLink").onclick = () => updateLink("youtube/" + linkJob.id + "/cancel", { method: "POST" });
$("anotherLink").onclick = () => {
  dismissed = linkJob.id;
  $("linkForm").reset();
  renderLink(linkJob);
  $("linkUrl").focus();
};
$("openLinkJob").onclick = () =>
  safe(async () => {
    const id = linkJob.job_id;
    $("videoDialog").close();
    await selectJob(id);
    await refresh();
  });
$("videoForm").onsubmit = (e) => {
  e.preventDefault();
  if (videoPending) return;
  videoRequest("video", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url: $("videoLink").value.trim(),
      height: Number($("videoHeight").value),
      permitted: $("permitted").checked,
    }),
  });
};
$("videoLink").oninput = () => {
  $("permitted").checked = false;
  show("videoHelp", "");
};
$("stopVideo").onclick = () => {
  if (!videoPending) videoRequest("video/" + videoJob.id + "/cancel", { method: "POST" });
};
$("clearVideo").onclick = () =>
  safe(async () => {
    const id = videoJob.id;
    if (
      !videoPending &&
      (await ask(
        "Удалить временную копию?",
        "Сохранённый через браузер MP4 останется на диске. Для новой загрузки освободите место в студии.",
        "Удалить",
      ))
    ) {
      detachMovie();
      $("videoForm").reset();
      await videoRequest("video/" + id, { method: "DELETE" });
    }
  });
const audio = $("player");
const screenBox = $("cinema"), frame = $("picture");
let conversion, accelerated = false, pressTimer, downAt;
function releaseFast() {
  clearTimeout(pressTimer);
  downAt = null;
  if (accelerated) audio.playbackRate = Number($("speed").value);
  accelerated = false;
  $("fast").hidden = true;
}
function resetPreview() {
  releaseFast();
  conversion?.abort();
  conversion = null;
  frame.hidden = true;
  $("caption").textContent = "";
  $("waitingMovie").hidden = true;
  if (document.fullscreenElement === screenBox) document.exitFullscreen().catch(() => {});
}
function previewError(message) {
  frame.hidden = $("playerBar").hidden = true;
  $("waitingMovie").hidden = true;
  show("playhint", message + " Текст и экспорт доступны.");
  $("playhint").hidden = false;
}
async function inspectPicture(job) {
  try {
    const result = await api("jobs/" + job.id + "/picture", { method: "POST" });
    if (result.picture && job === current && !conversion) compatibility(job);
  } catch (e) {
    if (job === current) notify(e.message);
  }
}
async function compatibility(job) {
  if (job !== current || conversion) return;
  const ctrl = conversion = new AbortController();
  $("waitingMovie").hidden = false;
  $("playerBar").hidden = frame.hidden = true;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  const path = "jobs/" + job.id + "/preview";
  try {
    await api(path, { method: "POST", signal: ctrl.signal });
    if (ctrl.signal.aborted || job !== current) return;
    $("waitingMovie").hidden = true;
    $("playerBar").hidden = false;
    audio.src = "/api/v1/" + path;
  } catch (e) {
    if (!ctrl.signal.aborted && job === current) previewError(e.message);
  }
}
$("stopPreview").onclick = () => {
  conversion?.abort();
  previewError("Подготовка остановлена.");
};
let trackInfo, trackTimer, trackSeq = 0, translated = false, trackPending = false;
const trackLabels = {ru: "Русский", en: "English"};
function usableTrack() {
  return !!trackInfo?.lines && !dirty && trackInfo.saved_revision === current?.revision;
}
function paintCaption() {
  const field = active?.querySelector("textarea");
  const enabled = $("subtitles").getAttribute("aria-pressed") === "true";
  if (!usableTrack()) translated = false;
  const text = !enabled || !field ? "" : translated
    ? trackInfo.lines[Number(field.dataset.index)] : field.value;
  $("caption").textContent = text || "";
  $("audioCaption").textContent = frame.hidden ? text || "" : "";
  $("quickTrack").hidden = !usableTrack();
  $("quickTrack").value = translated ? "translation" : "original";
  $("trackChoice").value = enabled ? $("quickTrack").value : "off";
}
function selectTrack(mode) {
  if (mode === "translation" && !usableTrack()) return;
  translated = mode === "translation";
  $("subtitles").setAttribute("aria-pressed", String(mode !== "off"));
  paintCaption();
}
$("subtitles").onclick = () => {
  $("subtitles").setAttribute("aria-pressed", String($("subtitles").getAttribute("aria-pressed") !== "true"));
  paintCaption();
};
$("quickTrack").onchange = $("trackChoice").onchange = e => selectTrack(e.target.value);
function resetTrack() {
  trackSeq++;
  clearTimeout(trackTimer);
  trackInfo = null;
  translated = trackPending = false;
  $("subtitles").setAttribute("aria-pressed", "false");
  $("audioCaption").textContent = "";
  $("quickTrack").hidden = true;
  $("tracks").classList.remove("working");
}
function renderTrack() {
  if (!current?.result) return;
  const info = trackInfo || {};
  const busy = ["queued","generating"].includes(info.state);
  const ready = usableTrack();
  const saved = trackLabels[info.saved_target];
  $("trackChoice").options[2].disabled = !ready;
  $("quickTrack").options[1].textContent = $("trackChoice").options[2].textContent =
    ready ? saved : "Перевод";
  $("trackFiles").hidden = !ready;
  if (ready) for (const fmt of ["srt","vtt"])
    $("get"+fmt).href = "/api/v1/jobs/"+current.id+"/track/"+fmt+"?revision="+current.revision;
  const missing = !info.available?.includes($("trackModel").value);
  $("tracks").classList.toggle("working",busy);
  $("startTrack").hidden = !info.state || busy;
  $("startTrack").disabled = missing || dirty || saving || trackPending;
  $("startTrack").textContent = ready ? "Перевести заново" : "Перевести";
  $("cancelTrack").hidden = !busy;
  $("cancelTrack").disabled = !!info.cancel || trackPending;
  $("trackModel").disabled = $("target").disabled = busy || trackPending;
  const states = {idle:"", queued:"В очереди", generating:info.cancel ? "Останавливаем…" :
    "Переводим" + (info.total ? " · готово частей " + info.done + " из " + info.total : ""),
    completed:"Готово", cancelled:"Перевод отменён", interrupted:"Перевод прерван. Запустите снова.",
    failed: errors[info.error] || "Не удалось перевести запись."};
  show("trackState", [states[info.state] ?? "Загружаем…", ready ? "· "+saved+" · "+info.saved_model : "",
    dirty || saving ? "Сохраните правки или отмените их." :
    info.stale || (info.lines && !ready) ? "Текст изменился. Переведите заново." : "",
    info.state && !busy && missing ? errors.notes_missing : ""].filter(Boolean).join("  "));
  paintCaption();
}
async function loadTrack(action) {
  const job = current, seq = ++trackSeq;
  clearTimeout(trackTimer);
  if (!job?.result) return;
  const path = "jobs/"+job.id+"/track";
  trackPending = true;
  renderTrack();
  try {
    if (action) await api(path+action,{method:"POST"});
    const info = await api(path);
    if (seq !== trackSeq || current !== job) return;
    if (!trackInfo || action || $("trackDialog").open === false) {
      $("trackModel").value = info.model || (info.available.includes(info.default) ? info.default : info.available[0] || info.default);
      $("target").value = info.target || (job.result.language === "ru" ? "en" : "ru");
    }
    const wasBusy = ["queued","generating"].includes(trackInfo?.state);
    trackInfo = info;
    trackPending = false;
    renderTrack();
    if (["queued","generating"].includes(info.state)) trackTimer = setTimeout(()=>loadTrack(),1200);
    else if ((wasBusy || action) && !$("trackDialog").open) notify($("trackState").textContent);
  } catch(e) {
    if (seq !== trackSeq) return;
    trackPending = false;
    renderTrack();
    show("trackState", e.message);
    if (!$("trackDialog").open) notify(e.message);
  }
}
$("trackModel").onchange = renderTrack;
$("tracks").onclick = () => {
  $("trackDialog").showModal();
  if (!trackPending) loadTrack();
};
$("startTrack").onclick = async () => {
  if (trackPending || dirty || saving) return;
  if (usableTrack() && !(await ask("Заменить перевод?", "После успешного перевода прежняя дорожка заменится. Оригинал сохранится.", "Перевести"))) return;
  loadTrack("?"+new URLSearchParams({target:$("target").value,model:$("trackModel").value,revision:current.revision}));
};
$("cancelTrack").onclick = () => loadTrack("/cancel");
$("expand").hidden = !document.fullscreenEnabled;
$("expand").onclick = () => safe(() => document.fullscreenElement
  ? document.exitFullscreen() : screenBox.requestFullscreen());
document.addEventListener("fullscreenchange", () => {
  const expanded = document.fullscreenElement === screenBox;
  $("expand").setAttribute("aria-label", expanded ? "Выйти из полного экрана" : "Полный экран");
  $("expand").textContent = expanded ? "↙" : "⛶";
  releaseFast();
});
audio.onpointerdown = e => {
  if (e.button || !e.isPrimary) return;
  audio.setPointerCapture(e.pointerId);
  downAt = [e.clientX, e.clientY];
  pressTimer = setTimeout(() => {
    if (audio.paused) return;
    audio.playbackRate = 2;
    accelerated = true;
    $("fast").hidden = false;
  }, 340);
};
audio.onpointerup = e => {
  if (!e.isPrimary) return;
  const tap = downAt && !accelerated && Math.hypot(e.clientX-downAt[0], e.clientY-downAt[1]) < 12;
  releaseFast();
  if (tap) $("play").click();
};
audio.oncontextmenu = e => e.preventDefault();
audio.onpointercancel = audio.onlostpointercapture = releaseFast;
window.addEventListener("blur", releaseFast);
document.addEventListener("visibilitychange", releaseFast);
const savedMovie = $("savedMovie");
function detachMovie() {
  savedMovie.pause();
  savedMovie.removeAttribute("src");
  savedMovie.load();
  savedMovie.hidden = true;
}
function showMovie() {
  if (videoJob.state !== "completed" || !$("videoDialog").open || $("videoPane").hidden) return;
  const path = "/api/v1/video/" + videoJob.id + "/file";
  if (savedMovie.getAttribute("src") !== path) savedMovie.src = path;
  savedMovie.hidden = false;
}
savedMovie.onplay = () => audio.pause();
savedMovie.onerror = () => {
  if (savedMovie.getAttribute("src")) show("videoHelp", "Браузер не воспроизводит этот MP4. Его можно сохранить.");
};
$("videoDialog").addEventListener("close", detachMovie);

// The hover preview and the pinned control share one hit area, including the gap.
const volumeControl = $("volumeControl");
const volumeButton = $("volume");
const level = $("level");
let volumeTimer,
  pinned = false,
  dragging = false;
function revealVolume(pin = false) {
  clearTimeout(volumeTimer);
  pinned ||= pin;
  $("sound").inert = false;
  volumeButton.setAttribute("aria-expanded", "true");
}
function hideVolume(restore = false) {
  clearTimeout(volumeTimer);
  pinned = dragging = false;
  if (restore) volumeButton.focus({ preventScroll: true });
  $("sound").inert = true;
  volumeButton.setAttribute("aria-expanded", "false");
}
function leaveVolume() {
  clearTimeout(volumeTimer);
  if (!pinned && !dragging && !level.matches(":focus-visible")) {
    volumeTimer = setTimeout(hideVolume, 450);
  }
}
volumeControl.onpointerenter = (e) => {
  if (e.pointerType === "mouse" && matchMedia("(any-hover: hover)").matches) revealVolume();
};
volumeControl.onpointerleave = leaveVolume;
volumeButton.onclick = () => {
  if (pinned) return hideVolume(true);
  revealVolume(true);
  level.focus({ preventScroll: true });
};
volumeButton.onkeydown = (e) => {
  if (["ArrowDown", "ArrowUp"].includes(e.key)) {
    e.preventDefault();
    revealVolume(true);
    level.focus({ preventScroll: true });
  }
};
level.onkeydown = () => revealVolume(true);
level.onpointerdown = () => {
  dragging = true;
  revealVolume();
};
function finishDrag() {
  if (!dragging) return;
  dragging = false;
  if (!volumeControl.matches(":hover")) leaveVolume();
}
document.addEventListener("pointerup", finishDrag);
document.addEventListener("pointercancel", finishDrag);
document.addEventListener("pointerdown", (e) => {
  if (!volumeControl.contains(e.target)) hideVolume();
});
volumeControl.addEventListener("focusout", (e) => {
  if (!volumeControl.contains(e.relatedTarget) && !dragging) hideVolume();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("sound").inert) {
    e.preventDefault();
    hideVolume(volumeControl.contains(document.activeElement));
  }
});
level.oninput = () => {
  audio.volume = Number(level.value) / 100;
};
audio.onvolumechange = () => {
  const value = Math.round(audio.volume * 100);
  level.value = value;
  level.style.setProperty("--gain", value + "%");
  show("volumeValue", value + "%");
  level.setAttribute("aria-valuetext", value + "%");
  icon(volumeButton, value === 0 ? "silent" : "volume");
};
function seekProgress() {
  const slider = $("seek");
  slider.style.setProperty("--position", (100 * Number(slider.value)) / Number(slider.max) + "%");
  slider.setAttribute("aria-valuetext", clock(slider.value));
}
const fields = () => Array.from($("segments").querySelectorAll("textarea"));
let matches = [],
  cursor = -1,
  active = null;
function draw() {
  resetTrack();
  const j = current,
    r = j.result;
  $("blank").hidden = true;
  $("job").hidden = false;
  $("editor").hidden = !r;
  $("notes").hidden = !r;
  $("progressArea").hidden = !!r;
  show("name", j.name);
  $("name").title = j.name;
  const sec = j.started ? Math.max(0, Math.round((j.ended || Date.now() / 1000) - j.started)) : 0;
  const eta =
    j.state === "transcribing" && j.eta_seconds != null
      ? " · осталось ≈ " + j.eta_seconds + " с"
      : "";
  const stage =
    states[j.state] +
    (j.state === "transcribing" && j.progress != null ? " · " + j.progress + "%" : "");
  show("stage", stage);
  $("stage").className = category(j);
  show(
    "timing",
    r
      ? [
          r.language?.toUpperCase(),
          r.backend,
          r.fallback_reason
            ? "Переход на CPU · " + (errors[r.fallback_reason] || r.fallback_reason)
            : "",
          sec + " с обработки",
        ]
          .filter(Boolean)
          .join(" · ")
      : j.started
        ? sec + " с обработки" + eta
        : "",
  );
  $("remove").hidden = !terminal.has(j.state);
  resetPreview();
  audio.pause();
  stopTracking();
  hideVolume();
  audio.removeAttribute("src");
  audio.load();
  if (!r) {
    const busy = !terminal.has(j.state);
    const progress = document.querySelector("progress");
    progress.hidden = !busy;
    if (j.state === "transcribing" && j.progress != null) progress.value = j.progress;
    else progress.removeAttribute("value");
    icon($("symbol"), busy ? "wave" : "clock");
    $("symbol").className = category(j);
    show("stateTitle", stage);
    show("info", "Дорожка " + (j.track + 1) + " · " + j.lang + " · Попытка " + j.attempt);
    show(
      "issue",
      errors[j.error] ||
        j.error ||
        (j.fallback_reason
          ? "Переход на CPU · " + (errors[j.fallback_reason] || j.fallback_reason)
          : ""),
    );
    const button = $("action");
    button.disabled = busy && !!j.cancel;
    button.textContent = busy ? (j.cancel ? "Отмена запрошена" : "Отменить") : "Повторить";
    return;
  }
  $("playerBar").hidden = false;
  $("playhint").hidden = true;
  if (j.track || /\.(mkv|avi|mov)$/i.test(j.name)) compatibility(j);
  else audio.src = "/api/v1/jobs/" + j.id + "/media";
  audio.playbackRate = Number($("speed").value);
  show("position", "00:00");
  show("total", clock(j.duration));
  $("seek").value = 0;
  $("seek").max = j.duration || 1;
  seekProgress();
  playing(false);
  active = null;
  loadTrack();
  const frag = document.createDocumentFragment();
  for (const [index, seg] of r.segments.entries()) {
    const row = document.createElement("div"),
      time = document.createElement("button"),
      field = document.createElement("textarea");
    row.className = "seg";
    time.className = "tonal";
    time.textContent = clock(seg.start_ms / 1000);
    time.title = new Date(seg.start_ms).toISOString().slice(11, 23);
    time.setAttribute("aria-label", "Воспроизвести с " + time.title);
    time.onclick = () =>
      safe(async () => {
        audio.currentTime = seg.start_ms / 1000;
        syncCue();
        await audio.play();
      });
    field.dataset.index = index;
    field.rows = 1;
    field.maxLength = 16000;
    field.value = seg.text;
    field.setAttribute("aria-label", "Текст сегмента " + time.title);
    row.append(time, field);
    frag.append(row);
  }
  $("segments").replaceChildren(frag);
  $("segments").scrollTop = 0;
  if (!r.segments.length) show("segments", "Речь не обнаружена.");
  $("only").setAttribute("aria-pressed", "false");
  $("find").value = "";
  $("editor").scrollTop = 0;
  requestAnimationFrame(fitAll);
  find();
  syncEdits();
}
$("action").onclick = () =>
  safe(async () => {
    const job = current,
      btn = $("action");
    btn.disabled = true;
    try {
      await api("jobs/" + job.id + "/" + (terminal.has(job.state) ? "retry" : "cancel"), {
        method: "POST",
      });
      const state = await api("jobs/" + job.id);
      if (current?.id === job.id && !current.result) {
        selection++;
        current = state;
        draw();
      }
      await refresh();
    } finally {
      if (current === job) btn.disabled = false;
    }
  });
$("remove").onclick = () =>
  safe(async () => {
    const job = current;
    if (
      saving ||
      !(await ask(
        "Удалить запись?",
        job.name + " и её расшифровка будут удалены без возможности отмены.",
        "Удалить",
      ))
    )
      return;
    await api("jobs/" + job.id, { method: "DELETE" });
    if (current?.id === job.id) {
      selection++;
      resetTrack();
      current = null;
      dirty = false;
      document.body.classList.remove("viewing");
      resetPreview();
      audio.pause();
      stopTracking();
      hideVolume();
      audio.removeAttribute("src");
      audio.load();
      $("segments").replaceChildren();
      $("job").hidden = true;
      $("blank").hidden = false;
    }
    notify("Запись удалена");
    await refresh();
  });
function playing(on) {
  $("play").classList.toggle("running", on);
  icon($("play"), on ? "pause" : "play");
  $("play").setAttribute("aria-label", on ? "Пауза" : "Слушать");
}
// Sample the media clock, including at non-default speeds. Only the colour
// fades. The active cue itself changes immediately at [start_ms, end_ms).
let cueFrame = 0;
function syncCue() {
  if (!current?.result) return;
  const ms = audio.currentTime * 1000,
    segments = current.result.segments;
  let low = 0,
    high = segments.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (segments[mid].start_ms <= ms) low = mid + 1;
    else high = mid;
  }
  const row =
    !audio.ended && low && segments[low - 1].end_ms > ms ? $("segments").children[low - 1] : null;
  if (active === row) return;
  active?.classList.remove("playing");
  active?.removeAttribute("aria-current");
  active = row;
  paintCaption();
  active?.classList.add("playing");
  active?.setAttribute("aria-current", "time");
}
function tickCue() {
  syncCue();
  if (!audio.paused && !audio.ended) cueFrame = requestAnimationFrame(tickCue);
}
function stopTracking() {
  cancelAnimationFrame(cueFrame);
  cueFrame = 0;
}
audio.onplay = () => {
  playing(true);
  stopTracking();
  tickCue();
};
audio.onpause = () => {
  releaseFast();
  playing(false);
  stopTracking();
  syncCue();
};
audio.onended = () => {
  stopTracking();
  syncCue();
};
audio.onseeking = syncCue;
audio.onseeked = syncCue;
audio.onerror = () => {
  if (!audio.getAttribute("src")) return;
  stopTracking();
  hideVolume();
  if (!conversion) compatibility(current);
  else previewError("Браузер не воспроизводит этот файл.");
};
audio.onloadedmetadata = () => {
  if (!audio.getAttribute("src")) return;
  if (!audio.videoWidth && !conversion && /\.(mp4|webm)$/i.test(current?.name))
    inspectPicture(current);
  frame.hidden = !audio.videoWidth;
  paintCaption();
  syncCue();
  if (Number.isFinite(audio.duration)) {
    $("seek").max = audio.duration;
    show("total", clock(audio.duration));
  }
  audio.playbackRate = Number($("speed").value);
};
$("play").onclick = () => safe(() => (audio.paused ? audio.play() : audio.pause()));
$("speed").onchange = () => (audio.playbackRate = Number($("speed").value));
$("seek").oninput = (e) => {
  audio.currentTime = Number(e.target.value);
  seekProgress();
  show("position", clock(audio.currentTime));
  syncCue();
};
audio.ontimeupdate = () => {
  if (!current?.result) return;
  $("seek").value = audio.currentTime;
  seekProgress();
  show("position", clock(audio.currentTime));
  syncCue();
};
function fit(el) {
  if (!CSS.supports("field-sizing", "content") && el.offsetWidth) {
    el.style.height = "auto";
    el.style.height = el.scrollHeight + "px";
  }
}
function fitAll() {
  if (!CSS.supports("field-sizing", "content")) fields().forEach(fit);
}
new ResizeObserver(fitAll).observe($("segments"));
function updateMatch(select = false) {
  $("segments").querySelector(".match")?.classList.remove("match");
  const hit = matches[cursor];
  show(
    "hits",
    $("find").value
      ? matches.length
        ? cursor + 1 + " / " + matches.length
        : "Нет совпадений"
      : "",
  );
  $("earlier").disabled = $("later").disabled = !hit;
  if (!hit) return;
  hit.el.parentNode.classList.add("match");
  if (!select) return;
  hit.el.parentNode.scrollIntoView({ block: "nearest" });
  hit.el.setSelectionRange(hit.start, hit.end);
}
$("only").onclick = () => {
  const button = $("only");
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  find();
};
function find(edited = false) {
  const term = $("find").value;
  matches = [];
  if (term) {
    const regex = new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "giu");
    for (const el of fields()) {
      for (const m of el.value.matchAll(regex))
        matches.push({ el, start: m.index, end: m.index + m[0].length });
    }
  }
  $("only").hidden = !term;
  const restrict = term && $("only").getAttribute("aria-pressed") === "true";
  const matched = new Set(matches.map((m) => m.el));
  // Keep the field being edited visible even if the last occurrence is removed.
  for (const el of fields())
    el.parentNode.hidden =
      !!restrict && !matched.has(el) && !(edited && el === document.activeElement);
  if (!edited) fitAll();
  cursor = matches.length ? 0 : -1;
  updateMatch(!edited);
}
function jump(step) {
  if (!matches.length) return;
  cursor = (cursor + step + matches.length) % matches.length;
  updateMatch(true);
  matches[cursor].el.focus({ preventScroll: true });
}
$("find").oninput = () => find();
$("earlier").onclick = () => jump(-1);
$("later").onclick = () => jump(1);
$("find").onkeydown = (e) => {
  if (e.key === "Enter" && matches.length) {
    e.preventDefault();
    if (e.shiftKey) jump(-1);
    else jump(0);
  }
};
function link() {
  const fmt = $("format").value.toLowerCase();
  $("times").disabled = ["srt", "vtt"].includes(fmt);
  const a = $("export");
  a.setAttribute("aria-disabled", String(dirty));
  if (dirty) {
    a.removeAttribute("href");
    a.title = "Сохраните правки для экспорта";
  } else if (current) {
    a.href = "/api/v1/jobs/" + current.id + "/export/" + fmt + "?times=" + $("times").checked;
    a.title = "Скачать " + fmt.toUpperCase();
  }
}
const changes = new Set();
function syncEdits(target = null) {
  if (!target) changes.clear();
  for (const el of target ? [target] : fields()) {
    const changed = el.value !== current.result.segments[Number(el.dataset.index)].text;
    el.parentNode.classList.toggle("changed", changed);
    if (changed) changes.add(el);
    else changes.delete(el);
  }
  dirty = changes.size > 0;
  renderTrack();
  $("save").disabled = !dirty || saving;
  $("undo").disabled = !dirty || saving;
  $("remove").disabled = saving;
  link();
}
$("segments").oninput = (e) => {
  editing++;
  fit(e.target);
  syncEdits(e.target);
  if ($("find").value) find(true);
};
$("times").onchange = $("format").onchange = link;
$("export").onclick = (e) => {
  if (dirty) {
    e.preventDefault();
    notify("Сохраните правки для экспорта");
  }
};
$("undo").onclick = () =>
  safe(async () => {
    if (
      !(await ask("Сбросить правки?", "Текст вернётся к последней сохранённой версии.", "Сбросить"))
    )
      return;
    fields().forEach((el, i) => (el.value = current.result.segments[i].text));
    editing++;
    fitAll();
    syncEdits();
    find();
  });
$("save").onclick = () =>
  safe(async () => {
    if (!dirty || saving) return;
    const job = current,
      texts = fields().map((el) => el.value);
    saving = true;
    syncEdits();
    try {
      const v = await api("jobs/" + job.id + "/transcript", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: job.revision, texts }),
      });
      job.revision = v.revision;
      job.result.segments.forEach((seg, i) => (seg.text = texts[i]));
      notify("Правки сохранены");
    } finally {
      saving = false;
      if (current === job) syncEdits();
    }
  });
$("copy").onclick = async () => {
  const text = fields()
    .map((el) => el.value)
    .join("\n");
  try {
    await navigator.clipboard.writeText(text);
    notify("Текст скопирован");
  } catch {
    const dialog = $("manualCopy");
    if (document.querySelector("dialog[open]")) return;
    $("copyText").value = text;
    dialog.showModal();
    $("copyText").select();
    dialog.onclose = () => ($("copyText").value = "");
  }
};
document.onkeydown = (e) => {
  if (document.querySelector("dialog[open]") || !current?.result || !$("editor").offsetWidth)
    return;
  if ((e.ctrlKey || e.metaKey) && e.code === "KeyS") {
    e.preventDefault();
    $("save").click();
  }
  if ((e.ctrlKey || e.metaKey) && e.code === "KeyF") {
    e.preventDefault();
    $("find").focus();
    $("find").select();
  }
  if (e.key === "F3" && matches.length) {
    e.preventDefault();
    jump(e.shiftKey ? -1 : 1);
  }
};
function report(title, rows) {
  show("sysTitle", title);
  $("metrics").replaceChildren();
  for (const [k, v] of rows) {
    const dt = document.createElement("dt"),
      dd = document.createElement("dd");
    dt.textContent = k;
    dd.textContent = v ?? "—";
    $("metrics").append(dt, dd);
  }
  $("monitor").showModal();
}
$("details").onclick = () => {
  const j = current,
    r = j.result;
  const rows = [
    ["Имя файла", j.name],
    ["Добавлено", date(j.created)],
    ["Дорожка", j.track + 1],
    ["Длительность", j.duration ? clock(j.duration) : "—"],
    ["Язык", r?.language || j.lang],
    ["Попытка", j.attempt],
  ];
  if (r)
    rows.push(
      ["Модель", r.model],
      ["Использован", r.backend],
      ["RTF", r.rtf],
      ["Версия текста", j.revision],
    );
  report("О записи", rows);
};
$("system").onclick = () =>
  safe(async () => {
    const s = await api("system");
    report("Система", [
      ["SpeechStudio", s.version],
      ["Обработчик", s.worker ? "Работает" : "Остановлен"],
      ["Запрошенный режим", s.backend],
      ["Индекс Vulkan", s.gpu],
      ["Модель", s.model_name],
      ["Потоки CPU", s.threads],
      ["Одновременные задачи", s.parallel],
      ["Переход на CPU", s.cpu_fallback ? "Разрешён" : "Выключен"],
      ["Доступная RAM", s.ram_available_gib + " ГиБ"],
      ["Свободно на диске", s.free_gib + " ГиБ"],
      ["Хранение", s.retention_days + " дней"],
    ]);
  });
window.onbeforeunload = (e) => {
  if (dirty || (!$("noteDraft").hidden && $("noteDraft").value !== noteInfo?.markdown)) {
    e.preventDefault();
    e.returnValue = "";
  }
};
async function poll() {
  try {
    if (!token) {
      token = (await api("session")).token;
      videoRequest();
      updateLink();
      const s = await api("system");
      show("limits", "До " + s.upload_mib + " МиБ на файл. Файлы загружаются по очереди.");
    }
    await refresh();
  } catch (e) {
    notify(e.message);
  } finally {
    setTimeout(poll, 1800);
  }
}
poll();

// Render text blocks only. Never fetch generated links or execute generated HTML.
function readNote(markdown) {
  const target = $("noteText");
  target.replaceChildren();
  let fence = false;
  for (const line of markdown.split("\n")) {
    if (line.startsWith("```") || line.startsWith("~~~~")) {
      fence = !fence;
      continue;
    }
    const h = !fence && line.match(/^(#{1,5})\s+/);
    if (h && line === "# Конспект") continue;
    const tag =
      fence || line.startsWith("|")
        ? "pre"
        : h
          ? "h" + Math.min(5, h[1].length + 1)
          : line.startsWith("> ")
            ? "blockquote"
            : "p";
    const node = document.createElement(tag);
    if (tag === "pre") node.textContent = line + "\n";
    else {
      const body = line.replace(/^#{1,5}\s+|^> /, "").replace(/^[-*] /, "• ");
      body.split(/(\*\*[^*]+\*\*)/).forEach((value, i) => {
        if (i % 2) {
          const b = document.createElement("strong");
          b.textContent = value.slice(2, -2);
          node.append(b);
        } else node.append(value);
      });
    }
    target.append(node);
  }
  target.scrollTop = 0;
}
let noteSeq = 0,
  noteTimer,
  noteInfo,
  availableModels = [];
function modelHint() {
  const ready = availableModels.includes($("noteModel").value);
  $("makeNote").disabled = !ready || dirty || saving;
  show(
    "noteError",
    dirty || saving
      ? "Сначала сохраните изменения расшифровки."
      : ready
        ? ""
        : errors.notes_missing,
  );
}
$("noteModel").onchange = modelHint;
function editingNote(edit) {
  $("noteOptions").hidden =
    $("noteText").hidden =
    $("editNote").hidden =
    $("getNote").hidden =
      edit;
  $("discardNote").hidden = $("saveNote").hidden = $("noteDraft").hidden = !edit;
  $("noteDraft").value = edit ? noteInfo.markdown : "";
  if (edit) $("noteDraft").focus();
}
async function fetchNote(action = "", first = false) {
  const seq = ++noteSeq,
    job = current,
    base = "jobs/" + job.id + "/notes";
  clearTimeout(noteTimer);
  if (action || first)
    $("stopNote").disabled = $("makeNote").disabled = $("editNote").disabled = true;
  try {
    if (action) await api(base + action, { method: "POST" });
    const info = await api(base);
    if (seq !== noteSeq || job !== current || !$("noteDialog").open) return;
    availableModels = info.available;
    const active = info.state === "queued" || info.state === "generating";
    if (active) $("noteModel").value = info.model;
    else if (first)
      $("noteModel").value =
        info.model ||
        (availableModels.includes(info.default)
          ? info.default
          : availableModels[0] || info.default);
    $("noteModel").disabled = $("editNote").disabled = active;
    $("stopNote").hidden = !active;
    $("stopNote").disabled = !!info.cancel;
    $("makeNote").hidden = active;
    show("makeNote", info.markdown ? "Создать заново" : "Создать конспект");
    let status =
      info.state === "idle"
        ? "Разделы, примеры и таймкоды по сохранённому тексту. Запись остаётся на компьютере."
        : states[info.state];
    if (active) {
      status = info.cancel
        ? "Отменяем…"
        : info.state === "queued"
          ? "В очереди · ждём освобождения движка"
          : info.total
            ? "Готово частей " + info.done + " из " + info.total
            : "Подготовка текста";
      status += " · " + info.backend.toUpperCase() + " · Можно закрыть окно";
      noteTimer = setTimeout(() => fetchNote(), 1400);
    }
    show("noteStatus", status);
    const bar = $("noteProgress");
    bar.hidden = !active;
    if (info.total) {
      bar.max = info.total;
      bar.value = info.done;
    } else bar.removeAttribute("value");
    modelHint();
    if (info.error) show("noteError", errors[info.error] || errors.notes_engine);
    $("noteResult").hidden = !info.markdown;
    if (info.markdown) {
      show(
        "noteVersion",
        (info.stale ? "Устарел · " : info.state !== "completed" ? "Предыдущий · " : "") +
          "Qwen3.5 " +
          info.saved_model +
          " · ред. " +
          (info.saved_revision + 1),
      );
      $("getNote").href = "/api/v1/" + base + ".md";
      if (noteInfo?.saved_at !== info.saved_at) readNote(info.markdown);
    }
    noteInfo = info;
  } catch (e) {
    if (seq === noteSeq) show("noteError", e.message + " Закройте и снова откройте конспект.");
  }
}
$("notes").onclick = () => {
  noteInfo = null;
  editingNote(false);
  $("noteResult").hidden = $("stopNote").hidden = $("noteProgress").hidden = true;
  $("makeNote").hidden = false;
  $("noteModel").disabled = true;
  show("noteSource", current.name);
  show("noteError", "");
  show("noteStatus", "Проверяем состояние…");
  $("noteDialog").showModal();
  fetchNote("", true);
};
function discardDraft() {
  return (
    $("noteDraft").hidden ||
    $("noteDraft").value === noteInfo?.markdown ||
    confirm("Отменить несохранённые правки конспекта?")
  );
}
$("noteClose").onclick = () => {
  if (discardDraft()) $("noteDialog").close();
};
$("noteDialog").oncancel = (e) => {
  if (!discardDraft()) e.preventDefault();
};
$("noteDialog").onclose = () => {
  ++noteSeq;
  clearTimeout(noteTimer);
  $("noteText").replaceChildren();
  $("noteDraft").value = "";
  $("getNote").removeAttribute("href");
};
$("makeNote").onclick = () => {
  if (
    !noteInfo?.markdown ||
    confirm("Заменить текущий конспект вместе с правками после успешной генерации?")
  )
    fetchNote("?revision=" + current.revision + "&model=" + $("noteModel").value);
};
$("stopNote").onclick = () => fetchNote("/cancel");
$("editNote").onclick = () => editingNote(true);
$("discardNote").onclick = () => {
  if (discardDraft()) editingNote(false);
};
$("saveNote").onclick = async () => {
  const seq = noteSeq;
  $("saveNote").disabled = $("noteDraft").readOnly = true;
  try {
    await api("jobs/" + current.id + "/notes", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ saved_at: noteInfo.saved_at, markdown: $("noteDraft").value }),
    });
    if (seq === noteSeq) {
      editingNote(false);
      await fetchNote("", true);
    }
  } catch (e) {
    if (seq === noteSeq) show("noteError", e.message);
  } finally {
    $("saveNote").disabled = $("noteDraft").readOnly = false;
  }
};
