import csv
import hashlib
import io
import json
import re
import subprocess
import time
import unicodedata
from urllib.error import HTTPError, URLError
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from discovery import discover, host, page_key, relevant_page, render, search_web, official_accounts
from editorial import enrich

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "site/data/events.json"
NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(ZoneInfo("Asia/Riyadh")).date()
STAMP = NOW.isoformat(timespec="seconds")
TOPICS = {
    "تقنيات الموارد البشرية": r"hr[ -]?tech|human resources technolog|تقنيات الموارد البشرية|تكنولوجيا الموارد البشرية",
    "استقطاب المواهب": r"استقطاب المواهب|ادارة المواهب|talent acquisition|talent management|talent summit",
    "التوظيف والمسار المهني": r"التوظيف|ملتقى وظيف|معرض الوظائف|معرض التوظيف|معرض المهن|يوم المهنة|لقاء مهن|career fair|job fair|careers? (?:day|expo|forum)|recruitment|employment forum",
    "الجامعات والخريجون": r"معرض الخريجين|ملتقى الخريجين|خريجي الجامع|graduate (?:job|career|fair|expo)|university career",
    "الموارد البشرية": r"الموارد البشرية|human resources|people analytics|future of work|مستقبل العمل",
    "الذكاء الاصطناعي": r"الذكاء الاصطناعي|الذكاء الصناعي|artificial intelligence|deepfest|\bai (?:leadership|summit|forum|conference|hackathon|expo)\b",
    "التحول الرقمي": r"التحول الرقمي|digital transformation|digital government forum|الحكومة الرقمية|cio summit",
    "ريادة الأعمال": r"ريادة الاعمال|ريادة الأعمال|entrepreneur|start[ -]?up (?:expo|forum|summit|conference)|ملتقى المنشآت|منتدى بيبان",
    "الشراكات": r"الشراكات|partnership forum|investment forum|future investment initiative|منتدى الاستثمار|مبادرة مستقبل الاستثمار|الفرص الاستثمارية",
}
STATUS = {"EventScheduled": "مجدولة", "EventCancelled": "ملغاة",
          "EventPostponed": "مؤجلة", "EventRescheduled": "أُعيدت جدولتها",
          "EventMovedOnline": "نُقلت إلى الإنترنت"}
REGIONS = json.loads((ROOT / "scripts/regions.json").read_text())
REGION_NAMES = {"الرياض":"riyadh region", "مكة المكرمة":"makkah region", "المدينة المنورة":"madinah region",
                "القصيم":"qassim", "الشرقية":"eastern province", "عسير":"asir", "تبوك":"tabuk region",
                "حائل":"hail region", "الحدود الشمالية":"northern borders", "جازان":"jazan region",
                "نجران":"najran region", "الباحة":"al baha region", "الجوف":"al jouf"}


def normalized(value):
    plain = unicodedata.normalize("NFKD", str(value or "")).lower()
    plain = "".join(char for char in plain if not unicodedata.combining(char) and char != "ـ")
    return " ".join(re.sub(r"[^\w ]", " ", plain).split())


CITIES = {normalized(alias):(region, city) for region, cities in REGIONS.items()
          for city, aliases in cities.items() for alias in [city, *aliases]}
AREAS = {normalized(alias):region for region, english in REGION_NAMES.items() for alias in [region, english]}


def geography(city, area="", venue=""):
    explicit = CITIES.get(normalized(city))
    region = AREAS.get(normalized(area))
    place = normalized(venue)
    for alias in ("ملهم", "malham", "mulham"):
        if re.search(r"(?<!\w)" + alias + r"(?!\w)", place):
            return "الرياض", "ملهم"
    if explicit:
        return explicit
    return region, str(city).strip() or None


CHANGES = {"start":"تاريخ البداية", "end":"تاريخ النهاية", "region":"المنطقة", "city":"المدينة", "venue":"المقر",
           "eventStatus":"حالة الفعالية", "registrationStatus":"حالة التسجيل",
           "registrationUrl":"رابط التسجيل"}
