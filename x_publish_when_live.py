#!/usr/bin/env python3
"""Wait until a scheduled Blogger post is live, then publish its clickable website card to X."""
import os, re, sys, time, json
from urllib.parse import quote, urlparse
import requests
from requests_oauthlib import OAuth1Session

BLOGGER_API = "https://www.googleapis.com/blogger/v3"
REQUIRED_X_TAGS = ["#cfc", "#chelsea", "#chelseanews", "#chelseafc"]

X_LIMIT = 260
# Words that read badly just before an ellipsis.
DANGLING_WORDS = set("a an and as at but by for from his her in into its of on or the their to with".split())

def required(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing GitHub Actions secret: {name}")
    return value

def make_tags(title, labels):
    candidates = list(labels or [])
    # Add a few title-derived related keywords, excluding generic stop words.
    stop = {"chelsea","the","and","for","with","from","after","before","into","their","this","that","over","under","news","latest"}
    words = re.findall(r"[A-Za-z0-9]+", title)
    candidates.extend(w for w in words if len(w) >= 4 and w.lower() not in stop)
    tags, seen = list(REQUIRED_X_TAGS), {tag.lower() for tag in REQUIRED_X_TAGS}
    for raw in candidates:
        words = re.findall(r"[A-Za-z0-9]+", str(raw))
        if not words:
            continue
        tag = "".join(x.title() for x in words)
        if not tag or tag.lower() in seen:
            continue
        seen.add(tag.lower())
        tags.append("#" + tag)
        if len(tags) >= 5:
            break
    return tags

def conservative_x_length(text):
    # X shortens posted URLs to a fixed t.co length of 23 characters.
    text = re.sub(r"https?://\S+", "x" * 23, text)
    # Conservative Basic-tier guard: Unicode-heavy text is counted more strictly.
    total = 0
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:
            total += 2
        elif ch in "ilI.,'!|:; ":
            total += 1
        elif code < 128:
            total += 2
        else:
            total += 2
    return total

def shorten_headline(title, keep):
    """First `keep` words, ending cleanly with an ellipsis."""
    short = " ".join(title.split()[:keep]).rstrip(" ,;:-–—‑.")
    while len(short.split()) > 3 and short.split()[-1].lower() in DANGLING_WORDS:
        short = short.rsplit(" ", 1)[0].rstrip(" ,;:-–—‑.")
    return short + "…"

def fit_post(title, tags, article_url, limit=X_LIMIT):
    """Fit the post to the limit: drop optional tags first, then trim the headline.

    The link and the required hashtags are always kept. Only the X text is shortened.
    """
    title, tags = " ".join(title.split()), list(tags)
    def compose(headline):
        text = "\n\n".join(part for part in (headline, " ".join(tags), article_url) if part)
        return text, conservative_x_length(text)
    text, length = compose(title)
    while len(tags) > len(REQUIRED_X_TAGS) and length > limit:
        tags.pop()
        text, length = compose(title)
    keep = len(title.split()) - 1
    while length > limit and keep >= 3:
        text, length = compose(shorten_headline(title, keep))
        keep -= 1
    if length > limit:
        raise RuntimeError(f"Post cannot fit the X limit ({length}/{limit}); X post withheld.")
    return text, tags, length

def self_test():
    url = "https://www.chelseafeeds.com/2026/12/example-article.html"
    for title in ("Lampard reflects on Chelsea tenure: no regrets and a ‘different animal’ second spell",
                  "Chelsea’s January Transfer Puzzle: £47m Camara Deal Looms as Alonso Eyes Reinforcements",
                  "Chelsea's Transfer Radar: Yildiz, Kvaratskhelia and Quansah on the Club’s Wish List",
                  "Jamie Gittens back in training as Xabi Alonso weighs his role ahead of Coventry clash"):
        text, tags, length = fit_post(title, make_tags(title, ["Transfer"]), url)
        headline = text.split("\n\n")[0]
        assert length <= X_LIMIT and headline.endswith("…") and text.endswith(url), (length, text)
        assert tags == REQUIRED_X_TAGS and title.startswith(headline[:-1]), text
        print(f"{length}/{X_LIMIT} {headline}")
    title = "Chelsea win again"
    assert fit_post(title, make_tags(title, []), url)[0].startswith(title + "\n\n")
    print("PASS: long headlines are shortened for X; short ones are unchanged")

def main():
    blog_id = required("BLOGGER_BLOG_ID")
    client_id = required("BLOGGER_CLIENT_ID")
    client_secret = required("BLOGGER_CLIENT_SECRET")
    refresh_token = required("BLOGGER_REFRESH_TOKEN")
    post_id = required("BLOGGER_POST_ID")
    title = required("ARTICLE_TITLE")
    labels = json.loads(os.getenv("ARTICLE_LABELS_JSON", "[]"))

    token_response = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": refresh_token, "grant_type": "refresh_token"
    }, timeout=30)
    token_response.raise_for_status()
    access_token = token_response.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}
    post_url = f"{BLOGGER_API}/blogs/{quote(blog_id, safe='')}/posts/{quote(post_id, safe='')}"
    deadline = time.time() + 35 * 60
    live_post = None
    while time.time() < deadline:
        response = requests.get(post_url, headers=headers, timeout=30)
        if response.status_code == 404:
            time.sleep(5); continue
        response.raise_for_status()
        item = response.json()
        status = str(item.get("status", "")).upper()
        if status == "LIVE" or (item.get("url") and item.get("published") and not item.get("draft")):
            live_post = item
            break
        print(f"Blogger post is not live yet (status={status or 'pending'}); checking again in 30 seconds.", flush=True)
        time.sleep(5)
    if not live_post:
        raise RuntimeError("Blogger post did not become live within 35 minutes; X publication was withheld.")

    article_url = str(live_post.get("url", "")).strip()
    parsed_url = urlparse(article_url)
    if parsed_url.scheme != "https" or parsed_url.hostname not in {"www.chelseafeeds.com", "chelseafeeds.com"}:
        raise RuntimeError(f"Unexpected Blogger permalink; refusing to publish an unsafe or non-ChelseaFeeds link: {article_url!r}")

    tags = make_tags(title, labels)
    text, tags, length = fit_post(title, tags, article_url)

    auth = OAuth1Session(
        required("X_API_KEY"), client_secret=required("X_API_SECRET"),
        resource_owner_key=required("X_ACCESS_TOKEN"),
        resource_owner_secret=required("X_ACCESS_TOKEN_SECRET")
    )
    # Reserve a durable quota slot before any billable X write. Blogger is untouched.
    from x_sharing_guard import Ledger
    ledger = Ledger()
    decision, score = ledger.reserve(post_id, title, article_url)
    if decision != "APPROVED":
        print(json.dumps({"x_status": decision.lower(), "blogger_post_id": post_id,
                          "similarity": round(score, 4), "x_api_write_sent": False}))
        return
    print(f"X_GUARD_APPROVED post_id={post_id} similarity={score:.4f}", flush=True)
    # Do not attach media separately: X may prioritize uploaded media over the URL card.
    # The Blogger permalink carries the article-specific Open Graph image and X card metadata.
    tweet_response = auth.post(
        "https://api.x.com/2/tweets",
        json={"text": text},
        headers={"Content-Type": "application/json"},
        timeout=45
    )
    tweet_response.raise_for_status()
    tweet_id = tweet_response.json().get("data", {}).get("id", "")
    if not tweet_id:
        raise RuntimeError("X response has no tweet ID; reservation remains blocked for manual reconciliation.")
    ledger.finish(post_id, "published", tweet_id)
    print(json.dumps({
        "x_status": "published",
        "tweet_id": tweet_id,
        "tweet_url": f"https://x.com/i/web/status/{tweet_id}" if tweet_id else "",
        "blogger_post_id": post_id,
        "blogger_url": article_url,
        "card_mode": "website_link_preview",
        "media_uploaded_separately": False,
        "character_guard": length,
        "tags": tags
    }, ensure_ascii=False))

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        sys.exit(0)
    try:
        main()
    except Exception as exc:
        print(f"X_PUBLISH_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
