#!/usr/bin/env python3
"""ChelseaFeeds Collector v4.0: editorial-quality, event-aware RSS collector.

Important: collection is not fact verification. Every candidate stays pending.
Ambiguous stories are kept separate; this intentionally prefers false-split over
false-merge. No article text is generated and nothing is published.
"""
from __future__ import annotations
import hashlib, json, logging, re, sys, time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode, urljoin
import feedparser, requests
from bs4 import BeautifulSoup

VERSION = "4.4"
ROOT = Path(__file__).resolve().parent
HISTORY_FILE = ROOT / "seen_stories.json"
CANDIDATES_FILE = ROOT / "news_candidates.json"
REPORT_FILE = ROOT / "collection_report.json"
TIMEOUT, MAX_AGE_HOURS, MAX_STORIES, HISTORY_DAYS = 18, 24, 60, 90
MAX_OPINION_CANDIDATES = 8

FEEDS = [
    {"name":"BBC Sport","url":"https://feeds.bbci.co.uk/sport/football/rss.xml"},
    {"name":"Sky Sports","url":"https://www.skysports.com/rss/12040"},
    {"name":"The Guardian Chelsea","url":"https://www.theguardian.com/football/chelsea/rss"},
    {"name":"TalkChelsea","url":"https://www.talkchelsea.net/feed/"},
    {"name":"Chelsea.news","url":"https://chelsea.news/feed"},
    {"name":"Chelsea FC Latest News","url":"https://chelseafclatestnews.com/feed"},
    {"name":"Football365","url":"https://www.football365.com/rss"},
    {"name":"Football Insider","url":"https://www.footballinsider247.com/feed/"},
    {"name":"BBC Sport Women's Football","url":"https://feeds.bbci.co.uk/sport/football/womens/rss.xml"},
    {"name":"BBC Sport Premier League","url":"https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml"},
    {"name":"Sky Sports Football","url":"https://www.skysports.com/rss/11095"},
    {"name":"The Guardian Football","url":"https://www.theguardian.com/football/rss"},
    {"name":"The Guardian Women's Football","url":"https://www.theguardian.com/football/womensfootball/rss"},
    {"name":"The Athletic","url":"https://www.nytimes.com/athletic/rss/news/"},
    {"name":"ESPN Soccer","url":"https://www.espn.com/espn/rss/soccer/news"},
    {"name":"Football London Chelsea","url":"https://www.football.london/chelsea-fc/?service=rss"},
    {"name":"90min Football","url":"https://www.90min.com/posts.rss"},
    {"name":"101 Great Goals","url":"https://www.101greatgoals.com/feed/"},
    {"name":"CaughtOffside","url":"https://www.caughtoffside.com/feed/"},
    {"name":"CBS Sports","url":"https://www.cbssports.com/rss/headlines/"},
    {"name":"FourFourTwo","url":"https://www.fourfourtwo.com/feeds.xml"},
    {"name":"Daily Mail Football","url":"https://www.dailymail.co.uk/sport/football/index.rss"},
    {"name":"The Mirror Football","url":"https://www.mirror.co.uk/sport/football/rss.xml"},
    {"name":"The Sun Football","url":"https://www.thesun.co.uk/sport/football/feed/"},
    {"name":"The i Paper Sport","url":"https://inews.co.uk/sport/football/feed"},
    {"name":"The Independent Football","url":"https://www.independent.co.uk/sport/football/rss"},
    {"name":"Evening Standard Sport","url":"https://www.standard.co.uk/sport/rss"},
    {"name":"talkSPORT Football","url":"https://talksport.com/football/feed/"},
    {"name":"Sky Sports Premier League","url":"https://www.skysports.com/rss/11661"},
    {"name":"BBC Sport Champions League","url":"https://feeds.bbci.co.uk/sport/football/champions-league/rss.xml"},
    {"name":"BBC Sport European Football","url":"https://feeds.bbci.co.uk/sport/football/european/rss.xml"},
    {"name":"Sky News Sport","url":"https://feeds.skynews.com/feeds/rss/sports.xml"},
    {"name":"Yahoo Sports","url":"https://sports.yahoo.com/rss/"},
    {"name":"Sports Illustrated","url":"https://www.si.com/feed"},
    {"name":"Football Italia","url":"https://www.football-italia.net/feed/"},
    {"name":"Planet Football","url":"https://www.planetfootball.com/feed/"},
    {"name":"Football España","url":"https://www.football-espana.net/feed/"},
]
OFFICIAL={"chelseafc.com","premierleague.com","uefa.com","thefa.com","wslfootball.com","englandfootball.com"}
ESTABLISHED={"bbc.co.uk","bbc.com","skysports.com","theguardian.com","reuters.com","apnews.com","espn.com","independent.co.uk","standard.co.uk","nytimes.com","theathletic.com","football365.com","thetimes.com","telegraph.co.uk","talksport.com","footballinsider247.com","independent.co.uk","standard.co.uk","tribalfootball.com","apnews.com","football.london","90min.com","goal.com","fourfourtwo.com","dailymail.co.uk","mirror.co.uk","thesun.co.uk","inews.co.uk","cbssports.com"}
AGGREGATORS={"news.google.com","newsnow.com","c.newsnow.com","bing.com"}
IRRELEVANT=("chelsea flower show","chelsea boots","chelsea handler","chelsea manning","chelsea hotel")
STOP=set("the a an and or but for to of in on at by with from after before as is are was were be been being this that these those his her their its our your how what why when where who which could would should may might will can has have had into over under about against says said claims claim according report reports latest news fc blues club team side player players manager boss head coach premier league football".split())
WOMEN_HINTS=("chelsea women","chelsea women's","chelsea ladies","women's champions league","women champions league","women's super league","women super league","wsl","lucy bronze","bompastor","wieke kaptein")
YOUTH_HINTS=("academy","under-21","under 21","u21","under-18","under 18","u18","youth league","cobham next gen","rio ngumoha")
INJURY=("injury","injured","fitness","hamstring","knee injury","ankle injury","ruled out","return to training","sidelined","surgery","rehabilitation","muscle problem")
OPINION=("opinion","analysis","why did","why chelsea","what .* means","verdict","pundit","claims","argues","believes","selection problem","biggest problem","failure","not improving","scary stats","might not agree","should chelsea","tactical improvement","identity still","only part")
TRANSFER_ACTION=("transfer","signing","sign","bid","deal","move","loan","contract","interest","target","fee","departure","depart","release clause","eyeing","sell","selling","offload")
TRANSFER_UNCERTAIN=("rumour","rumor","reportedly","linked","could","may","would","according to reports","report says","speculation","potential","talks","considering","monitoring","interested in","keen on","eyeing","wants to sign","set to sign","target")
TRANSFER_CONFIRMED=("officially announced","completes","completed","has signed","signs for","joins chelsea","extends contract","new contract","deal agreed","agreement reached")
MATCH_WORDS=("match report","match reaction","premier league","champions league","fa cup","carabao cup","kick-off","fixture"," vs "," v ","full-time","half-time","matchday","league table","draw","defeat","win","beat","beats","lost","loss","penalty","commentary","goalless")
PLAYER_AWARD_HINTS=("star of the match","player of the match","player of the month","player of the season","player award","award winner")