MONTHS = "January February March April May June July August September October November December".split()


class Page(HTMLParser):
    def __init__(self, body, url):
        super().__init__()
        self.body = body
        self.url, self.links, self.documents, self.meta = url, [], [], {}
        self.feeds, self.micro = [], {}
        self.heading, self.in_heading = "", False
        self.title = self.label = self.href = self.script = ""
        self.in_title = self.in_json = False
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        item = attrs.get("itemprop")
        value = attrs.get("content") or attrs.get("datetime")
        if item and value:
            self.micro[item] = value
        if tag == "link" and attrs.get("type") in {"application/rss+xml", "application/atom+xml"}:
            href = attrs.get("href")
            if href:
                self.feeds.append(urljoin(self.url, href))
        if tag == "h1":
            self.in_heading = True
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
        if self.in_heading:
            self.heading += data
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
        elif tag == "h1":
            self.in_heading = False
        elif tag == "a" and self.href:
            link = safe_url(urljoin(self.url, self.href))
            if link:
                self.links.append((link, " ".join(self.label.split())))
            self.href = ""


def safe_url(url):
    return url if isinstance(url, str) and urlsplit(url).scheme == "https" and urlsplit(url).hostname else None


def request_bytes(url, headers=None, attempts=2):
    encoded = quote(url, safe=":/?&=%#@+;,[]")
    request = Request(encoded, headers=headers or {"User-Agent": "TalentsSeaEvents/2.0 (+https://github.com/arwang1/talents-sea-events)"})
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=8) as response:
                return response.read(4_000_001), response.url
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt + 1 == attempts:
                raise
            retry = error.headers.get("Retry-After", "")
            if retry and (not retry.isdigit() or int(retry) > 5):
                raise
            time.sleep(int(retry) if retry else 1)
        except (URLError, TimeoutError):
            if attempt + 1 == attempts:
                raise
            time.sleep(1)


def read_bytes(url):
    return request_bytes(url)


def api_read(url, token):
    body, _ = request_bytes(url, {"Accept":"application/json", "X-Subscription-Token":token}, attempts=1)
    return json.loads(body)


def failure_reason(error):
    if isinstance(error, HTTPError):
        messages = {401:"يتطلب تسجيل الدخول", 403:"رفض الخادم الوصول", 404:"الصفحة غير موجودة",
                    429:"حد الطلبات", 503:"الخادم غير متاح مؤقتاً"}
        return f"HTTP {error.code} · " + messages.get(error.code, "استجابة غير ناجحة من الخادم")
    reason = getattr(error, "reason", error)
    if isinstance(reason, TimeoutError):
        return "انتهت مهلة الاتصال"
    message = str(reason).lower()
    if "certificate" in message or "ssl" in message:
        return "تعذر التحقق من اتصال TLS"
    if "name or service" in message or "getaddrinfo" in message or "resolve" in message:
        return "تعذر العثور على عنوان النطاق"
    if isinstance(error, subprocess.TimeoutExpired):
        return "انتهت مهلة عرض الصفحة الديناميكية"
    if isinstance(error, subprocess.SubprocessError):
        return "تعذر عرض الصفحة عبر Chromium"
    if isinstance(error, (ValueError, BadZipFile, ElementTree.ParseError, KeyError, IndexError)):
        return "تغير تنسيق بيانات المصدر أو تعذر قراءتها"
    return "تعذر الاتصال بالمصدر"

def read(url):
    body, final = read_bytes(url)
    return body.decode("utf-8-sig", "replace"), final


