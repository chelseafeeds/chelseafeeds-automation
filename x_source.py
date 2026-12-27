#!/usr/bin/env python3
"""Reporter accounts on X used as story leads, e.g. Fabrizio Romano.

A post is only a lead. Its headline is searched on the web, and matching publisher
articles are attached so the writer has real detail to work from. A post with no
matching coverage yet is kept and searched again on later runs for 24 hours.

Posts are read through the official X API, which charges for each post read. Costs are
held down by asking only for Chelsea posts newer than the last one seen, waiting at
least MIN_GAP between reads and stopping at DAILY_READS posts a day.
Photos attached to posts are not used: they usually belong to photo agencies.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import feedparser
import requests

import collect_news as c
import publisher_sources as p
from x_sharing_guard import RESET_HOUR_UTC
from story_dedupe import NOT_PEOPLE, people, plain, title_terms

ACCOUNTS = {"FabrizioRomano": "Fabrizio Romano on X"}
SEARCH_URL = "https://api.x.com/2/tweets/search/recent"
MIN_GAP = timedelta(minutes=20)
DAILY_READS = max(0, int(os.getenv("X_SOURCE_DAILY_READS", "40")))
PAGE = 10  # the smallest page the API allows
MAX_SUPPORT = 4
KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
REPRINTS = {"msn.com", "aol.com", "aol.co.uk", "x.com", "twitter.com", "facebook.com", "youtube.com", "chelseafeeds.com"}
ADVERT = re.compile(r"#ad\b|#sponsored|\bsponsored\b|\bpromo code\b|\bbetting\b|\bgiveaway\b", re.I)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ChelseaFeedsSourceDiscovery/2.0)"}


def cursor_id(account):
    return "x-source-" + account.lower()


def limit_day(when):
    """The daily limit restarts at 6am in Lagos, like the X sharing limit."""
    return (when - timedelta(hours=RESET_HOUR_UTC)).date().isoformat()


def is_x(url):
    return c.matches(c.domain(url), {"x.com", "twitter.com"})


def clean_post(text):
    """Post text without links, emoji, hashtag signs or handles' @ signs."""
    text = re.sub(r"https?://\S+", " ", str(text or "").replace("&amp;", "&"))
    text = re.sub(r"[#@](?=\w)", "", text)
    text = re.sub(r"[^\w\s.,:;!?'\"’‘“”£€$%&()/+–—-]", " ", text)
    lines = [re.sub(r"\s+", " ", line).strip(" -–—") for line in text.splitlines()]
    return "\n".join(line for line in lines if re.search(r"\w", line))


def headline(text):
    """Opening sentence of a cleaned post, extended until it names Chelsea."""
    title = ""
    for part in re.split(r"\n+|(?<=[.!?])\s+", text):
        title = (title + " " + part).strip()
        if len(title) >= 25 and "chelsea" in title.lower():
            break
    title = re.sub(r"^(?:exclusive|breaking|official|confirmed|understand)\s*[:,–—-]*\s*", "", title, flags=re.I)
    if len(title) > 180:
        title = title[:180].rsplit(" ", 1)[0]
    title = title.strip(" ,;:")
    return title if "chelsea" in title.lower() else "Chelsea: " + title


def about_chelsea(text):
    """Chelsea must be part of the news itself, not one line in a list of results."""
    text = re.sub(r"\d+\s*[-–]\s*\d+\s+(?:vs?\.?|against)\s+chelsea\b", " ", text, flags=re.I)
    found = re.search(r"\bchelsea\b|\bcfc\b", text, re.I)
    return bool(found) and found.start() <= 200


