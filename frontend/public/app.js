const $ = (id) => document.getElementById(id);
const { escapeHtml, fmtDateTime, fmtDay, fmtInt, fmtSigned, currencyHtml, currencyText } = window.Fmt;

const SNOWFLAKE_SVG =
  `<svg class="flake" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ` +
  `stroke-linecap="round" aria-hidden="true"><path d="M12 2v20M4.5 6.5l13 11M19.5 6.5l-13 11"/></svg>`;

let overview = null;
let iconPreviewUrl = null;

function showError(el, text) {
  el.hidden = false;
  el.textContent = text;
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : "Ошибка запроса";
    const err = new Error(typeof detail === "string" ? detail : "Ошибка запроса");
    err.status = res.status;
    throw err;
  }
  return data;
}

const authErrors = {
  discord: "Discord вернул ошибку входа. Попробуй ещё раз.",
  token: "Не удалось обменять код Discord на токен.",
  user: "Не удалось получить профиль Discord.",
  not_member: "Ты не состоишь на сервере Убежища. Сначала вступи в Discord.",
};

async function boot() {
  const params = new URLSearchParams(location.search);
  const authError = params.get("auth_error");
  if (authError) {
    showError($("login-error"), authErrors[authError] || "Ошибка авторизации");
  }

  try {
    const info = await api("/api/public/info");
    if (info.discord_invite) $("invite-btn").href = info.discord_invite;
    $("season-sub").textContent = `Личный кабинет · ${info.season_label}`;
  } catch { /* ignore */ }

  let me = null;
  try {
    me = await api("/api/auth/me");
  } catch (err) {
    if (err.status === 401) {
      $("login-view").hidden = false;
      $("app-view").hidden = true;
      return;
    }
    showError($("login-error"), err.message);
    $("login-view").hidden = false;
    return;
  }

  $("login-view").hidden = true;
  $("app-view").hidden = false;
  renderUser(me);
  await loadOverview();
  $("promo-banner").hidden = false;
  loadGreetMeta();
}

function renderUser(me) {
  $("user-name").textContent = me.global_name || me.username;
  $("user-role").textContent = me.is_admin ? "администратор" : "участник";
  $("avatar").src = me.avatar_url;
  $("user-id").textContent = me.id;
  $("admin-link").hidden = !me.is_admin;
}

async function loadOverview() {
  try {
    overview = await api("/api/me/overview");
    renderOverview(overview);
  } catch (err) {
    const banner = $("auth-banner");
    banner.hidden = false;
    banner.textContent = err.message;
  }
}

function renderOverview(data) {
  const isWinter = String(data.season.key || "").endsWith("-winter");
  const mark = isWinter ? SNOWFLAKE_SVG : escapeHtml(data.season.glyph || "");
  $("season-pill").innerHTML = mark + escapeHtml(data.season.label);
  $("balance-value").textContent = fmtInt(data.season.balance);
  $("balance-unit").innerHTML = currencyHtml(data.season.currency);
  $("voice-today").textContent = data.voice.today_human;
  $("voice-month").textContent = data.voice.month_human;
  $("voice-total").textContent = data.voice.total_human;
  $("user-messages").textContent = fmtInt(data.user.total_messages ?? 0);
  $("user-since").textContent = fmtDay(data.user.created_at);

  renderDaily(data);
  renderRoles(data);
  renderTransactions(data);
}