logging.basicConfig(level=logging.INFO,format="%(levelname)s: %(message)s")
def now(): return datetime.now(timezone.utc)
def textval(x):
    if isinstance(x,list): x=" ".join(map(str,x))
    if isinstance(x,dict): x=x.get("value","")
    return re.sub(r"\s+"," ",BeautifulSoup(str(x or ""),"html.parser").get_text(" ",strip=True)).strip()
def domain(url): return (urlparse(url).hostname or "").lower().removeprefix("www.")
def matches(d, names): return any(d==x or d.endswith("."+x) for x in names)
def normalize_url(url):
    p=urlparse(str(url or "").strip())
    if p.scheme.lower() not in ("http","https") or not p.netloc: return ""
    q=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in {"fbclid","gclid","mc_cid","mc_eid","ref","source","oc"}]
    return urlunparse((p.scheme.lower(),p.netloc.lower(),p.path.rstrip("/") or "/","",urlencode(q),""))
def publisher_type(url):
    d=domain(url)
    if matches(d,OFFICIAL): return "official_domain"
    if matches(d,ESTABLISHED): return "established_domain"
    if matches(d,AGGREGATORS): return "aggregator_unresolved"
    return "other_direct_domain" if d else "unknown_domain"
def parse_date(e):
    for k in ("published","updated","created"):
        if e.get(k):
            try:
                dt=parsedate_to_datetime(e[k]); dt=dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
                return dt.astimezone(timezone.utc)
            except Exception: pass
    for k in ("published_parsed","updated_parsed"):
        if e.get(k):
            try: return datetime(*e[k][:6],tzinfo=timezone.utc)
            except Exception: pass
    return None
def relevant(title,summary):
    t=(title+" "+summary).lower()
    if any(x in t for x in IRRELEVANT): return False
    return "chelsea" in title.lower() or any(x in t for x in ("chelsea fc","chelsea football club","stamford bridge","chelsea women","chelsea academy","chelsea's"))
def team_scope(title,summary,url=""):
    t=(title+" "+summary+" "+url).lower()
    # URL path hints are deliberately included: Sky commentary headlines often omit 'Women'.
    if any(x in t for x in WOMEN_HINTS) or "hacken" in t or re.search(r"women|womens|wcl|hacken",url.lower()): return "chelsea_women"
    if any(x in t for x in YOUTH_HINTS) or re.search(r"academy|youth|u21|u18|next-gen",url.lower()): return "academy_youth"
    return "mens_first_team_or_club" if "chelsea" in t or "stamford bridge" in t else "broader_chelsea_related"
def classify(title,summary):
    t=(title+" "+summary).lower()
    # FPL/club-policy stories must never be mistaken for player injury updates.
    if "fantasy premier league" in t or re.search(r"\bfpl\b",t): return "club_news"
    # Transfer signals first, but commentary/analysis must not become transfer news by incidental wording.
    action=any(x in t for x in TRANSFER_ACTION)
    confirmed=any(x in t for x in TRANSFER_CONFIRMED)
    uncertain=any(x in t for x in TRANSFER_UNCERTAIN) or (bool(re.search(r"[£€$]\s?\d",t)) and action) or (bool(re.search(r"[£€$]\s?\d",t)) and any(x in t for x in ("rumour","rumor")))
    if action and confirmed: return "confirmed_transfer"
    if (action and uncertain) or (bool(re.search(r"[£€$]\s?\d",t)) and any(x in t for x in ("rumour","rumor"))): return "transfer_rumour"
    if any(x in t for x in INJURY) and not any(x in t for x in ("stats with and without","analysis","scary stats","fantasy premier league","fpl")): return "injury_update"
    if any(x in t for x in PLAYER_AWARD_HINTS): return "player_award"
    if any(re.search(p,t) for p in OPINION): return "opinion_analysis"
    # Distinguish match preview, report and reaction so different stages never merge.
    if any(x in t for x in ("preview","previews","set to face","will face","ahead of")) or re.search(r"face .+ without|before .+ match",t): return "match_preview"
    if any(x in t for x in ("not ruthless enough","reaction","reacts","responds","take confidence from","confidence from man city victory")) or re.search(r"after .+ (draw|defeat|win)",t): return "match_reaction"
    if any(x in t for x in MATCH_WORDS) or "wcl" in t or "hacken" in t: return "match_report"
    if any(x in t for x in ("squad","starting xi","line-up","lineup","team news","availability","training","press conference","selection","starting eleven","call-up","called up")): return "team_news"
    return "general_news"
def opponent_key(title,summary,url):
    t=(title+" "+summary+" "+url).lower()
    known={"hacken":"hacken","häcken":"hacken","sunderland":"sunderland","everton":"everton","arsenal":"arsenal","barcelona":"barcelona","manchester city":"manchester_city","man city":"manchester_city","aston villa":"aston_villa","flor[a]? tallinn":"flora_tallinn"}
    for k,v in known.items():
        if re.search(k,t): return v
    return ""
def event_subject(title,summary,stype):
    t=(title+" "+summary).lower()
    # Use full, distinctive player names only. Short surnames (for example "James")
    # create false duplicate clusters across unrelated stories.
    names=["alejandro garnacho","levi colwill","cole palmer","joao pedro","joão pedro",
           "moises caicedo","moisés caicedo","enzo fernandez","enzo fernández",
           "reece james","estevao","estêvão","nicolo tresoldi","mike penders","malo gusto","veerle buurman","sandy baltimore","morgan rogers","kadeisha buchanan","melvine malard",
           "andrey santos","kendry paez","tyrique george","nico jackson","wieke kaptein","zubimendi","quenda"]
    for name in names:
        if re.search(r"(?<![a-z])"+re.escape(name)+r"(?![a-z])",t):
            return name.replace(" ","_")
    return ""