def to_observation(post, account):
    text = clean_post(post.get("text"))
    if len(text) < 40 or ADVERT.search(str(post.get("text"))) or not about_chelsea(text):
        return None
    try:
        published = datetime.fromisoformat(post["created_at"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    return c.observation(headline(text), text, f"https://x.com/{account}/status/{post['id']}",
                         "X: @" + account, ACCOUNTS[account], published)


def read_account(account, history, client):
    """New Chelsea posts from one account, within the spending limits."""
    events = history.setdefault("events", {})
    state = events.get(cursor_id(account)) or {}
    stamp = c.now()
    today = limit_day(stamp)
    used = int(state.get("reads_today") or 0) if state.get("reads_day") == today else 0
    row = {"source": "X @" + account, "url": "https://x.com/" + account, "status": "skipped", "entries_received": 0,
           "observations_collected": 0, "posts_read_today": used, "error": None}
    last = str(state.get("last_poll_at") or "")
    if last and stamp - datetime.fromisoformat(last) < MIN_GAP:
        row["error"] = "Checked a few minutes ago"
        return [], row
    if used + PAGE > DAILY_READS:
        row["error"] = "Daily read limit reached"
        return [], row
    params = {"query": f"from:{account} (chelsea OR cfc OR #cfc) -is:retweet -is:reply", "max_results": PAGE,
              "tweet.fields": "created_at"}
    since = datetime.fromisoformat(last) if last else None
    if state.get("since_id") and since and stamp - since < timedelta(days=5):
        params["since_id"] = state["since_id"]
    else:
        params["start_time"] = (stamp - timedelta(hours=c.MAX_AGE_HOURS - 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    posts = []
    try:
        response = client.get(SEARCH_URL, params=params, timeout=c.TIMEOUT)
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code} {response.text[:200]}")
        posts = response.json().get("data") or []
        row["status"] = "success" if posts else "empty"
    except Exception as exc:
        row["status"], row["error"] = "failed", f"{type(exc).__name__}: {str(exc)[:260]}"
        logging.warning("X @%s: %s", account, row["error"])
    newest = max([int(x["id"]) for x in posts] + [int(state.get("since_id") or 0)])
    row["entries_received"], row["posts_read_today"] = len(posts), used + len(posts)
    # The bookkeeping lives beside the stories so every run, on any machine, shares it.
    events[cursor_id(account)] = {"event_id": cursor_id(account), "title": "", "status": "source_cursor",
        "first_seen_at": state.get("first_seen_at") or stamp.isoformat(), "last_seen_at": stamp.isoformat(),
        "last_poll_at": stamp.isoformat(), "since_id": str(newest) if newest else "", "reads_day": today,
        "reads_today": used + len(posts), "publisher_domains": [], "last_observation_count": 0}
    found = [x for x in (to_observation(post, account) for post in posts) if x]
    row["observations_collected"] = len(found)
    return found, row


def waiting_posts(history):
    """Earlier posts that still have no publisher coverage attached."""
    waiting = []
    for event in history.get("events", {}).values():
        if not isinstance(event, dict) or event.get("status", "observed_not_processed") != "observed_not_processed":
            continue
        seen = (event.get("candidate_snapshot") or {}).get("source_observations") or []
        if seen and all(is_x(x.get("url", "")) for x in seen) and about_chelsea(seen[0].get("summary", "")):
            when = c.parse_observation_datetime(seen[0])
            if when and c.now() - when < timedelta(hours=c.MAX_AGE_HOURS):
                waiting.append(dict(seen[0]))
    return waiting


def search_terms(post):
    """(names the coverage must mention, web search query)"""
    names = [f"{' '.join(first)} {last}" for last, first in people(post["title"], post["summary"]).items()
             if last != "romano" and len(first) == 1][:2]
    if not names:  # players known by one name, or named by surname only
        words = re.findall(r"(?<=[a-z,:] )[A-Z][A-Za-z'-]{4,}", plain(post["title"]))
        names = [w.lower() for w in words if w.lower() not in NOT_PEOPLE][:1]
    if names:
        return names, "Chelsea " + names[0]
    words = [w for w in re.findall(r"[A-Za-z]+", plain(post["title"])) if title_terms(w)]
    return [], "Chelsea " + " ".join(words[:5])


def supports(post, title, summary, names):
    """How closely an article matches the post; 0 means it is a different story."""
    if "chelsea" not in plain(title + " " + summary).lower() or re.search(r"\blive\b\s*:|\blive updates\b|\blive blog\b", title, re.I):
        return 0
    shared = title_terms(post["title"] + " " + post["summary"]) & title_terms(title + " " + summary)
    if names:
        surname = re.escape(names[0].split()[-1])
        if not re.search(rf"\b{surname}\b", plain(title).lower()):
            return 0
        shared -= title_terms(" ".join(names))
        return len(shared)
    return len(shared) if len(shared) >= 4 else 0


def find_coverage(post):
    """Fresh publisher articles about the post, closest match and strongest publishers first."""
    names, query = search_terms(post)
    response = requests.get("https://www.bing.com/news/search?q=" + quote_plus(query) + "&format=rss",
                            timeout=c.TIMEOUT, headers=HEADERS)
    response.raise_for_status()
    found = {}
    for entry in feedparser.parse(response.content).entries[:25]:
        title, summary = c.textval(entry.get("title")), c.textval(entry.get("summary", ""))
        link, published = p.article_url(entry.get("link", "")), c.parse_date(entry)
        site = p.base_domain(link) if link else ""
        if not site or site in found or c.matches(site, REPRINTS) or not (closeness := supports(post, title, summary, names)):
            continue
        item = c.observation(title, summary, link, "Search for X post", site, published)
        if item:
            found[site] = dict(item, story_type=post["story_type"], team_scope=post["team_scope"], match_strength=closeness)
    rank = {"official_domain": 0, "established_domain": 1}
    return sorted(found.values(), key=lambda x: (-min(x["match_strength"], 3), rank.get(x["publisher_type"], 2)))[:MAX_SUPPORT]


def build_group(post, coverage):
    """One story holding the post and its coverage. The post's own link identifies it."""
    group = c.cluster([post])[0]
    rows = [post] + coverage
    group.update(source_observations=rows, source_urls=sorted({x["url"] for x in rows}),
                 publisher_domains=sorted({x["publisher_domain"] for x in rows}),
                 source_feeds=sorted({x["source_feed"] for x in rows}), observation_count=len(rows))
    group["publisher_count"] = len(group["publisher_domains"])
    if coverage:
        group["corroboration_status"] = "multiple_publishers_observed_independence_not_proven"
    return group


def discover(history, client=None):
    """Returns (story groups, source reports). Never stops the wider collection."""
    if client is None and all(os.getenv(key, "").strip() for key in KEYS):
        from requests_oauthlib import OAuth1Session
        client = OAuth1Session(os.environ["X_API_KEY"].strip(), client_secret=os.environ["X_API_SECRET"].strip(),
                               resource_owner_key=os.environ["X_ACCESS_TOKEN"].strip(),
                               resource_owner_secret=os.environ["X_ACCESS_TOKEN_SECRET"].strip())
    posts, rows = waiting_posts(history), []
    for account in ACCOUNTS:
        if client is None:
            rows.append({"source": "X @" + account, "status": "skipped", "error": "X keys are not available to this step"})
            continue
        found, row = read_account(account, history, client)
        posts += found
        rows.append(row)
    groups, seen = [], set()
    for post in posts:
        if post["url"] in seen:
            continue
        seen.add(post["url"])
        try:
            coverage = find_coverage(post)
        except Exception as exc:
            logging.warning("Coverage search failed: %s", type(exc).__name__)
            coverage = []
        logging.info("X_LEAD %s coverage=%s headline=%s", post["url"], [x["publisher_domain"] for x in coverage], post["title"][:110])
        groups.append(build_group(post, coverage))
    if rows:
        rows[0].update(leads=len(groups), leads_with_coverage=sum(1 for g in groups if g["observation_count"] > 1))
    return groups, rows


def self_test():
    stamp = c.now()
    iso = lambda hours: (stamp - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    raw = "🚨🔵 EXCLUSIVE: Chelsea have opened talks to sign Jérémy Jacquet from Rennes.\n\nPersonal terms discussed. #CFC https://t.co/abc"
    assert headline(clean_post(raw)) == "Chelsea have opened talks to sign Jérémy Jacquet from Rennes."
    assert not about_chelsea("Aston Villa’s last 13 Premier League games\n2-0 vs Leeds\n2-0 vs Chelsea")
    late = clean_post("Understand the deal is close! Jackson to leave Chelsea in January, fee agreed.")
    assert "Chelsea" in headline(late)

    class Reply:
        def __init__(self, code, data=None, content=b""):
            self.status_code, self._data, self.content, self.text = code, data, content, "no credits"
        def json(self): return self._data
        def raise_for_status(self): pass

    class Client:
        def __init__(self, reply): self.reply, self.calls = reply, []
        def get(self, url, params=None, timeout=None):
            self.calls.append(params)
            return self.reply

    posts = {"data": [{"id": "1002", "text": raw, "created_at": iso(1)},
                      {"id": "1001", "text": "Chelsea fans, get your bonus with my promo code today, betting offer! #ad", "created_at": iso(2)}]}
    when = stamp.strftime("%a, %d %b %Y %H:%M:%S GMT")
    item = lambda link, title, text: f"<item><title>{title}</title><link>{link}</link><description>{text}</description><pubDate>{when}</pubDate></item>"
    feed = ("<rss><channel>" + item("https://www.goal.com/a", "Chelsea open Jacquet talks with Rennes", "Chelsea want to sign the defender")
            + item("https://www.skysports.com/b", "Jacquet: Chelsea in talks to sign Rennes defender", "Talks opened")
            + item("https://www.mirror.co.uk/l", "Transfer news LIVE: Chelsea open Jacquet talks; Arsenal bid", "Chelsea sign talks")
            + item("https://www.msn.com/c", "Chelsea open Jacquet talks with Rennes", "Chelsea sign talks")
            + item("https://www.bbc.co.uk/d", "Chelsea beat Coventry to go second", "Palmer scored for Chelsea") + "</channel></rss>").encode()
    original = requests.get
    try:
        requests.get = lambda url, **_: Reply(200, content=feed)
        history, client = {"events": {}}, Client(Reply(200, posts))
        groups, rows = discover(history, client)
        assert len(groups) == 1 and rows[0]["posts_read_today"] == 2, rows
        assert groups[0]["publisher_domains"] == ["goal.com", "skysports.com", "x.com"], groups[0]["publisher_domains"]
        assert groups[0]["title"].startswith("Chelsea have opened talks")
        # Read again at once: no paid request. Later: only posts newer than the last one.
        discover(history, client)
        assert len(client.calls) == 1
        state = history["events"][cursor_id("FabrizioRomano")]
        state["last_poll_at"] = (stamp - timedelta(hours=1)).isoformat()
        discover(history, client)
        assert client.calls[-1]["since_id"] == "1002" and "start_time" not in client.calls[-1]
        # Daily cap stops paid reads.
        state = history["events"][cursor_id("FabrizioRomano")]
        state.update(last_poll_at=(stamp - timedelta(hours=1)).isoformat(), reads_today=DAILY_READS, reads_day=limit_day(c.now()))
        before = len(client.calls)
        discover(history, client)
        assert len(client.calls) == before
        # The bookkeeping survives a history save and is never treated as a story.
        saved = c.update_history(groups, history)
        assert saved["events"][cursor_id("FabrizioRomano")]["since_id"] == "1002"
        assert all(x["event_id"] != cursor_id("FabrizioRomano") for x in c.filter_pending_candidates([], saved))
        from persist_history import merge_histories
        merged = merge_histories(saved, {"events": {}})["events"][cursor_id("FabrizioRomano")]
        assert merged["since_id"] == "1002" and merged["status"] == "source_cursor"
        # A post without coverage waits, then is searched again without another paid read.
        requests.get = lambda url, **_: Reply(200, content=b"<rss><channel></channel></rss>")
        alone, _ = discover({"events": {}}, Client(Reply(200, posts)))
        kept = c.update_history(alone, {"events": {}})
        assert len(waiting_posts(kept)) == 1
        requests.get = lambda url, **_: Reply(200, content=feed)
        again, _ = discover(kept, Client(Reply(200, {})))
        assert again[0]["event_id"] == alone[0]["event_id"] and again[0]["observation_count"] == 3
        # A refused X request is reported and the run carries on.
        groups, rows = discover({"events": {}}, Client(Reply(402)))
        assert groups == [] and rows[0]["status"] == "failed" and "402" in rows[0]["error"]
    finally:
        requests.get = original
    print("PASS: X posts become leads, coverage is matched, adverts ignored, reads capped, failures isolated")


if __name__ == "__main__":
    self_test()
