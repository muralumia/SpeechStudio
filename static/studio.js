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
  invalid_media: "FFprobe не распознал содержимое файла.",
  audio_track_missing: "Выбранной аудиодорожки нет.",
  duration_limit: "Длительность превышает лимит.",
  duration_unknown: "Длительность не определена.",
  decoded_duration_limit: "Декодированный звук превышает лимит.",
  model_changed: "Модель изменилась. Добавьте файл заново или верните прежнюю модель и повторите задачу.",
  engine_or_model_missing: "Проверьте путь к модели и whisper-cli.",
  vulkan_unavailable:
    "Использование Vulkan не подтверждено. Проверьте устройство и сборку.",
  vulkan_failed: "Задача Vulkan завершилась ошибкой.",
  out_of_memory: "Движку не хватило памяти.",
  upload_limit: "Файл превышает лимит.",
  history_limit: "Достигнут лимит истории.",
  upload_busy: "Сейчас идёт другая загрузка. Повторите позже.",
  disk_reserve: "Недостаточно свободного места.",
  edit_conflict: "Текст уже изменён в другой вкладке. Откройте запись заново.",
  timeout: "Истекло время операции.",
};
let token = "",
  files = [],
  current = null,
  dirty = false,
  offset = 0,
  history = [],
  refreshing = false;
const terminal = new Set(["failed", "cancelled", "interrupted", "completed"]);
const show = (id, msg) => {
  $(id).textContent = msg;
};
function button(label, fn) {
  const el = document.createElement("button");
  el.textContent = label;
  el.onclick = () => safe(fn);
  return el;
}
async function api(path, options = {}) {
  const r = await fetch("/api/v1/" + path, {
    ...options,
    headers: { "X-Studio-Token": token, ...options.headers },
  });
  if (!r.ok) {
    const obj = await r.json().catch(() => ({}));
    throw Error(
      errors[obj.detail] ||
        "Запрос не выполнен (" +
          r.status +
          "). " +
          (typeof obj.detail === "string" ? obj.detail : ""),
    );
  }
  return r.json();
}
async function safe(fn) {
  try {
    show("notice", "");
    await fn();
  } catch (e) {
    show("notice", e.message);
  }
}
function choose(list) {
  files = Array.from(list);
  show("chosen", files.map((x) => x.name).join(", "));
  show("uploadstatus", "");
  if (!$("add").open) $("add").showModal();
}
$("new").onclick = $("pick").onclick = () => choose([]);
$("add").oncancel = event => { if ($("upload").disabled) event.preventDefault(); };
$("files").onchange = (e) => choose(e.target.files);
window.ondragover = (e) => e.preventDefault();
window.ondrop = (e) => {
  e.preventDefault();
  if (!$("upload").disabled) choose(e.dataTransfer.files);
};
$("upload").onclick = async () => {
  const track = Number($("track").value);
  if (!files.length || !Number.isInteger(track) || track < 1 || track > 64) {
    show("uploadstatus", "Выберите файл и дорожку от 1 до 64.");
    return;
  }
  const controls = [$("upload"), $("files"), $("lang"), $("track"), $("new"), $("pick"), $("add").querySelector("form button")];
  controls.forEach(control => { control.disabled = true; });
  let accepted = 0;
  try {
    while (files.length) {
      const f = files[0];
      show("uploadstatus", "Загрузка · " + f.name);
      const q = new URLSearchParams({
        name: f.name,
        lang: $("lang").value,
        track: track - 1,
      });
      const j = await api("jobs?" + q, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: f,
      });
      accepted++;
      files.shift();
      show("chosen", files.map((x) => x.name).join(", "));
      if (!dirty) await selectJob(j.id, false);
    }
    $("add").close();
    show("notice", "Принято файлов: " + accepted);
    await refresh();
  } catch (e) {
    show("uploadstatus", e.message + " Уже принято: " + accepted);
  } finally {
    $("files").value = "";
    controls.forEach(control => { control.disabled = false; });
  }
};
function list() {
  const host = $("jobs");
  host.replaceChildren();
  for (const j of history.filter((x) =>
    x.name.toLowerCase().includes($("filter").value.toLowerCase()),
  )) {
    const el = button("", () => selectJob(j.id));
    el.className = "jobrow" + (j.id === current?.id ? " current" : "");
    const strong = document.createElement("strong"),
      small = document.createElement("small");
    strong.textContent = j.name;
    small.textContent =
      states[j.state] +
      " · " +
      new Date(j.created * 1000).toLocaleString("ru", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    el.append(strong, small);
    host.append(el);
  }
  show(
    "count",
    history.length ? String(offset + 1) + "–" + (offset + history.length) : "0",
  );
  $("prev").hidden = offset === 0;
  $("next").hidden = history.length < 50;
}
$("filter").oninput = list;
$("prev").onclick = () =>
  safe(async () => {
    offset = Math.max(0, offset - 50);
    await refresh();
  });
$("next").onclick = () =>
  safe(async () => {
    offset += 50;
    await refresh();
  });
let selectionSeq = 0;
async function selectJob(id, confirmLoss = true) {
  if (dirty && confirmLoss && !confirm("Закрыть несохранённые правки?")) return;
  const seq = ++selectionSeq;
  const j = await api("jobs/" + id);
  if (seq !== selectionSeq) return;
  dirty = false;
  current = j;
  draw();
  list();
}
function draw() {
  const j = current;
  $("blank").hidden = true;
  $("job").hidden = false;
  show("name", j.name);
  show(
    "stage",
    states[j.state] +
      (j.state === "transcribing" && j.progress !== null
        ? " · " + j.progress + "%"
        : ""),
  );
  const seconds = j.started
    ? Math.max(0, Math.round((j.ended || Date.now() / 1000) - j.started))
    : 0;
  show(
    "timing",
    j.started
      ? seconds +
          " с обработки" +
          (j.state === "transcribing" && j.eta_seconds !== null
            ? " · осталось ≈ " + j.eta_seconds + " с"
            : "")
      : "",
  );
  show(
    "issue",
    errors[j.error] ||
      j.error ||
      (j.state === "transcribing" && j.fallback_reason
        ? "Переход на CPU · " + (errors[j.fallback_reason] || j.fallback_reason)
        : ""),
  );
  const r = j.result;
  show(
    "info",
    r
      ? [
          r.language,
          r.backend,
          r.model,
          "RTF " + r.rtf,
          r.fallback_reason
            ? "Переход на CPU · " +
              (errors[r.fallback_reason] || r.fallback_reason)
            : "",
        ]
          .filter(Boolean)
          .join(" · ")
      : "Дорожка " + (j.track + 1) + " · " + j.lang + " · Попытка " + j.attempt,
  );
  $("actions").replaceChildren();
  if (j.state !== "completed") {
    const active = !terminal.has(j.state);
    const el = button(
      active ? (j.cancel ? "Отмена запрошена" : "Отменить") : "Повторить",
      async () => {
        await api("jobs/" + j.id + "/" + (active ? "cancel" : "retry"), {
          method: "POST",
        });
        await selectJob(j.id, false);
      },
    );
    el.disabled = active && Boolean(j.cancel);
    $("actions").append(el);
  }
  if (terminal.has(j.state)) {
    $("actions").append(button("Удалить запись", async () => {
      if (!confirm("Удалить исходный файл и текст этой записи?")) return;
      await api("jobs/" + j.id, { method: "DELETE" });
      if (current?.id === j.id) {
        selectionSeq++;
        dirty = false;
        current = null;
        $("player").removeAttribute("src");
        $("player").load();
        $("job").hidden = true;
        $("blank").hidden = false;
      }
      await refresh();
    }));
  }
  $("editor").hidden = !r;
  if (!r) return;
  const player = $("player");
  player.src = "/api/v1/jobs/" + j.id + "/media";
  $("playhint").hidden = true;
  player.onerror = () => {
    $("playhint").hidden = false;
  };
  $("segments").replaceChildren();
  $("save").disabled = true;
  for (const seg of r.segments) {
    const row = document.createElement("div");
    row.className = "seg";
    const t = button(
      new Date(seg.start_ms).toISOString().slice(11, 23),
      async () => {
        player.currentTime = seg.start_ms / 1000;
        await player.play();
      },
    );
    const field = document.createElement("textarea");
    field.value = seg.text;
    field.setAttribute("aria-label", "Текст сегмента " + t.textContent);
    field.oninput = () => {
      dirty = true;
      $("save").disabled = false;
      link();
    };
    row.append(t, field);
    $("segments").append(row);
  }
  if (!r.segments.length) show("segments", "Речь не обнаружена.");
  $("find").value = "";
  link();
}
function link() {
  if (!current) return;
  const fmt = $("format").value.toLowerCase();
  $("times").disabled = ["vtt", "srt"].includes(fmt);
  if (dirty) {
    $("export").removeAttribute("href");
    $("export").title = "Сохраните правки для экспорта";
  } else {
    $("export").href =
      "/api/v1/jobs/" +
      current.id +
      "/export/" +
      fmt +
      "?times=" +
      $("times").checked;
    $("export").title = "";
  }
}
$("format").onchange = $("times").onchange = link;
$("export").onclick = (e) => {
  if (dirty) {
    e.preventDefault();
    show("notice", "Сохраните правки для экспорта.");
  }
};
const fields = () =>
  Array.from(document.querySelectorAll("#segments textarea"));
$("find").oninput = () => {
  for (const el of fields())
    el.parentNode.hidden = !el.value
      .toLowerCase()
      .includes($("find").value.toLowerCase());
};
$("save").onclick = () =>
  safe(async () => {
    const id = current.id,
      texts = fields().map((el) => el.value);
    const v = await api("jobs/" + id + "/transcript", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, texts }),
    });
    if (current.id !== id) return;
    current.revision = v.revision;
    dirty = fields().some((el, i) => el.value !== texts[i]);
    $("save").disabled = !dirty;
    link();
    show("notice", "Правки сохранены");
  });
