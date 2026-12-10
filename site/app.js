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
  const summary = element("td", event.summary || "نبذة موثقة غير متاحة", "event-summary");
  if (event.summary && event.summarySource) summary.append(link("مصدر النبذة ↗", event.summarySource));
  const date = element("td");
  date.append(element("span", dateLabel(event.start), "date"));
  if (event.end && event.end !== event.start) date.append(element("small", "إلى " + dateLabel(event.end), "date"));
  const region = element("td", event.region || missing);
  const city = element("td", event.city || missing);
  const venue = element("td", event.venue || missing);
  const registration = element("td");
  registration.append(pill(event.registrationStatus, event.registrationStatus === "مفتوح" ? "good" : ""));
  if (event.registrationUrl) registration.append(link("صفحة التسجيل ↗", event.registrationUrl));
  const source = element("td");
  source.append(link(event.source + " ↗", event.sourceUrl));
  const priority = element("td");
  priority.append(pill(event.priority, event.priority === "عالية" ? "warn" : ""));
  const value = element("td", event.value || "لم تُقيّم بعد", "event-value");
  const participation = element("td");
  if (event.participationType) participation.append(pill(event.participationType, "good"));
  if (event.participation) participation.append(element("small", event.participation));
  tr.append(title, summary, date, region, city, venue, registration, source, priority, value, participation);
  return tr;
}

function render() {
  if (!loaded) return;
  const { query, from, to, region, city, category, priority, sort } = Object.fromEntries(
    ["query", "from", "to", "region", "city", "category", "priority", "sort"].map(id => [id, byId(id).value])
  );
  const term = normalize(query.trim());
  const order = {
    start: (a, b) => a.start.localeCompare(b.start),
    latest: (a, b) => b.start.localeCompare(a.start),
    region: (a, b) => collator.compare(a.region || "", b.region || ""),
    city: (a, b) => collator.compare(a.city || "", b.city || ""),
    category: (a, b) => collator.compare(a.category, b.category),
    priority: (a, b) => priorities.indexOf(a.priority) - priorities.indexOf(b.priority)
  };
  const shown = events.filter(event =>
    normalize([event.name, event.summary, event.region, event.city, event.venue, event.category, event.source, event.value, event.participationType].join(" ")).includes(term) &&
    (!from || (event.end || event.start) >= from) && (!to || event.start <= to) &&
    (!region || event.region === region) && (!city || event.city === city) && (!category || event.category === category) &&
    (!priority || event.priority === priority)
  ).sort(order[sort]);
  byId("rows").replaceChildren(...shown.map(row));
  byId("result-count").textContent = number.format(shown.length) + " نتيجة";
  byId("empty").hidden = shown.length > 0;
  byId("empty").textContent = region
    ? "لا توجد نتائج موثقة مطابقة في هذه المنطقة ضمن التغطية الحالية."
    : events.length ? "لا توجد نتائج مطابقة للفلاتر الحالية." : "لا توجد فعاليات قادمة أمكن التحقق منها حالياً.";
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

function showRegions(regions, upcoming) {
  byId("region").append(...regions.map(region => new Option(region, region)));
  for (const region of regions) {
    const count = upcoming.filter(event => event.region === region).length;
    const button = element("button", null, "region-tile");
    button.type = "button";
    button.append(element("span", region), element("strong", number.format(count)));
    button.addEventListener("click", () => {
      filters.reset();
      byId("region").value = region;
      render();
      location.hash = "events";
    });
    byId("region-list").append(button);
  }
  const unspecified = upcoming.filter(event => !event.region).length;
  if (unspecified) byId("region-list").append(element("p", "المنطقة غير معلنة لـ " + number.format(unspecified) + " فعالية."));
}

function showSources(data) {
  const sources = data.sources;
  const labels = { checked: "فحص مكتمل", partial: "فحص جزئي", unavailable: "تعذّر الفحص" };
  const coverage = [
    ["مصادر فُحصت بنجاح", sources.filter(source => source.status === "checked").length],
    ["مصادر بفحص جزئي", sources.filter(source => source.status === "partial").length],
    ["مصادر تعذّر فحصها", sources.filter(source => source.status === "unavailable").length],
    ["فعاليات جديدة في آخر جولة", data.discoveredEvents ?? 0]
  ];
  for (const [label, count] of coverage) {
    const box = element("article");
    const text = element("div");
    text.append(element("p", label), element("strong", number.format(count)));
    box.append(text);
    byId("coverage").append(box);
  }
  const search = data.search;
  byId("scan-note").textContent = search?.status === "disabled" || !search
    ? "يجري الاكتشاف عبر روابط وتقويمات المصادر. البحث عبر فهرس الويب يحتاج إلى مفتاح Brave Search API."
    : "استعلامات فهرس الويب " + number.format(search.queries) + " · روابط مرشحة " + number.format(search.results)
      + (search.failedQueries ? " · استعلامات متعذرة " + number.format(search.failedQueries) : "")
      + (search.matchedAccountResults ? " · منشورات مرتبطة " + number.format(search.matchedAccountResults) : "")
      + (search.plannedQueries > search.queries ? " · المخطط " + number.format(search.plannedQueries) : "")
      + (search.errors ? Object.keys(search.errors).filter(key => key.startsWith("HTTP")).map(key => " · " + key).join("") : "");
  byId("source-list").append(...sources.map(source => {
    const item = element("article");
    const summary = element("div", null, "source-summary");
    summary.append(link(source.name, source.url),
      pill(labels[source.status], source.status === "checked" ? "good" : "warn"));
    const detail = element("small",
      (source.connected ? "تم الاتصال" : "الاتصال غير مؤكد") + " · " +
      (source.inspectedEventContent ? "فُحص محتوى الفعاليات" : "تعذّر فحص محتوى الفعاليات") + " · " +
      (source.extracted ? number.format(source.found) + " نتيجة مستخرجة" : "لم تُستخرج فعاليات مؤكدة"));
    item.append(summary, detail);
    if (source.errors?.length) {
      const details = element("details");
      details.append(element("summary", "تفاصيل التعذر"));
      for (const error of source.errors) {
        const entry = element("p");
        entry.append(link(error.reason, error.url));
        details.append(entry);
      }
      item.append(details);
    }
    if (source.officialAccounts?.length) {
      const accounts = element("details");
      accounts.append(element("summary", "حسابات مرتبطة من المصدر"));
      for (const url of source.officialAccounts) {
        const handle = url.replace(/^https:\/\//, "");
        accounts.append(link(handle, url));
      }
      item.append(accounts);
    }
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
    showRegions(data.regions || [], upcoming);
    showSources(data);
    loaded = true;
    render();
  } catch (error) {
    byId("updated").textContent = "تعذّر تحميل وقت التحديث";
    byId("empty").textContent = "تعذّر تحميل بيانات الفعاليات. أعد تحميل الصفحة للمحاولة مجدداً.";
    console.error(error);
  }
})();