function renderDaily(data) {
  const box = $("daily-box");
  box.innerHTML = "";
  const daily = data.daily;

  if (!daily.open) {
    box.innerHTML = `<div class="empty-box">Дейлики ещё не открыты публично.</div>`;
    return;
  }
  if (!daily.today) {
    box.innerHTML = `<div class="empty-box">Дейлик на сегодня ещё не выпал.</div>`;
    return;
  }

  const challenge = daily.today;
  const doneCount = challenge.tasks.filter((task) => task.done).length;
  const ready = challenge.tasks.every((task) => task.done);

  const badge = challenge.claimed
    ? `<span class="badge ok">награда получена</span>`
    : ready
      ? `<span class="badge ok">готов к получению</span>`
      : `<span class="badge warn">в процессе</span>`;

  const head = document.createElement("div");
  head.className = "row";
  head.innerHTML = `
    <div>
      <div class="title">Задания на ${escapeHtml(challenge.day_label || challenge.day)}</div>
      <div class="meta">Выполнено ${doneCount} из ${challenge.tasks.length} · награда ${fmtSigned(challenge.reward)} ${currencyHtml(data.season.currency)}</div>
    </div>
    ${badge}`;
  box.appendChild(head);

  for (const task of challenge.tasks) {
    const row = document.createElement("div");
    row.className = `task${task.done ? " done" : ""}`;
    row.innerHTML = `
      <span class="task-label">${escapeHtml(task.label)}</span>
      <span class="task-state">${task.done ? "выполнено" : "ожидает"}</span>`;
    box.appendChild(row);
  }
}

function renderRoles(data) {
  const box = $("roles-box");
  box.innerHTML = "";

  const items = data.roles.items || [];
  const currency = data.season.currency;

  if (!items.length) {
    box.innerHTML = `<div class="empty-box">Кастомных ролей пока нет.</div>`;
  } else {
    for (const role of items) {
      const card = document.createElement("div");
      card.className = "role-card";

      const badges = [];
      badges.push(role.is_owner
        ? `<span class="badge warn">моя</span>`
        : `<span class="badge">выдана</span>`);
      badges.push(role.worn
        ? `<span class="badge ok">надета</span>`
        : `<span class="badge">не надета</span>`);

      const meta = [];
      if (role.is_owner) {
        meta.push(`создана ${fmtDay(role.created_at)}`);
      } else {
        const who = role.granted_by_name ? `от ${escapeHtml(role.granted_by_name)} · ` : "";
        meta.push(`выдана ${who}${fmtDay(role.granted_at || role.created_at)}`);
      }
      meta.push(`<span class="mono">${escapeHtml(role.color)}</span>`);

      card.innerHTML = `
        <div class="role-main">
          <div class="role-name"><span class="role-dot" style="background:${escapeHtml(role.color)}"></span>${escapeHtml(role.name)}</div>
          <div class="role-meta">${meta.join(" · ")}</div>
        </div>
        <div class="role-badges">${badges.join("")}</div>`;
      box.appendChild(card);
    }
  }

  const create = data.roles.create;
  const costBox = $("roles-cost");
  const costHtml = `${fmtInt(create.cost)} ${currencyHtml(currency)}`;
  const usedHtml = `${create.used} из ${create.limit}`;

  if (!create.can && create.used >= create.limit) {
    costBox.innerHTML = `Лимит ролей: ${usedHtml} · создание стоит ${costHtml}`;
  } else if (!create.can) {
    const missing = Math.max(0, create.cost - data.season.balance);
    costBox.innerHTML =
      `Создание роли: ${costHtml} · у тебя ${fmtInt(data.season.balance)} ${currencyHtml(currency)} · не хватает ${fmtInt(missing)}`;
  } else {
    costBox.innerHTML = `Создание роли: ${costHtml} · занято ${usedHtml}`;
  }

  const button = $("role-create-btn");
  button.disabled = !create.can;
  button.title = create.can ? "" : (create.used >= create.limit
    ? `Лимит — ${create.limit} ролей на пользователя.`
    : `Нужно ${fmtInt(create.cost)} ${currencyText(currency)}.`);
}

