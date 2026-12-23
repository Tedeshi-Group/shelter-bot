const $ = (id) => document.getElementById(id);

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
  not_member: "Ты не состоишь на сервере Убежища.",
};

let currentOverview = null;

async function boot() {
  const params = new URLSearchParams(location.search);
  const authError = params.get("auth_error");
  if (authError) {
    $("login-error").hidden = false;
    $("login-error").textContent = authErrors[authError] || "Ошибка авторизации";
  }

  let me = null;
  try {
    me = await api("/api/auth/me");
  } catch (err) {
    if (err.status === 401) {
      $("login-view").hidden = false;
      $("app-view").hidden = true;
      return;
    }
    $("login-error").hidden = false;
    $("login-error").textContent = err.message;
    $("login-view").hidden = false;
    return;
  }

  if (!me.is_admin) {
    $("login-view").hidden = false;
    $("app-view").hidden = true;
    $("login-error").hidden = false;
    $("login-error").textContent = "Нужны права администратора сервера Убежища.";
    return;
  }

  $("login-view").hidden = true;
  $("app-view").hidden = false;
  $("user-name").textContent = me.global_name || me.username;
  $("avatar").src = me.avatar_url;

  await refreshAll();
}

async function refreshAll() {
  try {
    const overview = await api("/api/admin/overview");
    currentOverview = overview;
    $("season-sub").textContent = `Управление ботом · ${overview.season.label}`;
    $("stat-users").textContent = String(overview.stats.users);
    $("stat-roles").textContent = String(overview.stats.custom_roles);
    $("stat-issued").textContent = `${overview.stats.season_issued} ${overview.season.currency}`;
    $("set-season").textContent = overview.season.label;
    $("set-currency").textContent = overview.season.currency;
    $("set-daily").textContent = overview.settings.daily_public ? "да" : "нет";
    $("set-invite").textContent = overview.settings.discord_invite;
    $("set-guild").textContent = String(overview.settings.guild_id);
    $("currency-emoji").value = overview.settings.currency_emoji || "";
    $("users-msg").textContent = "";
  } catch (err) {
    $("auth-banner").hidden = false;
    $("auth-banner").textContent = err.message;
    return;
  }
  await loadUsers();
  await loadRoles();
}

async function loadUsers(query = "") {
  const body = $("users-body");
  body.innerHTML = `<tr><td colspan="4" class="muted">Загрузка…</td></tr>`;
  try {
    const q = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
    const data = await api("/api/admin/users" + q);
    if (!data.items.length) {
      body.innerHTML = `<tr><td colspan="4" class="muted">Никого не найдено.</td></tr>`;
      return;
    }
    const currency = currentOverview ? currentOverview.season.currency : "";
    body.innerHTML = "";
    for (const u of data.items) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(u.username)}</td>
        <td class="mono">${u.discord_id}</td>
        <td class="num">${u.balance} ${escapeHtml(currency)}</td>
        <td>
          <div class="toolbar" style="margin:0">
            <input data-id="${u.discord_id}" class="delta-input" type="number" placeholder="+/-" style="width:90px" />
            <button class="btn btn-ghost apply-delta" data-id="${u.discord_id}" type="button">Изменить</button>
            <input data-id="${u.discord_id}" class="set-input" type="number" min="0" placeholder="новый" style="width:100px" />
            <button class="btn btn-ghost apply-set" data-id="${u.discord_id}" type="button">Установить</button>
          </div>
        </td>`;
      body.appendChild(tr);
    }
  } catch (err) {
    body.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function loadRoles() {
  const body = $("roles-body");
  body.innerHTML = `<tr><td colspan="4" class="muted">Загрузка…</td></tr>`;
  try {
    const data = await api("/api/admin/roles");
    if (!data.items.length) {
      body.innerHTML = `<tr><td colspan="4" class="muted">Кастомных ролей нет.</td></tr>`;
      return;
    }
    body.innerHTML = "";
    for (const r of data.items) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><span class="role-dot" style="background:${r.color}"></span>${escapeHtml(r.name)}</td>
        <td>${escapeHtml(r.owner_username || "—")} <span class="mono">${r.owner_discord_id}</span></td>
        <td class="mono">${r.role_id}</td>
        <td><button class="btn btn-danger delete-role" data-id="${r.role_id}" type="button">Удалить</button></td>`;
      body.appendChild(tr);
    }
  } catch (err) {
    body.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

$("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
  btn.classList.add("active");
  const tab = btn.dataset.tab;
  $("panel-users").hidden = tab !== "users";
  $("panel-roles").hidden = tab !== "roles";
  $("panel-settings").hidden = tab !== "settings";
});

