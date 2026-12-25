// Общие форматтеры для кабинета и админки: даты, валюта, числа.
(function () {
  const MONTHS = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
  ];

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function toDate(iso) {
    if (!iso) return null;
    const hasZone = /[zZ]$|[+-]\d{2}:\d{2}$/.test(iso);
    const date = new Date(hasZone ? iso : iso + "Z");
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function fmtDateTime(iso) {
    const date = toDate(iso);
    if (!date) return "—";
    const hours = String(date.getHours()).padStart(2, "0");
    const minutes = String(date.getMinutes()).padStart(2, "0");
    return `${date.getDate()} ${MONTHS[date.getMonth()]} ${date.getFullYear()}, ${hours}:${minutes}`;
  }

  function fmtDay(iso) {
    const date = toDate(iso);
    if (!date) return "—";
    return `${date.getDate()} ${MONTHS[date.getMonth()]} ${date.getFullYear()}`;
  }

  function fmtInt(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value ?? "");
    return number.toLocaleString("ru-RU").replace(/^-/, "−");
  }

  function fmtSigned(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value ?? "");
    const sign = number < 0 ? "−" : "+";
    return sign + fmtInt(Math.abs(number));
  }

  function currencyHtml(currency) {
    if (!currency) return "";
    if (currency.type === "emoji" && currency.url) {
      const alt = escapeHtml(currency.text || `:${currency.name}:`);
      return `<img class="currency-emoji" src="${escapeHtml(currency.url)}" alt="${alt}" title="${alt}" loading="lazy" />`;
    }
    return escapeHtml(currency.text || "");
  }

  function currencyText(currency) {
    if (!currency) return "";
    if (currency.type === "emoji") return currency.text || `:${currency.name}:`;
    return currency.text || "";
  }

  window.Fmt = { escapeHtml, fmtDateTime, fmtDay, fmtInt, fmtSigned, currencyHtml, currencyText };
})();
