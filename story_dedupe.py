#!/usr/bin/env python3
"""Stop ChelseaFeeds covering the same story twice.

The collector identifies an event by the first URL it saw, so one development can
come back under several IDs (syndicated copies, a changed lead source, a reworded
headline). This module compares a candidate with everything already drafted,
scheduled or published and explains why it is a repeat. No network, no AI calls.
"""
from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

COVERED_STATUSES = {"draft_created_unpublished", "scheduled", "published", "archived"}
URL_WINDOW = timedelta(days=14)
TITLE_WINDOW = timedelta(days=5)
SIMILAR_WINDOW = timedelta(days=3)
SIMILAR_TITLE = 0.66

STOP = set("""a an the and or but for to of in on at by with from after before as is are was were be been being this
that these those his her their its our your how what why when where who which could would should may might will can has
have had into over under about against says said say claim claims according report reports reported reportedly latest news
update updates official site football club fc chelsea blues chelseas new star stars player players live here ahead amid
confirmed confirms reveals revealed set get gets got make makes made more most now still just than premier league
his he she they them it not no all out up off win back one two three""".split())

# Headlines about one person and one of these subjects describe one development
# for the period shown. A later, genuinely new development is allowed through.
TOPICS = {
    "crime": (r"burgl|robb(?:ed|ery)|break-?in|raid(?:ed)?\b|stolen", 5),
    "contract": (r"new (?:\w+[- ]){0,3}(?:contract|deal)|contract extension|extends? (?:his |her )?(?:contract|stay)|seven-year|long-term (?:contract|deal|future)|signs? (?:a )?new|penned|until (?:june |the summer of )?20\d\d|tie[sd]? down|lock(?:s|ed)? (?:up|down)", 7),
    "injury": (r"injur|fitness|sidelined|ruled out|hamstring|knee|ankle|return date|surgery|setback|pushing to start", 1.5),
    "suspension": (r"suspen|one-match ban|\bbanned\b|red card", 3),
    "award": (r"player of the (?:month|match|season)|(?:goal|save|manager) of the month|nominat|\baward", 4),
    "transfer": (r"transfer|sign(?:s|ing|ed)?\b|\bbid\b|\bmove\b|\bloan|target|swoop|\bdeal\b|interest|hijack|\bexit\b|re-?joins?|returns? to chelsea|\bfee\b|price tag", 2),
}
FIXTURE_TOPICS = {
    "how_to_watch": (r"tv channel|live stream|how to watch|kick-?off time|where to watch", 4),
    "lineup": (r"predicted (?:line-?up|xi|team)|line-?ups?\b|starting xi|\bxi vs\b|team news", 2),
    "preview": (r"preview|prediction|predicted score|score predict", 3),
    "tickets": (r"\btickets?\b", 4),
}
TRANSFER_DONE = re.compile(r"completes?|completed|has signed|signs for|re-?joins?|joins|returns to chelsea|announce|officially|unveil", re.I)

OPPONENTS = {
    "arsenal", "aston villa", "bournemouth", "brentford", "brighton", "burnley", "coventry", "crystal palace",
    "everton", "fulham", "hull", "ipswich", "leeds", "leicester", "liverpool", "manchester city", "man city",
    "manchester united", "man utd", "man united", "newcastle", "nottingham forest", "southampton", "sunderland",
    "tottenham", "spurs", "west ham", "wolves", "london city", "birmingham", "psg", "paris saint-germain", "hacken",
    "barcelona", "real madrid", "bayern", "juventus", "inter milan", "oxford united", "wimbledon",
}
OPPONENT_ALIASES = {"man city": "manchester city", "man utd": "manchester united", "man united": "manchester united",
                    "spurs": "tottenham", "paris saint-germain": "psg"}
# Words that look like names in headlines but do not identify a person.
NOT_PEOPLE = set("""premier league champions super women womens city united stamford bridge cup carabao world europa conference
manchester aston villa crystal palace nottingham forest leeds real madrid inter milan paris saint germain london bayern
sky sports talk football insider official site club news transfer window january february march april may june july august
september october november december monday tuesday wednesday thursday friday saturday sunday boxing day christmas new year
old trafford etihad stadium england france spain brazil portugal belgium argentina gotham west ham hove albion planet daily mail
team player goal save manager month season match report live chelsea blues fc the a an former shock next gen under academy
strasbourg coventry birmingham tottenham hotspur newcastle liverpool arsenal everton brighton brentford bournemouth sunderland
burnley fulham wolves evening standard athletic saturdays sundays spanish french brazilian english youth red devils monday night utd villa ham spurs forest palace fans boss coach""".split())
# Named in almost every headline, so sharing them proves nothing by itself.
COMMON_PEOPLE = {"alonso", "bompastor", "romano"}


