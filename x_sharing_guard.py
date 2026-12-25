"""X-only credit guard. State is isolated from Blogger on x-sharing-state."""
import base64
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from urllib.parse import quote
import requests

LIMIT = 15
THRESHOLD = 0.85
LOOKBACK = timedelta(hours=72)
STATE_BRANCH = "x-sharing-state"
STATE_PATH = "x_publication_ledger.json"

def now_utc():
    return datetime.now(timezone.utc)

def reset_window(now):
    now = now.astimezone(timezone.utc)
    boundary = now.replace(hour=12, minute=0, second=0, microsecond=0)
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary, boundary + timedelta(days=1)

def words(value):
    return re.findall(r"[a-z0-9]+", value.lower())

def similarity(a, b):
    # Token overlap plus ordered character similarity. No paid API calls.
    x, y = words(a), words(b)
    if not x or not y:
        return 0.0
    xs, ys = set(x), set(y)
    dice = 2 * len(xs & ys) / (len(xs) + len(ys))
    ordered = SequenceMatcher(None, " ".join(x), " ".join(y)).ratio()
    return max(dice, ordered)

def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def decision(records, post_id, title, now):
    start, end = reset_window(now)
    active = [r for r in records if r.get("status") in {"reserved", "published", "uncertain"}]
    if any(r.get("post_id") == post_id for r in active):
        return "SKIPPED_DUPLICATE", 1.0
    recent = [r for r in active if now - LOOKBACK <= parse_time(r["at"]) <= now]
    score = max((similarity(title, r.get("title", "")) for r in recent), default=0.0)
    if score >= THRESHOLD:
        return "SKIPPED_SIMILAR", score
    current = [r for r in active if start <= parse_time(r["at"]) < end]
    if len(current) >= LIMIT:
        return "SKIPPED_DAILY_LIMIT", score
    return "APPROVED", score

class Ledger:
    def __init__(self):
        repo = os.environ["GITHUB_REPOSITORY"]
        self.url = f"https://api.github.com/repos/{repo}/contents/{STATE_PATH}"
        self.headers = {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}

    def read(self):
        r = requests.get(self.url, params={"ref": STATE_BRANCH}, headers=self.headers, timeout=20)
        r.raise_for_status()
        data = r.json()
        return json.loads(base64.b64decode(data["content"])), data["sha"]

    def write(self, data, sha):
        payload = {"message": "Update X publication ledger", "branch": STATE_BRANCH,
                   "sha": sha, "content": base64.b64encode(json.dumps(data, ensure_ascii=False, indent=2).encode()).decode()}
        return requests.put(self.url, headers=self.headers, json=payload, timeout=20)

    def reserve(self, post_id, title, article_url):
        for _ in range(8):
            data, sha = self.read()
            now = now_utc()
            result, score = decision(data["records"], post_id, title, now)
            if result != "APPROVED":
                return result, score
            data["records"].append({"post_id": post_id, "title": title, "url": article_url,
                                    "at": now.isoformat(), "status": "reserved"})
            response = self.write(data, sha)
            if response.status_code in (409, 422):
                time.sleep(.5)
                continue
            response.raise_for_status()
            return result, score
        raise RuntimeError("X ledger contention: no X request sent")

    def finish(self, post_id, status, tweet_id=""):
        for _ in range(8):
            data, sha = self.read()
            matches = [r for r in data["records"] if r.get("post_id") == post_id and r.get("status") == "reserved"]
            if len(matches) != 1:
                raise RuntimeError("X reservation missing or already finalized")
            matches[0]["status"] = status
            matches[0]["tweet_id"] = tweet_id
            matches[0]["finished_at"] = now_utc().isoformat()
            response = self.write(data, sha)
            if response.status_code in (409, 422):
                time.sleep(.5)
                continue
            response.raise_for_status()
            return
        raise RuntimeError("X outcome could not be persisted; reservation remains blocking")

def self_test():
    from datetime import datetime
    n = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    assert reset_window(n)[0] == n
    assert reset_window(n - timedelta(seconds=1))[0] == n - timedelta(days=1)
    assert similarity("Chelsea prepare Osimhen offer", "Chelsea prepare Osimhen offer") == 1
    assert decision([], "1", "Chelsea confirm lineup", n)[0] == "APPROVED"
    n += timedelta(hours=2)  # keep all 15 sample posts after the 12:00 UTC daily reset
    rows = [{"post_id":str(i),"title":"Story "+str(i),"at":(n-timedelta(minutes=3*i)).isoformat(),"status":"published"} for i in range(15)]
    assert decision(rows, "0", "different", n)[0] == "SKIPPED_DUPLICATE"
    assert decision(rows, "16", "completely unrelated topic", n)[0] == "SKIPPED_DAILY_LIMIT"
    # Distinct articles may share immediately, including in the same second.
    assert decision(rows[:1], "16", "completely unrelated topic", n)[0] == "APPROVED"
    assert decision(rows[:1], "17", "completely unrelated topic", n+timedelta(seconds=1))[0] == "APPROVED"
    assert decision(rows[:1], "17", rows[0]["title"], n)[0] == "SKIPPED_SIMILAR"
    print("X sharing guard self-test passed")

if __name__ == "__main__":
    self_test()