def load_page(url):
    body, final = read(url)
    if re.search(r"/(?:error/)?404(?:[/?;]|$)", final, re.I) or re.search(r"<title[^>]*>\s*(?:just a moment|access denied|attention required)", body, re.I):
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
    return next((name for name, pattern in TOPICS.items() if re.search(pattern, text + " " + normalized(text), re.I)), None)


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
    items = [obj for doc in page.documents for obj in objects(doc)]
    if page.micro.get("startDate") and (page.heading or page.micro.get("name")):
        items.append({"@type":"Event", "name":page.heading.strip() or page.micro.get("name"),
                      "description":page.meta.get("description", ""), "startDate":page.micro["startDate"],
                      "endDate":page.micro.get("endDate"), "eventStatus":page.micro.get("eventStatus"),
                      "location":{"name":page.micro.get("location"), "address":page.micro}})
    if source.get("format") == "fii-announcement":
        vertex = " ".join((page.heading, page.title))
        visible = re.search(r"October\s+(\d{1,2})\s*[-–—]\s*(\d{1,2})[,]?\s+(20\d{2})", vertex, re.I)
        if visible and "fii10" in vertex.lower() and re.search(r"riyadh", page.meta.get("description", ""), re.I):
            first, last, year = visible.groups()
            items.append({"@type":"Event", "name":"FII10 Week", "startDate":f"{year}-10-{int(first):02}",
                          "endDate":f"{year}-10-{int(last):02}", "eventStatus":"EventRescheduled",
                          "location":{"address":{"addressLocality":"Riyadh","addressCountry":"SA"}}})
    for item in items:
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
        if isinstance(address, str):
            address = {"addressLocality":address} if normalized(address) in CITIES else {}
        if not isinstance(address, dict):
            address = {}
        country = address.get("addressCountry", "")
        if isinstance(country, dict):
            country = country.get("name", "")
        city_value = address.get("addressLocality") or ""
        venue = location.get("name")
        if not isinstance(venue, str):
            venue = None
        if str(country).strip() and normalized(country) not in {"sa", "sau", "saudi arabia", "السعودية", "المملكة العربية السعودية"}:
            continue
        region, city = geography(city_value, address.get("addressRegion"), str(venue or "") + " " + page.meta.get("description", ""))
        if not source.get("key") and not country and not region:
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
        fingerprint = source["key"] if source.get("key") else page_key(page.url) + "|" + str(item.get("@id") or normalized(re.sub(r"20\d{2}", "", title)))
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
        records.append(enrich({"id":identifier, "name":title, "start":start, "end":end,
                        "region":region, "city":city, "venue":venue,
                        "sourceUrl":page.url, "source":source["name"], "category":topic,
                        "priority":source.get("priority", "عالية" if topic in list(TOPICS)[:5] else "متوسطة"),
                        "participation":source.get("participation", "حضور ولقاءات مهنية"),
                        "eventStatus":status, "registrationStatus":reg_status, "registrationUrl":reg_url},
                              source.get("key"), item.get("description") if not source.get("format") == "fii-announcement" else None))
    return records


IDC_FIELDS = re.compile(r'([a-z]+):"((?:\\.|[^"\\])*)"', re.I)
IDC_ESCAPE = re.compile(r'\\x([a-f0-9]{2})|\\(["\\])', re.I)


