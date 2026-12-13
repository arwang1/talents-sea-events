import json
from html.parser import HTMLParser
from pathlib import Path

from categories import DIGITAL, HR

PROFILES = json.loads(Path(__file__).with_name("event-profiles.json").read_text())
RECOMMENDATIONS = {
    HR: ("جناح", "التواصل مع جهات التوظيف والكفاءات، واستكشاف فرص التعاون في استقطاب المواهب وتطوير خدمات الموارد البشرية."),
    DIGITAL: ("حضور", "استكشاف التقنيات وتطبيقاتها في التوظيف وخدمات الموارد البشرية، وتقييم فرص التعاون مع مزوّدي الحلول."),
    "تقنيات الموارد البشرية": ("زيارة", "مقارنة أنظمة الموارد البشرية وتقييم فرص التكامل مع مزوّدي الحلول."),
    "استقطاب المواهب": ("حضور", "تبادل الخبرات مع فرق استقطاب المواهب ودراسة فرص التعاون."),
    "التوظيف والمسار المهني": ("جناح", "عرض خدمات التوظيف وبناء علاقات مع الباحثين عن عمل وأصحاب العمل."),
    "الجامعات والخريجون": ("شراكة", "بحث التعاون مع مراكز المهنة وتوسيع الوصول إلى الخريجين."),
    "الموارد البشرية": ("حضور", "التعرّف إلى احتياجات فرق الموارد البشرية وتقييم الفرص المهنية والتجارية."),
    "الذكاء الاصطناعي": ("حضور", "تقييم تطبيقات الذكاء الاصطناعي ذات الصلة بالتوظيف وتحليل المهارات."),
    "التحول الرقمي": ("زيارة", "استكشاف حلول رقمنة إجراءات التوظيف وفرص التكامل."),
    "ريادة الأعمال": ("زيارة", "التعرّف إلى شركات ناشئة قد تحتاج إلى خدمات توظيف أو شراكات."),
    "الشراكات": ("شراكة", "تقييم فرص التعاون مع الجهات المشاركة وفق احتياجاتها وأهدافها."),
}


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_summary(value):
    if not isinstance(value, str):
        return None
    parser = PlainText()
    parser.feed(value[:5000])
    text = " ".join(" ".join(parser.parts).split())
    if len(text) < 30:
        return None
    if len(text) <= 280:
        return text
    return text[:279].rsplit(" ", 1)[0] + "…"


def enrich(event, key=None, description=None):
    profile = PROFILES.get(key)
    if profile:
        event.update(profile)
        return event
    kind, opportunity = RECOMMENDATIONS.get(
        event.get("category"), ("حضور", "تقييم صلة الفعالية بأعمال تالنت سي بعد مراجعة البرنامج."))
    event.setdefault("participationType", kind)
    event.setdefault("value", opportunity)
    summary = plain_summary(description)
    if summary:
        event.update(summary=summary, summarySource=event["sourceUrl"])
    return event