def plain(value):
    text = html.unescape(str(value or ""))
    text = re.sub(r"\s*[|]\s*(?:News|Official Site|Video)\b.*$", "", text, flags=re.I)
    text = re.sub(r"\s+-\s+(?:Club adviser|exclusive|report|sources)\s*$", "", text, flags=re.I)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("’", "'").replace("‘", "'").replace("‑", "-").replace("–", "-")
    return re.sub(r"\s+", " ", re.sub(r"'s\b", "", text)).strip()


def stem(word):
    for suffix in ("ings", "ing", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def title_terms(title):
    words = re.findall(r"[a-z0-9]+", plain(title).lower())
    return {stem(w) for w in words if w not in STOP and len(w) > 1}


def exact_key(title):
    return " ".join(re.findall(r"[a-z0-9]+", plain(title).lower()))


def people(title, summary=""):
    """{surname: first names} for people named in the text (Capitalised pairs)."""
    found = {}
    for text in (plain(title), plain(summary)[:400]):
        for first, last in re.findall(r"\b([A-Z][a-z]+)\s+([A-Z][A-Za-z'-]{2,})\b", text):
            if first.lower() in NOT_PEOPLE or last.lower() in NOT_PEOPLE:
                continue
            found.setdefault(last.lower(), set()).add(first.lower())
    return found


def known_people(records):
    """Surnames seen in ordinary sentences, used to clean up Title Case headlines."""
    counts = {}
    for record in records:
        for name in people("", record.get("summary", "")):
            counts[name] = counts.get(name, 0) + 1
    return {name for name, count in counts.items() if count >= 2}


def opponents(text):
    low = plain(text).lower()
    return {OPPONENT_ALIASES.get(x, x) for x in OPPONENTS if re.search(r"\b" + re.escape(x) + r"\b", low)}


def topics(text, table):
    low = plain(text).lower()
    return {name for name, (pattern, _) in table.items() if re.search(pattern, low)}


def clean_urls(values):
    urls = set()
    for value in values or []:
        parsed = urlparse(str(value or ""))
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if host and len(parsed.path.strip("/")) > 8:
            urls.add(host + parsed.path.rstrip("/").lower())
    return urls


def parse_time(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment
    except (TypeError, ValueError):
        return None


def make_record(title, summary="", urls=(), when=None, scope="", label="", event_id=""):
    text = plain(title) + ". " + plain(summary)[:400]
    return {"title": str(title or ""), "summary": str(summary or ""), "key": exact_key(title),
            "terms": title_terms(title), "urls": clean_urls(urls), "lead_url": clean_urls(list(urls)[-1:]), "when": when, "scope": scope or "",
            "people": people(title, summary), "opponents": opponents(title), "text": text,
            # Injury and transfer words turn up in passing, so those need the headline.
            "topics": topics(title, TOPICS) | (topics(text, TOPICS) & {"contract", "crime"}),
            "fixture_topics": topics(title, FIXTURE_TOPICS), "label": label or str(title or ""), "event_id": event_id}


def record_from_story(story, when=None):
    urls = list(story.get("source_urls") or []) + [story.get("representative_url")]
    return make_record(story.get("title"), story.get("best_summary"), urls,
                       when or datetime.now(timezone.utc), story.get("team_scope"))


def covered_records(history, published_articles=(), now=None):
    """Everything already written about, newest first."""
    now = now or datetime.now(timezone.utc)
    records = []
    for event_id, event in (history.get("events", {}) if isinstance(history, dict) else {}).items():
        if not isinstance(event, dict) or event.get("status") not in COVERED_STATUSES:
            continue
        when = parse_time(event.get("last_processed_at")) or parse_time(event.get("last_seen_at"))
        if not when or now - when > URL_WINDOW:
            continue
        if event["status"] == "draft_created_unpublished" and now - when > timedelta(hours=6):
            continue  # written but never posted, so readers have not seen it
        snapshot = event.get("candidate_snapshot") or {}
        urls = list(snapshot.get("source_urls") or []) + [snapshot.get("representative_url")]
        records.append(make_record(event.get("last_processed_headline") or event.get("title"),
                                   snapshot.get("best_summary"), urls, when, snapshot.get("team_scope"), event_id=event_id))
    # The headline that was actually published is usually worded differently.
    for article in published_articles or []:
        when = parse_time(article.get("published")) or now - timedelta(days=1)
        records.append(make_record(article.get("title"), "", (), when))
    records.sort(key=lambda r: r["when"], reverse=True)
    return records


def similarity(a, b):
    if len(a) < 3 or len(b) < 3:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def same_people(a, b):
    """Shared surnames, unless the first names show they are different people."""
    shared = set()
    for name in a.keys() & b.keys():
        if any(x[:2] == y[:2] for x in a[name] for y in b[name]):
            shared.add(name)
    return shared


def compare(new, old, names=None, headline_only=False):
    """Return the reason `new` repeats `old`, or an empty string."""
    gap = abs(new["when"] - old["when"])
    shared_urls = new["urls"] & old["urls"]
    if gap <= URL_WINDOW and shared_urls and (
            new["lead_url"] & old["urls"]
            or (len(shared_urls) * 2 >= min(len(new["urls"]), len(old["urls"]))
                and similarity(new["terms"], old["terms"]) >= 0.2)):
        return "same source article"
    if gap <= TITLE_WINDOW and new["key"] and new["key"] == old["key"]:
        return "same headline"
    different_match = bool(new["opponents"] and old["opponents"] and not new["opponents"] & old["opponents"])
    if gap <= SIMILAR_WINDOW and not different_match and similarity(new["terms"], old["terms"]) >= SIMILAR_TITLE:
        return "near-identical headline"
    if headline_only:
        return ""
    shared = same_people(new["people"], old["people"]) - COMMON_PEOPLE
    if names is not None:
        shared &= names
    for topic in new["topics"] & old["topics"]:
        if not shared or gap > timedelta(days=TOPICS[topic][1]):
            continue
        # The person must be the subject of at least one headline, not a passing mention.
        in_titles = {p for p in shared if p in new["key"].split() or p in old["key"].split()}
        if not in_titles:
            continue
        if topic == "transfer":
            if TRANSFER_DONE.search(new["title"]) and not TRANSFER_DONE.search(old["title"]):
                continue
            if similarity(new["terms"], old["terms"]) < 0.25 and not (
                    all(p in new["key"].split() and p in old["key"].split() for p in in_titles)):
                continue
        return f"same {topic} story about {sorted(in_titles)[0].title()}"
    if new["scope"] != old["scope"] and "chelsea_women" in (new["scope"], old["scope"]) and new["scope"] and old["scope"]:
        return ""  # men's and women's fixtures against the same club are different matches
    for topic in new["fixture_topics"] & old["fixture_topics"]:
        rivals = new["opponents"] & old["opponents"]
        if rivals and gap <= timedelta(days=FIXTURE_TOPICS[topic][1]):
            return f"same {topic.replace('_', ' ')} article for {sorted(rivals)[0].title()}"
    return ""


def find_duplicate(new, records, names=None, headline_only=False):
    for old in records:
        reason = compare(new, old, names, headline_only)
        if reason:
            return {"reason": reason, "matched": old["label"][:200]}
    return None


def self_test():
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    def rec(title, summary="", url="", hours=0, scope="mens_first_team_or_club"):
        return make_record(title, summary, [url] if url else [], now - timedelta(hours=hours), scope)
    penders = rec("Chelsea announce huge new contract for young star", "Mike Penders has been handed a new contract by Chelsea.",
                  "https://www.standard.co.uk/sport/football/chelsea-fc-new-contract-penders", 10)
    assert compare(rec("Totally different words here", url="https://standard.co.uk/sport/football/chelsea-fc-new-contract-penders/"), penders) == "same source article"
    assert compare(rec("Mike Penders signs new Chelsea contract! | News | Official Site - Chelsea Football Club"), penders)
    house = rec("Cole Palmer's £4.5m Surrey mansion burgled during Chelsea match while his girlfriend was home", hours=20)
    assert compare(rec("Xabi Alonso gives update on Cole Palmer after Chelsea star’s house burglary"), house)
    assert not compare(rec("Cole Palmer nominated for player of the month"), house)
    assert not compare(rec("Mike Penders suffers injury in Chelsea training"), penders)
    rumour = rec("Chelsea target Kevin Schade in January transfer swoop", hours=20)
    assert compare(rec("Chelsea interest in Kevin Schade transfer grows"), rumour)
    assert not compare(rec("Chelsea announce Kevin Schade has signed in £40m transfer"), rumour)
    watch = rec("Coventry vs Chelsea preview: TV channel, kick-off time and how to watch", hours=30)
    assert compare(rec("Coventry City vs Chelsea: Sky Sports TV channel, live stream and kick-off time"), watch)
    assert not compare(rec("Arsenal vs Chelsea: TV channel, live stream and kick-off time"), watch)
    lauren = rec("Lauren James injury leaves Chelsea needing a new spark", hours=5, scope="chelsea_women")
    assert not compare(rec("Reece James injury latest before Coventry"), lauren)
    # Once written, an article is only a repeat if its headline is.
    assert not compare(rec("Mike Penders contract gives Chelsea a new goalkeeping question"), penders, headline_only=True)
    assert compare(rec("Chelsea announce huge new contract for young star"), penders, headline_only=True)
    old_injury = rec("Reece James injury update from Alonso", hours=24 * 6)
    assert not compare(rec("Reece James injury latest before Arsenal"), old_injury)
    print("PASS: repeated articles, headlines, people/topic pairs and fixture guides are caught; new developments pass")


if __name__ == "__main__":
    self_test()
