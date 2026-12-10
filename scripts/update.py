import csv
import hashlib
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "site/data/events.json"
NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(ZoneInfo("Asia/Riyadh")).date()
STAMP = NOW.isoformat(timespec="seconds")
TOPICS = {
    "تقنيات الموارد البشرية": r"hr[ -]?tech|تقنيات الموارد البشرية|تكنولوجيا الموارد البشرية",
    "التوظيف والمواهب": r"استقطاب|التوظيف|ملتقى وظيف|معرض الوظائف|career fair|recruitment|talent acquisition",
    "الموارد البشرية": r"الموارد البشرية|human resources|people analytics",
    "الذكاء الاصطناعي": r"الذكاء الاصطناعي|الذكاء الصناعي|artificial intelligence|deepfest|\bai (?:summit|forum|conference|hackathon)\b",
    "الشراكات": r"الشراكات|partnership forum|investment forum|منتدى الاستثمار|الفرص الاستثمارية",
}
STATUS = {"EventScheduled": "مجدولة", "EventCancelled": "ملغاة",
          "EventPostponed": "مؤجلة", "EventRescheduled": "أُعيدت جدولتها",
          "EventMovedOnline": "نُقلت إلى الإنترنت"}
CITIES = {"riyadh":"الرياض", "malham":"ملهم", "jeddah":"جدة", "dammam":"الدمام",
          "dhahran":"الظهران", "makkah":"مكة المكرمة", "medina":"المدينة المنورة",
          "al khobar":"الخبر", "alula":"العلا", "abha":"أبها", "tabuk":"تبوك"}
CHANGES = {"start":"تاريخ البداية", "end":"تاريخ النهاية", "city":"المدينة", "venue":"المقر",
           "eventStatus":"حالة الفعالية", "registrationStatus":"حالة التسجيل",
           "registrationUrl":"رابط التسجيل"}
MONTHS = "January February March April May June July August September October November December".split()


class Page(HTMLParser):
    def __init__(self, body, url):
        super().__init__()
        self.url, self.links, self.documents, self.meta = url, [], [], {}
        self.title = self.label = self.href = self.script = ""
        self.in_title = self.in_json = False
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.in_json = attrs.get("type") == "application/ld+json"
        elif tag == "title":
            self.in_title = True
        elif tag == "a":
            self.href = attrs.get("href") or ""
            self.label = ""
        elif tag == "meta":
            self.meta[attrs.get("property", attrs.get("name", ""))] = attrs.get("content", "")

    def handle_data(self, data):
        if self.in_json:
            self.script += data
        if self.in_title:
            self.title += data
        if self.href:
            self.label += data

    def handle_endtag(self, tag):
        if tag == "script" and self.in_json:
            try:
                self.documents.append(json.loads(self.script))
            except ValueError:
                pass
            self.script, self.in_json = "", False
        elif tag == "title":
            self.in_title = False
        elif tag == "a" and self.href:
            link = safe_url(urljoin(self.url, self.href))
            if link:
                self.links.append((link, " ".join(self.label.split())))
            self.href = ""


def safe_url(url):
    return url if isinstance(url, str) and urlsplit(url).scheme == "https" and urlsplit(url).hostname else None


def read_bytes(url):
    encoded = quote(url, safe=":/?&=%#@+;,[]")
    request = Request(encoded, headers={"User-Agent": "TalentsSeaEvents/1.0 (+https://github.com/arwang1/talents-sea-events)"})
    with urlopen(request, timeout=15) as response:
        return response.read(4_000_001), response.url


def read(url):
    body, final = read_bytes(url)
    return body.decode("utf-8-sig", "replace"), final


def load_page(url):
    body, final = read(url)
    if "/error/404" in final.lower():
        raise ValueError("صفحة غير متاحة")
    return Page(body, final)


def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def category(text):
    return next((name for name, pattern in TOPICS.items() if re.search(pattern, text, re.I)), None)


