#!/usr/bin/env python3
"""Extra publishers checked for Chelsea stories, on top of the direct RSS feeds.

Every publisher below has already carried at least one Chelsea story in this project's
history. Each is read through a Bing News search feed limited to its own site, so one
publisher changing its RSS address cannot silently remove a source. A third of the list
is checked on each run to stay polite. Reprint sites (MSN, AOL) are left out on purpose:
they caused many of the repeated stories.
"""
from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs, quote_plus, urlparse

import feedparser
import requests

import collect_news as c

GROUPS, WORKERS = 3, 6
PUBLISHERS = """
goal.com teamtalk.com yardbarker.com sportsmole.co.uk thechelseachronicle.com dazn.com givemesport.com
footballtransfers.com apnews.com tribuna.com nbcsports.com usatoday.com dailypost.ng khelnow.com sportskeeda.com
vavel.com bolavip.com telegraph.co.uk aljazeera.com metro.co.uk footballfancast.com onefootball.com squawka.com
straitstimes.com theprideoflondon.com reuters.com eplindex.com legit.ng radiotimes.com punchng.com sportwitness.co.uk
westlondonsport.com rte.ie tribalfootball.com soccernews.com malaymail.com yorkshirepost.co.uk thesun.ie
sportingnews.com kickoff.com the4thofficial.net chelseanews.com beinsports.com en.as.com sportbible.com pulse.ng
channelnewsasia.com expressandstar.com manchestereveningnews.co.uk sportstar.thehindu.com express.co.uk
eyefootball.com besoccer.com footballleagueworld.co.uk balls.ie irishexaminer.com clutchpoints.com sports.ndtv.com
forbes.com ghanasoccernet.com getfootballnewsfrance.com irishnews.com thisisanfield.com liverpoolecho.co.uk
france24.com indiatoday.in soccerladuma.co.za arabnews.com irishtimes.com afrik-foot.com foxsports.com
tntsports.co.uk thefootballfaithful.com fawslfulltime.co.uk coventrytelegraph.net bleacherreport.com hayters.com
uefa.com myjoyonline.com lbc.co.uk nypost.com canadiansoccerdaily.com
""".split()


def base_domain(url):
    host = c.domain(url)
    for prefix in ("feeds.", "newsrss."):
        host = host.removeprefix(prefix)
    return {"bbci.co.uk": "bbc.co.uk", "skynews.com": "news.sky.com"}.get(host, host)


def all_publishers(extra_feeds=()):
    """Distinct publishers the collector checks, counting each site once."""
    feeds = {base_domain(f["url"]) for f in list(c.FEEDS) + list(extra_feeds)}
    return sorted(feeds | {"chelseafc.com"} | set(PUBLISHERS))


def current_group():
    run = os.getenv("GITHUB_RUN_NUMBER", "")
    return (int(run) if run.isdigit() else int(time.time() // 1500)) % GROUPS


def article_url(link):
    """Bing wraps each result; read the publisher's address from the wrapper."""
    if c.matches(c.domain(link), {"bing.com"}):
        link = (parse_qs(urlparse(link).query).get("url") or [""])[0]
    return c.normalize_url(link)


def read_publisher(site):
    url = "https://www.bing.com/news/search?q=" + quote_plus(f"Chelsea site:{site}") + "&format=rss"
    row = {"source": f"{site} (publisher search)", "url": url, "status": "failed", "entries_received": 0,
           "observations_collected": 0, "error": None}
    found = []
    try:
        response = requests.get(url, timeout=c.TIMEOUT, headers={"User-Agent": "Mozilla/5.0 (compatible; ChelseaFeedsSourceDiscovery/2.0)"})
        response.raise_for_status()
        entries = feedparser.parse(response.content).entries
        row["entries_received"] = len(entries)
        cutoff = c.now() - timedelta(hours=c.MAX_AGE_HOURS)
        for entry in entries:
            published, link = c.parse_date(entry), article_url(entry.get("link", ""))
            if not published or published < cutoff or not c.matches(c.domain(link), {site}):
                continue
            item = c.observation(entry.get("title"), entry.get("summary", ""), link, "Publisher search: " + site, site, published)
            if item:
                found.append(item)
        row["observations_collected"] = len(found)
        row["status"] = "success" if found else "empty"
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        logging.warning("%s: %s", site, row["error"])
    return found, row


def discover_publishers(group=None):
    group = current_group() if group is None else group
    sites = PUBLISHERS[group::GROUPS]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(read_publisher, sites))
    return [item for found, _ in results for item in found], [row for _, row in results]


def self_test():
    assert len(PUBLISHERS) == len(set(PUBLISHERS))
    assert len(all_publishers()) >= 100, len(all_publishers())
    assert sorted(s for g in range(GROUPS) for s in PUBLISHERS[g::GROUPS]) == sorted(PUBLISHERS)
    assert not {"msn.com", "aol.com", "aol.co.uk"} & set(all_publishers())
    wrapped = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url=https%3a%2f%2fwww.teamtalk.com%2fchelsea%2fstory-one&c=1"
    assert article_url(wrapped) == "https://www.teamtalk.com/chelsea/story-one"
    assert article_url("https://www.bing.com/news/other") == ""
    # One publisher failing must not stop the rest.
    original, stamp = requests.get, c.now().strftime("%a, %d %b %Y %H:%M:%S GMT")
    class Reply:
        content = (f"<rss><channel><item><title>Chelsea agree deal</title><link>{wrapped.replace('&', '&amp;')}</link>"
                   f"<description>Chelsea FC news</description><pubDate>{stamp}</pubDate></item></channel></rss>").encode()
        def raise_for_status(self): pass
    def fake(url, **_):
        if "goal.com" in url: raise requests.ConnectionError("down")
        return Reply()
    try:
        requests.get = fake
        assert read_publisher("goal.com")[1]["status"] == "failed"
        items, row = read_publisher("teamtalk.com")
        assert row["status"] == "success" and items[0]["publisher_domain"] == "teamtalk.com"
        assert read_publisher("reuters.com")[0] == []  # results from another site are ignored
    finally:
        requests.get = original
    print(f"PASS: {len(all_publishers())} distinct publishers, rotation covers all, failures isolated")


if __name__ == "__main__":
    self_test()