def scan_idc(page, source):
    rows = re.findall(r'\{name:"[^\n{}]+\}', page.body)
    if not rows:
        raise ValueError("تعذر العثور على تقويم فعاليات IDC")
    records = []
    for row in rows:
        fields = {field:IDC_ESCAPE.sub(lambda match: chr(int(match[1], 16)) if match[1] else match[2], value)
                  for field, value in IDC_FIELDS.findall(row)}
        title = fields.get("name", "")
        start = day(fields.get("date"))
        # Use the organizer's country label and published city, not its broad sales region.
        if not start or start < TODAY.isoformat() or "saudi arabia" not in title.lower():
            continue
        topic = category(title + " " + fields.get("topic", ""))
        region, city = geography(fields.get("city"))
        if not topic or not city:
            continue
        identifier = hashlib.sha256(("idc-calendar|" + normalized(title)).encode()).hexdigest()[:16]
        tags = fields.get("topic", "")
        audience = fields.get("aud", "")
        summary = "ضمن تقويم IDC الرسمي"
        if tags:
            summary += "، المحاور المنشورة " + tags
        if audience:
            summary += "؛ الجمهور المستهدف بحسب التقويم " + audience
        event = {"id":identifier, "name":title, "start":start, "end":None, "region":region,
                 "city":city, "venue":None, "sourceUrl":page.url, "source":source["name"],
                 "category":topic, "priority":"متوسطة", "participation":"حضور ولقاءات مهنية",
                 "eventStatus":"غير معلنة", "registrationStatus":"غير معلنة", "registrationUrl":None}
        records.append(enrich(event, description=summary))
    return records


def has_event_schema(page):
    for doc in page.documents:
        for item in objects(doc):
            types = item.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if isinstance(types, list) and any(str(kind).endswith("Event") for kind in types):
                if item.get("name") and (item.get("startDate") or item.get("eventStatus")):
                    return True
    return False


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
        region, city = geography(venue)
        if not region:
            for component in re.split(r"[-–،,]", venue):
                region, city = geography(component.strip())
                if region:
                    break
        if not region:
            city = None
        if (end or start) >= TODAY or status in {"ملغاة", "مؤجلة"}:
            records.append(enrich({"id": identifier, "name": title, "start": start.isoformat(),
                            "end": end.isoformat() if end else None, "region":region, "city":city,
                            "venue":venue or None, "sourceUrl":event_page.url, "source":source["name"],
                            "category":topic, "priority":"عالية" if topic in list(TOPICS)[:5] else "متوسطة",
                            "participation":"حضور ولقاءات مهنية", "eventStatus":status,
                            "registrationStatus":reg_status, "registrationUrl":reg_url}, description=cells.get("H")))
    return records, failures



def is_official_domain(url):
    domain = host(url)
    return domain.endswith((".gov.sa", ".edu.sa"))


