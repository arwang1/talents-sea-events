"""Refresh the registration list in the private administration repository."""
import html
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def cell(value):
    return html.escape(" ".join(str(value or "—").split())).replace("|", "&#124;")


def render(registrations, events, today):
    rows = []
    for identifier, saved in registrations.items():
        live = events.get(identifier, {})
        snapshot = {field: live.get(field) or saved.get(field) for field in ("name", "start", "end", "city")}
        if live.get("start") and live["start"] != saved.get("start"):
            snapshot["end"] = live.get("end")
        snapshot["eventStatus"] = live.get("eventStatus") or saved.get("eventStatus")
        if not snapshot["name"]:
            raise ValueError("Registration needs a known event ID or a saved name")
        registrations[identifier] = snapshot
        start, end = snapshot["start"], snapshot["end"]
        remaining = "لم يحدد الموعد"
        if start:
            days = (date.fromisoformat(start) - today).days
            if days > 0:
                remaining = f"{days} أيام" if 3 <= days <= 10 else f"{days} يوم"
            elif days == 0:
                remaining = "اليوم"
            else:
                remaining = "جارية" if end and date.fromisoformat(end) >= today else "انتهت"
        if snapshot["eventStatus"] in {"ملغاة", "مؤجلة"}:
            remaining = snapshot["eventStatus"]
        dates = f"{start} – {end}" if start and end and start != end else start
        rows.append((start or "9999", snapshot["name"], dates, snapshot["city"], remaining))

    output = [
        "# سجل مشاركات تالنت سي", "",
        "هذا سجل خاص بالفعاليات التي أكد الفريق التسجيل فيها.", "",
        "| الفعالية | التاريخ | المدينة | حالة مشاركتنا | المدة المتبقية |",
        "| --- | --- | --- | --- | --- |",
    ]
    for _, name, dates, city, remaining in sorted(rows, key=lambda row: row[:2]):
        output.append("| " + " | ".join(map(cell, (name, dates, city, "🟢 تم التسجيل", remaining))) + " |")
    if rows:
        output += ["", f"تاريخ احتساب المدة بتوقيت الرياض: **{today.isoformat()}**."]
    else:
        output += ["", "لا توجد مشاركات مؤكدة مسجلة حالياً."]
    return "\n".join(output) + "\n"


def main(folder):
    entries_path = folder / "participations.json"
    registrations = json.loads(entries_path.read_text()) if entries_path.exists() else {}
    if not isinstance(registrations, dict):
        raise ValueError("Registrations must be indexed by event ID")
    monitored = json.loads((folder / "monitor-state.json").read_text())
    events = {event["id"]: event for event in monitored["events"]}
    today = datetime.now(ZoneInfo("Asia/Riyadh")).date()
    report = render(registrations, events, today)
    entries_path.write_text(json.dumps(registrations, ensure_ascii=False, indent=2) + "\n")
    (folder / "participations.md").write_text(report)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit("Could not refresh the private participation register") from None