def date_bucket(iso):
    try: return datetime.fromisoformat(iso).date().isoformat()
    except Exception: return ""
def stable(value,n=24): return hashlib.sha256(value.encode()).hexdigest()[:n]
def fixture_key(url):
    """Extract a publisher's stable fixture ID from match report/live URLs."""
    path=urlparse(url or "").path.lower()
    m=re.search(r"/(?:report|live|commentary)/(\d+)(?:/|$)",path)
    return m.group(1) if m else ""
def observation(title,summary,url,feed,pub,published):
    title,summary,url=textval(title),textval(summary),normalize_url(url)
    if not title or not url or not relevant(title,summary) or published is None: return None
    if published>now()+timedelta(hours=12) or published<now()-timedelta(hours=MAX_AGE_HOURS): return None
    d=domain(url); pt=publisher_type(url)
    if not d or pt=="aggregator_unresolved": return None
    scope=team_scope(title,summary,url); typ=classify(title,summary)
    return {"title":title,"summary":summary[:500],"url":url,"publisher_domain":d,"publisher_name_hint":pub or None,"source_feed":feed,"published":published.isoformat(),"publisher_type":pt,"team_scope":scope,"story_type":typ,"opponent_key":opponent_key(title,summary,url),"fixture_key":fixture_key(url),"subject_key":event_subject(title,summary,typ)}
def parse_observation_datetime(observation):
    """Parse a historical observation timestamp without crashing on legacy data."""
    value = observation.get("published") if isinstance(observation, dict) else None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (TypeError, ValueError, OverflowError):
        return None


def same_event(a,b):
    # Never merge separate content categories or team scopes, even if an RSS feed
    # repeats a canonical URL with inconsistent metadata.
    if a.get("team_scope")!=b.get("team_scope") or a.get("story_type")!=b.get("story_type"): return False
    # Canonical identical article URL is safe to collapse after scope/type checks.
    if a.get("url") and a.get("url")==b.get("url"): return True
    # Historical records can contain missing/empty/malformed timestamps. They
    # cannot crash collection and must not be time-matched without valid dates.
    da=parse_observation_datetime(a); db=parse_observation_datetime(b)
    if da is None or db is None: return False
    if abs((da-db).total_seconds())>36*3600: return False
    typ=a["story_type"]
    if a["publisher_domain"]==b["publisher_domain"]:
        # Same-publisher articles merge only when the publisher's own stable
        # fixture ID proves they describe the identical match. Shared opponent
        # names alone are not enough: clubs can meet more than once.
        return bool(typ=="match_report" and a.get("fixture_key") and a.get("fixture_key")==b.get("fixture_key"))
    if typ=="match_reaction":
        # Reactions to the same fixture are not automatically the same story:
        # require the same clearly identified speaker/player to avoid merging
        # separate interviews, coach comments and publisher-specific reactions.
        return bool(a.get("opponent_key") and a.get("opponent_key")==b.get("opponent_key")
                    and a.get("subject_key") and a.get("subject_key")==b.get("subject_key"))
    if typ in {"match_report","match_preview"}:
        # Across publishers, require a positively identified shared opponent.
        return bool(a["opponent_key"] and a["opponent_key"]==b["opponent_key"])
    if typ in {"transfer_rumour","confirmed_transfer"}:
        return bool(a["subject_key"] and a["subject_key"]==b["subject_key"])
    if typ=="injury_update":
        return bool(a["subject_key"] and a["subject_key"]==b["subject_key"])
    if typ=="player_award":
        return bool(a["subject_key"] and a["subject_key"]==b["subject_key"])
    # For all other classes, only exact normalized URLs can merge.
    return False
def cluster(observations):
    groups=[]
    for o in sorted(observations,key=lambda x:x["published"]):
        target=next((g for g in groups if any(same_event(o,x) for x in g["source_observations"])),None)
        if target is None:
            identity=o["url"]
            groups.append({"event_id":stable(identity),"title":o["title"],"story_type":o["story_type"],"team_scope":o["team_scope"],"published":o["published"],"best_summary":o["summary"],"representative_title":o["title"],"representative_url":o["url"],"representative_publisher":o["publisher_domain"],"representative_publisher_type":o["publisher_type"],"source_observations":[o]})
        else:
            target["source_observations"].append(o)
            # Representative fields always come from one and the same observation.
            rank={"official_domain":4,"established_domain":3,"other_direct_domain":1}
            if rank.get(o["publisher_type"],0)>rank.get(target["representative_publisher_type"],0):
                target["representative_title"]=o["title"]; target["representative_url"]=o["url"]; target["representative_publisher"]=o["publisher_domain"]; target["representative_publisher_type"]=o["publisher_type"]
            if len(o["summary"])>len(target["best_summary"]): target["best_summary"]=o["summary"]
            target["published"]=min(target["published"],o["published"])
    for g in groups:
        g["title"]=g["representative_title"]
        g["source_observations"].sort(key=lambda x:(x["publisher_domain"],x["published"],x["url"]))
        g["source_urls"]=sorted({x["url"] for x in g["source_observations"]})
        g["publisher_domains"]=sorted({x["publisher_domain"] for x in g["source_observations"]})
        g["source_feeds"]=sorted({x["source_feed"] for x in g["source_observations"]})
        g["publisher_count"]=len(g["publisher_domains"]); g["observation_count"]=len(g["source_observations"])
        g["corroboration_status"]="multiple_publishers_observed_independence_not_proven" if g["publisher_count"]>1 else "single_publisher_observation"
    return groups
