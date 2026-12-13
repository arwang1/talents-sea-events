import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Lock
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from discovery import EVENT_PATH, discover, host, page_key, rank_indexed, relevant_page, render, search_web, official_accounts
from editorial import enrich
from event_archive import archive_events, edition_id
from eligibility import COMPANY_ACCESS, exclusion, participation_mode
from documents import announcement, calendar_events, dates, ocr_image, pdf_text
from registration import UNKNOWN, normalized_status, read_status
from manual_events import load_manual
from quality import DETAIL_ROUTES, REVIEWS, finalize_quality

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("TALENTS_MONITOR_STATE", ROOT / ".monitor-state.json"))
CONFIGURED_SOURCES = json.loads((ROOT / "scripts/sources.json").read_text())
PROVISIONAL_SOURCES = {host(source["url"]):source for source in CONFIGURED_SOURCES if source.get("provisionalSchedule")}
ORGANIZER_EDITIONS = {
    page_key(url):source for source in CONFIGURED_SOURCES
    if source.get("format") == "organizer-edition"
    for url in [source["url"], *source.get("alternatives", [])]
}
NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(ZoneInfo("Asia/Riyadh")).date()
STAMP = NOW.isoformat(timespec="seconds")
TOPICS = {
    "تقنيات الموارد البشرية": r"hr[ -]?tech|human resources technolog|تقنيات الموارد البشرية|تكنولوجيا الموارد البشرية",
    "استقطاب المواهب": r"استقطاب المواهب|ادارة المواهب|talent acquisition|talent management|talent summit",
    "التوظيف والمسار المهني": r"لقاءات القصيم|اسبوع المهنة|اسبوع المهن|career week|التوظيف|لقاءات وظيف|اليوم المهني|ايام المهن|ملتقى وظيف|معرض الوظائف|معرض التوظيف|معرض المهن|يوم المهنة|لقاء مهن|career fair|career guidance|career readiness|job fair|careers? (?:day|expo|forum)|recruitment|employment forum|hiring event|graduate recruitment|ملتقى المهن|الايام المهنية|الأيام المهنية",
    "الجامعات والخريجون": r"معرض الخريجين|ملتقى الخريجين|خريجي الجامع|graduate (?:job|career|fair|expo)|university career",
    "الموارد البشرية": r"الموارد البشرية|human resources|people analytics|future of work|مستقبل العمل",
    "الذكاء الاصطناعي": r"الذكاء الاصطناعي|الذكاء الصناعي|artificial intelligence|ai skills|مهارات الذكاء|deepfest|\bai (?:leadership|summit|forum|conference|symposium|hackathon|expo)\b",
    "التحول الرقمي": r"التحول الرقمي|digital transformation|digital government forum|الحكومة الرقمية|cio summit|تقنيات المعلومات|information technolog|technology conference|ieee mecom",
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
    return region, str(city or "").strip() or None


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
        self.registration_text, self.visible_text = [], []
        self.suppressed = 0
        self.heading, self.in_heading = "", False
        self.title = self.label = self.href = self.script = ""
        self.in_title = self.in_json = False
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "noscript", "template"}:
            self.suppressed += 1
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
        if not self.suppressed and not self.in_title and data.strip():
            self.visible_text.append(data.strip())
            if re.search(r"registration|ticket sales|booking|التسجيل|التذاكر", data, re.I):
                self.registration_text.append(data.strip())
        if self.in_json:
            self.script += data
        if self.in_title:
            self.title += data
        if self.in_heading:
            self.heading += data
        if self.href:
            self.label += data

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"} and self.suppressed:
            self.suppressed -= 1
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
            if error.code not in {408, 429, 500, 502, 503, 504} or attempt + 1 == attempts:
                raise
            retry = error.headers.get("Retry-After", "")
            if retry and (not retry.isdigit() or int(retry) > 5):
                raise
            time.sleep(int(retry) if retry else 1)
        except IncompleteRead as error:
            if attempt + 1 == attempts:
                raise URLError(error) from error
            time.sleep(1)
        except (URLError, TimeoutError, ConnectionError):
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
    if isinstance(reason, IncompleteRead):
        return "انقطع تنزيل محتوى المصدر قبل اكتماله"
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
        return "تعذر تشغيل قارئ المستند أو عارض الصفحة"
    if isinstance(error, ValueError) and str(error) in {"ملف PDF المصوّر يحتاج إلى OCR", "تعذّر استخراج نص من ملف PDF المصوّر", "ملف PDF يتجاوز حد الفحص", "الصورة تتجاوز حد الفحص", "تعذّر استخراج نص الإعلان المصوّر"}:
        return str(error)
    if isinstance(error, (ValueError, BadZipFile, ElementTree.ParseError, KeyError, IndexError)):
        return "تغير تنسيق بيانات المصدر أو تعذر قراءتها"
    return "تعذر الاتصال بالمصدر"

def read(url):
    body, final = read_bytes(url)
    return body.decode("utf-8-sig", "replace"), final


def locate_description(place):
    region, city = geography(place)
    if region:
        return region, city
    for piece in re.split(r"[-–،,|]", place):
        region, city = geography(piece.strip())
        if region:
            return region, city
    phrase = normalized(place)
    for alias in sorted(CITIES, key=len, reverse=True):
        if len(alias) >= 4 and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", phrase):
            return CITIES[alias]
    return None, None


def load_page(url):
    raw, final = read_bytes(url)
    image = raw.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) or raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
    if raw.startswith(b"%PDF-") or image:
        content = ocr_image(raw) if image else pdf_text(raw)
        page = Page("", final)
        page.visible_text = [line.strip() for line in content.splitlines() if line.strip()]
        page.body = content
        event = announcement(page.visible_text, "", locate_description)
        if event:
            page.documents.append(event)
        return page
    body = raw.decode("utf-8-sig", "replace")
    if body.lstrip().startswith("BEGIN:VCALENDAR"):
        page = Page("", final)
        page.documents = calendar_events(body, locate_description)
        page.body = body
        return page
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
    route = ticket if ticket and (page.url == ticket or any(link == ticket for link, _ in page.links)) else None
    if route and page.url != route:
        try:
            ticket_page = load_page(route)
            result = read_status(ticket_page, offers, TODAY.isoformat(), day, safe_url, route)
            if result[1] != UNKNOWN:
                return result
        except (OSError, ValueError):
            pass
    return read_status(page, offers, TODAY.isoformat(), day, safe_url, route)