function renderTransactions(data) {
  const box = $("tx-box");
  box.innerHTML = "";

  const transactions = data.transactions || [];
  if (!transactions.length) {
    box.innerHTML = `<div class="empty-box">Операций пока нет. Баллы начисляются за войс и дейлик.</div>`;
    return;
  }

  for (const t of transactions) {
    const row = document.createElement("div");
    row.className = "tx";
    const positive = t.amount >= 0;
    const kind = ["voice", "message", "daily", "role", "admin"].includes(t.kind) ? t.kind : "other";

    const meta = [];
    if (t.detail) meta.push(escapeHtml(t.detail));
    meta.push(fmtDateTime(t.created_at));
    meta.push(escapeHtml(t.season_label || t.season || ""));

    row.innerHTML = `
      <span class="tx-mark ${kind}"></span>
      <div class="tx-body">
        <div class="tx-title">${escapeHtml(t.title)}</div>
        <div class="tx-meta">${meta.join(" · ")}</div>
      </div>
      <div class="tx-amount ${positive ? "amount-pos" : "amount-neg"}">${fmtSigned(t.amount)} ${currencyHtml(data.season.currency)}</div>`;
    box.appendChild(row);
  }
}

// --- Создание роли -----------------------------------------------------------

function openRoleModal() {
  const data = overview;
  if (!data) return;
  $("role-form").reset();
  $("role-color").value = "#6bb2f7";
  $("role-color-value").textContent = "#6BB2F7";
  setIconPreview(null);
  $("role-form-error").hidden = true;
  $("role-form-ok").hidden = true;

  const create = data.roles.create;
  $("role-modal-cost").innerHTML =
    `Стоимость: ${fmtInt(create.cost)} ${currencyHtml(data.season.currency)} · ` +
    `баланс ${fmtInt(data.season.balance)} ${currencyHtml(data.season.currency)} · ` +
    `ролей ${create.used} из ${create.limit}`;
  $("role-modal").hidden = false;
  $("role-name").focus();
}

function closeRoleModal() {
  $("role-modal").hidden = true;
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
    reader.readAsDataURL(file);
  });
}

$("role-create-btn").addEventListener("click", openRoleModal);
$("role-cancel").addEventListener("click", closeRoleModal);
$("role-close").addEventListener("click", closeRoleModal);
$("role-modal").addEventListener("click", (event) => {
  if (event.target === $("role-modal")) closeRoleModal();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!$("greet-modal").hidden) closeGreetModal();
  else if (!$("role-modal").hidden) closeRoleModal();
});

$("role-color").addEventListener("input", (event) => {
  $("role-color-value").textContent = event.target.value.toUpperCase();
});

function setIconPreview(url) {
  const preview = $("role-icon-preview");
  if (iconPreviewUrl) {
    URL.revokeObjectURL(iconPreviewUrl);
    iconPreviewUrl = null;
  }
  if (!url) {
    preview.hidden = true;
    preview.removeAttribute("src");
    return;
  }
  iconPreviewUrl = url;
  preview.src = url;
  preview.hidden = false;
}

$("role-icon").addEventListener("change", (event) => {
  const file = event.target.files && event.target.files[0];
  const errorBox = $("role-form-error");
  errorBox.hidden = true;
  if (!file) {
    setIconPreview(null);
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    showError(errorBox, "Файл слишком большой — выбери изображение до 8MB.");
    event.target.value = "";
    setIconPreview(null);
    return;
  }
  setIconPreview(URL.createObjectURL(file));
});

$("role-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = $("role-form-error");
  const okBox = $("role-form-ok");
  const submit = $("role-submit");
  errorBox.hidden = true;
  okBox.hidden = true;

  const name = $("role-name").value.trim();
  if (!name) {
    showError(errorBox, "Название роли не может быть пустым.");
    return;
  }

  const fileInput = $("role-icon");
  const file = fileInput.files && fileInput.files[0];
  if (!file) {
    showError(errorBox, "Прикрепи иконку роли.");
    return;
  }

  submit.disabled = true;
  submit.textContent = "Создаём…";
  try {
    const iconBase64 = await fileToBase64(file);
    const result = await api("/api/me/roles", {
      method: "POST",
      body: JSON.stringify({
        name,
        color: $("role-color").value,
        icon_base64: iconBase64,
      }),
    });
    okBox.hidden = false;
    okBox.textContent = `Роль «${result.role.name}» создана.`;
    await loadOverview();
    setTimeout(closeRoleModal, 1200);
  } catch (err) {
    showError(errorBox, err.message);
  } finally {
    submit.disabled = false;
    submit.textContent = "Создать";
  }
});

