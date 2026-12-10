import re

OPEN = "مفتوح"
CLOSED = "مغلق"
PENDING = "لم يبدأ"
UNKNOWN = "لم يُعلن عنه"
NOT_REQUIRED = "لا يتطلب التسجيل"
STATUSES = {OPEN, CLOSED, PENDING, UNKNOWN, NOT_REQUIRED}

# Match explicit notices before promotional buttons and independently of event status.
NOTICES = (
    (NOT_REQUIRED, r"no registration (?:is )?(?:required|needed)|registration (?:is )?not (?:required|needed)|لا يتطلب (?:الحضور )?التسجيل|بدون تسجيل(?: مسبق)?|لا يلزم التسجيل"),
    (CLOSED, r"(?:registration|ticket sales|booking)\s+(?:(?:is|has)\s+)?(?:closed|ended|sold out)\b|(?:انته[ىي]|اغلق|أغلق|أُغلق)\s+التسجيل|التسجيل\s+(?:مغلق|منته[يٍ])|نفدت التذاكر"),
    (PENDING, r"(?:registration|ticket sales)\s+(?:opens?\s+(?:on|soon)|(?:will\s+)?open\s+soon|not yet open)|(?:يتاح|يفتح)\s+التسجيل\s+قريب[اً]*|التسجيل\s+(?:قريبا|قريباً|لم يبدأ)|سيفتح التسجيل|يبدأ التسجيل (?:في|يوم)"),
    (OPEN, r"(?:registration|booking)\s+(?:(?:is\s+)?(?:now\s+)?open)\b|التسجيل\s+(?:متاح|مفتوح)(?:\s+الآن)?"),
)
CTA = re.compile(r"^\s*(?:register now|register for|book your|buy tickets|get your (?:free|vip|priority) pass|سج[ّ]?ل الآن|احجز الآن)", re.I)


def normalized_status(value):
    return value if value in STATUSES else UNKNOWN


def read_status(page, offers, today, day, safe_url, ticket=None):
    links = [link for link, label in page.links if CTA.search(label)]
    offer_urls = [url for offer in offers if (url := safe_url(offer.get("url")))]
    route = ticket or next(iter(links + offer_urls), None)
    notices = [" ".join(text.split()) for text in page.registration_text]
    for state, pattern in NOTICES:
        if any(re.search(pattern, notice, re.I) for notice in notices):
            return route, state

    states = []
    for offer in offers:
        starts = day(offer.get("validFrom") or offer.get("availabilityStarts"))
        ends = day(offer.get("validThrough") or offer.get("availabilityEnds") or offer.get("priceValidUntil"))
        stock = str(offer.get("availability", "")).rstrip("/").rsplit("/", 1)[-1]
        if (starts and starts > today):
            states.append(PENDING)
        elif (ends and ends < today) or stock in {"SoldOut", "OutOfStock", "Discontinued"}:
            states.append(CLOSED)
        elif stock in {"InStock", "LimitedAvailability", "OnlineOnly"} or (starts and starts <= today and route):
            states.append(OPEN)
        else:
            states.append(UNKNOWN)
    if OPEN in states:
        return route, OPEN
    # A closed or future ticket tier alone is conclusive only when all tiers agree.
    if states and all(state == CLOSED for state in states):
        return route, CLOSED
    if states and all(state in {PENDING, CLOSED} for state in states) and PENDING in states:
        return route, PENDING
    return route, OPEN if links else UNKNOWN
