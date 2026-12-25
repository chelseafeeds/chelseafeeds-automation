#!/usr/bin/env python3
"""Give every article an original ChelseaFeeds illustration.

Priority: a thumbnail drawn by thumbnail_art.py that scores at least 85% relevance to
the headline. Otherwise the ChelseaFeeds logo. Photos from other publishers are not used.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import tempfile
from pathlib import Path

import requests
from PIL import Image, ImageOps

import thumbnail_art

WIDTH, HEIGHT = 1200, 675
TIMEOUT = (5, 30)
SITE = "https://www.chelseafeeds.com/"
ILLUSTRATION, LOGO = "chelseafeeds_generated_illustration", "chelseafeeds_blog_logo"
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


def process_one(story, draft, images_dir, session, event_id=""):
    images_dir.mkdir(parents=True, exist_ok=True)
    title = str(draft.get("title") or story.get("title") or "Chelsea news")
    context = " ".join([str(story.get("title") or ""), str(draft.get("focus_keyword") or ""), str(draft.get("excerpt") or "")])
    image, info = thumbnail_art.render(title, context, story.get("team_scope", ""), str(event_id))
    source_type = ILLUSTRATION
    if info["relevance"] < thumbnail_art.MIN_RELEVANCE:
        logging.info("Thumbnail scored %d%% (needs %d%%); using the logo: %s", info["relevance"], thumbnail_art.MIN_RELEVANCE, title[:110])
        image, source_type = logo_image(session, images_dir), LOGO
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:75].strip("-") or "chelsea-story"
    filename = f"chelseafeeds-{base}-featured.jpg"
    destination = images_dir / filename
    save_jpeg(image, destination)
    return {
        "role": "thumbnail", "filename": filename, "local_path": f"images/{filename}",
        "alt_text": info["alt_text"] if source_type == ILLUSTRATION else "ChelseaFeeds",
        "width": WIDTH, "height": HEIGHT, "bytes": destination.stat().st_size, "source_type": source_type,
        "source_page": SITE, "source_image_url": "" if source_type == ILLUSTRATION else BLOG_LOGO_URL,
        "credit_text": "Illustration by ChelseaFeeds" if source_type == ILLUSTRATION else "Featured by ChelseaFeeds",
        "license_name": "", "license_url": "", "scene": info["scene"], "matched_terms": info["scene_terms"],
        "relevance_score": info["relevance"], "minimum_relevance": thumbnail_art.MIN_RELEVANCE, "branded": True,
    }


def self_test():
    thumbnail_art.self_test()
    with tempfile.TemporaryDirectory() as tmp:
        asset = process_one({"title": "Penders contract"}, {"title": "Chelsea goalkeeper Mike Penders signs new contract until 2033"}, Path(tmp), None)
        assert asset["source_type"] == ILLUSTRATION and asset["relevance_score"] >= 85 and asset["scene"] == "contract"
        with Image.open(Path(tmp) / asset["filename"]) as saved:
            assert saved.format == "JPEG" and saved.size == (WIDTH, HEIGHT)
    print("PASS: original illustration is first choice, scored and saved as a 1200x675 JPEG")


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
    counts, scores, eligible, held = {}, {}, [], []
    for post in ready_payload.get("posts", []):
        event_id = str(post.get("event_id", ""))
        item = items.get(event_id)
        if not item:
            held.append({"event_id": event_id, "reason": "matching article draft not found"})
            continue
        draft = item.get("draft", {})
        story = {"title": item.get("collector_headline", ""), "team_scope": item.get("team_scope", "")}
        try:
            asset = process_one(story, draft, output / "images", session, event_id)
        except Exception as exc:
            reason = type(exc).__name__ + ": " + str(exc)[:250]
            logging.warning("Holding %s: featured image unavailable (%s)", event_id, reason)
            held.append({"event_id": event_id, "reason": reason})
            draft["image_generation_status"] = "featured_image_error"
            draft["image_note"] = "Featured image could not be created; article was not sent to Blogger."
            continue
        logging.info("Featured image for %s: %s scene=%s relevance=%d%%", event_id, asset["source_type"], asset["scene"], asset["relevance_score"])
        counts[asset["source_type"]] = counts.get(asset["source_type"], 0) + 1
        scores[event_id] = asset["relevance_score"]
        draft["image_assets"], draft["featured_image"] = [asset], asset
        draft["image_generation_status"] = asset["source_type"]
        draft["image_note"] = "Original ChelseaFeeds illustration, or the ChelseaFeeds logo when relevance is under 85%."
        post["featured_image"], post["image_alt_text"] = asset, asset["alt_text"]
        eligible.append(post)
    ready_payload["posts"] = eligible
    pipeline = {"image_counts": counts, "relevance_scores": scores, "minimum_relevance": thumbnail_art.MIN_RELEVANCE,
                "eligible_blogger_posts": len(eligible), "held_for_image_review": held,
                "fallback_policy": "ChelseaFeeds logo when the illustration scores under 85%.", "third_party_photos_used": False}
    drafts_path.write_text(json.dumps(drafts_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ready_path.write_text(json.dumps(ready_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_path = output / "editorial_report.json"
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["thumbnail_method"] = "original_code_drawn_illustration_else_chelseafeeds_logo"
        report["featured_image_pipeline"] = pipeline
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"featured_image_pipeline": pipeline}, ensure_ascii=False))


if __name__ == "__main__":
    main()
