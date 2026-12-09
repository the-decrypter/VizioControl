"""Publish only the total number of distinct active Community Pro accounts."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://nyc.cloud.appwrite.io/v1"
PROJECT = "6b18aab900033a5bf9f9"
ROUTES = {"sharing", "donation"}


def count():
    key = os.environ["APPWRITE_SUPPORTER_READ_KEY"]
    headers = {"X-Appwrite-Project": PROJECT, "X-Appwrite-Key": key}
    seen = set()
    supporters = set()
    cursor = None
    while True:
        queries = [{"method": "limit", "values": [100]}, {"method": "orderAsc", "attribute": "$id"}]
        if cursor:
            queries.append({"method": "cursorAfter", "values": [cursor]})
        params = urlencode([("queries[]", json.dumps(query)) for query in queries])
        with urlopen(Request(f"{ENDPOINT}/users?{params}", headers=headers), timeout=15) as response:
            users = json.load(response)["users"]
        if not users:
            return len(supporters)
        for user in users:
            ident = user["$id"]
            if ident in seen:
                raise RuntimeError("Appwrite returned a duplicate page.")
            seen.add(ident)
            if user["status"] and user["prefs"].get("supporter") in ROUTES:
                supporters.add(ident)
        cursor = users[-1]["$id"]
        if len(users) < 100:
            return len(supporters)


if __name__ == "__main__":
    (ROOT / "docs" / "supporters.json").write_text(json.dumps({"total": count()}) + "\n", encoding="utf-8")