def day(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def registration(page, offers, ticket=None):
    if ticket and any(link == ticket for link, _ in page.links):
        try:
            page = load_page(ticket)
        except (OSError, ValueError):
            return ticket, "غير مؤكدة"
    if ticket and page.url != ticket:
        ticket = None
    links = [(link, label) for link, label in page.links
             if re.search(r"^\s*(?:register now|register for|book your|buy tickets|get your (?:free|vip|priority) pass|سج[ّ]?ل الآن|احجز الآن)", label, re.I)]
    if links:
        return (ticket if page.url == ticket else links[0][0]), "مفتوح"
    availability = {str(offer.get("availability", "")).rsplit("/", 1)[-1] for offer in offers}
    offer_url = next((safe_url(offer.get("url")) for offer in offers if safe_url(offer.get("url"))), None)
    if "InStock" in availability and offer_url:
        return offer_url, "مفتوح"
    if availability & {"SoldOut", "OutOfStock"}:
        return offer_url, "مغلق"
    return offer_url or ticket, "غير معلنة"


def extract(page, source, known):
    records = []
    for item in (obj for doc in page.documents for obj in objects(doc)):
        types = item.get("@type", [])
        if isinstance(types, str):
            types = [types]
        if not any(str(kind).endswith("Event") for kind in types):
            continue
        title = item.get("name")
        if not isinstance(title, str):
            continue
        topic = source.get("category") or category(title + " " + str(item.get("description", "")))
        if not topic:
            continue
        location = item.get("location", {})
        if isinstance(location, list):
            location = next((place for place in location if isinstance(place, dict) and place.get("address")), {})
        if not isinstance(location, dict):
            location = {}
        address = location.get("address", {})
        if not isinstance(address, dict):
            address = {}
        country = address.get("addressCountry", "")
        if isinstance(country, dict):
            country = country.get("name", "")
        city = str(address.get("addressLocality") or "")
        if not source.get("key") and str(country).lower() not in {"sa", "sau", "saudi arabia", "السعودية"} and city.lower() not in CITIES and city not in CITIES.values():
            continue
        start, end = day(item.get("startDate")), day(item.get("endDate"))
        if source.get("format") == "visible-title":
            visible = re.search(r"(\d{1,2})\s*[-–—]\s*(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(20\d{2})", page.title, re.I)
            if visible:
                first, last, month, year = visible.groups()
                month = MONTHS.index(month.title()) + 1
                start, end = (date(int(year), month, int(value)).isoformat() for value in (first, last))
                title = page.title.split("|")[0].strip()
        status = STATUS.get(str(item.get("eventStatus", "")).rsplit("/", 1)[-1], "غير معلنة")
        fingerprint = source["key"] if source.get("key") else page.url + "|" + str(item.get("@id") or title)
        identifier = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
        if not start or (end or start) < TODAY.isoformat():
            if identifier not in known or status not in {"ملغاة", "مؤجلة"}:
                continue
            start = start or known[identifier]["start"]
        offers = item.get("offers", [])
        if isinstance(offers, dict):
            offers = [offers]
        ticket = source.get("ticket")
        if source.get("format") == "visible-title":
            ticket = next((link for link, label in page.links if re.search(r"explore tickets", label, re.I)), None)
        reg_url, reg_status = registration(page, [x for x in offers if isinstance(x, dict)], ticket)
        if status in {"ملغاة", "مؤجلة"}:
            reg_status = "مغلق" if status == "ملغاة" else "معلّق"
        records.append({"id":identifier, "name":title, "start":start, "end":end,
                        "city":CITIES.get(city.lower(), city) or None, "venue":location.get("name"),
                        "sourceUrl":page.url, "source":source["name"], "category":topic,
                        "priority":source.get("priority", "عالية" if topic in list(TOPICS)[:3] else "متوسطة"),
                        "participation":source.get("participation", "حضور ولقاءات مهنية"),
                        "eventStatus":status, "registrationStatus":reg_status, "registrationUrl":reg_url})
    return records


def scan_hrdf(page, source, known):
    export = next((link for link, _ in page.links if "/MediaCenter/ExportEvents" in link), None)
    if not export:
        raise ValueError("تعذر العثور على ملف فعاليات هدف")
    content, _ = read_bytes(export)
    with ZipFile(io.BytesIO(content)) as workbook:
        files = ["xl/sharedStrings.xml", "xl/worksheets/sheet1.xml"]
        if sum(workbook.getinfo(name).file_size for name in files) > 20_000_000:
            raise ValueError("ملف فعاليات هدف أكبر من الحد المسموح")
        strings = ["".join(node.itertext()) for node in ElementTree.fromstring(workbook.read(files[0]))]
        rows = ElementTree.fromstring(workbook.read(files[1])).findall(".//{*}row")
    records, failures = [], 0
    epoch = date(1899, 12, 30)
    for row in rows[1:]:
        cells = {}
        for cell in row:
            value = cell.findtext("{*}v")
            if value is not None:
                column = cell.get("r", "").rstrip("0123456789")
                cells[column] = strings[int(value)] if cell.get("t") == "s" else value
        title, path = cells.get("A", "").strip(), cells.get("I", "")
        topic = category(title + " " + cells.get("H", ""))
        if not title or not path.startswith("/media-center/events/") or not topic or cells.get("M") != "فعالية":
            continue
        try:
            start = epoch + timedelta(days=int(float(cells["B"])))
            end = epoch + timedelta(days=int(float(cells["C"]))) if cells.get("C") else None
        except (KeyError, ValueError, OverflowError):
            continue
        url = urljoin(page.url, path)
        identifier = hashlib.sha256(url.encode()).hexdigest()[:16]
        if (end or start) < TODAY and identifier not in known:
            continue
        try:
            event_page = load_page(url)
        except (OSError, ValueError):
            failures += 1
            continue
        status = "غير معلنة"
        for pattern, label in ((r"إلغاء الفعالية|الفعالية ملغاة", "ملغاة"), (r"تأجيل الفعالية|الفعالية مؤجلة", "مؤجلة")):
            if re.search(pattern, title + " " + cells.get("H", "")):
                status = label
                break
        reg_url, reg_status = registration(event_page, [])
        if status in {"ملغاة", "مؤجلة"}:
            reg_status = "مغلق" if status == "ملغاة" else "معلّق"
        venue = cells.get("G", "").strip()
        cities = set(CITIES.values())
        if (end or start) >= TODAY or status in {"ملغاة", "مؤجلة"}:
            records.append({"id": identifier, "name": title, "start": start.isoformat(),
                            "end": end.isoformat() if end else None, "city":venue if venue in cities else None,
                            "venue":venue or None, "sourceUrl":event_page.url, "source":source["name"],
                            "category":topic, "priority":"عالية" if topic in list(TOPICS)[:3] else "متوسطة",
                            "participation":"حضور ولقاءات مهنية", "eventStatus":status,
                            "registrationStatus":reg_status, "registrationUrl":reg_url})
    return records, failures



def scan(source, known, trusted_hosts):
    url = source["url"]
    mode = source.get("format")
    candidates, pages, failures = [], [], 0
    try:
        if mode == "utd":
            body, _ = read(url)
            asset = re.search(r'src="(/assets/[^"]+\.js)"', body)
            script, _ = read(urljoin(url, asset.group(1))) if asset else ("", "")
            feed = re.search(r"https://docs\.google\.com/spreadsheets/d/[\w-]+/gviz/tq\?tqx=out:csv&sheet=Events", script)
            if not feed:
                raise ValueError("تعذر العثور على دليل المعارض")
            rows = csv.DictReader(io.StringIO(read(feed.group())[0]))
            if not rows.fieldnames or "website_link" not in rows.fieldnames:
                raise ValueError("تغير تنسيق دليل المعارض")
            for row in rows:
                start = day(row.get("start_date"))
                if start and (day(row.get("end_date")) or start) >= TODAY.isoformat():
                    if category((row.get("title_ar") or "") + " " + (row.get("title_en") or "")):
                        candidates.append(row.get("website_link"))
        else:
            page = load_page(url)
            if mode == "hrdf":
                records, failures = scan_hrdf(page, source, known)
                return records, {"name":source["name"], "url":url, "status":"partial" if failures else "checked",
                                 "checkedAt":STAMP, "found":len(records)}
            if mode == "directory":
                relevant = [link for link, label in page.links if "/events/" in link and category(unquote(link).replace("-", " ") + " " + label)]
                for link in list(dict.fromkeys(relevant))[:10]:
                    try:
                        listing = load_page(link)
                        candidates.extend(dest for dest, label in listing.links
                                          if label and re.search(r"رسمي|المنظم|organizer|official website|موقع الفعالية", label, re.I))
                    except (OSError, ValueError):
                        failures += 1
            else:
                pages.append(page)
                if mode == "official":
                    host = urlsplit(page.url).hostname
                    candidates.extend(link for link, label in page.links
                                      if urlsplit(link).hostname == host and category(unquote(link).replace("-", " ") + " " + label))
                candidates.extend(event["sourceUrl"] for event in known.values()
                                  if event["source"] == source["name"] and event["sourceUrl"] != page.url)
    except (OSError, ValueError, BadZipFile, ElementTree.ParseError, KeyError, IndexError) as exc:
        print(f'{source["name"]}: {exc}')
        return [], {"name":source["name"], "url":url, "status":"unavailable", "checkedAt":STAMP, "found":0}
    approved = [link for link in dict.fromkeys(candidates) if safe_url(link)
                and (mode not in {"directory", "utd"} or urlsplit(link).hostname in trusted_hosts)]
    for link in approved[:12]:
        try:
            pages.append(load_page(link))
        except (OSError, ValueError):
            failures += 1
    records = [record for page in pages for record in extract(page, source, known)]
    report = {"name":source["name"], "url":url, "status":"partial" if failures else "checked",
              "checkedAt":STAMP, "found":len(records)}
    return records, report


def main():
    sources = json.loads((ROOT / "scripts/sources.json").read_text())
    old = json.loads(DATA.read_text()) if DATA.exists() else {}
    known = {event["id"]:event for event in old.get("events", [])}
    hosts = {urlsplit(source["url"]).hostname for source in sources if source.get("format") not in {"utd", "directory"}}
    with ThreadPoolExecutor(max_workers=10) as workers:
        results = list(workers.map(lambda src: scan(src, known, hosts), sources))
    reports = [report for _, report in results]
    if all(report["status"] == "unavailable" for report in reports):
        raise SystemExit("تعذّر الوصول إلى جميع المصادر")
    latest, history = {}, old.get("changes", [])
    for records, _ in results:
        for event in records:
            if any(saved["sourceUrl"].rstrip("/") == event["sourceUrl"].rstrip("/")
                   and saved["start"] == event["start"] and saved["name"] == event["name"] for saved in latest.values()):
                continue
            latest[event["id"]] = event
    for identifier, event in latest.items():
        previous = known.get(identifier)
        updates = [{"field":label, "before":previous.get(field), "after":event.get(field)}
                   for field, label in CHANGES.items() if previous and previous.get(field) != event.get(field)]
        if not previous or updates:
            history.insert(0, {"id":identifier, "name":event["name"], "at":STAMP, "type":"updated" if previous else "new", "fields":updates})
        event["verifiedAt"] = STAMP
    for identifier, event in known.items():
        if identifier not in latest and (event.get("end") or event["start"]) >= TODAY.isoformat():
            latest[identifier] = event
    for event in latest.values():
        event["stale"] = event["verifiedAt"] != STAMP
    result = {"updatedAt":STAMP, "events":sorted(latest.values(), key=lambda x: (x["start"], x["name"])),
              "changes":history[:60], "sources":reports}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    temporary = DATA.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(DATA)
    print(f'{len(latest)} events, {sum(r["status"] == "checked" for r in reports)}/{len(reports)} sources checked')


if __name__ == "__main__":
    main()
