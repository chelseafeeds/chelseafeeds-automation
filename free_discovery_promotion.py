#!/usr/bin/env python3
"""Post-publication discovery and promotion for ChelseaFeeds.

This workflow never publishes Blogger posts. It only processes URLs found in the
completed scheduler's logs, verifies public availability, and notifies discovery
services. X remains owned by the existing LIVE-gated scheduler to avoid duplicates.
"""
from __future__ import annotations

import argparse
import html
import http.client
import json
import os
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse, urlunparse
import xmlrpc.client

import feedparser
import requests

SITE_HOSTS = {"www.chelseafeeds.com", "chelseafeeds.com"}
SITE_URL = "https://www.chelseafeeds.com/"
RSS_URL = SITE_URL + "feeds/posts/default?alt=rss&max-results=100"
SITEMAP_URLS = [SITE_URL + "sitemap.xml", SITE_URL + "sitemap-pages.xml"]
USER_AGENT = "ChelseaFeedsDiscovery/1.0 (+https://www.chelseafeeds.com/)"
HISTORY_PATH = Path("promotion_history.json")
REPORT_PATH = Path("promotion_report.json")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalized_article_url(value: str) -> str:
    parsed = urlparse(str(value or "").strip())
    if parsed.scheme != "https" or parsed.hostname not in SITE_HOSTS or not parsed.path:
        raise ValueError("URL is not a secure ChelseaFeeds article permalink")
    return urlunparse(("https", parsed.netloc.lower(), parsed.path, "", "", ""))


def load_history() -> dict:
    if not HISTORY_PATH.exists():
        return {"version": 1, "articles": {}}
    data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("articles", {}), dict):
        raise ValueError("promotion_history.json has an invalid structure")
    data.setdefault("version", 1)
    data.setdefault("articles", {})
    return data


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def download_scheduler_logs(session: requests.Session, repo: str, run_id: str, token: str) -> bytes:
    url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/logs"
    response = session.get(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }, timeout=60)
    response.raise_for_status()
    return response.content


def extract_scheduler_observations(zip_bytes: bytes) -> tuple[list[dict], dict]:
    """Extract only structured Blogger/X status lines; never retain raw logs."""
    posts: dict[str, dict] = {}
    social = {"x_status": "unreported", "x_detail": ""}
    with zipfile.ZipFile(BytesIO(zip_bytes)) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".txt"):
                continue
            try:
                content = archive.read(name).decode("utf-8", errors="replace")
            except Exception:
                continue
            for line in content.splitlines():
                if "X credentials are not configured" in line:
                    social = {"x_status": "credentials_absent", "x_detail": "Scheduler reported X credentials are not configured."}
                if "X_PUBLISH_ERROR:" in line:
                    social = {"x_status": "failed", "x_detail": line.strip()[-500:]}
                if "X announcement failed" in line or "X publication was withheld" in line:
                    social = {"x_status": "failed", "x_detail": line.strip()[-500:]}
                candidate_line = line.strip()
                match = re.search(r"(\{.*\})\s*$", candidate_line)
                if not match:
                    continue
                try:
                    obj = json.loads(match.group(1))
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("blogger_status") and obj.get("post_url"):
                    try:
                        article_url = normalized_article_url(obj["post_url"])
                    except ValueError:
                        continue
                    posts[article_url] = {
                        "url": article_url,
                        "title": str(obj.get("title") or "").strip(),
                        "blogger_status": str(obj.get("blogger_status")),
                        "post_id": str(obj.get("post_id") or ""),
                        "scheduled_for_utc": obj.get("scheduled_for_utc"),
                        "scheduler_observation": "publisher_output",
                    }
                if obj.get("x_status") == "published":
                    social = {
                        "x_status": "published",
                        "tweet_url": str(obj.get("tweet_url") or ""),
                        "x_detail": "Existing scheduler published the X announcement after Blogger LIVE confirmation.",
                    }
    return list(posts.values()), social


