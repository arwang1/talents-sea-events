const byId = id => document.getElementById(id);
const dateFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeZone: "Asia/Riyadh", calendar: "gregory" });
const timeFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Riyadh", calendar: "gregory" });
const number = new Intl.NumberFormat("ar-SA");
const collator = new Intl.Collator("ar", { numeric: true });
const page = document.body.dataset.page;
const root = document.body.dataset.root;
const filters = byId("filters");
const missing = "تعذّر التحقق";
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

const indicatorLabels = {
  events:"الفعاليات القادمة", open:"القادمة ذات التسجيل المفتوح",
  high:"القادمة ذات الأولوية العالية", month:"الفعاليات خلال ٣٠ يوماً"
};
let eventView = "";
let today = "";

function matchesIndicator(event, view, day) {
  if (!view) return true;
  if (event.start < day || ["ملغاة", "مؤجلة"].includes(event.eventStatus)) return false;
  if (view === "open") return event.registrationStatus === "مفتوح" && !event.registrationStale;
  if (view === "high") return event.priority === "عالية";
  if (view === "month") {
    const boundary = new Date(day + "T12:00:00Z");
    boundary.setUTCDate(boundary.getUTCDate() + 30);
    return event.start <= boundary.toISOString().slice(0, 10);
  }
  return true;
}

function verificationLabel(event, field) {
  const status = event.fieldStatus?.[field];
  if (status === "notApplicable") return "لا ينطبق (عن بُعد)";
  if (status === "unannounced") return "لم يُعلن عنه";
  return status === "unreachable" ? "تعذّر الوصول للمصدر" : "لم يُوثّق بعد";
}

function registrationLabel(event) {
  if (event.registrationStale || ["unverified", "unreachable"].includes(event.fieldStatus?.registrationStatus)) return "تعذّر التحقق";
  return event.registrationStatus === "لم يبدأ" ? "التسجيل قريباً" : event.registrationStatus;
}