def score(g):
    p=g["representative_publisher_type"]; typ=g["story_type"]
    points=20+{"official_domain":35,"established_domain":25,"other_direct_domain":5}.get(p,0)+min(12,(g["publisher_count"]-1)*4)
    points+={"injury_update":10,"team_news":9,"confirmed_transfer":14,"match_report":10,"match_reaction":5,"match_preview":5,"transfer_rumour":-5,"opinion_analysis":-8,"general_news":0,"club_news":4,"player_award":8}.get(typ,0)
    points+={"mens_first_team_or_club":5,"chelsea_women":2,"academy_youth":1}.get(g["team_scope"],0)
    age=max(0,(now()-datetime.fromisoformat(g["published"])).total_seconds()/3600); points-=min(12,int(age//12))
    g["importance_score"]=max(0,min(100,points))
    g["priority"]="P1_OFFICIAL_SOURCE_REVIEW" if p=="official_domain" else ("P2_ESTABLISHED_REPORT_REVIEW" if p=="established_domain" and typ!="opinion_analysis" and typ!="transfer_rumour" else ("P3_TRANSFER_RUMOUR_REQUIRES_LABEL" if typ=="transfer_rumour" else ("P4_OPINION_LOW_PRIORITY" if typ=="opinion_analysis" else "P3_SPECIALIST_OR_OTHER_SOURCE_REVIEW")))
    g.update(editorial_status="pending_editorial_verification",verification_required=True,claims_verified=False,article_generated=False,published_to_blogger=False,published_to_x=False)
def verification_checklist(g):
    """Return concrete checks for a human/automated verifier; never imply they passed."""
    common=[
        "Open the original source URL and confirm the article is accessible and dated correctly.",
        "Verify every factual claim against an official or otherwise authoritative primary source.",
        "Check whether the development is still current; record the verification time and source links.",
        "Do not treat multiple publishers as independent confirmation without checking their original sourcing."
    ]
    typ=g["story_type"]
    specific={
        "match_report":["Confirm final score, competition, match date and venue from the competition/club record.","Check that the headline describes the completed match, not a preview or reaction.","Confirm whether the story concerns the men's first team, Chelsea Women or academy."],
        "match_reaction":["Verify the match result and identify the speaker; check the exact quotation and its context.","Keep opinion/reaction separate from independently established match facts."],
        "match_preview":["Confirm fixture date, kick-off time, competition, venue and opponent from an official fixture source.","Verify availability/team news separately and label predictions as predictions."],
        "transfer_rumour":["Identify the original reporter/source and verify the exact wording; do not upgrade a rumour into fact.","Check player's current club, contract situation and any claimed fee/offer with reliable sources.","Clearly label unconfirmed interest, negotiations, bids and completed deals as different stages."],
        "confirmed_transfer":["Require an official club/league announcement before describing the move as completed.","Verify player identity, contract term and effective date from the announcement."],
        "injury_update":["Verify the injury and expected availability from a direct club/manager/medical update where available.","Do not infer a diagnosis, recovery date or match availability from vague wording."],
        "team_news":["Check the official squad/call-up/line-up announcement and the relevant competition/date.","Distinguish selection omission from injury, suspension or confirmed unavailability."],
        "opinion_analysis":["Attribute opinions and predictions to the named author/commentator; do not present them as facts.","Check any statistics or factual premises independently and add context/caveats."],
        "club_news":["Verify the exact club-policy/administrative issue and quote from the original source or an official statement.","Explain the context without implying disciplinary action or consequences that are not confirmed."],
        "player_award":["Verify the named winner and award category against the club, competition or organiser announcement.","Treat fan-vote percentages and voting details as facts only when the original announcement states them.","Do not infer performance claims or award criteria beyond the supplied sources."],
        "general_news":["Confirm the central development and all named people, dates and figures from reliable sources."]
    }
    return common+specific.get(typ,specific["general_news"])

TERMINAL_EVENT_STATUSES = {"draft_created_unpublished", "duplicate_story", "scheduled", "published", "archived"}
SNAPSHOT_FIELDS = (
    "event_id", "title", "story_type", "team_scope", "published", "best_summary",
    "representative_title", "representative_url", "representative_publisher",
    "representative_publisher_type", "source_observations", "source_urls",
    "publisher_domains", "source_feeds", "publisher_count", "observation_count",
    "corroboration_status", "opponent_key", "fixture_key", "subject_key", "evidence_refresh"
)

def candidate_snapshot(group):
    """Persist the evidence-bearing event data needed to recover an interrupted queue."""
    return {key: group[key] for key in SNAPSHOT_FIELDS if key in group}

def find_matching_history_event(group, events, exclude_event_id=None):
    """Match a source pack to the strongest prior event even if its representative URL changed."""
    matches_found = []
    status_priority = {"published": 5, "scheduled": 4, "draft_created_unpublished": 3,
                       "rejected_quality_gate": 2, "observed_not_processed": 1}
    for previous_id, record in events.items():
        if previous_id == exclude_event_id or not isinstance(record, dict):
            continue
        snapshot = record.get("candidate_snapshot")
        if not isinstance(snapshot, dict):
            continue
        previous_observations = snapshot.get("source_observations") or []
        if any(same_event(new_observation, old_observation)
               for new_observation in group.get("source_observations", [])
               for old_observation in previous_observations):
            matches_found.append((
                status_priority.get(record.get("status"), 0),
                str(record.get("last_processed_at") or ""),
                str(record.get("last_seen_at") or ""),
                previous_id,
            ))
    return max(matches_found)[3] if matches_found else None


def filter_pending_candidates(groups, history, reference_time=None):
    """Reopen terminal events only when stronger, new publisher evidence arrives."""
    events = history.get("events", {}) if isinstance(history, dict) else {}
    current = {}
    for group in groups:
        event_id = group.get("event_id")
        matched_id = find_matching_history_event(group, events, exclude_event_id=event_id)
        if matched_id:
            event_id = matched_id
            group["event_id"] = matched_id
        record = events.get(event_id, {}) if event_id else {}
        status = record.get("status") if isinstance(record, dict) else None
        if event_id and status not in TERMINAL_EVENT_STATUSES and status != "rejected_quality_gate":
            current[event_id] = group
            continue
        if not event_id or status in {"published", "archived"}:
            continue
        if status in {"rejected_quality_gate", "draft_created_unpublished"}:
            previous_domains = set(record.get("last_editorial_source_domains") or
                                   (record.get("candidate_snapshot") or {}).get("publisher_domains", []))
            current_domains = set(group.get("publisher_domains", []))
            new_domains = current_domains - previous_domains
            has_official = any(matches(d, OFFICIAL) for d in current_domains)
            established_domains = {d for d in current_domains if matches(d, ESTABLISHED)}
            stronger_for_schedule = has_official or len(established_domains) >= 2
            reopen = bool(group.get("evidence_refresh") is True or record.get("force_evidence_refresh") is True or new_domains)
            # Rejected stories may retry on new publisher evidence. Existing drafts
            # are refreshed only when the new evidence now meets scheduling standards.
            if status == "draft_created_unpublished":
                reopen = reopen and stronger_for_schedule
            if reopen:
                group["evidence_refresh"] = True
                current[event_id] = group

    now_value = reference_time or now()
    if now_value.tzinfo is None:
        now_value = now_value.replace(tzinfo=timezone.utc)
    cutoff = now_value - timedelta(hours=MAX_AGE_HOURS)

    for event_id, record in events.items():
        if event_id in current or not isinstance(record, dict):
            continue
        if record.get("status") in TERMINAL_EVENT_STATUSES:
            continue
        if record.get("status", "observed_not_processed") != "observed_not_processed":
            continue
        published_value = record.get("last_published_at")
        try:
            published = datetime.fromisoformat(str(published_value).replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            else:
                published = published.astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        if published < cutoff or published > now_value + timedelta(hours=12):
            continue
        snapshot = record.get("candidate_snapshot")
        if not isinstance(snapshot, dict) or not snapshot.get("source_urls") or not snapshot.get("source_observations"):
            continue
        recovered = dict(snapshot)
        recovered["event_id"] = event_id
        recovered["published"] = published.isoformat()
        score(recovered)
        recovered["verification_status"] = "not_started"
        recovered["verification_checklist"] = verification_checklist(recovered)
        recovered["recovered_from_history"] = True
        current[event_id] = recovered

    return list(current.values())


def select_candidates(groups,limit=MAX_STORIES,opinion_limit=MAX_OPINION_CANDIDATES):
    selected=[]; opinions=0
    for g in groups:
        if g["story_type"]=="opinion_analysis":
            if opinions>=opinion_limit: continue
            opinions+=1
        selected.append(g)
        if len(selected)>=limit: break
    return selected

def fetch_feed(cfg,session):
    out=[]; rep={"source":cfg["name"],"url":cfg["url"],"status":"failed","entries_received":0,"observations_collected":0,"rejected_undated":0,"rejected_old":0,"rejected_irrelevant":0,"rejected_unresolved_aggregator":0,"error":None}
    try:
        r=session.get(cfg["url"],timeout=TIMEOUT); r.raise_for_status(); feed=feedparser.parse(r.content); rep["entries_received"]=len(feed.entries)
        for e in feed.entries:
            title=textval(e.get("title")); summary=textval(e.get("summary",e.get("description","")))
            if not relevant(title,summary): rep["rejected_irrelevant"]+=1; continue
            dt=parse_date(e)
            if not dt: rep["rejected_undated"]+=1; continue
            if dt>now()+timedelta(hours=12) or dt<now()-timedelta(hours=MAX_AGE_HOURS): rep["rejected_old"]+=1; continue
            url=normalize_url(e.get("link"))
            if matches(domain(url),AGGREGATORS): rep["rejected_unresolved_aggregator"]+=1; continue
            src=e.get("source") or {}; pub=textval(src.get("title")) if isinstance(src,dict) else ""
            item=observation(title,summary,url,cfg["name"],pub,dt)
            if item: out.append(item)
        rep["observations_collected"]=len(out); rep["status"]="success" if out else "empty"
        if not out: rep["error"]="No eligible direct Chelsea stories in this feed"
    except Exception as ex: rep["error"]=f"{type(ex).__name__}: {ex}"; logging.warning("%s: %s",cfg["name"],rep["error"])
    return out,rep
def fetch_newsnow(session):
    """Use NewsNow as a discovery index, but retain only resolved publisher URLs.

    NewsNow is not treated as evidence or an article source. Its c.newsnow.com
    redirect links are followed to the originating publisher before creating
    candidate observations.
    """
    page_url = "https://www.newsnow.com/us/?search=Chelsea"
    report = {"source":"NewsNow Chelsea discovery","url":page_url,"status":"failed",
              "entries_received":0,"observations_collected":0,"rejected_unresolved":0,
              "error":None}
    out=[]
    try:
        response=session.get(page_url,timeout=TIMEOUT,allow_redirects=True)
        response.raise_for_status()
        soup=BeautifulSoup(response.text,"html.parser")
        anchors=[]
        for a in soup.find_all("a",href=True):
            href=urljoin(response.url,a.get("href",""))
            title=textval(a.get_text(" ",strip=True))
            if not title or len(title)<24 or not matches(domain(href),{"c.newsnow.com","newsnow.com"}):
                continue
            if not relevant(title,""): continue
            anchors.append((a,title))
        seen=set()
        for a,title in anchors:
            if len(out)>=45: break
            wrapper=a.parent
            card_text=textval(wrapper.get_text(" ",strip=True)) if wrapper else ""
            # NewsNow timestamps are displayed as HH:MM; map them to the
            # closest recent UTC day. The original publisher date is checked
            # again by the evidence processor before drafting.
            match=re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b",card_text)
            published=now()
            if match:
                published=published.replace(hour=int(match.group(1)),minute=int(match.group(2)),second=0,microsecond=0)
                if published>now()+timedelta(minutes=5): published-=timedelta(days=1)
            try:
                resolved=session.get(a.get("href"),timeout=TIMEOUT,allow_redirects=True)
                final_url=normalize_url(resolved.url)
                if not final_url or matches(domain(final_url),{"newsnow.com","c.newsnow.com"}) or final_url in seen:
                    report["rejected_unresolved"]+=1; continue
                seen.add(final_url)
                # Publisher/source label is retained only as metadata, never as proof.
                publisher=""
                for child in wrapper.find_all(["span","small","div"]) if wrapper else []:
                    candidate=textval(child.get_text(" ",strip=True))
                    if candidate and candidate!=title and len(candidate)<90:
                        publisher=candidate; break
                item=observation(title,"Discovered via NewsNow; publisher article requires direct evidence.",final_url,
                                 "NewsNow discovery",publisher,published)
                if item: out.append(item)
            except requests.RequestException:
                report["rejected_unresolved"]+=1
        report["entries_received"]=len(anchors)
        report["observations_collected"]=len(out)
        report["status"]="success" if out else "empty"
        if not out: report["error"]="NewsNow returned no resolvable direct Chelsea publisher links"
    except Exception as exc:
        report["error"]=f"{type(exc).__name__}: {str(exc)[:220]}"
        logging.warning("NewsNow discovery: %s",report["error"])
    return out,report

def load_history():
    try:
        data=json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data,dict) and isinstance(data.get("events"),dict): return data
    except Exception: pass
    return {"events":{}}
def update_history(groups,history):
    old=history.get("events",{}); ev=dict(old); stamp=now().isoformat(); cutoff=now()-timedelta(days=HISTORY_DAYS)
    for g in groups:
        k=g["event_id"]; prev=ev.get(k,{})
        record=dict(prev)
        record.update({
            "event_id":k,
            "title":g["title"][:240],
            "first_seen_at":prev.get("first_seen_at",stamp),
            "last_seen_at":stamp,
            "last_published_at":g["published"],
            "last_observation_count":g["observation_count"],
            "publisher_domains":g["publisher_domains"],
            "status":prev.get("status","observed_not_processed"),
            "candidate_snapshot":candidate_snapshot(g)
        })
        ev[k]=record
    kept={}
    for k,v in ev.items():
        try:
            dt=datetime.fromisoformat(v["last_seen_at"].replace("Z","+00:00")); dt=dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            if dt>=cutoff: kept[k]=v
        except Exception: continue
    return {"history_version":VERSION,"updated_at":stamp,"events":kept}
def write(path,data): path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def run_self_tests():
    base=datetime(2026,11,10,18,tzinfo=timezone.utc)
    def o(title,url,feed,summary="",dt=base):
        return {"title":title,"summary":summary,"url":url,"publisher_domain":domain(url),"publisher_name_hint":None,"source_feed":feed,"published":dt.isoformat(),"publisher_type":publisher_type(url),"team_scope":team_scope(title,summary,url),"story_type":classify(title,summary),"opponent_key":opponent_key(title,summary,url),"fixture_key":fixture_key(url),"subject_key":event_subject(title,summary,classify(title,summary))}
    # Exact live-output regression: BBC coverage plus two different Sky URLs
    # (live commentary and match report) share the same Sky fixture ID 578259.
    h=[o("Chelsea play out goalless draw with Hacken","https://www.bbc.co.uk/sport/football/videos/c62keklwjpe0o?at_medium=RSS&at_campaign=rss", "BBC", "Chelsea maintain their unbeaten start in the Women's Champions League but were frustrated by Hacken who pick up their second point in this season's competition.", datetime(2026,11,10,20,7,12,tzinfo=timezone.utc)),o("Hacken 0-0 Chelsea commentary","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/live/578259", "Sky", "", datetime(2026,11,10,17,15,tzinfo=timezone.utc)),o("Chelsea frustrated at Hacken in WCL","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/report/578259", "Sky", "Chelsea remain unbeaten in the Women's Champions League but they were frustrated in a goalless draw at BK Hacken.", datetime(2026,11,10,19,0,tzinfo=timezone.utc))]
    gh=cluster(h); assert len(gh)==1 and gh[0]["team_scope"]=="chelsea_women" and gh[0]["observation_count"]==3 and gh[0]["publisher_count"]==2
    # Same publisher + same opponent is NOT enough when fixture IDs differ.
    x=[o("Chelsea draw with Hacken","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/report/111111","Sky"),o("Chelsea beat Hacken","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/report/222222","Sky",dt=base+timedelta(minutes=20))]
    assert len(cluster(x))==2
    # Same fixture ID cannot bridge different story stages.
    x=[o("Chelsea Women face Hacken preview","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/report/333333","Sky"),o("Chelsea frustrated at Hacken after goalless draw","https://www.skysports.com/football/bk-hcken-women-vs-chelsea-women/live/333333","Sky")]
    assert len(cluster(x))==2
    # Unrelated BBC injury/team story and Zubimendi transfer stay apart.
    x=[o("Chelsea staff warned over Fantasy Premier League use","https://www.bbc.co.uk/sport/football/c","BBC"),o("Chelsea named as one of three teams interested in £60m January move for Zubimendi","https://www.talkchelsea.net/d","TalkChelsea")]
    assert len(cluster(x))==2
    # Everton reaction and Hacken preview are separate event types and opponents.
    x=[o("Bompastor says Chelsea were not ruthless enough after Everton draw","https://chelsea.news/e","Chelsea.news"),o("Chelsea Women face Hacken without James and Girma","https://chelsea.news/f","Chelsea.news")]
    assert len(cluster(x))==2
    # Same publisher opinion pieces must not merge.
    x=[o("The only part of Chelsea working well after Sunderland defeat","https://www.talkchelsea.net/g","TalkChelsea"),o("Why did Chelsea sign him?","https://www.talkchelsea.net/h","TalkChelsea")]
    assert len(cluster(x))==2
    assert classify("The first summer AFCON in eight years: what 2027 means for Chelsea and the Premier League","")=="opinion_analysis"
    assert classify("Steven Gerrard predicts Estevao will give Xabi Alonso a selection problem at Chelsea","")=="opinion_analysis"
    assert classify("Chelsea’s scary stats with and without injured star show bigger problem than Alonso","")=="opinion_analysis"
    assert team_scope("Manchester City break clear of Chelsea in WSL after Bronze’s freak own goal","")=="chelsea_women"
    assert team_scope("Rio Ngumoha reveals why he left Chelsea to join Liverpool","")=="academy_youth"
    assert classify("Chelsea staff warned over Fantasy Premier League use","")== "club_news"
    assert classify("Chelsea confirm Quenda has a muscle injury","")== "injury_update"
    assert classify("Veerle Buurman named Star of the Match after Chelsea win","") == "player_award"
    assert classify("Wieke Kaptein: We can take confidence from Man City victory","") == "match_reaction"
    assert team_scope("Wieke Kaptein: We can take confidence from Man City victory","") == "chelsea_women"
    assert event_subject("Wieke Kaptein: We can take confidence from Man City victory","", "match_reaction") == "wieke_kaptein"
    # A player interview and a generic post-match reaction about the same fixture
    # must remain separate; two reports of the same player's reaction can merge.
    wieke=o("Wieke Kaptein: We can take confidence from Man City victory",
        "https://www.chelseafc.com/en/news/article/wieke-kaptein-we-can-take-confidence-from-man-city-victory",
        "Chelsea Official", "Wieke Kaptein said the team can take confidence from the win over Manchester City.",
        datetime(2026,11,15,13,0,tzinfo=timezone.utc))
    generic_reaction=o("Chelsea Women post-match reaction after Manchester City win",
        "https://www.theguardian.com/football/chelsea-city-reaction", "Guardian",
        "Chelsea Women reflect on their victory over Manchester City.",
        datetime(2026,11,15,14,0,tzinfo=timezone.utc))
    assert len(cluster([wieke,generic_reaction])) == 2
    same_speaker=o("Wieke Kaptein reacts after Chelsea victory",
        "https://www.bbc.co.uk/sport/football/articles/wieke-kaptein-reaction", "BBC",
        "Wieke Kaptein discusses the Manchester City win.",
        datetime(2026,11,15,14,30,tzinfo=timezone.utc))
    assert len(cluster([wieke,same_speaker])) == 1
    assert classify("Chelsea reach decision on selling star to Liverpool or Man Utd in the January transfer window","Chelsea could complicate a move for Malo Gusto according to reports") == "transfer_rumour"
    award_a=o("Veerle Buurman named Star of the Match","https://www.chelseafc.com/en/news/article/award","Chelsea Official")
    award_b=o("Chelsea defender Veerle Buurman wins Star of the Match vote","https://www.bbc.co.uk/sport/football/articles/award","BBC")
    assert len(cluster([award_a,award_b])) == 1
    # Player identity must use distinctive full names, never generic surname fragments.
    assert event_subject("Chelsea linked with Reece James","", "transfer_rumour")=="reece_james"
    assert event_subject("Chelsea linked with James","", "transfer_rumour")==""
    # Invalid legacy timestamps never crash or trigger fuzzy event merges.
    valid_observation=o("Chelsea Women beat Manchester City","https://www.bbc.co.uk/sport/chelsea-city","BBC")
    for bad_timestamp in ("", "   ", None, "not-a-date"):
        legacy_observation=dict(valid_observation, url="https://www.theguardian.com/football/chelsea-city",
                                publisher_domain="theguardian.com", published=bad_timestamp)
        assert not same_event(valid_observation, legacy_observation)
    # Exact canonical URLs remain safely collapsible even with a malformed legacy date.
    malformed_same_url=dict(valid_observation, published="")
    assert same_event(valid_observation, malformed_same_url)
    # Identical URLs cannot merge across different team scopes or story classes.
    same_url_a=o("Chelsea Women face Hacken preview","https://www.bbc.co.uk/sport/a","BBC")
    same_url_b=o("Chelsea Women beat Hacken","https://www.bbc.co.uk/sport/a","BBC")
    assert not same_event(same_url_a,same_url_b)
    # Opinion cap must not displace higher-ranked factual candidates.
    queue=[{"story_type":"opinion_analysis","importance_score":90-i} for i in range(7)]+[{"story_type":"match_report","importance_score":80},{"story_type":"team_news","importance_score":79}]
    picked=select_candidates(queue,limit=8,opinion_limit=4)
    assert sum(x["story_type"]=="opinion_analysis" for x in picked)==4 and any(x["story_type"]=="match_report" for x in picked) and any(x["story_type"]=="team_news" for x in picked)
    processed = {"events": {"done": {"status": "draft_created_unpublished"}, "held": {"status": "rejected_quality_gate"}}}
    pending = filter_pending_candidates([{"event_id":"done"},{"event_id":"held"},{"event_id":"new"}], processed)
    assert [x["event_id"] for x in pending] == ["new"]
    # A quality-rejected event may re-enter only after a new publisher domain adds evidence.
    rejected_with_source = {"events": {"refresh": {
        "status": "rejected_quality_gate",
        "last_editorial_source_domains": ["sports.yahoo.com"],
        "candidate_snapshot": {"publisher_domains": ["sports.yahoo.com"]}
    }}}
    refreshed = filter_pending_candidates([{"event_id":"refresh","publisher_domains":["sports.yahoo.com","talksport.com"]}], rejected_with_source)
    assert len(refreshed) == 1 and refreshed[0]["evidence_refresh"] is True
    # The marker survives the direct-source discovery pass after history has the new snapshot.
    second_pass_history = {"events":{"refresh":{
        "status":"rejected_quality_gate",
        "candidate_snapshot":{"publisher_domains":["sports.yahoo.com","talksport.com"]}
    }}}
    second_pass = filter_pending_candidates(refreshed, second_pass_history)
    assert len(second_pass) == 1 and second_pass[0]["evidence_refresh"] is True
    unchanged = filter_pending_candidates([{"event_id":"refresh","publisher_domains":["sports.yahoo.com"]}], rejected_with_source)
    assert unchanged == []
    old_observation = {
        "team_scope":"chelsea_women","story_type":"match_report",
        "url":"https://www.bbc.co.uk/sport/football/articles/chelsea-city",
        "published":"2026-11-14T18:55:34+00:00","publisher_domain":"bbc.co.uk",
        "opponent_key":"manchester_city","fixture_key":"","subject_key":""
    }
    guardian_observation = {
        "team_scope":"chelsea_women","story_type":"match_report",
        "url":"https://www.theguardian.com/football/2026/nov/14/chelsea-manchester-city-womens-super-league-match-report",
        "published":"2026-11-14T15:36:00+00:00","publisher_domain":"theguardian.com",
        "opponent_key":"manchester_city","fixture_key":"","subject_key":""
    }
    sky_observation = dict(guardian_observation, url="https://www.skysports.com/football/chelsea-women-vs-man-city-women/report/575819",
                           publisher_domain="skysports.com", published="2026-11-14T15:33:00+00:00")
    old_draft = {"events":{"match-old":{
        "status":"draft_created_unpublished",
        "last_editorial_source_domains":["bbc.co.uk"],
        "candidate_snapshot":{"publisher_domains":["bbc.co.uk"],"source_observations":[old_observation]}
    }}}
    stronger_group = {"event_id":"match-new","publisher_domains":["bbc.co.uk","theguardian.com","skysports.com"],
                      "source_observations":[guardian_observation,sky_observation]}
    stronger = filter_pending_candidates([stronger_group], old_draft)
    assert len(stronger) == 1 and stronger[0]["event_id"] == "match-old" and stronger[0]["evidence_refresh"] is True
    weak_group = {"event_id":"match-new","publisher_domains":["bbc.co.uk","talkchelsea.net"],
                  "source_observations":[guardian_observation]}
    weak = filter_pending_candidates([weak_group], old_draft)
    assert weak == []
    duplicate_history = {"events":{
        "match-old":{"status":"scheduled","candidate_snapshot":{"source_observations":[old_observation]}},
        "match-new":{"status":"observed_not_processed","candidate_snapshot":{"source_observations":[guardian_observation]}}
    }}
    duplicate_group = {"event_id":"match-new","publisher_domains":["bbc.co.uk","theguardian.com"],
                       "source_observations":[guardian_observation,sky_observation]}
    duplicate_pending = filter_pending_candidates([duplicate_group], duplicate_history)
    assert duplicate_pending == []
    # A previously observed but unprocessed story is recovered from its stored
    # evidence snapshot while it remains inside the 24-hour publication window.
    recoverable_group = cluster([o("Chelsea Women reaction after Manchester City win",
        "https://www.espn.com/soccer/story/example", "ESPN", dt=base)])[0]
    history_with_queue = {"events": {"recoverable": {
        "status": "observed_not_processed", "last_published_at": base.isoformat(),
        "candidate_snapshot": {**candidate_snapshot(recoverable_group), "event_id": "recoverable"}
    }}}
    recovered = filter_pending_candidates([], history_with_queue, reference_time=base+timedelta(hours=12))
    assert len(recovered) == 1 and recovered[0]["event_id"] == "recoverable"
    assert recovered[0]["recovered_from_history"] is True and recovered[0]["source_urls"] == recoverable_group["source_urls"]
    # Expired queue items and terminal editorial outcomes must never be revived.
    expired = filter_pending_candidates([], history_with_queue, reference_time=base+timedelta(hours=25))
    assert expired == []
    terminal_queue = {"events": {"recoverable": {
        **history_with_queue["events"]["recoverable"], "status": "rejected_quality_gate"
    }}}
    assert filter_pending_candidates([], terminal_queue, reference_time=base+timedelta(hours=12)) == []
    # A current observation wins over its history snapshot and is not duplicated.
    current_group = dict(recoverable_group)
    current_group["event_id"] = "recoverable"
    current_group["title"] = "Current feed headline"
    current = filter_pending_candidates([current_group], history_with_queue, reference_time=base+timedelta(hours=12))
    assert len(current) == 1 and current[0]["title"] == "Current feed headline"
    # Same Sunderland result, distinct publishers and clear opponent: merge.
    x=[o("Le Fée penalty sinks Chelsea at Sunderland","https://www.theguardian.com/a","Guardian"),o("Chelsea lose at Sunderland after Le Fee penalty","https://chelsea.news/i","Chelsea.news")]
    gs=cluster(x); assert len(gs)==1 and gs[0]["observation_count"]==2
    # Every representative title and URL must originate from the same observation.
    for g in gh+gs:
        assert any(s["title"]==g["representative_title"] and s["url"]==g["representative_url"] for s in g["source_observations"])
        assert set(g["source_urls"])=={s["url"] for s in g["source_observations"]}
    print("PASS: 17 regression checks (Hacken 3-way merge; fixture/stage/false-merge guards; opinion and FPL classification; injury classification; opinion queue cap; Sunderland merge; source integrity).")
def main():
    # Fail fast if a known regression is reintroduced before any live collection.
    run_self_tests()
    started=now(); old=load_history(); session=requests.Session(); session.headers.update({"User-Agent":f"Mozilla/5.0 (compatible; ChelseaFeedsBot/{VERSION}; +https://www.chelseafeeds.com/)"})
    obs=[]; reports=[]
    for cfg in FEEDS:
        logging.info("Collecting %s",cfg["name"]); items,rep=fetch_feed(cfg,session); obs.extend(items); reports.append(rep); time.sleep(.15)
    logging.info("Discovering direct publisher links via NewsNow")
    newsnow_items,newsnow_report=fetch_newsnow(session)
    obs.extend(newsnow_items); reports.append(newsnow_report)
    groups=cluster(obs)
    for g in groups:
        score(g)
        g["verification_status"]="not_started"
        g["verification_checklist"]=verification_checklist(g)
    pending_groups=filter_pending_candidates(groups,old)
    order={"P1_OFFICIAL_SOURCE_REVIEW":0,"P2_ESTABLISHED_REPORT_REVIEW":1,"P3_TRANSFER_RUMOUR_REQUIRES_LABEL":2,"P3_SPECIALIST_OR_OTHER_SOURCE_REVIEW":3,"P4_OPINION_LOW_PRIORITY":4}
    pending_groups.sort(key=lambda g:(order.get(g["priority"],9),-g["importance_score"],g["published"],g["title"].lower()))
    selected=select_candidates(pending_groups); stamp=now(); history=update_history(groups,old)
    statuses=Counter(r["status"] for r in reports)
    candidate={"collector_version":VERSION,"generated_at":stamp.isoformat(),"selection_limit":MAX_STORIES,"queue_semantics":"Pending candidates only. A later verification processor must explicitly approve claims before article generation or publication.","stories":selected}
    report = {
        "collector_version": VERSION,
        "run_started_at": started.isoformat(),
        "run_completed_at": stamp.isoformat(),
        "duration_seconds": round((stamp-started).total_seconds(), 2),
        "configured_sources": len(reports),
        "newsnow_discovery_enabled": True,
        "successful_sources": statuses["success"],
        "empty_sources": statuses["empty"],
        "failed_sources": statuses["failed"],
        "raw_observations_collected": len(obs),
        "unique_events_after_conservative_deduplication": len(groups),
        "duplicate_observations_merged": len(obs)-len(groups),
        "selected_pending_candidates": len(selected),
        "recovered_from_history_candidates": sum(1 for g in selected if g.get("recovered_from_history")),
        "eligible_unprocessed_events": len(pending_groups),
        "skipped_previously_processed_events": len(groups)-len(pending_groups),
        "opinion_candidate_limit": MAX_OPINION_CANDIDATES,
        "selected_opinion_candidates": sum(g["story_type"]=="opinion_analysis" for g in selected),
        "events_not_selected_due_to_limit": max(0, len(pending_groups)-len(selected)),
        "selected_team_scope_distribution": dict(Counter(g["team_scope"] for g in selected)),
        "selected_story_type_distribution": dict(Counter(g["story_type"] for g in selected)),
        "selected_priority_distribution": dict(Counter(g["priority"] for g in selected)),
        "selected_events_with_multiple_publishers": sum(g["publisher_count"]>1 for g in selected),
        "selected_source_link_count": sum(len(g["source_urls"]) for g in selected),
        "source_reports": reports,
        "excluded_sources": [{"source":"Google News","status":"disabled","reason":"Aggregator URLs are not accepted as evidence."}],
        "quality_controls": [
            "Conservative event clustering; ambiguous stories remain separate.",
            "NewsNow discovers and resolves original publisher URLs only; it is never evidence.",
            "RSS excerpts are discovery hints, not article copy or factual verification.",
            "All candidates remain pending editorial verification; claims_verified is always false.",
            "Opinion/analysis candidates are capped at four per run.",
            "Type-specific verification checklists are instructions, not completed checks.",
            "Collection does not generate articles or publish to Blogger or X."
        ]
    }
    write(CANDIDATES_FILE,candidate); write(REPORT_FILE,report); write(HISTORY_FILE,history)
    logging.info("v%s: %d observations -> %d conservative events -> %d pending candidates (%d recovered from history)",VERSION,len(obs),len(groups),len(selected),sum(1 for g in selected if g.get("recovered_from_history")))
    return 0
if __name__=="__main__":
    if "--self-test" in sys.argv: run_self_tests()
    else: raise SystemExit(main())