// --- Тайные поздравления -----------------------------------------------------

let greetMembers = null;
let greetSelected = null;

function closeGreetModal() {
  $("greet-modal").hidden = true;
}

function renderMemberList() {
  const box = $("greet-members");
  const query = $("greet-search").value.trim().toLowerCase();
  box.innerHTML = "";

  if (!greetMembers) {
    box.innerHTML = `<div class="member-empty">Загружаем участников…</div>`;
    return;
  }

  const items = greetMembers.filter((m) => {
    if (!query) return true;
    return m.name.toLowerCase().includes(query) || m.username.toLowerCase().includes(query);
  });

  if (!items.length) {
    box.innerHTML = `<div class="member-empty">Никого не нашлось.</div>`;
    return;
  }

  for (const m of items) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "member-row" + (greetSelected && greetSelected.id === m.id ? " selected" : "");
    row.innerHTML = `
      <img class="member-avatar" src="${escapeHtml(m.avatar_url)}" alt="" />
      <span class="member-name">${escapeHtml(m.name)}</span>
      <span class="member-handle">@${escapeHtml(m.username)}</span>`;
    row.addEventListener("click", () => {
      greetSelected = m;
      renderMemberList();
      $("greet-form-error").hidden = true;
    });
    box.appendChild(row);
  }
}

async function loadGreetMeta() {
  try {
    const data = await api("/api/me/greetings");
    const count = $("greet-count");
    count.hidden = false;
    count.textContent = data.count
      ? `Оформлено поздравлений: ${fmtInt(data.count)}`
      : "Пока ни одного";
  } catch { /* метка просто не покажется */ }
}

async function openGreetModal() {
  $("greet-form").reset();
  greetSelected = null;
  $("greet-form-error").hidden = true;
  $("greet-form-ok").hidden = true;
  $("greet-modal").hidden = false;
  $("greet-search").value = "";
  renderMemberList();

  if (!greetMembers) {
    try {
      const data = await api("/api/members");
      greetMembers = data.items || [];
    } catch (err) {
      greetMembers = [];
      showError($("greet-form-error"), err.message);
    }
    renderMemberList();
  }
  $("greet-search").focus();
}

$("greet-open-btn").addEventListener("click", openGreetModal);
$("greet-cancel").addEventListener("click", closeGreetModal);
$("greet-close").addEventListener("click", closeGreetModal);
$("greet-modal").addEventListener("click", (event) => {
  if (event.target === $("greet-modal")) closeGreetModal();
});
$("greet-search").addEventListener("input", renderMemberList);

$("greet-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = $("greet-form-error");
  const okBox = $("greet-form-ok");
  const submit = $("greet-submit");
  errorBox.hidden = true;
  okBox.hidden = true;

  if (!greetSelected) {
    showError(errorBox, "Выбери получателя из списка.");
    return;
  }
  const tz = $("greet-tz").value.trim();
  if (!tz) {
    showError(errorBox, "Укажи часовой пояс получателя.");
    return;
  }
  const body = $("greet-body").value.trim();
  if (!body) {
    showError(errorBox, "Напиши само поздравление.");
    return;
  }

  submit.disabled = true;
  submit.textContent = "Отправляем…";
  try {
    await api("/api/me/greetings", {
      method: "POST",
      body: JSON.stringify({
        recipient_id: greetSelected.id,
        tz,
        body,
        anonymous: $("greet-anon").checked,
      }),
    });
    okBox.hidden = false;
    okBox.textContent = `Поздравление для ${greetSelected.name} записано.`;
    loadGreetMeta();
    setTimeout(closeGreetModal, 1400);
  } catch (err) {
    showError(errorBox, err.message);
  } finally {
    submit.disabled = false;
    submit.textContent = "Отправить";
  }
});

boot();
