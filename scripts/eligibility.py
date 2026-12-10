"""Decide whether an announced event offers a relevant in-person opportunity."""
import re

from editorial import plain_summary

EDUCATION_TITLE = re.compile(
    r"^(?:launch of (?:the )?)?(?:(?:training |educational |career guidance )?(?:program(?:me)?|course|bootcamp|webinar)\b"
    r"|(?:انطلاق |إطلاق |اعلان |إعلان عن )?(?:برنامج|دورة|معسكر|ويبينار)(?:\s|$))", re.I
)
BUSINESS_EVENT = re.compile(
    r"\b(?:career fair|career day|career week|job fair|trade show|exhibition|conference|summit|expo)\b"
    r"|أسبوع المهن|معرض (?:التوظيف|المهن|الوظائف)|ملتقى (?:التوظيف|المهن)|مؤتمر|قمة", re.I
)
COMPANY_ACCESS = re.compile(
    r"\b(?:exhibit(?:or|ors|ing)?|book a stand|sponsorship|employer registration|industry partners|b2b matchmaking)\b"
    r"|جناح|رعاية|تسجيل المنشآت|تسجيل الشركات|فرص الشراكة|الجهات المشاركة|بمشاركة جهات التوظيف", re.I
)
ONLINE_ONLY = re.compile(
    r"\b(?:online only|fully virtual|held online|virtual (?:event|conference|summit|workshop)|online (?:event|workshop|webinar))\b"
    r"|(?:تقام|يقام|يعقد|يُعقد|ينفذ|يقدم|يُقدم|تُقدم|الحضور|التدريب|برنامج تدريبي|ورشة عمل)\s+عن\s+ب[ُـ]?عد|إلكترونيًا فقط", re.I
)
HYBRID = re.compile(r"\bhybrid\b|هجين|حضوري(?:اً|ًا)?\s+(?:و|أو)\s*عن\s+ب[ُـ]?عد", re.I)


def participation_mode(item, location, title, description):
    """Prefer explicit organizer metadata to wording in an announcement."""
    raw = item.get("eventAttendanceMode") or []
    modes = {str(value).rsplit("/", 1)[-1] for value in (raw if isinstance(raw, list) else [raw])}
    if "MixedEventAttendanceMode" in modes or {"OfflineEventAttendanceMode", "OnlineEventAttendanceMode"} <= modes:
        return "hybrid"
    if "OfflineEventAttendanceMode" in modes:
        return "inPerson"
    if "OnlineEventAttendanceMode" in modes:
        return "online"
    types = {str(place.get("@type", "")).rsplit("/", 1)[-1]
             for place in (item.get("location") if isinstance(item.get("location"), list) else [location])
             if isinstance(place, dict)}
    if "VirtualLocation" in types:
        return "hybrid" if location.get("address") else "online"
    text = f"{title} {plain_summary(description) or ''}"
    if HYBRID.search(text):
        return "hybrid"
    if ONLINE_ONLY.search(text):
        return "online"
    if location.get("address") or location.get("name"):
        return "inPerson"
    return None


def exclusion(event, review=None):
    if review and review.get("start") == event["start"] and review.get("exclude"):
        return review["exclude"]
    if event.get("attendanceMode") == "online" or event.get("eventStatus") == "نُقلت إلى الإنترنت":
        return "عن بُعد فقط"
    name = event["name"].strip()
    if EDUCATION_TITLE.search(name) and not BUSINESS_EVENT.search(name) and not event.get("companyAccess"):
        if not COMPANY_ACCESS.search(event.get("summary") or ""):
            return "تدريب أو إرشاد فردي دون مشاركة مؤسسية موثقة"
    return None
