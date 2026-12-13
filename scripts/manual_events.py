"""Load public event metadata explicitly approved by a repository maintainer."""
import hashlib
import json
import re
from datetime import date

from categories import canonical_category
from registration import STATUSES

REQUIRED = {"id", "publish", "name", "organizer", "start", "region", "category", "summary", "evidence"}
OPTIONAL = {"end", "city", "venue", "governorate", "registrationStatus", "eventStatus", "priority", "value", "registrationUrl"}
EVIDENCE = {"official-invitation": "دعوة رسمية اعتمدها مالك الموقع",
            "organizer-email": "إعلان من المنظم اعتمده مالك الموقع"}
STATES = {"مجدولة", "مؤجلة", "ملغاة", "أُعيدت جدولتها", "غير معلنة"}
PRIVATE_CONTENT = re.compile(r"https?://|www\.|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\+?[\d٠-٩][ .()-]*){8,}", re.I)


def load_manual(path, today, regions, topics):
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ValueError("ملف الاعتماد اليدوي ليس JSON صالحاً") from None
    if not isinstance(raw, list) or len(raw) > 300:
        raise ValueError("يجب أن يحتوي ملف الاعتماد على قائمة فعاليات صالحة")
    records, identifiers = [], set()
    for index, item in enumerate(raw, 1):
        try:
            if not isinstance(item, dict) or REQUIRED - item.keys() or item.keys() - (REQUIRED | OPTIONAL):
                raise ValueError
            if item["publish"] is not True:
                raise ValueError
            slug = item["id"]
            if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,79}", slug) or slug in identifiers:
                raise ValueError
            registration_url = item.get("registrationUrl")
            if "registrationUrl" in item and (not isinstance(registration_url, str) or not re.fullmatch(
                    r"https://jadarat\.sa/JobFairDetails\?JobFairID=[A-Za-z0-9_-]{1,80}={0,2}", registration_url)):
                raise ValueError
            for field in REQUIRED - {"publish"} | (OPTIONAL - {"registrationUrl"}):
                if field not in item:
                    continue
                value = item[field]
                if not isinstance(value, str) or not value.strip() or len(value) > 450 or "<" in value or (field not in {"start", "end"} and PRIVATE_CONTENT.search(value)):
                    raise ValueError
            topic = canonical_category(item["category"])
            if item["region"] not in regions or topic not in topics or item["evidence"] not in EVIDENCE:
                raise ValueError
            start = date.fromisoformat(item["start"])
            end = date.fromisoformat(item["end"]) if "end" in item else None
            if end and end < start:
                raise ValueError
            registration = item.get("registrationStatus", "لم يُعلن عنه")
            status = item.get("eventStatus", "غير معلنة")
            priority = item.get("priority", "متوسطة")
            if registration not in STATUSES or status not in STATES or priority not in {"عالية جداً", "عالية", "متوسطة", "منخفضة"}:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"السجل اليدوي رقم {index} غير صالح للنشر") from None
        identifiers.add(slug)
        if (end or start) < today:
            continue
        identifier = hashlib.sha256(("manual|" + slug).encode()).hexdigest()[:16]
        records.append({"id":identifier, "name":item["name"], "start":start.isoformat(),
                        "end":end.isoformat() if end else None, "region":item["region"], "city":item.get("city"),
                        "governorate":item.get("governorate"), "venue":item.get("venue"), "category":topic,
                        "registrationStatus":registration, "registrationUrl":registration_url, "eventStatus":status,
                        "source":item["organizer"] + " · " + EVIDENCE[item["evidence"]], "sourceUrl":registration_url,
                        "summary":item["summary"], "summarySource":registration_url, "priority":priority,
                        "value":item.get("value"), "manual":True})
        if registration_url:
            records[-1]["fieldSources"] = dict.fromkeys(("start", "end", "venue", "registrationUrl", "registrationStatus"), registration_url)
    return records