def scan(source, known, trusted_hosts):
    url, mode = source["url"], source.get("format")
    candidates, pages, problems, discovered, peers = [], [], [], 0, set()
    connected, processed, content_pages = False, False, 0

    def note(link, error):
        problems.append({"url":link, "reason":failure_reason(error)})

    def finish(records):
        return records, {
            "name":source["name"], "url":url, "scopeRegion":source.get("scopeRegion"),
            "status":("partial" if problems else "checked") if processed else ("partial" if connected else "unavailable"),
            "connected":connected, "extracted":bool(records),
            "checkedAt":STAMP, "found":len(records), "pages":len(pages),
            "candidates":discovered, "errors":problems[:8], "inspectedEventContent":processed,
            "eventPages":content_pages, "officialAccounts":official_accounts(pages),
        }, peers

    try:
        if mode == "utd":
            body, _ = read(url)
            connected = True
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
            processed = True
        else:
            page = None
            for endpoint in [url, *source.get("alternatives", [])]:
                try:
                    page = load_page(endpoint)
                    connected = True
                    break
                except (OSError, ValueError) as error:
                    note(endpoint, error)
            if page is None:
                return finish([])
            if source.get("dynamic") and not relevant_page(page, has_event_schema(page)):
                try:
                    page = render(page, Page)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    note(page.url, error)
            if mode == "idc-calendar":
                pages.append(page)
                records = scan_idc(page, source)
                processed, content_pages = True, 1
                return finish(records)
            if mode == "hrdf":
                records, failures = scan_hrdf(page, source, known)
                pages.append(page)
                processed, content_pages = True, 1
                if failures:
                    problems.append({"url":page.url, "reason":f"تعذر التحقق من {failures} صفحات تفاصيل"})
                return finish(records)
            elif mode == "directory":
                pages.append(page)
                relevant = [link for link, label in page.links if "/events/" in link and category(unquote(link).replace("-", " ") + " " + label)]
                for link in list(dict.fromkeys(relevant))[:8]:
                    try:
                        listing = load_page(link)
                        pages.append(listing)
                        candidates.extend(dest for dest, label in listing.links
                                          if label and re.search(r"رسمي|المنظم|organizer|official website|موقع الفعالية", label, re.I))
                    except (OSError, ValueError) as error:
                        note(link, error)
            elif mode == "official":
                pages, errors, discovered = discover(source, page, read_bytes, load_page, category)
                for link, error in errors:
                    note(link, error)
            else:
                pages.append(page)
            if mode not in {"utd", "directory"}:
                candidates.extend(event["sourceUrl"] for event in known.values()
                                  if event["source"] == source["name"] and page_key(event["sourceUrl"]) not in {page_key(item.url) for item in pages})
    except (OSError, ValueError, BadZipFile, ElementTree.ParseError, KeyError, IndexError) as error:
        note(url, error)

    approved = []
    for link in dict.fromkeys(candidates):
        if not safe_url(link):
            continue
        if mode not in {"directory", "utd"} or host(link) in trusted_hosts or is_official_domain(link):
            approved.append(link)
        if is_official_domain(link) and host(link) not in trusted_hosts:
            peers.add(link)
    for link in approved[:8]:
        try:
            pages.append(load_page(link))
        except (OSError, ValueError) as error:
            note(link, error)
    if mode == "official":
        for page in pages:
            for link, label in page.links:
                if is_official_domain(link) and host(link) not in trusted_hosts and category(unquote(link).replace("-", " ") + " " + label):
                    peers.add(link)
    records = []
    for page in pages:
        if mode == "directory" and host(page.url) == host(url):
            continue
        try:
            records.extend(extract(page, source, known))
        except (ValueError, TypeError, OverflowError, AttributeError) as error:
            note(page.url, error)
    content_pages = sum(relevant_page(page, has_event_schema(page)) for page in pages)
    processed = processed or bool(content_pages or records)
    if connected and not processed:
        problems.append({"url":url, "reason":"تم الاتصال ولم يُفحص محتوى فعاليات قابل للتحقق"})
    discovered += len(set(link for link in candidates if link))
    return finish(records)


def equivalent(left, right):
    if left["id"] == right["id"]:
        return True
    left_name = normalized(re.sub(r"20\d{2}", "", left["name"]))
    right_name = normalized(re.sub(r"20\d{2}", "", right["name"]))
    if left_name != right_name:
        return False
    if page_key(left["sourceUrl"]) == page_key(right["sourceUrl"]):
        return True
    return left["start"] == right["start"] and bool(left.get("city")) and left["city"] == right.get("city")


