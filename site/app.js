const byId = id => document.getElementById(id);
const dateFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeZone: "Asia/Riyadh", calendar: "gregory" });
const timeFormat = new Intl.DateTimeFormat("ar-SA", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Riyadh", calendar: "gregory" });
const number = new Intl.NumberFormat("ar-SA");
const collator = new Intl.Collator("ar", { numeric: true });
const page = document.body.dataset.page;
const requestedView = new URLSearchParams(location.search).get("view");
const archiveView = page === "events" && requestedView === "archive";
const combinedView = page === "events" && requestedView === "all";
const root = document.body.dataset.root;
const filters = byId("filters");
const missing = "غير محدد";
const uncertainRegistration = "حالة التسجيل غير مؤكدة";
const priorities = ["عالية جداً", "عالية", "متوسطة", "منخفضة"];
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
  if (event.provisional || event.start < day || ["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus)) return false;
  if (view === "open") return event.registrationStatus === "مفتوح" && !event.registrationStale;
  if (view === "high") return priorities.slice(0, 2).includes(event.priority);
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
  const names = {venue:"المقر", region:"المنطقة", city:"المدينة", end:"تاريخ النهاية"};
  if (status === "unannounced") return (field === "region" || field === "city" ? "لم تُعلن " : "لم يُعلن ") + names[field];
  return names[field] + (field === "region" || field === "city" ? " غير مؤكدة" : " غير مؤكد");
}

function registrationLabel(event) {
  if (event.registrationStale || ["unverified", "unreachable"].includes(event.fieldStatus?.registrationStatus)) return uncertainRegistration;
  if (event.registrationStatus === "لم يبدأ") return "التسجيل قريباً";
  if (event.fieldStatus?.registrationStatus === "unannounced") return "لم يُعلن موعد التسجيل";
  return !event.registrationStatus || event.registrationStatus === "لم يُعلن عنه" ? uncertainRegistration : event.registrationStatus;
}

function eventLifecycle(event) {
  if (event.provisional && !["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus)) return "بانتظار تأكيد الموعد";
  if (["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus)) return event.eventStatus;
  if ((event.end || event.start) < today) return "منتهية";
  if (event.start <= today) return "جارية بحسب الموعد";
  return "قادمة";
}

function eventCell(label, value, className = "") {
  const cell = element("td", value, className);
  cell.setAttribute("role", "cell");
  cell.dataset.label = label;
  return cell;
}

const riyadhDate = new Intl.DateTimeFormat("en-CA", { dateStyle: "short", timeZone: "Asia/Riyadh" });

function remainingDays(event) {
  if (event.provisional) return "";
  if (["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus)) return "";
  const days = (Date.parse(event.start) - Date.parse(today)) / 86400000;
  if (days > 0) return "متبقٍ " + number.format(days) + (days >= 3 && days <= 10 ? " أيام" : " يوم");
  if (days === 0) return "اليوم";
  return (event.end || event.start) >= today ? "جارية" : "";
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

  const dates = eventCell("التاريخ", "", "event-dates");
  const previous = event.previousSchedule;
  if (previous?.start) {
    const former = [dateLabel(previous.start)];
    if (previous.end && previous.end !== previous.start) former.push(dateLabel(previous.end));
    const oldDate = element("del", former.join(" – "), "previous-date");
    oldDate.setAttribute("aria-label", "التاريخ السابق: " + former.join(" – "));
    dates.append(oldDate, element("small", "تم تحديث الموعد", "date-update"));
  }
  const currentDate = element("span", dateLabel(event.start), previous ? "current-date" : "");
  dates.append(currentDate);
  if (event.end !== event.start) dates.append(element("small",
    event.end ? "إلى " + dateLabel(event.end) : verificationLabel(event, "end"), previous && event.end ? "current-date" : ""));
  if (event.hijriDateLabel) dates.append(element("small", event.hijriDateLabel));
  if (event.provisional) dates.append(element("small", "موعد مبدئي"));
  const countdown = remainingDays(event);
  if (countdown) dates.append(element("small", countdown, "countdown"));
  const location = eventCell("المنطقة والمدينة", event.region || event.city || verificationLabel(event, "region"));
  if (event.region && event.city && event.region !== event.city) location.append(element("small", event.city));
  if (event.region && !event.city) location.append(element("small", "المدينة: " + verificationLabel(event, "city")));
  if (event.city && !event.region) location.append(element("small", verificationLabel(event, "region")));
  const venue = eventCell("المقر");
  venue.append(event.venue && event.venueUrl ? link(event.venue, event.venueUrl)
    : element("span", event.venue || verificationLabel(event, "venue")));
  const registration = eventCell("التسجيل");
  const reg = registrationLabel(event);
  registration.append(pill(reg, reg === "مفتوح" ? "good" : ""));
  const eventStatus = eventCell("حالة الفعالية");
  const lifecycle = archiveView ? "منتهية" : eventLifecycle(event);
  const lifecycleClass = lifecycle === "منتهية" ? "finished"
    : ["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"].includes(event.eventStatus) ? "warn" : "";
  eventStatus.append(pill(lifecycle, lifecycleClass));
  const links = eventCell("الروابط", "", "event-links");
  if (event.registrationUrl) links.append(link(event.registrationUrl === event.sourceUrl ? "التسجيل والجهات المشاركة ↗" : "التسجيل ↗", event.registrationUrl));
  if (!event.registrationUrl || event.sourceUrl !== event.registrationUrl) {
    links.append(event.sourceUrl ? link("المصدر الرسمي ↗", event.sourceUrl) : element("span", event.source));
  }
  const references = [...new Set(Object.values(event.fieldSources || {}))]
    .filter(url => url && url !== event.sourceUrl && url !== event.registrationUrl && url !== event.summarySource);
  if (references.length) {
    const more = element("details", "", "event-references");
    more.append(element("summary", "مراجع إضافية"), ...references.map((url, index) => link("مرجع " + number.format(index + 1) + " ↗", url)));
    links.append(more);
  }
  const priority = eventCell("الأولوية");
  priority.append(pill(event.priority || "غير محددة", priorities.slice(0, 2).includes(event.priority) ? "warn" : ""));
  tr.append(title, summary, dates, location, venue, registration, eventStatus, links, priority);
  return tr;
}

function render() {
  if (!loaded) return;
  const { query, from, to, region, city, category, priority, registration, sort, year } = Object.fromEntries(
    ["query", "from", "to", "region", "city", "category", "priority", "registration", "sort", "year"].map(id => [id, byId(id).value])
  );
  const term = normalize(query.trim());
  const order = {
    start: (a, b) => a.start.localeCompare(b.start),
    latest: (a, b) => b.start.localeCompare(a.start),
    region: (a, b) => collator.compare(a.region || "", b.region || ""),
    city: (a, b) => collator.compare(a.city || "", b.city || ""),
    category: (a, b) => collator.compare(a.category, b.category),
    priority: (a, b) => (a.priority ? priorities.indexOf(a.priority) : priorities.length) -
      (b.priority ? priorities.indexOf(b.priority) : priorities.length)
  };
  const shown = events.filter(event =>
    matchesIndicator(event, eventView, today) && normalize([event.name, event.summary, event.region, event.city, event.venue, event.category, event.source, event.value, event.registrationStatus, event.eventStatus].join(" ")).includes(term) &&
    (!from || (event.end || event.start) >= from) && (!to || event.start <= to) &&
    (!year || event.start.startsWith(year + "-")) && (!region || event.region === region) && (!city || event.city === city) && (!category || event.category === category) &&
    (!priority || event.priority === priority) && (!registration || registrationLabel(event) === registration)
  ).sort(order[sort]);
  byId("rows").replaceChildren(...shown.map(row));
  byId("result-count").textContent = number.format(shown.length) + " نتيجة";
  byId("empty").hidden = shown.length > 0;
  byId("empty").textContent = region
    ? "لا توجد نتائج مطابقة ضمن ما رصده الموقع لهذه المنطقة."
    : events.length ? "لا توجد نتائج مطابقة للفلاتر الحالية." : archiveView ? "لا توجد فعاليات مؤرشفة." : "لا توجد فعاليات قادمة أمكن التحقق منها حالياً.";
}

function fill(id) {

  if (id === "registration") {
    const states = ["مفتوح", "مغلق", "التسجيل قريباً", "لم يُعلن موعد التسجيل", "لا يتطلب التسجيل", uncertainRegistration];
    byId(id).append(...states.map(state => new Option(state, state)));
    return;
  }
  const values = [...new Set(events.map(event => id === "year" ? event.start.slice(0, 4) : event[id]).filter(Boolean))];
  values.sort(id === "priority" ? (a, b) => priorities.indexOf(a) - priorities.indexOf(b) : collator.compare);
  const select = byId(id);
  const selected = select.value;
  select.replaceChildren(select.options[0], ...values.map(value => new Option(value, value)));
  if (values.includes(selected)) select.value = selected;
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
  chart.replaceChildren();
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
  const palette = ["#08796e", "#285a93", "#ac5e21", "#7b416d", "#388356", "#4d4598", "#a43d3d", "#036d92", "#74621d"];
  let fraction = 0;
  const sectors = categories.map(([label, count], index) => {
    const start = fraction;
    fraction += count / records.length;
    return {label, count, start, end:fraction, color:palette[index % palette.length]};
  });
  const detail = element("div", null, "category-detail");
  detail.id = "category-detail";
  detail.setAttribute("role", "status");
  detail.hidden = true;
  const name = element("strong");
  const figures = element("span");
  detail.append(name, figures);
  let selected = -1;
  function show(index) {
    const sector = sectors[index];
    detail.hidden = !sector;
    if (sector) {
      name.textContent = sector.label;
      figures.textContent = number.format(sector.count) + " فعالية · " + percent.format(sector.count / records.length);
      const angle = (sector.start + sector.end) * Math.PI;
      const box = donut.getBoundingClientRect();
      const x = box.width / 2 + Math.sin(angle) * box.width * .47;
      const y = box.height / 2 - Math.cos(angle) * box.height * .47;
      const left = Math.min(window.innerWidth - detail.offsetWidth - 8,
        Math.max(8, box.left + x - detail.offsetWidth / 2));
      const above = box.top + y >= detail.offsetHeight + 14;
      detail.style.left = (left - box.left) + "px";
      detail.style.top = (above ? y - detail.offsetHeight - 7 : y + 7) + "px";
    }
    donut.style.background = "conic-gradient(" + sectors.map((part, position) =>
      (index < 0 || position === index ? part.color : part.color + "a8")
      + " " + part.start * 100 + "% " + part.end * 100 + "%"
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
    if (index >= 0) selected = index === selected && event.detail ? -1 : index;
    show(selected);
  });
  donut.addEventListener("blur", () => {
    selected = -1;
    show(selected);
  });
  donut.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      selected = -1;
      show(selected);
      return;
    }
    const step = {ArrowLeft:1, ArrowDown:1, ArrowRight:-1, ArrowUp:-1}[event.key];
    if (!step) return;
    event.preventDefault();
    selected = selected < 0 ? (step > 0 ? 0 : sectors.length - 1) : (selected + step + sectors.length) % sectors.length;
    show(selected);
  });
  sectors.forEach(({label, count, color}, index) => {
    const item = element("li");
    const swatch = element("i");
    swatch.style.backgroundColor = color;
    const category = eventLink(label, {view:"all", category:label});
    category.addEventListener("focus", () => show(index));
    category.addEventListener("mouseenter", () => show(index));
    category.addEventListener("mouseleave", () => show(selected));
    category.addEventListener("blur", () => show(selected));
    item.append(swatch, category, element("b", number.format(count)));
    legend.append(item);
  });
  const ring = element("div", null, "category-ring");
  ring.append(donut, detail);
  const controls = element("div", null, "category-controls");
  controls.append(legend);
  chart.append(ring, controls);
  show(selected);
}

function showOverview(records, archive, data, today) {
  for (const view of Object.keys(indicatorLabels)) {
    byId("count-" + view).textContent = number.format(records.filter(event => matchesIndicator(event, view, today)).length);
  }
  byId("updated").textContent = "آخر تحديث · " + timeFormat.format(new Date(data.updatedAt)) + " بتوقيت الرياض";
  byId("count-archive").textContent = number.format(archive.length);
  const combined = [...records, ...archive];
  showCategoryChart(combined);
  showRegions(data.regions, combined);
  byId("upcoming-list").replaceChildren();
  for (const event of [...records].sort((a,b) => a.start.localeCompare(b.start)).slice(0, 3)) {
    const item = element("article", null, "upcoming-item");
    const text = element("div");
    text.append(eventLink(event.name, {query:event.name}), element("small", [event.category, event.city || event.region].filter(Boolean).join(" · ")));
    item.append(element("time", dateLabel(event.start)), text, pill(registrationLabel(event), registrationLabel(event) === "مفتوح" ? "good" : ""));
    byId("upcoming-list").append(item);
  }
  if (!records.length) byId("upcoming-list").append(element("p", "لا توجد فعاليات قادمة مؤكدة.", "empty"));
}

function showRegions(regions, records) {
  const knownRegions = new Set(regions);
  const counts = new Map(groupCounts(records, "region", regions));
  const list = byId("region-list");
  list.replaceChildren();
  for (const region of regions) {
    const count = counts.get(region);
    const tile = eventLink("", {view:"all", region});
    tile.className = "region-tile";
    const icon = element("span", "location_on", "icon metric-icon");
    icon.setAttribute("aria-hidden", "true");
    const text = element("span");
    text.append(element("strong", region));
    tile.setAttribute("aria-label", region + " · " + number.format(count) + " فعالية قادمة ومنتهية");
    tile.append(icon, text, element("b", number.format(count)));
    list.append(tile);
  }
  const unspecified = records.filter(event => !knownRegions.has(event.region)).length;
  byId("unconfirmed-region-count").textContent = "فعاليات المنطقة غير المؤكدة · " + number.format(unspecified);
}

if (page === "overview" && location.hash === "#events") location.replace(root + "events/");

(async function init() {
  try {
    const response = await fetch(root + "data/events.json", { cache: "no-cache" });
    if (!response.ok) throw new Error("تعذّر تحميل البيانات");
    const data = await response.json();
    today = riyadhDate.format(new Date());
    const currentRecords = [...new Map(data.events.map(event => [event.id, event])).values()];
    const nonHeld = new Set(["ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"]);
    const collections = () => {
      const current = currentRecords.filter(event => (event.end || event.start) >= today);
      const upcoming = current.filter(event => !event.provisional && !nonHeld.has(event.eventStatus) && event.start >= today);
      const archived = new Map((data.archivedEvents || []).map(event => [event.id, event]));
      for (const event of currentRecords) {
        if ((event.end || event.start) < today && !event.provisional && !nonHeld.has(event.eventStatus)) archived.set(event.id, event);
        else archived.delete(event.id);
      }
      return {current, upcoming, archive:[...archived.values()]};
    };
    const refresh = () => {
      const {current, upcoming, archive} = collections();
      if (page === "overview") showOverview(upcoming, archive, data, today);
      else events = combinedView ? [...upcoming, ...archive] : archiveView ? archive : current;
    };
    refresh();
    window.setInterval(() => {
      const day = riyadhDate.format(new Date());
      if (day === today) return;
      today = day;
      refresh();
      if (page === "events") {
        if (archiveView) fill("year");
        ["city", "category", "priority"].forEach(fill);
        render();
      }
    }, 60000);
    if (page === "events") {
      byId("region").append(...data.regions.map(region => new Option(region, region)));
      ["city", "category", "priority", "registration"].forEach(fill);
      const parameters = new URLSearchParams(location.search);
      if (archiveView) {
        document.title = "أرشيف الفعاليات | Talents Sea – Events Hub";
        byId("events-heading").textContent = "أرشيف الفعاليات";
        byId("events-title").textContent = "الفعاليات المنتهية";
        byId("events-description").textContent = "النسخ السابقة من الفعاليات التي وثّقها الرصد.";
        byId("events-nav").removeAttribute("aria-current");
        byId("archive-nav").setAttribute("aria-current", "page");
        byId("archive-year").hidden = false;
        byId("sort").value = "latest";
        fill("year");
      }
      if (combinedView) {
        byId("events-title").textContent = "الفعاليات القادمة والمنتهية";
        byId("events-description").textContent = "تشمل نتائج الجدول الفعاليات القادمة والفعاليات المحفوظة في الأرشيف.";
      }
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
      for (const id of ["query", "region", "category", "year"]) {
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
        if (!archiveView && !combinedView) parameters.delete("view");
        history.replaceState(null, "", location.pathname + (archiveView || combinedView ? "?view=" + requestedView : ""));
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
