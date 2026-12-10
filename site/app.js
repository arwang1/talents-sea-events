const byId = id => document.getElementById(id);
const dateFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeZone: "Asia/Riyadh", calendar: "gregory" });
const timeFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Riyadh", calendar: "gregory" });
const number = new Intl.NumberFormat("ar-SA");
const collator = new Intl.Collator("ar", { numeric: true });
const filters = byId("filters");
const missing = "غير معلن";
const priorities = ["عالية", "متوسطة", "منخفضة"];
let events = [];
let loaded = false;

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function link(label, url) {
  const anchor = element("a", label);
  try {
    if (new URL(url).protocol !== "https:") return element("span", label);
  } catch {
    return element("span", label);
  }
  anchor.href = url;
  anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  return anchor;
}

function dateLabel(day) {
  return day ? dateFormat.format(new Date(day + "T12:00:00Z")) : missing;
}

function normalize(value) {
  return String(value ?? "").normalize("NFKD").replace(/\p{M}|ـ/gu, "").replace(/ى/g, "ي").toLowerCase();
}

function pill(label, type) {
  return element("span", label, ["pill", type].filter(Boolean).join(" "));
}

function row(event) {
  const tr = element("tr");
  const title = element("td");
  title.append(element("strong", event.name), element("small", event.category));
  if (event.eventStatus !== "مجدولة") title.append(pill(event.eventStatus, "warn"));
  if (event.stale) title.append(element("small", "آخر تحقق " + timeFormat.format(new Date(event.verifiedAt))));
  const date = element("td");
  date.append(element("span", dateLabel(event.start), "date"));
  if (event.end && event.end !== event.start) date.append(element("small", "إلى " + dateLabel(event.end), "date"));
  const place = element("td", event.city || missing);
  place.append(element("small", event.venue || "المقر غير معلن"));
  const registration = element("td");
  registration.append(pill(event.registrationStatus, event.registrationStatus === "مفتوح" ? "good" : ""));
  if (event.registrationUrl) registration.append(link("صفحة التسجيل ↗", event.registrationUrl));
  const source = element("td");
  source.append(link(event.source + " ↗", event.sourceUrl));
  const priority = element("td");
  priority.append(pill(event.priority, event.priority === "عالية" ? "warn" : ""));
  tr.append(title, date, place, registration, source, priority, element("td", event.participation));
  return tr;
}

function render() {
  if (!loaded) return;
  const { query, from, to, city, category, priority, sort } = Object.fromEntries(
    ["query", "from", "to", "city", "category", "priority", "sort"].map(id => [id, byId(id).value])
  );
  const term = normalize(query.trim());
  const order = {
    start: (a, b) => a.start.localeCompare(b.start),
    latest: (a, b) => b.start.localeCompare(a.start),
    city: (a, b) => collator.compare(a.city || "", b.city || ""),
    category: (a, b) => collator.compare(a.category, b.category),
    priority: (a, b) => priorities.indexOf(a.priority) - priorities.indexOf(b.priority)
  };
  const shown = events.filter(event =>
    normalize([event.name, event.city, event.venue, event.category, event.source].join(" ")).includes(term) &&
    (!from || (event.end || event.start) >= from) && (!to || event.start <= to) &&
    (!city || event.city === city) && (!category || event.category === category) &&
    (!priority || event.priority === priority)
  ).sort(order[sort]);
  byId("rows").replaceChildren(...shown.map(row));
  byId("result-count").textContent = number.format(shown.length) + " نتيجة";
  byId("empty").hidden = shown.length > 0;
  byId("empty").textContent = events.length ? "لا توجد نتائج مطابقة للفلاتر الحالية." : "لا توجد فعاليات قادمة أمكن التحقق منها حالياً.";
}

function fill(id) {
  const values = [...new Set(events.map(event => event[id]).filter(Boolean))];
  values.sort(id === "priority" ? (a, b) => priorities.indexOf(a) - priorities.indexOf(b) : collator.compare);
  byId(id).append(...values.map(value => new Option(value, value)));
}

function showChanges(changes) {
  const list = byId("change-list");
  if (!changes.length) list.append(element("p", "لا توجد تغييرات مسجلة.", "empty"));
  for (const change of changes) {
    const item = element("article", null, "log");
    const title = element("strong", (change.type === "new" ? "فعالية جديدة · " : "تحديث · ") + change.name);
    item.append(title, element("time", timeFormat.format(new Date(change.at))));
    for (const field of change.fields) {
      item.append(element("p", field.field + " · " + (field.before || missing) + " ← " + (field.after || missing)));
    }
    list.append(item);
  }
}

function showSources(sources) {
  const labels = { checked: "تم الفحص", partial: "فحص جزئي", unavailable: "تعذّر الوصول" };
  byId("source-list").append(...sources.map(source => {
    const item = element("article");
    item.append(link(source.name, source.url), pill(labels[source.status], source.status === "checked" ? "good" : "warn"));
    return item;
  }));
}

filters.addEventListener("submit", event => event.preventDefault());
filters.addEventListener("input", render);
filters.addEventListener("change", render);
filters.addEventListener("reset", () => requestAnimationFrame(render));

function setNavigation() {
  for (const anchor of document.querySelectorAll("nav a")) {
    if (anchor.getAttribute("href") === (location.hash || "#dashboard")) anchor.setAttribute("aria-current", "location");
    else anchor.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange", setNavigation);
setNavigation();

(async function init() {
  try {
    const response = await fetch("./data/events.json", { cache: "no-cache" });
    if (!response.ok) throw new Error("تعذر تحميل البيانات");
    const data = await response.json();
    const today = new Intl.DateTimeFormat("en-CA", { dateStyle: "short", timeZone: "Asia/Riyadh" }).format(new Date());
    events = data.events.filter(event => (event.end || event.start) >= today);
    const upcoming = events.filter(event => !["ملغاة", "مؤجلة"].includes(event.eventStatus));
    const counts = [upcoming.length, upcoming.filter(event => event.registrationStatus === "مفتوح" && !event.stale).length,
      new Set(upcoming.map(event => event.city).filter(Boolean)).size, upcoming.filter(event => event.priority === "عالية").length];
    ["events", "open", "cities", "high"].forEach((id, index) => {
      byId("count-" + id).textContent = number.format(counts[index]);
    });
    byId("updated").textContent = "آخر تحديث ناجح · " + timeFormat.format(new Date(data.updatedAt)) + " بتوقيت الرياض";
    ["city", "category", "priority"].forEach(fill);
    showChanges(data.changes);
    showSources(data.sources);
    loaded = true;
    render();
  } catch (error) {
    byId("updated").textContent = "تعذّر تحميل وقت التحديث";
    byId("empty").textContent = "تعذّر تحميل بيانات الفعاليات. أعد تحميل الصفحة للمحاولة مجدداً.";
    console.error(error);
  }
})();
