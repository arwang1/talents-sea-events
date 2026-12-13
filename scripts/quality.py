"""Track field-level verification and normalize public Arabic display values."""
import hashlib
import json
import re
from pathlib import Path

from registration import UNKNOWN
from translation import arabic_summary, mostly_arabic

REVIEWS = json.loads(Path(__file__).with_name("field-review.json").read_text())
DETAIL_ROUTES = {
    "a76f47a688f22080": ("https://onegiantleap.com/attend/2027-tickets",),
    "fdd2d0cdff48b1ba": ("https://onegiantleap.com/attend/2027-tickets",),
    "fe79909147baa5dc": ("https://www.terrapinn.com/exhibition/seamless-saudi-arabia/Venue.stm",),
    "323a50caed979ba4": ("https://www.idc.com/mea/events/become-a-sponsor/ai-leadership/",),
    "8a71a81b5b06a6f9": ("https://www.idc.com/mea/events/become-a-sponsor/cio-summits/",),
    "134bd5a506d01dcc": ("https://www.qu.edu.sa/en/events/hosting-ieee-mecom-2027-conference/",),
}
FIELDS = ("region", "city", "venue", "end", "registrationUrl")
PLACEHOLDER = re.compile(r"^(?:tba|tbc|to be announced|to be confirmed|غير معلن[ة]?|يُعلن لاحقاً)$", re.I)
VENUES = {
    "riyadh exhibition and convention center": "مركز الرياض للمعارض والمؤتمرات في ملهم",
    "riyadh exhibition and convention center - malham": "مركز الرياض للمعارض والمؤتمرات في ملهم",
    "riyadh front": "مركز واجهة الرياض للمعارض والمؤتمرات",
}


def finalize_quality(event, previous, geography):
    if event.get("region") or event.get("city"):
        region, city = geography(event.get("city"), event.get("region"))
        event["region"] = region
        event["city"] = city if not city or mostly_arabic(city) else None
    venue = event.get("venue")
    if venue:
        event["venue"] = VENUES.get(venue.casefold(), venue)
    review = REVIEWS.get(event["id"], {})
    if review.get("summary") and review.get("start") == event["start"]:
        event["summary"], event["summarySource"] = review["summary"], review["source"]
    original = event.get("summary")
    if original and not mostly_arabic(original):
        signature = hashlib.sha256(original.encode()).hexdigest()
        cached = (previous or {}).get("summary") if (previous or {}).get("summaryFingerprint") == signature else None
        event["summary"] = cached or arabic_summary(original)
        event["summaryFingerprint"] = signature
        event["summaryTranslation"] = "automatic" if event["summary"] else "pending"
    status = event.setdefault("fieldStatus", {})
    for field in FIELDS:
        value = event.get(field)
        if value and PLACEHOLDER.fullmatch(value.strip()):
            event[field] = None
            status[field] = "unannounced"
        elif value:
            status[field] = "confirmed"
        else:
            status.setdefault(field, "unverified")
    if event.get("registrationStatus") == UNKNOWN:
        status.setdefault("registrationStatus", "unverified")
    elif not event.get("registrationStale"):
        status["registrationStatus"] = "confirmed"
    old = previous or {}
    if review.get("scheduleStart") == event["start"]:
        event["previousSchedule"] = review["previousSchedule"]
    elif not event.get("provisional") and not old.get("provisional") and old.get("verifiedAt") and old.get("start") and (old["start"] != event["start"] or (
            old.get("end") and event.get("end") and old["end"] != event["end"])):
        event["previousSchedule"] = {"start":old["start"], "end":old.get("end")}
    elif old.get("previousSchedule"):
        event["previousSchedule"] = old["previousSchedule"]
    event.pop("governorate", None)
    return event