def fetch_public_article(session: requests.Session, url: str) -> dict:
    response = session.get(url, headers={"User-Agent": USER_AGENT}, timeout=35, allow_redirects=True)
    final_url = normalized_article_url(response.url)
    result = {
        "http_status": response.status_code,
        "final_url": final_url,
        "public_live_confirmed": False,
        "reason": "",
    }
    if response.status_code != 200:
        result["reason"] = f"Public page returned HTTP {response.status_code}"
        return result
    body = response.text[:2_000_000]
    canonical = re.search(r"""<link[^>]+rel=["']canonical["'][^>]+href=["']([^"']+)""", body, re.I)
    if not canonical:
        canonical = re.search(r"""<link[^>]+href=["']([^"']+)["'][^>]+rel=["']canonical""", body, re.I)
    canonical_url = ""
    if canonical:
        try:
            canonical_url = normalized_article_url(html.unescape(canonical.group(1)))
        except ValueError:
            canonical_url = ""
    if not canonical_url:
        result["reason"] = "No canonical permalink was found; public LIVE status remains unconfirmed"
        return result
    if canonical_url != final_url:
        result["reason"] = "Canonical URL does not match the submitted article permalink"
        return result
    if not re.search(r"<title[^>]*>.+?</title>", body, re.I | re.S):
        result["reason"] = "HTTP 200 but no article title element was found"
        return result
    if not re.search(r"""<meta[^>]+property=["']og:type["'][^>]+content=["']article""", body, re.I):
        # Blogger themes do not always emit og:type consistently; canonical + title
        # + a visible article body is sufficient, but the missing tag is recorded.
        has_article_body = bool(re.search(r"""<article\b|class=["'][^"']*(?:post-body|post-outer|blog-post)[^"']*["']""", body, re.I))
        if not has_article_body:
            result["reason"] = "HTTP 200 but article-body markup could not be confirmed"
            return result
        result["og_type_missing"] = True
    result["public_live_confirmed"] = True
    result["reason"] = "Public HTTP 200, canonical permalink and article markup confirmed"
    return result


def fetch_feed(session: requests.Session) -> dict:
    response = session.get(RSS_URL, headers={"User-Agent": USER_AGENT}, timeout=35)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(f"RSS feed parse failed: {parsed.bozo_exception}")
    urls = set()
    for entry in parsed.entries:
        link = str(entry.get("link") or "").strip()
        if link:
            try:
                urls.add(normalized_article_url(link))
            except ValueError:
                pass
    return {
        "url": RSS_URL,
        "http_status": response.status_code,
        "entries": len(parsed.entries),
        "article_urls": urls,
        "bozo": bool(parsed.bozo),
    }


def check_sitemaps(session: requests.Session) -> list[dict]:
    results = []
    for url in SITEMAP_URLS:
        try:
            response = session.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
            results.append({
                "url": url,
                "http_status": response.status_code,
                "available": response.status_code == 200,
                "content_type": response.headers.get("Content-Type", ""),
            })
        except requests.RequestException as exc:
            results.append({"url": url, "available": False, "error": f"{type(exc).__name__}: {exc}"})
    return results



def inspect_google_indexing(urls: list[str]) -> dict:
    """Read-only Search Console URL Inspection; never submits an indexing request."""
    raw_credentials = os.getenv("GSC_SERVICE_ACCOUNT_JSON", "").strip()
    site_url = os.getenv("GSC_SITE_URL", "").strip()
    if not raw_credentials or not site_url:
        return {"status": "blocked_not_configured", "detail": "GSC_SERVICE_ACCOUNT_JSON and GSC_SITE_URL are required for read-only URL Inspection; sitemap discovery remains available."}
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import AuthorizedSession
        info = json.loads(raw_credentials)
        credentials = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/webmasters.readonly"]
        )
        authorized = AuthorizedSession(credentials)
    except Exception as exc:
        return {"status": "configuration_error", "detail": f"{type(exc).__name__}: {exc}"}
    results = []
    for url in urls[:20]:
        try:
            response = authorized.post(
                "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                json={"inspectionUrl": url, "siteUrl": site_url, "languageCode": "en"},
                timeout=35,
            )
            if response.status_code >= 400:
                results.append({
                    "url": url,
                    "status": "retryable_error" if response.status_code == 429 or response.status_code >= 500 else "failed",
                    "http_status": response.status_code,
                    "detail": response.text[:300],
                })
                continue
            inspection = response.json().get("inspectionResult", {}).get("indexStatusResult", {})
            results.append({
                "url": url,
                "status": "inspected",
                "verdict": inspection.get("verdict", "unknown"),
                "coverage_state": inspection.get("coverageState", ""),
                "indexing_state": inspection.get("indexingState", ""),
                "last_crawl_time": inspection.get("lastCrawlTime", ""),
                "page_fetch_state": inspection.get("pageFetchState", ""),
                "google_canonical": inspection.get("googleCanonical", ""),
            })
        except Exception as exc:
            results.append({"url": url, "status": "retryable_error", "detail": f"{type(exc).__name__}: {exc}"})
    return {"status": "completed", "inspected": len(results), "results": results}