def qassim_event(page):
    if host(page.url) != "qu.edu.sa" or "/events/" not in urlsplit(page.url).path:
        return None
    title = " ".join(page.heading.split())
    if not category(title):
        return None
    values = {}
    labels = {"وقت البدء":"startDate", "وقت الانتهاء":"endDate", "Start Time":"startDate", "End Time":"endDate"}
    for index, label in enumerate(page.visible_text[1:], 1):
        if label in labels and re.fullmatch(r"20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}", page.visible_text[index - 1]):
            values[labels[label]] = page.visible_text[index - 1]
    if not values.get("startDate"):
        return None
    if "ieee mecom" not in title.lower() or "استضافة" not in title and "hosting" not in title.lower():
        return None
    return {"@type":"Event", "name":title, **values,
            "description":"أعلنت جامعة القصيم استضافة مؤتمر IEEE MECOM في تقويمها الرسمي، وتتولى وكالة الجامعة للدراسات العليا والبحث العلمي تنسيق الاستضافة وفق صفحة الحدث.",
            "location":{"address":{"addressCountry":"SA"}}}


def upm_career_week(page):
    if host(page.url) != "upm.edu.sa" or not re.fullmatch(r"/ar/careerfair20\d{2}/?", urlsplit(page.url).path):
        return None
    title = re.match(r"أسبوع المهنة\s+(20\d{2})", page.title.strip())
    if title is None:
        return None
    timing = {dates(line) for line in page.visible_text if len(line) < 80 and title[1] in line}
    timing.discard((None, None))
    venues = [line.rstrip(".") for line in page.visible_text
              if len(line) < 170 and "مقر شطر البنين" in line and "المدينة المنورة" in line and line.startswith("جامعة الأمير مقرن")]
    if len(timing) != 1 or not venues:
        return None
    start, end = timing.pop()
    if end is None or end < start or end.year != int(title[1]):
        return None
    description = next((line for line in page.visible_text if line.startswith("يأتي أسبوع المهنة") and len(line) > 40), None)
    return {"@type":"Event", "name":title[0] + " – جامعة الأمير مقرن", "startDate":start.isoformat(),
            "endDate":end.isoformat(), "description":description, "eventStatus":"EventScheduled",
            "location":{"name":venues[0].rsplit(" – ", 1)[0], "address":{
                "addressLocality":"المدينة المنورة", "addressRegion":"المدينة المنورة", "addressCountry":"SA"}}}


def kaust_symposium(page):
    if host(page.url) != "kaust.edu.sa":
        return None
    path = urlsplit(page.url).path.rstrip("/").lower()
    if path not in {"/events/neuroai27", "/events/rsais27"} or not any(re.fullmatch(r"KAUST\s*[-–]\s*Thuwal", line, re.I)
                                     for line in page.visible_text):
        return None
    date_heading = next((line for line in page.visible_text if re.fullmatch(
        r"(?:April|May)\s+\d{1,2}\s*[-–]\s*\d{1,2},\s*2027", line, re.I)), None)
    if not date_heading:
        return None
    start, end = dates(date_heading)
    name = page.heading.strip() or page.title.strip()
    if "symposium" not in name.casefold():
        return None
    venue = "جامعة الملك عبدالله للعلوم والتقنية"
    if "Building 19" in page.visible_text:
        venue = "المبنى 19 – " + venue
    return {"@type":"Event", "name":name, "startDate":start.isoformat(), "endDate":end.isoformat(),
            "eventAttendanceMode":"OfflineEventAttendanceMode",
            "location":{"name":venue, "address":{"addressLocality":"Thuwal", "addressCountry":"SA"}}}


def organizer_edition(page, source):
    """Read the current published edition rather than stale structured metadata."""
    if host(page.url) != host(source["url"]):
        return None
    lines = [" ".join(line.split()) for line in page.visible_text]
    if not any(re.search(source["editionEvidence"], line, re.I) for line in lines):
        return None
    if not any(re.search(r"\bRiyadh\b|الرياض", line, re.I) for line in lines):
        return None
    confirmed = set()
    for line in lines:
        if not re.search(source["dateEvidence"], line, re.I):
            continue
        text = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", line, flags=re.I)
        text = re.sub(r"(?<=\d)\s+and\s+(?=\d)", "-", text, flags=re.I)
        for month in MONTHS:
            text = re.sub(r"\b" + month[:3] + r"\b", month, text, flags=re.I)
        start, end = dates(text)
        if start and (not end or end >= start):
            confirmed.add((start, end))
    if len(confirmed) != 1:
        return None
    start, end = confirmed.pop()
    venue = None
    if source.get("venueEvidence") and any(re.search(source["venueEvidence"], line, re.I) for line in lines):
        venue = source["venueLabel"]
    return {"@type":"Event", "name":source["eventName"].replace("{year}", str(start.year)),
            "startDate":start.isoformat(), "endDate":end.isoformat() if end else None,
            "eventStatus":"EventScheduled", "eventAttendanceMode":"OfflineEventAttendanceMode",
            "location":{"name":venue, "address":{"addressLocality":"Riyadh","addressCountry":"SA"}}}