function eventLifecycle(event) {
  if (["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus)) return event.eventStatus;
  if ((event.end || event.start) < today) return "منتهية";
  if (event.start <= today) return "جارية بحسب الموعد";
  return event.eventStatus === "أُعيدت جدولتها" ? event.eventStatus : "قادمة";
}

function eventCell(label, value, className = "") {
  const cell = element("td", value, className);
  cell.setAttribute("role", "cell");
  cell.dataset.label = label;
  return cell;
}

function row(event) {
  const tr = element("tr");
  tr.setAttribute("role", "row");
  const title = eventCell("الفعالية", "", "event-name");
  title.append(element("strong", event.name), element("small", event.category));
  if (event.stale) title.append(element("small", "آخر تحقق " + timeFormat.format(new Date(event.verifiedAt))));

  const summary = eventCell("نبذة عن الفعالية", "", "brief-cell");
  const details = element("details", "", "event-brief");
  const toggle = element("summary");
  toggle.append(element("span", event.summary || "نبذة موثقة غير متاحة", "brief-preview"),
    element("span", "التفاصيل", "brief-toggle"));
  details.append(toggle, element("p", event.summary));
  if (event.value) {
    const value = element("p", "", "brief-value");
    value.append(element("strong", "أهميتها لتالنت سي"), " — " + event.value);
    details.append(value);
  }
  if (event.summarySource && event.summarySource !== event.sourceUrl) details.append(link("مصدر النبذة ↗", event.summarySource));
  summary.append(details);

  const dates = eventCell("التاريخ", dateLabel(event.start), "event-dates");
  if (event.end !== event.start) dates.append(element("small",
    event.end ? "إلى " + dateLabel(event.end) : "النهاية: " + verificationLabel(event, "end")));
  const location = eventCell("المنطقة والمدينة", event.region || event.city || verificationLabel(event, "region"));
  if (event.region && event.city && event.region !== event.city) location.append(element("small", event.city));
  if (event.region && !event.city) location.append(element("small", "المدينة: " + verificationLabel(event, "city")));
  if (event.city && !event.region) location.append(element("small", "المنطقة: " + verificationLabel(event, "region")));
  const venue = eventCell("المقر", event.venue || verificationLabel(event, "venue"));
  const registration = eventCell("التسجيل");
  const reg = registrationLabel(event);
  const regDisplay = reg === "تعذّر التحقق" ? verificationLabel(event, "registrationStatus") : reg;
  registration.append(pill(regDisplay, reg === "مفتوح" ? "good" : ""));
  const eventStatus = eventCell("حالة الفعالية");
  eventStatus.append(pill(eventLifecycle(event), ["ملغاة", "مؤجلة"].includes(event.eventStatus) ? "warn" : ""));
  const links = eventCell("الروابط", "", "event-links");
  if (event.registrationUrl) links.append(link("التسجيل ↗", event.registrationUrl));
  links.append(event.sourceUrl ? link("المصدر الرسمي ↗", event.sourceUrl) : element("span", event.source));
  const references = [...new Set(Object.values(event.fieldSources || {}))]
    .filter(url => url && url !== event.sourceUrl && url !== event.registrationUrl && url !== event.summarySource);
  if (references.length) {
    const more = element("details", "", "event-references");
    more.append(element("summary", "مراجع إضافية"), ...references.map((url, index) => link("مرجع " + number.format(index + 1) + " ↗", url)));
    links.append(more);
  }
  const priority = eventCell("الأولوية");
  priority.append(pill(event.priority, event.priority === "عالية" ? "warn" : ""));
  tr.append(title, summary, dates, location, venue, registration, eventStatus, links, priority);
  return tr;
}

function render() {
  if (!loaded) return;
  const { query, from, to, region, city, category, priority, registration, sort } = Object.fromEntries(
    ["query", "from", "to", "region", "city", "category", "priority", "registration", "sort"].map(id => [id, byId(id).value])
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
    matchesIndicator(event, eventView, today) && normalize([event.name, event.summary, event.region, event.city, event.venue, event.category, event.source, event.value, event.registrationStatus, event.eventStatus].join(" ")).includes(term) &&
    (!from || (event.end || event.start) >= from) && (!to || event.start <= to) &&
    (!region || event.region === region) && (!city || event.city === city) && (!category || event.category === category) &&
    (!priority || event.priority === priority) && (!registration || registrationLabel(event) === (registration === "لم يبدأ" ? "التسجيل قريباً" : registration))
  ).sort(order[sort]);
  byId("rows").replaceChildren(...shown.map(row));
  byId("result-count").textContent = number.format(shown.length) + " نتيجة";
  byId("empty").hidden = shown.length > 0;
  byId("empty").textContent = region
    ? "لا توجد نتائج موثقة مطابقة في هذه المنطقة ضمن التغطية الحالية."
    : events.length ? "لا توجد نتائج مطابقة للفلاتر الحالية." : "لا توجد فعاليات قادمة أمكن التحقق منها حالياً.";
}

function fill(id) {

  if (id === "registration") {
    const states = ["مفتوح", "مغلق", "لم يبدأ", "لم يُعلن عنه", "لا يتطلب التسجيل", "تعذّر التحقق"];
    byId(id).append(...states.map(state => new Option(state === "لم يبدأ" ? "التسجيل قريباً" : state, state)));
    return;
  }
  const values = [...new Set(events.map(event => event[id]).filter(Boolean))];
  values.sort(id === "priority" ? (a, b) => priorities.indexOf(a) - priorities.indexOf(b) : collator.compare);
  byId(id).append(...values.map(value => new Option(value, value)));
}

function showChanges(changes) {
  const list = byId("change-list");
  if (!changes.length) list.append(element("p", "لا توجد تغييرات مسجلة.", "empty"));
  for (const change of [...changes].sort((a, b) => b.at.localeCompare(a.at))) {
    const item = element("article", null, "log");
    const title = element("strong", (change.type === "new" ? "فعالية جديدة · " : "تحديث · ") + change.name);
    item.append(title, element("time", timeFormat.format(new Date(change.at))));
    for (const field of change.fields) {
      item.append(element("p", field.field + " · " + (field.before || missing) + " ← " + (field.after || missing)));
    }
    list.append(item);
  }
}

function eventLink(label, parameters) {
  const anchor = element("a", label);
  anchor.href = root + "events/?" + new URLSearchParams(parameters).toString();
  return anchor;
}

function groupCounts(records, key, labels = []) {
  const counts = new Map(labels.map(label => [label, 0]));
  for (const event of records) {
    const label = event[key] || missing;
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  return [...counts];
}

function showCategoryChart(records) {
  const categories = groupCounts(records, "category").sort((a, b) => b[1] - a[1]);
  const chart = byId("category-chart");
  const donut = element(categories.length ? "button" : "div", null, "donut");
  const total = element("strong", number.format(records.length));
  donut.append(total);
  const legend = element("ul", null, "legend");
  if (!categories.length) {
    legend.append(element("li", "لا توجد فعاليات مؤكدة حالياً."));
    chart.append(donut, legend);
    return;
  }
  donut.type = "button";
  donut.setAttribute("aria-label", "مخطط التصنيفات. استخدم مفاتيح الأسهم أو اضغط على أحد قطاعات الدائرة.");
  donut.setAttribute("aria-describedby", "category-detail");
  const percent = new Intl.NumberFormat("ar-SA", {style:"percent", maximumFractionDigits:1});
  const palette = ["#007e72","#357da1","#8dbda4","#1d485c","#b18a45","#585d99","#5b956b","#728b9a","#accfd3"];
  let fraction = 0;
  const sectors = categories.map(([label, count], index) => {
    const start = fraction;
    fraction += count / records.length;
    return {label, count, start, end:fraction, color:palette[index % palette.length]};
  });
  const detail = element("div", null, "category-detail");
  detail.id = "category-detail";
  detail.setAttribute("role", "status");
  const name = element("strong");
  const figures = element("span");
  detail.append(name, figures);
  let selected = 0;
  function show(index) {
    const sector = sectors[index];
    name.textContent = sector.label;
    figures.textContent = number.format(sector.count) + " فعالية · " + percent.format(sector.count / records.length);
    donut.style.background = "conic-gradient(" + sectors.map((part, position) =>
      (position === index ? part.color : part.color + "85") + " " + part.start * 100 + "% " + part.end * 100 + "%"
    ).join(", ") + ")";
  }
  function atPointer(event) {
    const box = donut.getBoundingClientRect();
    const x = event.clientX - (box.left + box.width / 2);
    const y = event.clientY - (box.top + box.height / 2);
    const radius = Math.hypot(x, y) / box.width;
    if (radius > .5 || radius < .30) return -1;
    const fraction = (Math.atan2(x, -y) / (2 * Math.PI) + 1) % 1;
    return sectors.findIndex(sector => fraction >= sector.start && fraction < sector.end);
  }
  donut.addEventListener("pointermove", event => {
    if (event.pointerType === "touch") return;
    const index = atPointer(event);
    show(index < 0 ? selected : index);
  });
  donut.addEventListener("pointerleave", () => show(selected));
  donut.addEventListener("click", event => {
    const index = event.detail ? atPointer(event) : (selected + 1) % sectors.length;
    if (index >= 0) selected = index;
    show(selected);
  });
  donut.addEventListener("keydown", event => {
    const step = {ArrowLeft:1, ArrowDown:1, ArrowRight:-1, ArrowUp:-1}[event.key];
    if (!step) return;
    event.preventDefault();
    selected = (selected + step + sectors.length) % sectors.length;
    show(selected);
  });
  sectors.forEach(({label, count, color}, index) => {
    const item = element("li");
    const swatch = element("i");
    swatch.style.backgroundColor = color;
    const category = eventLink(label, {category:label});
    category.addEventListener("focus", () => show(index));
    category.addEventListener("mouseenter", () => show(index));
    category.addEventListener("mouseleave", () => show(selected));
    category.addEventListener("blur", () => show(selected));
    item.append(swatch, category, element("b", number.format(count)));
    legend.append(item);
  });
  show(selected);
  const controls = element("div", null, "category-controls");
  controls.append(legend, detail);
  chart.append(donut, controls);
}

function showOverview(records, data, today) {
  for (const view of Object.keys(indicatorLabels)) {
    byId("count-" + view).textContent = number.format(records.filter(event => matchesIndicator(event, view, today)).length);
  }
  byId("updated").textContent = "آخر تحديث · " + timeFormat.format(new Date(data.updatedAt)) + " بتوقيت الرياض";
  showCategoryChart(records);
  for (const event of [...records].sort((a,b) => a.start.localeCompare(b.start)).slice(0, 3)) {
    const item = element("article", null, "upcoming-item");
    const text = element("div");
    text.append(eventLink(event.name, {query:event.name}), element("small", [event.category, event.city || event.region].filter(Boolean).join(" · ")));
    item.append(element("time", dateLabel(event.start)), text, pill(registrationLabel(event), registrationLabel(event) === "مفتوح" ? "good" : ""));
    byId("upcoming-list").append(item);
  }
  if (!records.length) byId("upcoming-list").append(element("p", "لا توجد فعاليات قادمة مؤكدة.", "empty"));
}

function showRegions(regions, upcoming) {
  for (const [region, count] of groupCounts(upcoming, "region", regions)) {
    if (region === missing) continue;
    const tile = eventLink("", {region});
    tile.className = "region-tile";
    const icon = element("span", "location_on", "icon metric-icon");
    icon.setAttribute("aria-hidden", "true");
    const text = element("span");
    text.append(element("strong", region));
    tile.setAttribute("aria-label", region + " · " + number.format(count) + " فعالية قادمة");
    tile.append(icon, text, element("b", number.format(count)));
    byId("region-list").append(tile);
  }
  const unspecified = upcoming.filter(event => !event.region).length;
  if (unspecified) byId("region-list").after(element("p", "تعذّر التحقق من المنطقة لـ " + number.format(unspecified) + " فعالية.", "scan-note"));
}

function showSources(data) {
  const sources = data.sources;
  const labels = { checked: "فحص مكتمل", partial: "فحص جزئي", unavailable: "تعذّر الفحص" };
  const coverage = [
    ["إجمالي المصادر", sources.length],
    ["مصادر فُحصت بنجاح", sources.filter(source => source.status === "checked").length],
    ["مصادر بفحص جزئي", sources.filter(source => source.status === "partial").length],
    ["مصادر تعذّر فحصها", sources.filter(source => source.status === "unavailable").length]
  ];
  for (const [label, count] of coverage) {
    const box = element("article");
    const text = element("div");
    text.append(element("p", label), element("strong", number.format(count)));
    box.append(text);
    byId("coverage").append(box);
  }
  byId("scan-audit").hidden = false;
  const audit = data.search?.audit || data.search?.previous?.audit;
  for (const [field, label] of Object.entries({
    eligible:"روابط من جهات قابلة للتحقق", unapproved:"نطاقات تحتاج إلى اعتماد",
    directory:"روابط أدلة أو حسابات وسيطة", deferred:"مرشحات مؤجلة لهذه الجولة",
    failedAccess:"صفحات تعذّر الوصول إليها", robotsBlocked:"صفحات قيّد الموقع فحصها آلياً", directoryChecked:"صفحات وسيطة فُحصت بحثاً عن المنظّم", directoryFailed:"أدلة تعذّر الوصول إليها", directoryBlocked:"أدلة قيّدت الفحص", directoryDeferred:"أدلة مؤجلة لهذه الجولة", linkedOfficial:"روابط رسمية عُثر عليها في الأدلة", linkedOrganizers:"منظمون تشير إليهم جهات رسمية", noEvidence:"صفحات بلا دليل كافٍ",
    noUpcoming:"محتوى لا يضم فعالية قادمة مطابقة", matched:"روابط أثمرت سجلات موثقة"
  })) {
    if (Number.isInteger(audit?.[field])) {
      byId("audit-list").append(element("p", label + " · " + number.format(audit[field])));
    }
  }
  const search = data.search;
  const lastSearch = search?.previous;
  byId("scan-note").textContent = search?.status === "disabled" || !search
    ? "يجري الاكتشاف عبر روابط وتقويمات المصادر. البحث عبر فهرس الويب يحتاج إلى مفتاح Brave Search API."
    : search.status === "quota-reserved" ? "حُجزت حصة Brave لتشغيل اليوم. تستمر مراجعة المصادر المباشرة." + (lastSearch ? " آخر بحث · " + number.format(lastSearch.queries) + " استعلاماً · " + number.format(lastSearch.results) + " رابطاً مرشحاً." : "")
    : "استعلامات فهرس الويب " + number.format(search.queries) + " · روابط مرشحة " + number.format(search.results)
      + (search.failedQueries ? " · استعلامات متعذرة " + number.format(search.failedQueries) : "")
      + (search.matchedAccountResults ? " · منشورات مرتبطة " + number.format(search.matchedAccountResults) : "")
      + (search.plannedQueries > search.queries ? " · المخطط " + number.format(search.plannedQueries) : "")
      + (search.completedAt ? " · " + timeFormat.format(new Date(search.completedAt)) : "")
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
    if (source.checkedAt) {
      const time = element("time", "آخر فحص · " + timeFormat.format(new Date(source.checkedAt)));
      time.dateTime = source.checkedAt;
      item.append(time);
    }
    if (source.lastContentVerifiedAt && source.lastContentVerifiedAt !== source.checkedAt) {
      const time = element("time", "آخر قراءة موثقة · " + timeFormat.format(new Date(source.lastContentVerifiedAt)));
      time.dateTime = source.lastContentVerifiedAt;
      item.append(time);
    }
    if (source.alternatives?.length) {
      const alternatives = element("details");
      alternatives.append(element("summary", "المسارات البديلة المستخدمة"));
      for (const url of source.alternatives) alternatives.append(link(url, url));
      item.append(alternatives);
    }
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

const legacy = { "#events":"events", "#changes":"changes", "#sources":"sources" };
if (page === "overview" && legacy[location.hash]) location.replace(root + legacy[location.hash] + "/");

(async function init() {
  try {
    const response = await fetch(root + "data/events.json", { cache: "no-cache" });
    if (!response.ok) throw new Error("تعذّر تحميل البيانات");
    const data = await response.json();
    today = new Intl.DateTimeFormat("en-CA", { dateStyle: "short", timeZone: "Asia/Riyadh" }).format(new Date());
    events = data.events.filter(event => (event.end || event.start) >= today);
    const active = events.filter(event => !["ملغاة", "مؤجلة"].includes(event.eventStatus));
    if (page === "overview") {
      const upcoming = active.filter(event => event.start >= today);
      showOverview(upcoming, data, today);
      showRegions(data.regions, upcoming);
    }
    if (page === "changes") showChanges(data.changes);
    if (page === "sources") showSources(data);
    if (page === "events") {
      byId("region").append(...data.regions.map(region => new Option(region, region)));
      ["city", "category", "priority", "registration"].forEach(fill);
      const parameters = new URLSearchParams(location.search);
      const view = parameters.get("view");
      eventView = Object.hasOwn(indicatorLabels, view) ? view : "";
      const activeView = byId("active-view");
      activeView.hidden = !eventView;
      if (eventView) byId("active-view-label").textContent = "الفلتر المطبق · " + indicatorLabels[eventView];
      byId("clear-view").addEventListener("click", () => {
        eventView = "";
        activeView.hidden = true;
        parameters.delete("view");
        history.replaceState(null, "", location.pathname + (parameters.size ? "?" + parameters : ""));
        render();
        byId("result-count").focus();
      });
      for (const id of ["query", "region", "category"]) {
        const input = byId(id);
        const value = parameters.get(id);
        if (value && (!input.options || [...input.options].some(option => option.value === value))) input.value = value;
      }
      filters.addEventListener("submit", event => event.preventDefault());
      filters.addEventListener("input", render);
      filters.addEventListener("change", render);
      filters.addEventListener("reset", () => {
        eventView = "";
        activeView.hidden = true;
        parameters.delete("view");
        history.replaceState(null, "", location.pathname);
        requestAnimationFrame(render);
      });
      loaded = true;
      render();
    }
  } catch (error) {
    const message = byId("load-error");
    message.hidden = false;
    message.textContent = "تعذّر تحميل البيانات. أعد تحميل الصفحة للمحاولة مجدداً.";
    if (byId("empty")) byId("empty").hidden = true;
    if (byId("updated")) byId("updated").textContent = "وقت التحديث غير متاح";
    console.error(error);
  }
})();