def main():
    sources = json.loads((ROOT / "scripts/sources.json").read_text())
    old = json.loads(DATA.read_text()) if DATA.exists() else {}
    known = {event["id"]:event for event in old.get("events", [])}
    for event in known.values():
        if not event.get("region"):
            event["region"], event["city"] = geography(event.get("city"), venue=event.get("venue") or "")
    hosts = {host(source["url"]) for source in sources if source.get("format") not in {"utd", "directory"}}
    regions = {source["scopeRegion"]:source["searchRegion"] for source in sources if source.get("searchRegion")}
    accounts = sorted({url for source in sources for url in source.get("searchAccounts", [])})
    with ThreadPoolExecutor(max_workers=12) as workers:
        search = workers.submit(search_web, regions, api_read, TODAY, accounts)
        results = list(workers.map(lambda source: scan(source, known, hosts), sources))
        indexed, search_report = search.result()
        peers = {link for _, _, links in results for link in links}
        retained = old.get("discoveredSources", [])
        verified = {host(source["url"]):source for source in retained if host(source["url"]) not in hosts}
        root_by_host = {host(source["url"]):source for source in sources}
        indexed_urls = {entry["url"] for entry in indexed.values()}
        external = {}
        for link in sorted(peers | indexed_urls):
            domain = host(link)
            if domain in hosts:
                if link in indexed_urls and not any(page_key(link) == page_key(source["url"]) for source in sources):
                    parent = root_by_host[domain]
                    if parent.get("format") in {None, "official", "visible-title", "fii-announcement"}:
                        external[page_key(link)] = {"name":parent["name"], "url":link}
            elif is_official_domain(link):
                parent = verified.get(domain, {"name":domain, "url":f"https://{urlsplit(link).netloc}/", "format":"official"})
                external[domain] = {**parent, "calendars":[link]}
        def rotation(source):
            return hashlib.sha256((TODAY.isoformat() + "|" + source["url"]).encode()).hexdigest()

        active = sorted(verified.values(), key=lambda source:source["url"])[:150]
        run_sources = sorted(external.values(), key=rotation)[:16]
        seen_hosts = {host(source["url"]) for source in run_sources}
        run_sources.extend(source for source in sorted(active, key=rotation) if host(source["url"]) not in seen_hosts)
        checked_sources = run_sources[:24]
        checked_results = list(workers.map(lambda source: scan(source, known, hosts | set(verified)), checked_sources))
        for source, (_, report, _) in zip(checked_sources, checked_results):
            domain = host(source["url"])
            if is_official_domain(source["url"]) and domain not in hosts and report["inspectedEventContent"]:
                verified[domain] = source
        active = sorted(verified.values(), key=lambda source:source["url"])[:150]
        results.extend(checked_results)
    reports = [report for _, report, _ in results]
    if not any(report["inspectedEventContent"] for report in reports):
        raise SystemExit("تعذرت معالجة جميع المصادر")
    latest, history = {}, old.get("changes", [])
    for records, _, _ in results:
        for event in records:
            if any(equivalent(event, saved) for saved in latest.values()):
                continue
            previous = known.get(event["id"]) or next((item for item in known.values() if equivalent(event, item)), None)
            if previous:
                event["id"] = previous["id"]
                if not event.get("summary") and previous.get("summary"):
                    event.update(summary=previous["summary"], summarySource=previous.get("summarySource"))
            latest[event["id"]] = event
    for identifier, event in latest.items():
        previous = known.get(identifier)
        updates = [{"field":label, "before":previous.get(field), "after":event.get(field)}
                   for field, label in CHANGES.items() if previous and previous.get(field) != event.get(field)]
        if not previous or updates:
            history.insert(0, {"id":identifier, "name":event["name"], "at":STAMP, "type":"updated" if previous else "new", "fields":updates})
        event["verifiedAt"] = STAMP
    for identifier, event in known.items():
        if identifier not in latest and ((event.get("end") or event["start"]) >= TODAY.isoformat()
                                      or event["eventStatus"] in {"ملغاة", "مؤجلة"} and event["verifiedAt"][:10] >= (TODAY - timedelta(days=30)).isoformat()):
            latest[identifier] = event
    profiles = {hashlib.sha256(source["key"].encode()).hexdigest()[:16]:source["key"] for source in sources if source.get("key")}
    for event in latest.values():
        enrich(event, profiles.get(event["id"]))
        event["stale"] = event["verifiedAt"] != STAMP
    result = {"updatedAt":STAMP, "events":sorted(latest.values(), key=lambda x: (x["start"], x["name"])),
              "changes":history[:120], "sources":reports, "discoveredSources":active,
              "regions":list(REGIONS), "search":search_report,
              "discoveredEvents":sum(change["at"] == STAMP and change["type"] == "new" for change in history)}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    temporary = DATA.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(DATA)
    print(f'{len(latest)} events, {sum(r["status"] != "unavailable" for r in reports)}/{len(reports)} sources processed')


if __name__ == "__main__":
    main()
