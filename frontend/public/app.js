const $ = (id) => document.getElementById(id);

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso + (iso.endsWith("Z") ? "" : "Z")).toLocaleString("ru-RU", {
      day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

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

  try {
    const data = await api("/api/me/overview");
    renderOverview(data);
  } catch (err) {
    const banner = $("auth-banner");
    banner.hidden = false;
    banner.textContent = err.message;
  }
}

function renderUser(me) {
  $("user-name").textContent = me.global_name || me.username;
  $("user-role").textContent = me.is_admin ? "администратор" : "участник";
  $("avatar").src = me.avatar_url;
  $("user-id").textContent = me.id;
  $("admin-link").hidden = !me.is_admin;
}

function renderOverview(data) {
  $("season-pill").textContent = `${data.season.label}`;
  $("balance-value").textContent = String(data.season.balance);
  $("balance-unit").textContent = data.season.currency;
  $("voice-today").textContent = data.voice.today_human;
  $("voice-month").textContent = data.voice.month_human;
  $("voice-total").textContent = data.voice.total_human;
  $("user-messages").textContent = String(data.user.total_messages ?? 0);
  $("user-since").textContent = fmtDate(data.user.created_at);
  $("roles-cost").textContent = `Создание новой роли в Discord: ${data.roles.create_cost} ${data.season.currency}`;

  const dailyBox = $("daily-box");
  dailyBox.innerHTML = "";
  if (!data.daily.open) {
    dailyBox.innerHTML = `<div class="empty">Дейлики ещё не открыты публично.</div>`;
  } else if (!data.daily.today) {
    dailyBox.innerHTML = `<div class="empty">Дейлик на сегодня ещё не выпал.</div>`;
  } else {
    const ch = data.daily.today;
    const badge = ch.claimed
      ? `<span class="badge ok">награда получена</span>`
      : (ch.tasks.every((t) => t.done)
        ? `<span class="badge ok">готов</span>`
        : `<span class="badge warn">в процессе</span>`);
    const head = document.createElement("div");
    head.className = "row";
    head.innerHTML = `<span class="title">${ch.day}</span>${badge}`;
    dailyBox.appendChild(head);
    for (const task of ch.tasks) {
      const row = document.createElement("div");
      row.className = "row";
      row.innerHTML = `<span class="title">${task.done ? "✅" : "⬜"} ${task.label}</span><span class="meta">${task.done ? "выполнено" : "ожидает"}</span>`;
      dailyBox.appendChild(row);
    }
  }

  const rolesBox = $("roles-box");
  rolesBox.innerHTML = "";
  const owned = data.roles.owned || [];
  const granted = data.roles.granted || [];
  if (!owned.length && !granted.length) {
    rolesBox.innerHTML = `<div class="empty">Кастомных ролей пока нет.</div>`;
  } else {
    for (const role of owned) {
      const row = document.createElement("div");
      row.className = "row";
      row.innerHTML = `
        <div>
          <div class="title"><span class="role-dot" style="background:${role.color}"></span>${role.name}</div>
          <div class="meta">моя · <span class="mono">${role.role_id}</span></div>
        </div>
        <span class="badge">владелец</span>`;
      rolesBox.appendChild(row);
    }
    for (const item of granted) {
      const role = item.role;
      const row = document.createElement("div");
      row.className = "row";
      row.innerHTML = `
        <div>
          <div class="title"><span class="role-dot" style="background:${role.color}"></span>${role.name}</div>
          <div class="meta">выдана · ${fmtDate(item.granted_at)}</div>
        </div>
        <span class="badge ${item.worn ? "ok" : ""}">${item.worn ? "надета" : "не надета"}</span>`;
      rolesBox.appendChild(row);
    }
  }

  const txBox = $("tx-box");
  txBox.innerHTML = "";
  const txs = data.transactions || [];
  if (!txs.length) {
    txBox.innerHTML = `<div class="empty">Операций пока нет.</div>`;
  } else {
    for (const t of txs) {
      const row = document.createElement("div");
      row.className = "row";
      const cls = t.amount >= 0 ? "amount-pos" : "amount-neg";
      const sign = t.amount >= 0 ? "+" : "";
      row.innerHTML = `
        <div>
          <div class="title">${t.reason}</div>
          <div class="meta">${fmtDate(t.created_at)} · ${t.season}</div>
        </div>
        <div class="${cls}">${sign}${t.amount} ${data.season.currency}</div>`;
      txBox.appendChild(row);
    }
  }
}

$("logout-btn").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  location.href = "/";
});

boot();
