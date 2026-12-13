"""Keep completed editions separate from the active monitoring queue."""
import hashlib
from datetime import date

NON_HELD = {"ملغاة", "مؤجلة", "نُقلت إلى الإنترنت"}


def finished(event, today):
    return (event.get("end") or event["start"]) < today.isoformat()


def edition_id(event, previous, today):
    """Keep the original ID for reschedules; mint an ID for a later edition."""
    if previous and finished(previous, today) and event["start"] > (previous.get("end") or previous["start"]):
        gap = date.fromisoformat(event["start"]) - date.fromisoformat(previous["start"])
        if gap.days >= 60:
            fingerprint = f'{event["id"]}|edition|{event["start"][:4]}'
            if event["start"][:4] == previous["start"][:4]:
                fingerprint += "|" + event["start"]
            return hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
    return event["id"]


def archive_events(seeds, saved, known, latest, excluded, today, eligible):
    records = {event["id"]: event for event in [*seeds, *saved]}
    for event in known.values():
        identifier = event["id"]
        if identifier in latest or identifier in excluded:
            continue
        if finished(event, today) and not event.get("provisional") and event.get("eventStatus") not in NON_HELD and eligible(event):
            records[identifier] = event
    return sorted(
        (event for event in records.values() if event["id"] not in latest),
        key=lambda event: (event["start"], event["name"]), reverse=True,
    )
