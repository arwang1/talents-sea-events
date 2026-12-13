import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, timedelta

MONTH_NAMES = (
    ("january", "يناير"), ("february", "فبراير"), ("march", "مارس"), ("april", "أبريل", "ابريل"),
    ("may", "مايو"), ("june", "يونيو"), ("july", "يوليو"), ("august", "أغسطس", "اغسطس"),
    ("september", "سبتمبر"), ("october", "أكتوبر", "اكتوبر"), ("november", "نوفمبر"), ("december", "ديسمبر"),
)
MONTHS = {name: index for index, names in enumerate(MONTH_NAMES, 1) for name in names}
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
SEPARATOR = r"\s*(?:-|–|—|إلى|الى|حتى|to)\s*"
MONTH = r"(" + "|".join(MONTHS) + r")"
EVENT_LABEL = re.compile(r"^(?:(?:اسم الفعالية|event name)\s*[:：]\s*)?((?:ملتقى|معرض|مؤتمر|منتدى|ورشة|لقاء|ندوة|[\w &'-]*?(?:summit|conference|career fair|symposium|workshop))[^\n]{4,150})$", re.I)
DATE_LABEL = re.compile(r"(?:موعد (?:إقامة )?(?:الفعالية|الملتقى|المؤتمر|المعرض)|تاريخ الفعالية|الفترة|event dates?|conference dates?|dates?)\s*[:：]\s*", re.I)
PLACE_LABEL = re.compile(r"^(?:الموقع|المدينة|مقر (?:الفعالية|الملتقى|المعرض)|المكان|venue|location|city)\s*[:：]\s*(.{2,150})$", re.I)


def dates(text):
    text = text.translate(DIGITS).lower()
    iso_range = re.search(r"(20\d{2}-\d{2}-\d{2})(?:" + SEPARATOR + r"(20\d{2}-\d{2}-\d{2}))?", text)
    if iso_range:
        return date.fromisoformat(iso_range[1]), date.fromisoformat(iso_range[2]) if iso_range[2] else None
    cross_month = re.search(r"(\d{1,2})\s+" + MONTH + SEPARATOR + r"(\d{1,2})\s+" + MONTH + r"\s*[,]?\s*(20\d{2})", text)
    if cross_month:
        first, earlier, last, later, year = cross_month.groups()
        start_year = int(year) - (MONTHS[earlier] > MONTHS[later])
        return date(start_year, MONTHS[earlier], int(first)), date(int(year), MONTHS[later], int(last))
    by_day = re.search(r"(\d{1,2})(?:" + SEPARATOR + r"(\d{1,2}))?\s+" + MONTH + r"\s*[,]?\s*(20\d{2})", text)
    if by_day:
        first, last, month, year = by_day.groups()
    else:
        by_month = re.search(MONTH + r"\s+(\d{1,2})(?:" + SEPARATOR + r"(\d{1,2}))?\s*[,]?\s*(20\d{2})", text)
        if not by_month:
            return None, None
        month, first, last, year = by_month.groups()
    start = date(int(year), MONTHS[month], int(first))
    end = date(int(year), MONTHS[month], int(last)) if last else None
    return start, end


def ocr_image(content):
    if len(content) > 4_000_000:
        raise ValueError("الصورة تتجاوز حد الفحص")
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "ara+eng"], input=content,
                                capture_output=True, timeout=12, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("تعذّر استخراج نص الإعلان المصوّر") from error
    text = result.stdout.decode("utf-8", "replace").strip()
    if not text:
        raise ValueError("تعذّر استخراج نص الإعلان المصوّر")
    return text


def pdf_text(content):
    if len(content) > 4_000_000:
        raise ValueError("ملف PDF يتجاوز حد الفحص")
    result = subprocess.run(["pdftotext", "-f", "1", "-l", "12", "-layout", "-", "-"],
                            input=content, capture_output=True, timeout=15, check=True)
    text = result.stdout.decode("utf-8", "replace").strip()
    if text:
        return text
    try:
        with TemporaryDirectory() as folder:
            prefix = str(Path(folder) / "page")
            subprocess.run(["pdftoppm", "-f", "1", "-l", "2", "-r", "150", "-png", "-", prefix],
                           input=content, capture_output=True, timeout=15, check=True)
            pages = []
            for image in sorted(Path(folder).glob("page-*.png")):
                ocr = subprocess.run(["tesseract", str(image), "stdout", "-l", "ara+eng"],
                                     capture_output=True, timeout=12, check=True)
                pages.append(ocr.stdout.decode("utf-8", "replace"))
            text = "\n".join(pages).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("تعذّر استخراج نص من ملف PDF المصوّر") from error
    if not text:
        raise ValueError("تعذّر استخراج نص من ملف PDF المصوّر")
    return text


def announcement(lines, heading, locate):
    text = [" ".join(re.sub(r"[\u202a-\u202e\u2066-\u2069]", "", line).split()) for line in lines]
    titles = {match[1] for line in ([heading] if heading else text[:20]) if (match := EVENT_LABEL.fullmatch(line))}
    if len(titles) != 1:
        return None
    date_values = {dates(DATE_LABEL.split(line, maxsplit=1)[-1]) for line in text if DATE_LABEL.search(line)}
    date_values.discard((None, None))
    places = {match[1] for line in text if (match := PLACE_LABEL.fullmatch(line))}
    if len(date_values) != 1 or len(places) != 1:
        return None
    start, end = date_values.pop()
    place = places.pop()
    region, city = locate(place)
    if not city or (end and end < start):
        return None
    return {"@type":"Event", "name":titles.pop(), "startDate":start.isoformat(),
            "endDate":end.isoformat() if end else None, "location":{"name":place,
            "address":{"addressLocality":city, "addressRegion":region, "addressCountry":"SA"}}}


def calendar_events(text, locate):
    if not text.lstrip("\ufeff").startswith("BEGIN:VCALENDAR"):
        return []
    records = []
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    for segment in unfolded.split("BEGIN:VEVENT")[1:]:
        entries = segment.split("END:VEVENT", 1)[0].splitlines()
        fields = {}
        for entry in entries:
            key, delimiter, value = entry.partition(":")
            if delimiter:
                tag = key.split(";", 1)[0].upper()
                fields[tag] = value.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ")
        first = re.match(r"(20\d{2})(\d{2})(\d{2})(?:T\d{6}Z?)?$", fields.get("DTSTART", ""))
        last = re.match(r"(20\d{2})(\d{2})(\d{2})(?:T\d{6}Z?)?$", fields.get("DTEND", ""))
        location = fields.get("LOCATION", "")
        region, city = locate(location)
        if not first or not fields.get("SUMMARY") or not city:
            continue
        start = date(*map(int, first.groups()))
        end = date(*map(int, last.groups())) if last else None
        if end and "T" not in fields["DTEND"]:
            end -= timedelta(days=1)
        records.append({"@type":"Event", "@id":fields.get("UID"), "name":fields["SUMMARY"],
                        "startDate":start.isoformat(), "endDate":max(start, end).isoformat() if end else None,
                        "description":fields.get("DESCRIPTION"), "url":fields.get("URL"),
                        "eventStatus":{"CANCELLED":"EventCancelled", "CONFIRMED":"EventScheduled", "TENTATIVE":"EventTentative"}.get(fields.get("STATUS")),
                        "location":{"name":location, "address":{"addressLocality":city, "addressRegion":region, "addressCountry":"SA"}}})
    return records