def submit_indexnow(session: requests.Session, article_urls: list[str]) -> dict:
    if not article_urls:
        return {"status": "skipped_no_new_urls"}
    key = os.getenv("INDEXNOW_KEY", "").strip()
    key_location = os.getenv("INDEXNOW_KEY_LOCATION", "").strip()
    if not key or not key_location:
        return {"status": "blocked_not_configured", "detail": "INDEXNOW_KEY and INDEXNOW_KEY_LOCATION are required; no request sent."}
    parsed_key = urlparse(key_location)
    if parsed_key.scheme != "https" or parsed_key.hostname not in SITE_HOSTS or not parsed_key.path.endswith(".txt"):
        return {"status": "blocked_invalid_key_location", "detail": "Key location must be an HTTPS .txt URL on the ChelseaFeeds hostname."}
    submitted_hosts = {urlparse(url).hostname for url in article_urls}
    if submitted_hosts and submitted_hosts != {parsed_key.hostname}:
        return {"status": "blocked_host_mismatch", "detail": "IndexNow key host must exactly match the hostname of every submitted permalink."}
    try:
        check = session.get(key_location, headers={"User-Agent": USER_AGENT}, timeout=25)
        if check.status_code != 200 or check.text.strip() != key:
            return {"status": "blocked_key_file_not_verified", "http_status": check.status_code, "detail": "Key file did not return the configured key exactly; no IndexNow request sent."}
    except requests.RequestException as exc:
        return {"status": "blocked_key_file_unreachable", "detail": f"{type(exc).__name__}: {exc}"}
    payload = {
        "host": parsed_key.hostname,
        "key": key,
        "keyLocation": key_location,
        "urlList": article_urls[:10000],
    }
    try:
        response = session.post("https://api.indexnow.org/indexnow", json=payload, timeout=35)
    except requests.RequestException as exc:
        return {"status": "retryable_error", "detail": f"{type(exc).__name__}: {exc}"}
    if response.status_code in (200, 202):
        return {"status": "accepted", "http_status": response.status_code, "submitted": len(payload["urlList"])}
    return {"status": "retryable_error" if response.status_code == 429 or response.status_code >= 500 else "failed",
            "http_status": response.status_code, "detail": response.text[:400]}


def pingomatic(session: requests.Session, article_count: int) -> dict:
    if article_count < 1:
        return {"status": "skipped_no_new_live_articles"}
    try:
        # Ping-O-Matic's XML-RPC endpoint accepts a blog name and homepage URL.
        class TimeoutSafeTransport(xmlrpc.client.SafeTransport):
            def make_connection(self, host):
                return http.client.HTTPSConnection(host, timeout=20)
        proxy = xmlrpc.client.ServerProxy(
            "https://rpc.pingomatic.com/",
            transport=TimeoutSafeTransport(),
            allow_none=True,
            use_builtin_types=True,
        )
        result = proxy.weblogUpdates.ping("ChelseaFeeds", SITE_URL)
        return {"status": "notified", "response": str(result)[:300]}
    except Exception as exc:
        return {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}