$("user-search-btn").addEventListener("click", () => loadUsers($("user-search").value));
$("user-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") loadUsers($("user-search").value);
});

$("users-body").addEventListener("click", async (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  const id = Number(btn.dataset.id);
  const msg = $("users-msg");
  msg.textContent = "";
  try {
    if (btn.classList.contains("apply-delta")) {
      const input = document.querySelector(`.delta-input[data-id="${id}"]`);
      const amount = Number(input.value);
      if (!Number.isFinite(amount) || amount === 0) {
        msg.textContent = "Укажи ненулевое число.";
        return;
      }
      const res = await api(`/api/admin/users/${id}/points`, {
        method: "POST",
        body: JSON.stringify({ amount, reason: "admin_web" }),
      });
      msg.textContent = `Баланс обновлён: ${res.balance}`;
      await refreshAll();
    } else if (btn.classList.contains("apply-set")) {
      const input = document.querySelector(`.set-input[data-id="${id}"]`);
      const amount = Number(input.value);
      if (!Number.isFinite(amount) || amount < 0) {
        msg.textContent = "Укажи неотрицательное число.";
        return;
      }
      const res = await api(`/api/admin/users/${id}/points/set`, {
        method: "POST",
        body: JSON.stringify({ amount, reason: "admin_web_set" }),
      });
      msg.textContent = `Баланс установлен: ${res.balance}`;
      await refreshAll();
    }
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("roles-body").addEventListener("click", async (e) => {
  const btn = e.target.closest(".delete-role");
  if (!btn) return;
  const roleId = Number(btn.dataset.id);
  if (!confirm(`Удалить кастомную роль ${roleId} из БД и Discord?`)) return;
  const msg = $("roles-msg");
  msg.textContent = "";
  try {
    const res = await api(`/api/admin/roles/${roleId}`, { method: "DELETE" });
    msg.textContent = res.discord_deleted
      ? "Роль удалена."
      : `Запись удалена, Discord: ${res.discord_error || "не подтверждено"}`;
    await refreshAll();
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("save-currency").addEventListener("click", async () => {
  const msg = $("settings-msg");
  try {
    const res = await api("/api/admin/settings", {
      method: "PUT",
      body: JSON.stringify({ currency_emoji: $("currency-emoji").value }),
    });
    msg.textContent = `Сохранено: ${res.currency_emoji || "(сезонное имя)"}`;
    await refreshAll();
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("clear-currency").addEventListener("click", async () => {
  const msg = $("settings-msg");
  try {
    await api("/api/admin/settings", {
      method: "PUT",
      body: JSON.stringify({ clear_currency_emoji: true }),
    });
    msg.textContent = "Эмодзи сброшен.";
    await refreshAll();
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("daily-on").addEventListener("click", async () => {
  const msg = $("settings-msg");
  try {
    await api("/api/admin/settings", {
      method: "PUT",
      body: JSON.stringify({ daily_public: true }),
    });
    msg.textContent = "Публичные дейлики включены.";
    await refreshAll();
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("daily-off").addEventListener("click", async () => {
  const msg = $("settings-msg");
  try {
    await api("/api/admin/settings", {
      method: "PUT",
      body: JSON.stringify({ daily_public: false }),
    });
    msg.textContent = "Публичные дейлики выключены.";
    await refreshAll();
  } catch (err) {
    msg.textContent = err.message;
  }
});

$("logout-btn").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  location.href = "/";
});

boot();
