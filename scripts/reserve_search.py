"""Reserve one search batch per UTC day before making any billable requests."""
import json
from datetime import datetime, timezone
from pathlib import Path

BATCH_LIMIT = 30
MONTH_LIMIT = 930
LEDGER = Path(__file__).with_name("search-usage.json")


def reserve(ledger, today):
    state = json.loads(ledger.read_text()) if ledger.exists() else {}
    month = today[:7]
    if state.get("month") != month:
        state = {"month":month, "reserved":0, "lastDay":None}
    if state["lastDay"] == today or state["reserved"] + BATCH_LIMIT > MONTH_LIMIT:
        return False
    state["lastDay"] = today
    state["reserved"] += BATCH_LIMIT
    ledger.write_text(json.dumps(state, indent=2) + "\n")
    return True


if __name__ == "__main__":
    print("true" if reserve(LEDGER, datetime.now(timezone.utc).date().isoformat()) else "false")