def facebook_share(session: requests.Session, article: dict) -> dict:
    token = os.getenv("FACEBOOK_PAGE_ACCESS_TOKEN", "").strip()
    page_id = os.getenv("FACEBOOK_PAGE_ID", "").strip()
    if not token or not page_id:
        return {"status": "draft_only_credentials_absent"}
    message = f"{article.get('title') or 'Chelsea FC update'}\n\nRead the full story on ChelseaFeeds:"
    graph_version = os.getenv("FACEBOOK_GRAPH_API_VERSION", "v22.0").strip()
    try:
        response = session.post(
            f"https://graph.facebook.com/{graph_version}/{page_id}/feed",
            data={"message": message, "link": article["url"], "access_token": token},
            timeout=35,
        )
    except requests.RequestException as exc:
        return {"status": "retryable_error", "detail": f"{type(exc).__name__}: {exc}"}
    if response.status_code >= 400:
        return {"status": "failed", "http_status": response.status_code, "detail": response.text[:300]}
    return {"status": "published", "post_id": response.json().get("id", "")}


def build_social_drafts(article: dict) -> dict:
    title = article.get("title") or "Chelsea FC update"
    url = article["url"]
    return {
        "facebook": f"{title}\n\nRead the full story: {url}",
        "reddit": f"{title}\n\n{url}",
    }


