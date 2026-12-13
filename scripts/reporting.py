"""Publish a limited events feed and render the private monitoring dashboard."""
import html
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from categories import canonical_category

PUBLIC_FIELDS = (
    "id", "name", "start", "end", "hijriDateLabel", "region", "city", "venue", "venueUrl", "sourceUrl", "source",
    "category", "priority", "summary", "summarySource", "value", "eventStatus",
    "registrationStatus", "registrationUrl", "registrationStale", "fieldStatus",
    "fieldSources", "verifiedAt", "stale", "previousSchedule", "provisional",
)
FIELD_KEYS = {"start", "end", "region", "city", "venue", "registrationUrl", "registrationStatus"}
SOURCE_STATES = {"checked": "مكتمل", "partial": "جزئي", "unavailable": "متعذّر"}


def public_feed(data):
    def public_event(item):
        event = {key: item[key] for key in PUBLIC_FIELDS if key in item}
        if "category" in event:
            event["category"] = canonical_category(event["category"], event.get("name") or "")
        for key in ("fieldStatus", "fieldSources"):
            if key in event:
                event[key] = {field: value for field, value in event[key].items() if field in FIELD_KEYS}
        if "fieldStatus" in event:
            event["fieldStatus"] = {field: ("unverified" if status == "unreachable" else status)
                                    for field, status in event["fieldStatus"].items()}
        if "previousSchedule" in event:
            event["previousSchedule"] = {field: event["previousSchedule"][field]
                                         for field in ("start", "end") if field in event["previousSchedule"]}
        return event
    return {"updatedAt": data["updatedAt"], "regions": data["regions"],
            "events": [public_event(item) for item in data["events"]],
            "archivedEvents": [public_event(item) for item in data.get("archivedEvents", [])]}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def cell(value):
    if value is None or value == "":
        return "—"
    return html.escape(" ".join(str(value).split())).replace("|", "&#124;").replace("\\", "&#92;")


def riyadh(value):
    return datetime.fromisoformat(value).astimezone(ZoneInfo("Asia/Riyadh")).strftime("%Y-%m-%d %H:%M") if value else None


def dashboard(data):
    sources = data.get("sources", [])
    counts = Counter(source["status"] for source in sources)
    lines = [
        "# إدارة رصد فعاليات تالنت سي", "",
        f"آخر تحديث بتوقيت الرياض **{cell(riyadh(data['updatedAt']))}**", "",
        f"المصادر **{len(sources)}** · مكتملة **{counts['checked']}** · جزئية **{counts['partial']}** · متعذرة **{counts['unavailable']}**", "",
        "## مصادر الرصد", "",
        "| المصدر | العنوان | حالة الفحص | آخر محاولة | آخر قراءة موثقة | المسارات البديلة | أسباب التعذر |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for source in sources:
        reasons = "؛ ".join(f"{error['reason']} ({error['url']})" for error in source.get("errors", []))
        values = (source["name"], source["url"], SOURCE_STATES.get(source["status"]), riyadh(source.get("checkedAt")),
                  riyadh(source.get("lastContentVerifiedAt")), " · ".join(source.get("alternatives", [])), reasons)
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    lines += ["", "## سجل التغييرات", "", "| التوقيت | الفعالية | المستجد |", "| --- | --- | --- |"]
    for change in sorted(data.get("changes", []), key=lambda row: row["at"], reverse=True):
        details = "؛ ".join(f"{item['field']}: {item.get('before') or '—'} ← {item.get('after') or '—'}" for item in change["fields"])
        values = (riyadh(change["at"]), change["name"], details or "فعالية جديدة")
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    search = data.get("search", {})
    last = search.get("previous", {})
    lines += [
        "", "## التقرير التقني", "",
        f"- حالة Brave في هذا التشغيل `{cell(search.get('status'))}`، الاستعلامات **{int(search.get('queries', 0))}**.",
        f"- آخر بحث فعلي محفوظ · **{cell(riyadh(last.get('completedAt') or search.get('completedAt')))}**.",
        "- [التقرير الكامل بصيغة JSON](monitor-state.json).",
        "- [مراجعة الرصد السابقة](monitoring-review.md).", "",
    ]
    if data.get("eventRejections"):
        lines += ["### أسباب استبعاد سجلات الفعاليات", "",
                  *[f"- {cell(reason)} · {count}" for reason, count in sorted(data["eventRejections"].items())], ""]
    if (search.get("audit") or last.get("audit")):
        lines += ["### نتائج التحقق من الروابط", "", "```json",
                  json.dumps(search.get("audit") or last["audit"], ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    mode, src, dest = sys.argv[1:]
    data = json.loads(Path(src).read_text())
    if mode == "public":
        write_json(Path(dest), public_feed(data))
    elif mode == "seed":
        public = json.loads(Path("site/data/events.json").read_text())
        data["events"] = public["events"]
        data["archivedEvents"] = public.get("archivedEvents", [])
        write_json(Path(dest), data)
    elif mode == "admin":
        Path(dest).write_text(dashboard(data))
    else:
        raise SystemExit("Unknown report format")