def extract(page, source, known, rejected=None):
    provisional_source = PROVISIONAL_SOURCES.get(host(page.url))
    if source.get("provisionalSchedule") and host(page.url) != host(source["url"]):
        return []
    source = provisional_source or ORGANIZER_EDITIONS.get(page_key(page.url), source)
    records = []

    def reject(reason):
        if rejected is not None:
            rejected[reason] += 1
    items = [obj for doc in page.documents for obj in objects(doc)]
    for specialized in (qassim_event, upm_career_week, kaust_symposium):
        item = specialized(page)
        if item:
            items.append(item)
    if not has_event_schema(page) and host(page.url) != "ksaevent.com":
        heading = page.heading or (page.title.split("|", 1)[0].strip() if EVENT_PATH.search(urlsplit(page.url).path) else "")
        item = announcement(page.visible_text, " ".join(heading.split()), locate_description)
        if item:
            items.append(item)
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
    if provisional_source and not items and re.search(source["eventEvidence"], page.heading or page.title, re.I):
        schedule_lines = [
            (dates(line), line) for line in page.visible_text
            if re.match(r"^(?:event dates?|dates?|موعد الملتقى|التاريخ|الموعد)\s*[:：]", line, re.I)
        ]
        schedule_lines = [(schedule, line) for schedule, line in schedule_lines if schedule[0]]
        if len(schedule_lines) == 1:
            (start, end), line = schedule_lines[0]
            items.append({"@type":"Event", "name":source["name"], "startDate":start.isoformat(),
                          "endDate":end.isoformat() if end else None,
                          "eventStatus":"EventTentative" if re.search(r"مبدئي|tentative", line, re.I) else "EventScheduled"})
    if source.get("format") == "organizer-edition":
        verified = organizer_edition(page, source)
        items = [verified] if verified else []
    for item in items:
        types = item.get("@type", [])
        if isinstance(types, str):
            types = [types]
        if not any(str(kind).endswith("Event") for kind in types):
            continue
        title = item.get("name")
        if not isinstance(title, str):
            continue
        if provisional_source and not re.search(provisional_source["eventEvidence"], title, re.I):
            continue
        topic = source.get("category") or category(title + " " + str(item.get("description", "")))
        if not topic:
            reject("غير مرتبط بتصنيفات الموقع")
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
        governorate = address.get("addressCounty") or address.get("governorate")
        if not isinstance(venue, str):
            venue = None
        if str(country).strip() and normalized(country) not in {"sa", "sau", "saudi arabia", "السعودية", "المملكة العربية السعودية"}:
            reject("الموقع المعلن خارج المملكة")
            continue
        region, city = geography(city_value, address.get("addressRegion"), str(venue or "") + " " + page.meta.get("description", ""))
        if not source.get("key") and not country and not region:
            if not re.search(r"\bSaudi Arabia\b|المملكة العربية السعودية", str(item.get("description", "")), re.I):
                reject("لا يوجد دليل كافٍ على انعقادها في المملكة")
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
        provisional = str(item.get("eventStatus") or "").rsplit("/", 1)[-1] in {"EventTentative", "EventProposed"}
        schedule = source.get("provisionalSchedule")
        if schedule and not start and (region or venue or city) and schedule["start"][:4] in title:
            previous = known.get(identifier) or schedule
            start, end = previous["start"], previous.get("end")
            provisional = previous is schedule or bool(previous.get("provisional"))
        if schedule and start and start[:4] != schedule["start"][:4]:
            continue
        if not start or (end or start) < TODAY.isoformat():
            if identifier not in known or status not in {"ملغاة", "مؤجلة"}:
                reject("تاريخ البداية غير موثق" if not start else "الموعد انتهى")
                continue
            start = start or known[identifier]["start"]
        offers = item.get("offers", [])
        if isinstance(offers, dict):
            offers = [offers]
        ticket = source.get("ticket")
        if source.get("format") == "visible-title":
            ticket = next((link for link, label in page.links if re.search(r"explore tickets", label, re.I)), None)
        reg_url, reg_status = registration(page, [x for x in offers if isinstance(x, dict)], ticket)
        if source.get("format") == "organizer-edition" and not reg_url and ticket:
            reg_url = ticket if any(link == ticket for link, _ in page.links) else None
        if source.get("format") == "kaust-symposium":
            if any(line.casefold() == "registration details coming soon" for line in page.visible_text):
                reg_status = "لم يبدأ"
            if not reg_url:
                reg_url = next((url for url, label in page.links if host(url) == "reg.eventnook.com"
                                and label.casefold() in {"register", "register here"}), None)
        description = item.get("description") if not source.get("format") == "fii-announcement" else None
        records.append(enrich({"id":identifier, "name":title, "start":start, "end":end,
                        "region":region, "city":city, "governorate":governorate if isinstance(governorate, str) else None, "venue":venue,
                        "sourceUrl":source["url"] if provisional_source else page.url, "source":source["name"], "category":topic,
                        "provisional":provisional,
                        "priority":source.get("priority", "عالية" if topic in list(TOPICS)[:5] else "متوسطة"),
                        "participation":source.get("participation", "حضور ولقاءات مهنية"),
                        "eventStatus":status, "registrationStatus":reg_status, "registrationUrl":reg_url,
                        "attendanceMode":participation_mode(item, location, title, description),
                        "companyAccess":bool(COMPANY_ACCESS.search(str(description or "")))},
                              source.get("key"), description))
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
                 "eventStatus":"غير معلنة", "registrationStatus":UNKNOWN, "registrationUrl":None}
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


def next_values(html, field):
    decoder = json.JSONDecoder()
    for match in re.finditer(r'self\.__next_f\.push\((\[1,.*?)\)</script>', html, re.S):
        try:
            packet = json.loads(match[1])[1]
        except (ValueError, TypeError, IndexError):
            continue
        for part in re.finditer(r'"' + re.escape(field) + r'"\s*:\s*(?=\[)', packet):
            try:
                value, _ = decoder.raw_decode(packet[part.end():])
            except ValueError:
                continue
            yield from value


def scan_kau(page, source):
    links = {page_key(link) for link, _ in page.links}
    rows = [row for row in next_values(page.body, "items") if isinstance(row, dict)
            and isinstance(row.get("href"), str) and row["href"].startswith(("/en/announcement/", "/ar/announcement/"))]
    if not rows:
        raise ValueError("تعذر العثور على محتوى إعلانات الجامعة")
    records, failures = [], []
    for row in rows:
        title = row.get("title", "")
        summary = row.get("summary", "")
        topic = category(title + " " + summary)
        start, end = day(row.get("start")), day(row.get("end"))
        if not topic or not start or (end or start) < TODAY.isoformat():
            continue
        url = urljoin(page.url, row["href"])
        if page_key(url) not in links:
            continue
        try:
            detail = load_page(url)
        except (OSError, ValueError) as error:
            failures.append((url, error))
            continue
        if normalized(detail.heading) != normalized(title):
            continue
        reg_url, reg_status = registration(detail, [])
        identifier = hashlib.sha256(("kau-announcement|" + page_key(url).replace("/ar/announcement/", "/en/announcement/")).encode()).hexdigest()[:16]
        records.append(enrich({"id":identifier, "name":title, "start":start, "end":end,
                               "region":None, "city":None, "venue":None, "sourceUrl":detail.url,
                               "source":source["name"], "category":topic, "priority":"متوسطة",
                               "eventStatus":"غير معلنة", "registrationStatus":reg_status,
                               "registrationUrl":reg_url}, description=summary))
    return records, failures