def process(run_id: str, repo: str) -> dict:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required to inspect the completed scheduler run.")
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    zip_bytes = download_scheduler_logs(session, repo, run_id, token)
    observations, x = extract_scheduler_observations(zip_bytes)
    history = load_history()
    now = utc_now()
    report = {
        "generated_at": now,
        "scheduler_run_id": run_id,
        "scheduler_conclusion": os.getenv("SCHEDULER_CONCLUSION", "manual"),
        "repository": repo,
        "observed_posts": len(observations),
        "posts": [],
        "discovery": {},
        "social": {"x": x, "facebook": "not_attempted", "reddit": "drafts_only"},
        "notes": [
            "Only URLs explicitly emitted by the Blogger publisher are considered.",
            "A post is promoted only after its public page returns HTTP 200 and article markup is confirmed.",
            "Google has no general-purpose URL ping endpoint; sitemap/feed availability is checked, not represented as an indexing request.",
            "X publication remains owned by the existing scheduler to prevent duplicate tweets.",
            "Reddit promotion is prepared as a share-ready draft; automated community posting is intentionally disabled.",
        ],
    }
    eligible = []
    for post in observations:
        url = post["url"]
        old = history["articles"].get(url, {})
        item = {**post, "discovery": {}, "social": {}}
        try:
            item["public"] = fetch_public_article(session, url)
        except requests.RequestException as exc:
            item["public"] = {"public_live_confirmed": False, "reason": f"{type(exc).__name__}: {exc}"}
        if not item["public"].get("public_live_confirmed"):
            if post.get("blogger_status") in {"scheduled", "already_scheduled"}:
                item["status"] = "scheduled"
            elif post.get("blogger_status") in {"saved_as_draft", "updated_existing_draft"}:
                item["status"] = "draft"
            else:
                item["status"] = "inaccessible_unconfirmed"
            report["posts"].append(item)
            continue
        item["status"] = "live_verified"
        eligible.append(item)
        report["posts"].append(item)

    feed = None
    try:
        feed = fetch_feed(session)
        report["discovery"]["rss"] = {
            "status": "available",
            "http_status": feed["http_status"],
            "entries": feed["entries"],
            "matching_live_articles": [p["url"] for p in eligible if p["url"] in feed["article_urls"]],
        }
    except Exception as exc:
        report["discovery"]["rss"] = {"status": "error", "detail": f"{type(exc).__name__}: {exc}"}
    report["discovery"]["sitemaps"] = check_sitemaps(session)
    gsc_urls = [p["url"] for p in eligible if not history["articles"].get(p["url"], {}).get("gsc_inspected_at")]
    gsc = inspect_google_indexing(gsc_urls)
    report["discovery"]["google"] = {
        "status": "sitemap_and_feed_checked",
        "indexing_api": "read_only_url_inspection",
        "inspection": gsc,
        "detail": "Google has no general-purpose URL-ping endpoint. Search Console URL Inspection is read-only and reports indexing state; it does not request indexing.",
    }
    if gsc.get("status") == "completed":
        for result in gsc.get("results", []):
            if result.get("status") == "inspected":
                history["articles"].setdefault(result["url"], {})["gsc_inspected_at"] = now

    feed_urls = feed["article_urls"] if feed else set()
    new_live = []
    eligible_for_ping = []
    for item in eligible:
        url = item["url"]
        old = history["articles"].get(url, {})
        record = old or {"first_seen_at": now}
        record.update({"title": item.get("title", ""), "public_live_confirmed": True, "last_verified_at": now})
        item["discovery"]["rss"] = "present" if url in feed_urls else "not_yet_in_feed"
        if url in feed_urls:
            record["rss_seen_at"] = record.get("rss_seen_at") or now
            if not old.get("indexnow_status") == "accepted":
                new_live.append(item)
            if not old.get("pingomatic_notified_at"):
                eligible_for_ping.append(item)
        history["articles"][url] = record

    indexnow = submit_indexnow(session, [p["url"] for p in new_live])
    report["discovery"]["indexnow"] = indexnow
    if indexnow.get("status") == "accepted":
        for item in new_live:
            history["articles"][item["url"]]["indexnow_status"] = "accepted"
            history["articles"][item["url"]]["indexnow_submitted_at"] = now
    ping_result = pingomatic(session, len(eligible_for_ping))
    report["discovery"]["pingomatic"] = ping_result
    if ping_result.get("status") == "notified":
        for item in eligible_for_ping:
            history["articles"][item["url"]]["pingomatic_notified_at"] = now

    for item in eligible:
        url = item["url"]
        old = history["articles"].get(url, {})
        if old.get("facebook_status") == "published":
            item["social"]["facebook"] = {"status": "already_published"}
        else:
            fb = facebook_share(session, item)
            item["social"]["facebook"] = fb
            if fb.get("status") == "published":
                history["articles"][url]["facebook_status"] = "published"
                history["articles"][url]["facebook_post_id"] = fb.get("post_id", "")
        item["social"]["share_drafts"] = build_social_drafts(item)
        item["social"]["x"] = x

    report["counts"] = {
        "scheduler_urls_observed": len(observations),
        "public_pages_confirmed_live": len(eligible),
        "not_yet_public_or_unconfirmed": len(observations) - len(eligible),
        "rss_visible": sum(1 for p in eligible if p["url"] in feed_urls),
        "facebook_published": sum(1 for p in eligible if p["social"].get("facebook", {}).get("status") == "published"),
        "facebook_draft_only": sum(1 for p in eligible if p["social"].get("facebook", {}).get("status") == "draft_only_credentials_absent"),
    }
    history["updated_at"] = now
    save_json(HISTORY_PATH, history)
    save_json(REPORT_PATH, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def self_test() -> None:
    assert normalized_article_url("https://www.chelseafeeds.com/2026/12/test.html") == "https://www.chelseafeeds.com/2026/12/test.html"
    for bad in ("http://www.chelseafeeds.com/x", "https://example.com/x", "https://chelseafeeds.com"):
        try:
            normalized_article_url(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unsafe URL accepted: {bad}")
    sample = b'2026-12-07T00:00:00Z {"blogger_status":"scheduled","post_url":"https://www.chelseafeeds.com/2026/12/sample.html","title":"Sample","post_id":"123"}\n2026-12-07T00:00:01Z {"x_status":"published","tweet_url":"https://x.com/i/web/status/1"}\n'
    import io
    mem = BytesIO()
    with zipfile.ZipFile(mem, "w") as z:
        z.writestr("job/log.txt", sample)
    posts, social = extract_scheduler_observations(mem.getvalue())
    assert len(posts) == 1 and posts[0]["blogger_status"] == "scheduled"
    assert social["x_status"] == "published"
    print("ChelseaFeeds discovery self-test passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        try:
            process(os.getenv("SCHEDULER_RUN_ID", ""), os.getenv("GITHUB_REPOSITORY", ""))
        except Exception as exc:
            print(f"DISCOVERY_PROMOTION_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.exit(1)
