#!/usr/bin/env python3
"""Give every article a real photo that ChelseaFeeds is allowed to use.

Priority: a freely licensed photo of the person in the story scoring at least 85
(commons_photos.py), then a Stamford Bridge photo, then the ChelseaFeeds logo.
Photos from other publishers are not used.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import tempfile
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

import commons_photos

WIDTH, HEIGHT = 1200, 675
TIMEOUT = (5, 30)
SITE = "https://www.chelseafeeds.com/"
PHOTO, LOGO = "wikimedia_commons_photo", "chelseafeeds_blog_logo"
BLOG_LOGO_URL = "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEj_LQEuUeApFnfW2_XrI4dtabQ38WxGe6ULYAvXpFm1XRpbsgd2oEM8x_F-X5I4PzOuBJIqEit80zFgQXXL05oL6ycNSTC1wb9bR0dvlwowu6Z9upUx1zZy15KI5SPFlqRP9zLXR9B37OTjpfbchhhT97kySZ5I36Vh9Qj0LNB_-yMw7pRHbLOo9I_Ceu8/w800/1001060295.png"
HEADERS = {"User-Agent": "ChelseaFeedsImageBot/3.0 (https://www.chelseafeeds.com/)"}
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def save_jpeg(image, path):
    image.convert("RGB").save(path, "JPEG", quality=91, optimize=True, progressive=True)


def logo_image(session, images_dir):
    response = session.get(BLOG_LOGO_URL, timeout=TIMEOUT)
    response.raise_for_status()
    raw = images_dir / "logo.source"
    raw.write_bytes(response.content)
    try:
        with Image.open(raw) as source:
            return ImageOps.fit(source.convert("RGB"), (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
    finally:
        raw.unlink(missing_ok=True)


def process_one(story, draft, images_dir, session, event_id="", used=()):
    images_dir.mkdir(parents=True, exist_ok=True)
    title = str(draft.get("title") or story.get("title") or "Chelsea news")
    soup = BeautifulSoup(str(draft.get("article_html") or ""), "html.parser")
    for section in soup.find_all("section"):  # sources and related links are not the story
        section.decompose()
    text = " ".join([str(story.get("title") or ""), str(draft.get("excerpt") or "")]) + ". " + soup.get_text(" ", strip=True)
    photo = image = None
    for finder in (lambda: commons_photos.find_person_photo(session, title, text, str(event_id), used),
                   lambda: commons_photos.find_stadium_photo(session, str(event_id), used)):
        try:
            photo = finder()
            if photo:
                image = commons_photos.frame(commons_photos.download(session, photo))
                break
        except Exception as exc:
            logging.warning("Photo step failed (%s: %s); trying the next option", type(exc).__name__, str(exc)[:160])
        photo = image = None
    if image is None:
        image = logo_image(session, images_dir)
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:75].strip("-") or "chelsea-story"
    filename = f"chelseafeeds-{base}-featured.jpg"
    destination = images_dir / filename
    save_jpeg(image, destination)
    asset = {"role": "thumbnail", "filename": filename, "local_path": f"images/{filename}", "alt_text": "ChelseaFeeds",
             "width": WIDTH, "height": HEIGHT, "bytes": destination.stat().st_size, "source_type": LOGO, "source_page": SITE,
             "source_image_url": BLOG_LOGO_URL, "credit_text": "Featured by ChelseaFeeds", "license_name": "", "license_url": "",
             "subject": "", "relevance_score": 0, "minimum_relevance": commons_photos.MIN_RELEVANCE, "branded": True}
    if photo:
        asset.update(alt_text=(f"{photo['subject']}" + (f", photographed in {photo['year']}" if photo["year"] else ""))[:250],
                     source_type=PHOTO, source_page=photo["page_url"], source_image_url=photo["download_url"],
                     credit_text=commons_photos.credit(photo), license_name=photo["license"], license_url=photo["license_url"],
                     subject=photo["subject"], commons_title=photo["title"], matched_in=photo["matched_in"],
                     relevance_score=photo["score"], score_parts=photo["points"], branded=False)
    return asset


def self_test():
    commons_photos.self_test()
    fake = {"title": "File:Mike Penders 2026.jpg", "page_url": "https://commons.wikimedia.org/wiki/File:Mike_Penders_2026.jpg",
            "download_url": "https://upload.wikimedia.org/a.jpg", "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "artist": "A. Photographer", "year": 2026, "subject": "Mike Penders", "score": 95, "points": {}, "matched_in": "headline"}
    saved = commons_photos.find_person_photo, commons_photos.find_stadium_photo, commons_photos.download
    try:
        commons_photos.download = lambda session, photo: Image.new("RGB", (1600, 1000), "navy")
        with tempfile.TemporaryDirectory() as tmp:
            commons_photos.find_person_photo = lambda *a: dict(fake)
            asset = process_one({}, {"title": "Mike Penders signs new Chelsea contract until 2033"}, Path(tmp), None)
            assert asset["source_type"] == PHOTO and asset["relevance_score"] == 95 and "A. Photographer" in asset["credit_text"]
            with Image.open(Path(tmp) / asset["filename"]) as image:
                assert image.format == "JPEG" and image.size == (WIDTH, HEIGHT)
            def broken(*a): raise requests.ConnectionError("down")
            commons_photos.find_person_photo = broken
            commons_photos.find_stadium_photo = lambda *a: dict(fake, subject="Stamford Bridge", score=0, matched_in="fallback")
            assert process_one({}, {"title": "Chelsea news round-up for Friday"}, Path(tmp), None)["subject"] == "Stamford Bridge"
    finally:
        commons_photos.find_person_photo, commons_photos.find_stadium_photo, commons_photos.download = saved
    print("PASS: matched photo first, Stamford Bridge second, saved as a 1200x675 JPEG with credit")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="output")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    output = Path(args.output)
    drafts_path, ready_path = output / "article_drafts.json", output / "blogger_ready_posts.json"
    if not drafts_path.is_file() or not ready_path.is_file():
        raise RuntimeError("Expected article_drafts.json and blogger_ready_posts.json in the processor output directory.")
    drafts_payload = json.loads(drafts_path.read_text(encoding="utf-8"))
    ready_payload = json.loads(ready_path.read_text(encoding="utf-8"))
    items = {str(x.get("event_id", "")): x for x in drafts_payload.get("drafts", [])}
    session = requests.Session()
    session.headers.update(HEADERS)
    counts, scores, eligible, held, used = {}, {}, [], [], set()
    for post in ready_payload.get("posts", []):
        event_id = str(post.get("event_id", ""))
        item = items.get(event_id)
        if not item:
            held.append({"event_id": event_id, "reason": "matching article draft not found"})
            continue
        draft = item.get("draft", {})
        story = {"title": item.get("collector_headline", ""), "team_scope": item.get("team_scope", "")}
        try:
            asset = process_one(story, draft, output / "images", session, event_id, used)
        except Exception as exc:
            reason = type(exc).__name__ + ": " + str(exc)[:250]
            logging.warning("Holding %s: featured image unavailable (%s)", event_id, reason)
            held.append({"event_id": event_id, "reason": reason})
            draft["image_generation_status"] = "featured_image_error"
            draft["image_note"] = "Featured image could not be created; article was not sent to Blogger."
            continue
        used.add(asset.get("commons_title", ""))
        logging.info("Featured image for %s: %s subject=%s relevance=%d%% licence=%s", event_id, asset["source_type"], asset["subject"] or "-", asset["relevance_score"], asset["license_name"] or "-")
        counts[asset["source_type"]] = counts.get(asset["source_type"], 0) + 1
        scores[event_id] = asset["relevance_score"]
        draft["image_assets"], draft["featured_image"] = [asset], asset
        draft["image_generation_status"] = asset["source_type"]
        draft["image_note"] = "Freely licensed Wikimedia Commons photo with credit, or the ChelseaFeeds logo."
        post["featured_image"], post["image_alt_text"] = asset, asset["alt_text"]
        eligible.append(post)
    ready_payload["posts"] = eligible
    pipeline = {"image_counts": counts, "relevance_scores": scores, "minimum_relevance": commons_photos.MIN_RELEVANCE,
                "eligible_blogger_posts": len(eligible), "held_for_image_review": held,
                "fallback_policy": "Stamford Bridge photo, then the ChelseaFeeds logo, when no photo of the person scores 85.", "news_publisher_photos_used": False}
    drafts_path.write_text(json.dumps(drafts_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ready_path.write_text(json.dumps(ready_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_path = output / "editorial_report.json"
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["thumbnail_method"] = "licensed_commons_photo_else_stadium_else_logo"
        report["featured_image_pipeline"] = pipeline
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"featured_image_pipeline": pipeline}, ensure_ascii=False))


if __name__ == "__main__":
    main()