def structured_calendar(page):
    return any(isinstance(row, dict) and row.get("title") and row.get("canonical")
               and isinstance(row.get("date_range"), dict) and day(row["date_range"].get("value"))
               for row in next_values(page.body, "events"))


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
        if not title or not path.startswith(("/media-center/events/", "/en/media-center/events/")) or not topic or str(cells.get("M", "")).lower() not in {"فعالية", "event", "activity"}:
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


ORGANIZER_LINK = re.compile(r"الموقع الرسمي (?:للفعالية|للمؤتمر|للمعرض|للملتقى)|official (?:event|conference|forum|exhibition) (?:site|website)", re.I)


def organizer_reference(page, link, label):
    domain = host(link)
    return (is_official_domain(page.url) and bool(ORGANIZER_LINK.search(label))
            and bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+(?:com|org|net|sa)", domain))
            and domain not in {"x.com", "linkedin.com", "twitter.com", "youtube.com", "facebook.com",
                               "instagram.com", "google.com", "microsoft.com", "forms.cloud.microsoft"})


def scan(source, known, trusted_hosts):
    url, mode = source["url"], source.get("format")
    candidates, pages, problems, discovered, peers = [], [], [], 0, set()
    connected, processed, content_pages = False, False, 0
    alternatives = []
    rejected = Counter()

    def note(link, error):
        problems.append({"url":link, "reason":failure_reason(error)})

    def finish(records):
        return records, {
            "name":source["name"], "url":url, "scopeRegion":source.get("scopeRegion"),
            "status":("partial" if problems else "checked") if processed else ("partial" if connected else "unavailable"),
            "connected":connected, "extracted":bool(records),
            "checkedAt":STAMP, "found":len(records), "pages":len(pages),
            "candidates":discovered, "errors":problems[:8], "inspectedEventContent":processed,
            "eventPages":content_pages, "eventRejections":dict(rejected), "officialAccounts":official_accounts(pages), "alternatives":alternatives,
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
            recovery = source.get("alternatives", [])
            if mode == "official":
                recovery = [*recovery, *(urljoin(url, path) for path in source.get("calendars", []))]
            attempted = set()
            for endpoint in dict.fromkeys([url, *recovery]):
                attempted.add(page_key(endpoint))
                try:
                    page = load_page(endpoint)
                    connected = True
                    if endpoint != url:
                        alternatives.append(endpoint)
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
            if mode == "kau-announcements":
                pages.append(page)
                records, failures = scan_kau(page, source)
                for link, error in failures:
                    note(link, error)
                processed, content_pages = True, 1
                return finish(records)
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
    except (OSError, ValueError, subprocess.SubprocessError, BadZipFile, ElementTree.ParseError, KeyError, IndexError) as error:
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
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            note(link, error)
    if mode == "official":
        for page in pages:
            for link, label in page.links:
                if host(link) in trusted_hosts:
                    continue
                if organizer_reference(page, link, label) or (is_official_domain(link) and category(unquote(link).replace("-", " ") + " " + label)):
                    peers.add(link)
    records = []
    for page in pages:
        if mode == "directory" and host(page.url) == host(url):
            continue
        try:
            records.extend(extract(page, source, known, rejected))
        except (ValueError, TypeError, OverflowError, AttributeError) as error:
            note(page.url, error)
    if mode == "organizer-edition" and not records:
        for endpoint in source.get("alternatives", []):
            if page_key(endpoint) in {page_key(item.url) for item in pages}:
                continue
            try:
                alternative = load_page(endpoint)
                pages.append(alternative)
                if endpoint not in alternatives:
                    alternatives.append(endpoint)
                records = extract(alternative, source, known, rejected)
                if records:
                    break
            except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as error:
                note(endpoint, error)
    if mode == "official" and source.get("dynamic") and not records:
        for original in [page for page in pages if page.url in source.get("renderPages", [])][:2]:
            try:
                rendered = render(original, Page)
                pages.append(rendered)
                records.extend(extract(rendered, source, known, rejected))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                note(original.url, error)
    content_pages = len({page_key(page.url) for page in pages if relevant_page(page, has_event_schema(page)) or structured_calendar(page)})
    if mode == "official" and (not content_pages or problems):
        for endpoint in source.get("alternatives", []):
            if page_key(endpoint) in attempted or page_key(endpoint) in {page_key(page.url) for page in pages}:
                continue
            try:
                alternative = load_page(endpoint)
                pages.append(alternative)
                alternatives.append(endpoint)
                records.extend(extract(alternative, source, known, rejected))
                if relevant_page(alternative, has_event_schema(alternative)) or structured_calendar(alternative):
                    content_pages += 1
                if not content_pages and not records:
                    fallback = {**source, "url":alternative.url, "calendars":[]}
                    extra_pages, errors, count = discover(fallback, alternative, read_bytes, load_page, category)
                    discovered += count
                    for link, error in errors:
                        note(link, error)
                    for detail in extra_pages:
                        if page_key(detail.url) in {page_key(seen.url) for seen in pages}:
                            continue
                        pages.append(detail)
                        records.extend(extract(detail, source, known, rejected))
                        if relevant_page(detail, has_event_schema(detail)) or structured_calendar(detail):
                            content_pages += 1
                if content_pages or records:
                    break
            except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as error:
                note(endpoint, error)
    processed = processed or bool(content_pages or records)
    if connected and not processed:
        problems.append({"url":url, "reason":"تم الاتصال ولم يُفحص محتوى فعاليات قابل للتحقق"})
    discovered += len(set(link for link in candidates if link))
    return finish(records)


def scan_report_for_verified(page, records, source):
    report = {"name":source["name"], "url":page.url, "scopeRegion":None, "status":"checked",
              "connected":True, "extracted":bool(records), "checkedAt":STAMP, "found":len(records),
              "pages":1, "candidates":0, "errors":[], "inspectedEventContent":True, "eventPages":1,
              "officialAccounts":official_accounts([page]), "alternatives":[]}
    return records, report, set()


RELATED_LABEL = re.compile(r"^\s*(?:venue|location|registration|event details|event information|الموقع|مقر الفعالية|التسجيل|تفاصيل الفعالية)\s*$", re.I)


def review_event_details(event, previous):
    if event.get("manual") or not event.get("sourceUrl"):
        return event
    identifier, primary_url = event["id"], event["sourceUrl"]
    supplementary = DETAIL_ROUTES.get(identifier, ())
    audit = REVIEWS.get(identifier, {})
    if exclusion(event, audit):
        return event
    if not supplementary and all(event.get(field) for field in ("end", "region", "city", "venue")) and event["registrationStatus"] != UNKNOWN:
        return event
    field_sources = event.setdefault("fieldSources", {})
    field_status = event.setdefault("fieldStatus", {})
    routes = [*supplementary]
    if event.get("registrationUrl"):
        routes.append(event["registrationUrl"])
    if not supplementary:
        try:
            primary = load_page(primary_url)
            routes.extend(link for link, label in primary.links
                          if host(link) == host(primary.url) and (RELATED_LABEL.fullmatch(label) or category(label))
                          and page_key(primary.url) != page_key(link))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    for route in list(dict.fromkeys(routes))[:5]:
        try:
            page = load_page(route)
        except (OSError, ValueError, subprocess.SubprocessError):
            if route == event.get("registrationUrl") and event["registrationStatus"] == UNKNOWN:
                event["registrationStale"] = True
                field_status["registrationStatus"] = "unreachable"
            continue
        if host(page.url) != host(route):
            continue
        event_name = normalized(re.sub(r"20\d{2}", "", event["name"]))
        page_name = normalized(page.title + " " + page.heading)
        source_titles = {"a76f47a688f22080":"leap", "fdd2d0cdff48b1ba":"leap",
                         "fe79909147baa5dc":"seamless saudi arabia", "134bd5a506d01dcc":"ieee mecom",
                         "323a50caed979ba4":"ai leadership summit", "8a71a81b5b06a6f9":"cio summit"}
        signature = source_titles.get(identifier, event_name)
        if not signature or signature not in page_name:
            continue
        year = event["start"][:4]
        if year not in page.title and not any(year in line for line in page.visible_text if len(line) < 130):
            continue
        for item in (value for doc in page.documents for value in objects(doc)):
            if day(item.get("startDate")) != event["start"] or not item.get("location"):
                continue
            location = item["location"]
            if not isinstance(location, dict):
                continue
            address = location.get("address", {})
            if isinstance(address, dict):
                country = address.get("addressCountry")
                if isinstance(country, dict):
                    country = country.get("name")
                if country and normalized(country) not in {"sa", "sau", "saudi arabia", "السعودية", "المملكة العربية السعودية"}:
                    continue
                region, city = geography(address.get("addressLocality"), address.get("addressRegion"), location.get("name") or "")
            else:
                region, city = geography(address)
            for field, value in (("city", city), ("region", region), ("venue", location.get("name")), ("end", day(item.get("endDate")))):
                if value and isinstance(value, str) and not event.get(field):
                    event[field] = value
                    field_sources[field] = page.url
        for line in page.visible_text:
            if len(line) < 135 and year in line and event.get("city") == "الرياض" and re.search(r"Riyadh|الرياض", line):
                try:
                    start, _ = dates(line)
                except ValueError:
                    continue
                if start and start.isoformat() == event["start"]:
                    field_sources.update(start=page.url, city=page.url)
                    break
        if identifier == "fe79909147baa5dc" and "Riyadh Front Exhibition & Conference Center" in page.visible_text:
            event["venue"] = "مركز واجهة الرياض للمعارض والمؤتمرات"
            field_sources["venue"] = page.url
        if identifier in {"a76f47a688f22080", "fdd2d0cdff48b1ba"} and "2027-tickets" in urlsplit(page.url).path:
            if identifier != "fdd2d0cdff48b1ba" or any("DeepFest" in line and "LEAP" in line for line in page.visible_text):
                link, status = read_status(page, [], TODAY.isoformat(), day, safe_url, page.url)
                if status != UNKNOWN:
                    event["registrationUrl"], event["registrationStatus"] = link, status
                    event.pop("registrationStale", None)
                    field_sources["registrationStatus"] = page.url
                    event["registrationVerifiedAt"] = STAMP
                field_sources["venue"] = page.url
        if page_key(route) == page_key(event.get("registrationUrl") or ""):
            _, status = read_status(page, [], TODAY.isoformat(), day, safe_url, page.url)
            if field_status.get("registrationStatus") == "unreachable":
                field_status["registrationStatus"] = "unverified"
                event.pop("registrationStale", None)
            if status != UNKNOWN:
                event["registrationStatus"] = status
                event.pop("registrationStale", None)
                field_sources["registrationStatus"] = page.url
                event["registrationVerifiedAt"] = STAMP
        announcements = {
            "venue": r"venue|المقر",
            "city": r"city|المدينة",
            "end": r"end date|تاريخ النهاية",
            "registrationUrl": r"registration link|رابط التسجيل",
        }
        for field, label in announcements.items():
            pattern = rf"^(?:{label})\s*[:：]\s*(?:TBA|to be announced|يُعلن لاحقاً|سيُعلن لاحقًا)[.!]?$"
            if not event.get(field) and any(re.search(pattern, text, re.I) for text in page.visible_text):
                field_status[field] = "unannounced"
                field_sources[field] = page.url
    if previous and previous["start"] == event["start"] and host(previous.get("sourceUrl") or "") == host(primary_url):
        for field in ("region", "city", "venue", "end", "registrationUrl"):
            if not event.get(field) and previous.get(field) and previous.get("fieldSources", {}).get(field):
                event[field] = previous[field]
                field_sources[field] = previous["fieldSources"][field]
    return event


def equivalent(left, right):
    if left["id"] == right["id"]:
        return True
    if left["start"][:4] != right["start"][:4]:
        return False
    left_name = normalized(re.sub(r"20\d{2}", "", left["name"]))
    right_name = normalized(re.sub(r"20\d{2}", "", right["name"]))
    if left_name != right_name:
        return False
    if left.get("sourceUrl") and right.get("sourceUrl") and page_key(left["sourceUrl"]) == page_key(right["sourceUrl"]):
        return True
    return left["start"] == right["start"] and bool(left.get("city")) and left["city"] == right.get("city")


def retain_published_editions(known, feed):
    """Carry a previously verified organizer edition through a runner access failure."""
    for event in feed.get("events", []):
        source = ORGANIZER_EDITIONS.get(page_key(event.get("sourceUrl") or ""))
        if not source or not event.get("verifiedAt"):
            continue
        identifier = hashlib.sha256(source["key"].encode()).hexdigest()[:16]
        if event["id"] == identifier:
            known.setdefault(identifier, event)


def include_provisional_events(latest, known, excluded, sources):
    for source in sources:
        if not source.get("provisionalSchedule"):
            continue
        identifier = hashlib.sha256(source["key"].encode()).hexdigest()[:16]
        schedule = source["provisionalSchedule"]
        if identifier in latest or identifier in excluded or identifier in known:
            continue
        if (schedule.get("end") or schedule["start"]) >= TODAY.isoformat():
            latest[identifier] = {
                "id":identifier, "name":source["name"], **schedule,
                "sourceUrl":source["url"], "source":source["name"], "category":source["category"],
                "provisional":True, "eventStatus":"غير معلنة", "registrationStatus":UNKNOWN,
            }


def apply_approved_details(latest, excluded, sources):
    for source in sources:
        details = source.get("approvedDetails")
        if not details:
            continue
        identifier = hashlib.sha256(source["key"].encode()).hexdigest()[:16]
        schedule = source["provisionalSchedule"]
        if identifier in excluded or (schedule.get("end") or schedule["start"]) < TODAY.isoformat():
            continue
        event = latest.setdefault(identifier, {
            "id":identifier, "name":source["name"], **schedule, "sourceUrl":source["url"],
            "source":source["name"], "category":source["category"], "registrationStatus":UNKNOWN,
            "eventStatus":"مجدولة",
        })
        if event["start"] == schedule["start"]:
            for field in ("region", "city", "venue"):
                if not event.get(field):
                    event[field] = details[field]
            if event["venue"] == details["venue"]:
                event["venueUrl"] = details["venueUrl"]
            if not event.get("verifiedAt"):
                event["end"] = schedule["end"]
                event["eventStatus"] = "مجدولة"
                event["provisional"] = False
        if (event["start"], event.get("end")) == (schedule["start"], schedule["end"]):
            event["hijriDateLabel"] = details["hijriDateLabel"]
        else:
            event.pop("hijriDateLabel", None)
        if not event.get("summary"):
            event["summary"] = details["summary"]
        event.update(value=details["value"], priority=details["priority"])


def main():
    sources = json.loads((ROOT / "scripts/sources.json").read_text())
    manual = load_manual(ROOT / "scripts/manual-events.json", TODAY, REGIONS, TOPICS)
    history_file = Path(os.environ["TALENTS_HISTORY"]) if os.environ.get("TALENTS_HISTORY") else DATA
    if not history_file.exists():
        history_file = ROOT / "site/data/events.json"
    old = json.loads(history_file.read_text()) if history_file.exists() else {}
    known = {event["id"]:event for event in old.get("events", [])}
    public_path = ROOT / "site/data/events.json"
    previous_public = json.loads(public_path.read_text()) if public_path.is_file() else {}
    if history_file != public_path:
        retain_published_editions(known, previous_public)
    archive_path = ROOT / "scripts/archive-events.json"
    archive_seed = json.loads(archive_path.read_text()) if archive_path.exists() else []
    saved_archive = {event["id"]:event for event in [*previous_public.get("archivedEvents", []), *old.get("archivedEvents", [])]}
    for event in known.values():
        event["registrationStatus"] = normalized_status(event.get("registrationStatus"))
        if not event.get("region"):
            event["region"], event["city"] = geography(event.get("city"), venue=event.get("venue") or "")
    hosts = {host(source["url"]) for source in sources if source.get("format") not in {"utd", "directory"}}
    regions = REGION_NAMES
    accounts = sorted(
        {url for source in sources for url in source.get("searchAccounts", [])}
        | {url for report in old.get("sources", []) if report.get("inspectedEventContent")
           for url in report.get("officialAccounts", []) if host(url) in {"linkedin.com", "x.com", "twitter.com"}}
    )
    with ThreadPoolExecutor(max_workers=12) as workers:
        search = workers.submit(search_web, regions, api_read, TODAY, accounts, REGIONS)
        results = list(workers.map(lambda source: scan(source, known, hosts), sources))
        indexed, search_report = search.result()
        peers = {link for _, _, links in results for link in links}
        retained = old.get("discoveredSources", [])
        verified = {host(source["url"]):source for source in retained if host(source["url"]) not in hosts}
        root_by_host = {host(source["url"]):source for source in sources}
        directory_hosts = {host(source["url"]) for source in sources if source.get("format") in {"directory", "utd"}}
        def trusted(url):
            return host(url) in hosts or is_official_domain(url)

        selected, audit = rank_indexed(indexed, category, trusted, directory_hosts)
        linked_organizers = sorted(url for url in peers if not is_official_domain(url) and host(url) not in hosts)
        verification_keys = {page_key(url) for url in selected}
        selected.extend(url for url in linked_organizers if page_key(url) not in verification_keys)
        audit["linkedOrganizers"] = len(linked_organizers)
        audit.update(failedAccess=0, noEvidence=0, noUpcoming=0, matched=0, robotsBlocked=0, directoryChecked=0)
        leads = [item["url"] for item in indexed.values() if host(item["url"]) == "ksaevent.com"
                 and "/events/" in urlsplit(item["url"]).path]
        to_check = [*selected, *leads]
        endpoints = {}
        for url in to_check:
            endpoints.setdefault(host(url), f"https://{urlsplit(url).netloc}")

        def rules_for(item):
            domain, origin = item
            parser = RobotFileParser()
            try:
                data, _ = read(origin + "/robots.txt")
                parser.parse(data.splitlines())
            except HTTPError as error:
                if error.code in {401, 403}:
                    parser.disallow_all = True
                else:
                    parser.parse([])
            except (OSError, ValueError):
                parser.parse([])
            return domain, parser

        rules = dict(workers.map(rules_for, endpoints.items()))
        gates = {domain:BoundedSemaphore(2) for domain in endpoints}
        indexed_deadline = time.monotonic() + 8 * 60

        class VerificationWindowEnded(Exception):
            pass

        def access(url):
            domain = host(url)
            with gates[domain]:
                if time.monotonic() >= indexed_deadline:
                    raise VerificationWindowEnded
                return load_page(url)

        def directory_official_urls(url):
            if not rules[host(url)].can_fetch("TalentsSeaEvents", url):
                return "directoryBlocked", []
            try:
                page = access(url)
            except VerificationWindowEnded:
                return "directoryDeferred", []
            except (OSError, ValueError, subprocess.SubprocessError):
                return "directoryFailed", []
            if host(page.url) != host(url):
                return "directoryFailed", []
            return "directoryChecked", [link for link, label in page.links if trusted(link) and host(link) != host(url)
                                       and re.search(r"رسمي|المنظم|organizer|official website|موقع الفعالية", label, re.I)]

        selected_keys = {page_key(link) for link in selected}
        for disposition, found in workers.map(directory_official_urls, leads):
            audit[disposition] = audit.get(disposition, 0) + 1
            for link in found:
                domain = host(link)
                if domain not in rules:
                    _, rules[domain] = rules_for((domain, f"https://{urlsplit(link).netloc}"))
                    gates[domain] = BoundedSemaphore(2)
                if page_key(link) not in selected_keys:
                    selected.append(link)
                    selected_keys.add(page_key(link))
                    audit["linkedOfficial"] = audit.get("linkedOfficial", 0) + 1
        for url in sorted(peers):
            if is_official_domain(url) and host(url) not in hosts and host(url) not in verified:
                verified[host(url)] = {"name":host(url), "url":f"https://{urlsplit(url).netloc}/", "format":"official", "calendars":[url]}

        rendered_hosts, render_lock = set(), Lock()

        def try_dynamic(page):
            # Avoid opening arbitrary home pages and never render a refused response.
            path = unquote(urlsplit(page.url).path)
            if not EVENT_PATH.search(path) or not re.search(
                r"<(?:div|main)[^>]+id=[\"'](?:__next|__nuxt|app|root)[\"']|<script[^>]+type=[\"']module", page.body, re.I
            ):
                return page
            domain = host(page.url)
            with render_lock:
                if domain in rendered_hosts or len(rendered_hosts) >= 12:
                    return page
                rendered_hosts.add(domain)
            return render(page, Page)

        rejection_counts = Counter()

        def verify_indexed(url):
            rejected = Counter()
            domain = host(url)
            parent = root_by_host.get(domain, {})
            if not rules[domain].can_fetch("TalentsSeaEvents", url):
                return "robotsBlocked", None, None, rejected
            try:
                page = access(url)
            except VerificationWindowEnded:
                return "deferred", None, None, rejected
            except (OSError, ValueError, subprocess.SubprocessError):
                return "failedAccess", None, None, rejected
            if host(page.url) != domain:
                return "noEvidence", None, None, rejected
            source = {"name":parent.get("name", domain), "url":page.url}
            try:
                records = extract(page, source, known, rejected)
                inspected = relevant_page(page, has_event_schema(page)) or structured_calendar(page)
                if not records and not inspected:
                    rendered = try_dynamic(page)
                    if rendered is not page:
                        rejected.clear()
                        records = extract(rendered, source, known, rejected)
                        inspected = relevant_page(rendered, has_event_schema(rendered)) or structured_calendar(rendered)
                        page = rendered
            except (OSError, subprocess.SubprocessError):
                return "failedAccess", None, None, rejected
            except (ValueError, TypeError, OverflowError, AttributeError):
                return "noEvidence", None, None, rejected
            if not records and (not inspected or not trusted(url)):
                return "noEvidence", None, None, rejected
            _, report, _ = scan_report_for_verified(page, records, source)
            official_links = {link for link, label in page.links if organizer_reference(page, link, label)}
            return ("matched" if records else "noUpcoming"), (records, report, official_links), domain, rejected

        for disposition, result, domain, rejected in workers.map(verify_indexed, selected):
            rejection_counts.update(rejected)
            audit[disposition] += 1
            if result:
                results.append(result)
                report = result[1]
                if domain not in hosts and is_official_domain(report["url"]):
                    verified.setdefault(domain, {"name":domain, "url":f"https://{urlsplit(report['url']).netloc}/",
                                                 "format":"official", "calendars":[report["url"]]})
        verified_links = {link for _, _, links in results for link in links if host(link) not in hosts}
        candidate_hosts = set(verified)
        for link in sorted(verified_links):
            domain = host(link)
            if domain not in candidate_hosts:
                verified[domain] = {"name":domain, "url":link, "format":"official"}
                candidate_hosts.add(domain)
        audit["eventRejections"] = dict(rejection_counts)
        def rotation(source):
            return hashlib.sha256((TODAY.isoformat() + "|" + source["url"]).encode()).hexdigest()
        rotating = sorted(verified.values(), key=rotation)[:20]
        checked = list(workers.map(lambda source: scan(source, known, hosts | set(verified)), rotating))
        retained_hosts = {host(source["url"]) for source in retained}
        for source, result in zip(rotating, checked):
            if result[1]["inspectedEventContent"] or host(source["url"]) in retained_hosts:
                results.append(result)
            elif host(source["url"]) not in retained_hosts:
                verified.pop(host(source["url"]), None)
        active = sorted(verified.values(), key=lambda source:source["url"])[:150]
        if search_report.get("queries"):
            search_report.update(audit=audit, completedAt=STAMP)
        elif old.get("search", {}).get("queries"):
            search_report["previous"] = {**old["search"], "completedAt":old["search"].get("completedAt", old.get("updatedAt"))}
        elif old.get("search", {}).get("previous"):
            search_report["previous"] = old["search"]["previous"]
    reports = list({page_key(report["url"]):report for _, report, _ in results}.values())
    previous_reports = {page_key(report["url"]):report for report in old.get("sources", [])}
    for report in reports:
        previous = previous_reports.get(page_key(report["url"]), {})
        if report["inspectedEventContent"]:
            report["lastContentVerifiedAt"] = STAMP
        else:
            report["lastContentVerifiedAt"] = previous.get("lastContentVerifiedAt") or (
                previous.get("checkedAt") if previous.get("inspectedEventContent") else None)
        report["incompleteRuns"] = 0 if report["status"] == "checked" else previous.get("incompleteRuns", 0) + 1
    if not any(report["inspectedEventContent"] for report in reports):
        raise SystemExit("تعذرت معالجة جميع المصادر")
    latest, history = {}, old.get("changes", [])
    for records, _, _ in [(manual, {}, set()), *results]:
        for event in records:
            prior_edition = known.get(event["id"]) or saved_archive.get(event["id"])
            if not event.get("manual"):
                event["id"] = edition_id(event, prior_edition, TODAY)
            if any(equivalent(event, saved) for saved in latest.values()):
                continue
            previous = known.get(event["id"]) or next((item for item in known.values()
                if not (item is prior_edition and event["id"] != item["id"]) and equivalent(event, item)), None)
            if previous:
                if not event.get("manual") and not previous.get("manual"):
                    event["id"] = previous["id"]
                if not event.get("summary") and previous.get("summary"):
                    event.update(summary=previous["summary"], summarySource=previous.get("summarySource"))
            latest[event["id"]] = event
    with ThreadPoolExecutor(max_workers=6) as reviewers:
        list(reviewers.map(lambda event: review_event_details(event, known.get(event["id"])), latest.values()))
    excluded = {}
    for identifier, event in list(latest.items()):
        reason = exclusion(event, REVIEWS.get(identifier))
        if reason:
            excluded[identifier] = (event, reason)
            del latest[identifier]
    for identifier, event in latest.items():
        finalize_quality(event, known.get(identifier), geography)
        previous = known.get(identifier)
        updates = [{"field":label, "before":previous.get(field), "after":event.get(field)}
                   for field, label in CHANGES.items() if previous and previous.get(field) != event.get(field)]
        if not previous or updates:
            history.insert(0, {"id":identifier, "name":event["name"], "at":STAMP, "type":"updated" if previous else "new", "fields":updates})
        event["verifiedAt"] = STAMP
    for identifier, event in known.items():
        if (not event.get("manual") and (event.get("verifiedAt") or event.get("provisional")) and identifier not in latest and identifier not in excluded
                and not exclusion(event, REVIEWS.get(identifier))
                and not any(equivalent(event, saved) for saved in manual)) and ((event.get("end") or event["start"]) >= TODAY.isoformat()
                                      or event["eventStatus"] in {"ملغاة", "مؤجلة"} and event["verifiedAt"][:10] >= (TODAY - timedelta(days=30)).isoformat()):
            latest[identifier] = event
    for identifier, (event, reason) in excluded.items():
        if identifier in known:
            history.insert(0, {"id":identifier, "name":event["name"], "at":STAMP, "type":"updated",
                               "fields":[{"field":"أهلية الإدراج", "before":"مدرجة", "after":reason}]})
    carried = [event for event in latest.values() if event.get("verifiedAt") and event["verifiedAt"] != STAMP]
    with ThreadPoolExecutor(max_workers=4) as reviewers:
        list(reviewers.map(lambda event: review_event_details(event, None), carried))
    profiles = {hashlib.sha256(source["key"].encode()).hexdigest()[:16]:source["key"] for source in sources if source.get("key")}
    for event in latest.values():
        if not event.get("value"):
            event.pop("value", None)
        enrich(event, profiles.get(event["id"]))
        event.pop("participationType", None)
        event.pop("participation", None)
        event["stale"] = bool(event.get("verifiedAt") and event["verifiedAt"] != STAMP)
        if event["stale"] and event.get("registrationVerifiedAt") != STAMP:
            event["registrationStale"] = True
            source_host = host(event.get("sourceUrl") or "")
            if source_host and any(host(report["url"]) == source_host and not report["connected"] for report in reports):
                for field in ("city", "region", "venue", "end", "registrationUrl"):
                    if not event.get(field) and event.setdefault("fieldStatus", {}).get(field) != "unannounced":
                        event["fieldStatus"][field] = "unreachable"
                event["fieldStatus"]["registrationStatus"] = "unreachable"
        finalize_quality(event, known.get(event["id"]), geography)
    include_provisional_events(latest, known, excluded, sources)
    apply_approved_details(latest, excluded, sources)
    archived = archive_events(archive_seed, list(saved_archive.values()), {**{event["id"]:event for event in previous_public.get("events", [])}, **known},
                              latest, excluded, TODAY, lambda event: not exclusion(event, REVIEWS.get(event["id"])))
    event_rejections = Counter(audit.get("eventRejections", {}))
    for report in reports:
        event_rejections.update(report.get("eventRejections", {}))
    event_rejections.update(reason for _, reason in excluded.values())
    result = {"updatedAt":STAMP, "events":sorted(latest.values(), key=lambda x: (x["start"], x["name"])),
              "archivedEvents":archived, "changes":history[:120], "sources":reports, "discoveredSources":active,
              "regions":list(REGIONS), "search":search_report, "eventRejections":dict(event_rejections),
              "discoveredEvents":sum(change["at"] == STAMP and change["type"] == "new" for change in history)}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    temporary = DATA.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(DATA)
    print(f'{len(latest)} events, {sum(r["status"] != "unavailable" for r in reports)}/{len(reports)} sources processed')


if __name__ == "__main__":
    if sys.argv[1:] == ["--validate-manual"]:
        load_manual(ROOT / "scripts/manual-events.json", TODAY, REGIONS, TOPICS)
    else:
        main()