$("copy").onclick = () =>
  safe(async () => {
    await navigator.clipboard.writeText(
      fields()
        .map((x) => x.value)
        .join("\n"),
    );
    show("notice", "Текст скопирован");
  });
$("system").onclick = () =>
  safe(async () => {
    const s = await api("system");
    const rows = [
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
    ];
    $("metrics").replaceChildren();
    for (const [k, v] of rows) {
      const dt = document.createElement("dt"),
        dd = document.createElement("dd");
      dt.textContent = k;
      dd.textContent = v;
      $("metrics").append(dt, dd);
    }
    $("monitor").showModal();
  });
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    history = await api("jobs?limit=50&offset=" + offset);
    list();
    if (!current && history.length) {
      await selectJob(history[0].id, false);
    } else if (current && !terminal.has(current.state)) {
      const id = current.id,
        seq = selectionSeq,
        j = await api("jobs/" + id);
      if (seq === selectionSeq && current.id === id && !dirty) {
        current = j;
        draw();
        list();
      }
    }
  } finally {
    refreshing = false;
  }
}
window.onbeforeunload = (e) => {
  if (dirty) {
    e.preventDefault();
    e.returnValue = "";
  }
};
safe(async () => {
  token = (await api("session")).token;
  const sys = await api("system");
  show(
    "limits",
    "До " + sys.upload_mib + " МиБ на файл. Файлы загружаются по очереди.",
  );
  await refresh();
  setInterval(() => safe(refresh), 1800);
});
