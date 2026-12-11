"""Add one verified event ID to the private register without logging it."""
import json
from pathlib import Path
import re
import sys

folder = Path(sys.argv[1])
identifier = Path(sys.argv[2]).read_text().strip()
events = json.loads((folder / "monitor-state.json").read_text())["events"]
if not re.fullmatch(r"[a-f0-9]{16}", identifier) or not any(event["id"] == identifier for event in events):
    raise SystemExit("Registration did not match an event")
path = folder / "participations.json"
registrations = json.loads(path.read_text()) if path.exists() else {}
registrations.setdefault(identifier, {})
path.write_text(json.dumps(registrations, ensure_ascii=False, indent=2) + "\n")
