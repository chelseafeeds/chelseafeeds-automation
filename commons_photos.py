#!/usr/bin/env python3
"""Find a real, freely licensed photo of the person a ChelseaFeeds story is about.

Photos come from Wikimedia Commons, whose files may be reused commercially with credit.
Identity is checked, not guessed: the name in the headline is matched to a football
person in Wikidata, and only photos filed under that exact person are considered. Free
public endpoints, no key, no paid service.
"""
from __future__ import annotations

import hashlib
import html
import io
import logging
import re
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from story_dedupe import COMMON_PEOPLE, NOT_PEOPLE, opponents, plain

WIDTH, HEIGHT = 1200, 675
MIN_RELEVANCE = 85
COMMONS, WIKIDATA = "https://commons.wikimedia.org/w/api.php", "https://www.wikidata.org/w/api.php"
HEADERS = {"User-Agent": "ChelseaFeedsPhotoBot/1.0 (https://www.chelseafeeds.com/)"}
TIMEOUT = (6, 30)
CHELSEA = {"Q9616", "Q1071374"}  # refreshed from Wikidata by club_ids()
FOOTBALL_JOBS = {"Q937857", "Q628099", "Q3246315", "Q21057452"}  # player, manager, coach, women's-football roles
# Each checked by eye: the ground itself, no tour groups or identifiable members of the public.
STADIUM_PHOTOS = (
    "Outside Stamford Bridge (7234155976).jpg", "Outside Stamford Bridge (50302033152).jpg", "Stamford Bridge Clear Skies.JPG",
    "Stamford Bridge (6804129639).jpg", "Stamford Bridge 5 April 2017.jpg", "Stamford Bridge, London (2) (6884067202).jpg",
    "Chelsea Football Club, Stamford Bridge 08.jpg", "Chelsea Football Club, Stamford Bridge 13.jpg",
    "Chelsea Football Club, Stamford Bridge (Ank kumar) 10.jpg", "Chelsea Football Club, Stamford Bridge (Ank kumar) 18.jpg",
    "Chelsea Football Club, Stamford Bridge (Ank kumar) 22.jpg",
)
# Right person, poor picture (for example, facing away). Add file titles here to stop one being used.
BLOCKED = {"File:Cole Palmer 20042025 (3).jpg"}
LICENSE = re.compile(r"^(?:cc0|cc[- ]by(?:-sa)?[- ]\d|public domain|pd\b)", re.I)
UNSUITABLE = re.compile(r"signature|autograph|\blogo\b|crest|statue|est[aá]tua|sculpture|\bbust\b|muse[ou]|\bshirt\b|mural|graffiti|wax|chart|graph\b|\bmap\b|"
                        r"diagram|locker|tattoo|grave|banner|poster|sticker|card\b|boots\b|plaque|\bsign\b|programme|screenshot|"
                        r"\bfans?\b|supporter|\bflag|drawing|painting|cartoon|illustration|crowd|line[- ]?up|\bteams?\b|huddle|celebrat\w+ trophy|training ground|from behind", re.I)


def get(session, url, params, tries=5):
    params = dict(params, format="json", formatversion=2)
    for attempt in range(tries):
        response = session.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        error = {}
        if response.status_code not in (429, 500, 502, 503, 504):
            response.raise_for_status()
            data = response.json()
            error = data.get("error") or {}
            if not error:
                return data
        logging.info("Wikimedia busy (HTTP %s %s); retrying", response.status_code, error.get("code", ""))
        if attempt < tries - 1:
            time.sleep(min(30, max(4 * (attempt + 1), int(response.headers.get("retry-after") or 0))))
    raise RuntimeError(f"Wikimedia unavailable: HTTP {response.status_code} {error.get('code', '')}")


# ---------------------------------------------------------------- who is it about?

def full_names(text):
    """'First Last' pairs in reading order; accents removed."""
    names = []
    for match in re.finditer(r"\b([A-Z][a-z]+)\s+((?:(?:van|de|di|da|dos)\s+)?[A-Z][A-Za-z'-]{2,})\b", plain(text)):
        first, last = match.group(1), match.group(2)
        if first.lower() in NOT_PEOPLE or last.split()[-1].lower() in NOT_PEOPLE:
            continue
        names.append(f"{first} {last}")
    return list(dict.fromkeys(names))


def people_in_story(title, article_text=""):
    """[(full name, where)] - headline names first, then the article's main person."""
    in_article = full_names(article_text)
    head, found = plain(title), []
    for name in full_names(title):
        # Title Case headlines make false pairs, so the article must use the name too.
        if not in_article or name in in_article or name.split()[-1] in {x.split()[-1] for x in in_article}:
            found.append((head.find(name), next((x for x in in_article if x.split()[-1] == name.split()[-1] and x[0] == name[0]), name)))
    for name in in_article:  # headlines often give only the surname
        spot = re.search(r"\b" + re.escape(name.split()[-1]) + r"\b", head)
        if spot and name.split()[-1] not in {x.split()[-1] for _, x in found}:
            found.append((spot.start(), name))
    found.sort(key=lambda x: (x[1].split()[-1].lower() in COMMON_PEOPLE, x[0]))
    result = [(name, "headline") for _, name in found]
    body = plain(article_text)
    counts = sorted(((len(re.findall(r"\b" + re.escape(n.split()[-1]) + r"\b", body)), n) for n in in_article), reverse=True)
    result += [(n, "article") for k, n in counts[:3] if k >= 3 and n not in dict(result)]
    return result[:6]


def claims(entity, prop):
    values = []
    for claim in (entity.get("claims") or {}).get(prop, []):
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if value is not None:
            values.append((value.get("id") if isinstance(value, dict) and "id" in value else value, claim.get("qualifiers") or {}))
    return values


def year_of(value):
    match = re.search(r"(?:19|20)\d\d", str(value or ""))
    return int(match.group(0)) if match else None


def qualifier_year(qualifiers, prop):
    for item in qualifiers.get(prop, []):
        return year_of(((item.get("datavalue") or {}).get("value") or {}).get("time"))
    return None


def club_ids(session):
    """Wikidata ids for Chelsea's men's, women's and youth teams."""
    if not getattr(club_ids, "done", False):
        club_ids.done = True
        for term in ("Chelsea F.C.", "Chelsea F.C. Women", "Chelsea F.C. Under-23s and Academy"):
            for row in get(session, WIKIDATA, {"action": "wbsearchentities", "search": term, "language": "en", "limit": 3}).get("search", []):
                if "chelsea" in str(row.get("label", "")).lower() and "football" in str(row.get("description", "")).lower():
                    CHELSEA.add(row["id"])
    return CHELSEA


def commons_category(entity):
    link = ((entity.get("sitelinks") or {}).get("commonswiki") or {}).get("title", "")
    return link.split(":", 1)[1] if link.startswith("Category:") else None


PEOPLE = {}


def identify(session, name):
    if name not in PEOPLE:
        PEOPLE[name] = look_up(session, name)
    return PEOPLE[name]


def look_up(session, name):
    """The football person with this name, preferring one connected with Chelsea."""
    rows = get(session, WIKIDATA, {"action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": 7}).get("search", [])
    if not rows:
        return None
    entities = get(session, WIKIDATA, {"action": "wbgetentities", "ids": "|".join(r["id"] for r in rows),
                                       "props": "claims|labels|descriptions|sitelinks", "languages": "en", "sitefilter": "commonswiki"}).get("entities", {})
    clubs, best = club_ids(session), None
    for order, row in enumerate(rows):
        entity = entities.get(row["id"]) or {}
        jobs = {job for job, _ in claims(entity, "P106")}
        about = ((entity.get("descriptions") or {}).get("en") or {}).get("value", "").lower()
        if not (jobs & FOOTBALL_JOBS or "football" in about):
            continue
        spells = [(qualifier_year(q, "P580"), qualifier_year(q, "P582")) for club, q in claims(entity, "P54") + claims(entity, "P6087") if club in clubs]
        person = {"id": row["id"], "name": ((entity.get("labels") or {}).get("en") or {}).get("value") or name,
                  "chelsea": bool(spells), "spells": spells,
                  "category": next((v for v, _ in claims(entity, "P373")), None) or commons_category(entity), "image": next((v for v, _ in claims(entity, "P18")), None)}
        if not person["category"] and not person["image"]:
            continue
        rank = (not person["chelsea"], order)
        if best is None or rank < best[0]:
            best = (rank, person)
    return best[1] if best else None


# ---------------------------------------------------------------- which photo?

def text_of(value):
    return re.sub(r"\s+", " ", BeautifulSoup(html.unescape(str(value or "")), "html.parser").get_text(" ", strip=True)).strip()


def photo_record(page):
    info = (page.get("imageinfo") or [{}])[0]
    meta = {k: text_of(v.get("value")) for k, v in (info.get("extmetadata") or {}).items() if isinstance(v, dict)}
    taken = year_of(meta.get("DateTimeOriginal")) or year_of(page.get("title"))
    link = str(meta.get("LicenseUrl") or "")
    return {"title": page.get("title", ""), "page_url": info.get("descriptionurl", ""),
            "download_url": info.get("thumburl") or info.get("url", ""), "width": info.get("width") or 0, "height": info.get("height") or 0,
            "mime": info.get("mime", ""), "license": meta.get("LicenseShortName", ""),
            "license_url": re.sub(r"^(?:http:)?//", "https://", link) if link else "",
            "artist": re.sub(r"\s*\(talk\).*$", "", meta.get("Artist", ""))[:90],
            "text": " ".join([page.get("title", ""), meta.get("ImageDescription", ""), meta.get("ObjectName", ""), meta.get("Categories", "")]), "year": taken}


def usable(photo):
    return bool(photo["mime"] == "image/jpeg" and photo["width"] >= 700 and photo["height"] >= 450
                and photo["width"] / max(1, photo["height"]) < 2.6
                and LICENSE.search(photo["license"]) and photo["page_url"].startswith("https://commons.wikimedia.org/")
                and re.match(r"https://(?:upload|thumb)\.wikimedia\.org/", photo["download_url"])
                and (photo["artist"] or re.search(r"cc0|public|pd", photo["license"], re.I))
                and photo["title"] not in BLOCKED and not UNSUITABLE.search(photo["title"]))


IMAGE_INFO = {"action": "query", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1280,
              "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|DateTimeOriginal|ImageDescription|ObjectName|Categories"}


def collect(session, params, limit, tries):
    """Gather files page by page, keeping what arrived if Wikimedia gets busy."""
    pages, more = [], {}
    while len(pages) < limit:
        try:
            data = get(session, COMMONS, dict(IMAGE_INFO, **params, **more), tries)
        except Exception as exc:
            logging.info("PHOTO_SOURCE_SKIPPED %s (%s)", params.get("gsrsearch") or params.get("gcmtitle"), str(exc)[:90])
            break
        pages += (data.get("query") or {}).get("pages") or []
        more = data.get("continue") or {}
        if not more:
            break
    return [photo_record(p) for p in pages if p.get("imageinfo")]


def search_photos(session, query, limit=150):
    """Commons search. deepcat: also looks inside nested albums. Sometimes busy."""
    return collect(session, {"generator": "search", "gsrsearch": query + " filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 50}, limit, 2)


def album_photos(session, category, limit=200):
    """Files directly in one album. Does not depend on the search service."""
    return collect(session, {"generator": "categorymembers", "gcmtitle": "Category:" + category, "gcmtype": "file", "gcmlimit": 50}, limit, 4)


def person_photos(session, person):
    """Photos filed under, or tagged as showing, exactly this person."""
    found, year = {}, datetime.now(timezone.utc).year
    def add(photos, verified):
        for photo in photos:
            photo["verified"] = verified or found.get(photo["title"], {}).get("verified", False)
            found[photo["title"]] = photo
    if person["category"]:
        add(album_photos(session, person["category"]), True)
        album = f'deepcat:"{person["category"]}"'
        add(search_photos(session, album + " Chelsea", 100), True)
        add(search_photos(session, album), True)
    add(search_photos(session, f"haswbstatement:P180={person['id']}", 100), True)
    if person["image"]:
        # The main picture is trusted only when its own title names the person.
        surname = plain(person["name"]).split()[-1].lower()
        add([dict(p, lead=surname in plain(p["title"]).lower()) for p in file_photo(session, person["image"])], True)
    # A bare name can belong to someone else, so these must also mention Chelsea.
    add([p for p in search_photos(session, f'intitle:"{person["name"]}" Chelsea', 50) if p["title"] not in found and "chelsea" in p["text"].lower()], False)
    logging.info("PHOTO_POOL person=%s files=%d newest=%s", person["name"], len(found), max((p["year"] or 0 for p in found.values() if (p["year"] or 0) <= year), default="-"))
    return list(found.values())


def file_photo(session, filename):
    data = get(session, COMMONS, dict(IMAGE_INFO, titles="File:" + filename))
    return [photo_record(p) for p in (data.get("query") or {}).get("pages") or [] if p.get("imageinfo")]


def score_photo(photo, person, where, now_year=None):
    """0-100. 50 right person, 20 Chelsea setting, 15 right period, 15 clear picture."""
    now_year = now_year or datetime.now(timezone.utc).year
    low, surname = plain(photo["text"]).lower(), plain(person["name"]).split()[-1].lower()
    own_text = plain(photo["title"]).lower()
    points = {"person": (50 if where == "headline" else 45) if surname in own_text or photo.get("lead") else 30,
              "setting": 20 if "chelsea" in low else 0 if opponents(photo["title"]) else 10}  # 0: another club's match
    year, age = photo["year"], None
    if year:
        age = now_year - year
    in_spell = bool(year) and any((start or 1900) <= year <= (end or now_year) for start, end in person.get("spells", []))
    points["period"] = 0 if age is None else 15 if age <= 2 or in_spell else 10 if age <= 4 else 4 if age <= 6 else 0
    ratio = photo["width"] / max(1, photo["height"])
    # Close-ups are cropped by hand on Commons, or picked as the person's main picture.
    close_up = photo.get("lead") or re.search(r"cropped|portrait|headshot", own_text) or ratio < 0.85
    points["quality"] = (6 if photo["width"] >= 1200 else 5 if photo["width"] >= 900 else 3) + (3 if 1.2 <= ratio <= 2.2 else 2) + (6 if close_up else 1)
    others = [n for n in full_names(re.sub(r"[_,&]| and ", " . ", photo["title"].split(":", 1)[-1])) if n.split()[-1].lower() != surname and surname not in n.lower()]
    points["other_people"] = -6 if others and not photo.get("lead") else 0
    return sum(points.values()), points


def seeded(items, seed):
    return sorted(items, key=lambda p: hashlib.sha256((seed + p["title"]).encode()).hexdigest())


def find_person_photo(session, title, article_text="", seed="", used=()):
    """Best photo scoring MIN_RELEVANCE or more, or None with the closest miss logged."""
    closest = None
    for name, where in people_in_story(title, article_text):
        person = identify(session, name)
        if not person or (where == "article" and not person["chelsea"]):
            continue
        unique = {p["title"]: p for p in person_photos(session, person) if usable(p)}
        ranked = sorted(((score_photo(p, person, where), p) for p in unique.values()), key=lambda x: x[0][0], reverse=True)
        logging.info("PHOTO_SEARCH person=%s (%s, %s) usable=%d best=%s", person["name"], person["id"], where, len(ranked), ranked[0][0][0] if ranked else "-")
        if ranked and (closest is None or ranked[0][0][0] > closest[0]):
            closest = (ranked[0][0][0], person["name"])
        good = [(score, points, p) for (score, points), p in ranked if score >= MIN_RELEVANCE]
        good = [g for g in good if g[2]["title"] not in used] or good
        if good:
            # Rotate between equally suitable photos so one player's stories do not all look the same.
            near = {p["title"]: (score, points) for score, points, p in good if score >= good[0][0] - 4}
            photo = seeded([p for _, _, p in good if p["title"] in near], seed)[0]
            score, points = near[photo["title"]]
            return dict(photo, subject=person["name"], score=score, points=points, matched_in=where)
    if closest:
        logging.info("PHOTO_NONE_OVER_%d closest=%s scored %d", MIN_RELEVANCE, closest[1], closest[0])
    return None


def find_stadium_photo(session, seed="", used=()):
    """Stand-in when nobody in the story has a suitable photo. Not scored as a match."""
    data = get(session, COMMONS, dict(IMAGE_INFO, titles="|".join("File:" + t for t in STADIUM_PHOTOS)))
    photos = [p for p in (photo_record(x) for x in (data.get("query") or {}).get("pages") or [] if x.get("imageinfo")) if usable(p)]
    logging.info("STADIUM_POOL files=%d", len(photos))
    choices = [p for p in photos if p["title"] not in used] or photos
    return dict(seeded(choices, seed)[0], subject="Stamford Bridge", score=0, points={}, matched_in="fallback") if choices else None


# ---------------------------------------------------------------- finished picture

def download(session, photo):
    for attempt in range(3):
        response = session.get(photo["download_url"], headers=HEADERS, timeout=TIMEOUT)
        if response.status_code in (429, 503) and attempt < 2:
            time.sleep(6 * (attempt + 1))
            continue
        break
    response.raise_for_status()
    if not response.headers.get("content-type", "").startswith("image/") or len(response.content) > 15 * 1024 * 1024:
        raise RuntimeError("Commons did not return a usable image")
    with Image.open(io.BytesIO(response.content)) as source:
        return ImageOps.exif_transpose(source).convert("RGB")


def frame(image):
    """1200x675. Wide photos fill it; tall ones sit whole on a soft copy of themselves."""
    if image.width / image.height >= 1.2:
        return ImageOps.fit(image, (WIDTH, HEIGHT), Image.Resampling.LANCZOS, centering=(0.5, 0.08))
    back = ImageOps.fit(image, (WIDTH, HEIGHT), Image.Resampling.BICUBIC, centering=(0.5, 0.3)).filter(ImageFilter.GaussianBlur(28))
    back = ImageEnhance.Brightness(back).enhance(0.6)
    # Trim very tall photos from the bottom, where the legs are, never from the head.
    if image.width / image.height < 0.8:
        image = image.crop((0, 0, image.width, int(image.width / 0.8)))
    front = image.resize((round(HEIGHT * image.width / image.height), HEIGHT), Image.Resampling.LANCZOS)
    back.paste(front, ((WIDTH - front.width) // 2, 0))
    return back


def credit(photo):
    when = f", pictured in {photo['year']}" if photo.get("year") else ""
    return f"{photo['subject']}{when}. Photo: {photo['artist'] or 'Unknown author'} / Wikimedia Commons (cropped)"


def self_test():
    assert people_in_story("Alonso gives update on Palmer after burglary", "Xabi Alonso said Cole Palmer was fine. Palmer will train.")[0][0] == "Cole Palmer"
    assert people_in_story("Reece James returns to Chelsea training", "Reece James trained on Friday.")[0] == ("Reece James", "headline")
    assert people_in_story("Chelsea lose at Villa", "Chelsea struggled. Cole Palmer tried. Palmer shot wide. Palmer went off.") == [("Cole Palmer", "article")]
    good = {"title": "File:Cole Palmer Chelsea 2026.jpg", "text": "Cole Palmer Chelsea 2026", "year": 2026, "width": 3000, "height": 2000, "mime": "image/jpeg",
            "license": "CC BY-SA 4.0", "page_url": "https://commons.wikimedia.org/wiki/File:X.jpg", "download_url": "https://upload.wikimedia.org/x.jpg", "artist": "A. Photographer"}
    person = {"name": "Cole Palmer", "spells": [(2023, None)]}
    assert usable(good) and score_photo(dict(good, lead=True), person, "headline", 2026)[0] == 100
    assert score_photo(dict(good, title="File:IMG 1.jpg", text="Manchester City youth", year=2019), person, "headline", 2026)[0] < MIN_RELEVANCE
    assert score_photo(dict(good, text="File:Cole Palmer Manchester City", title="File:Cole Palmer.jpg", year=2019), person, "headline", 2026)[0] < MIN_RELEVANCE
    assert score_photo(dict(good, title="File:Manchester City Cole Palmer (cropped).jpg", text="Manchester City", year=2023), person, "headline", 2026)[0] < MIN_RELEVANCE
    # Right album but the title does not say it is him: probably a team or crowd picture.
    assert score_photo(dict(good, title="File:Chelsea v Leeds 32.jpg"), person, "headline", 2026)[0] < MIN_RELEVANCE
    assert score_photo(dict(good, title="File:Bara Ndiaye France v Senegal.jpg", text="Senegal"), person, "headline", 2026)[0] < MIN_RELEVANCE
    assert score_photo(dict(good, title="File:Antoine Semenyo 11, Cole Palmer 10.jpg"), person, "headline", 2026)[0] < score_photo(good, person, "headline", 2026)[0]
    for change in ({"license": "CC BY-NC 2.0"}, {"license": "All rights reserved"}, {"license": ""}, {"license": "Fair use"}, {"artist": ""},
                   {"title": "File:Cole Palmer signature.jpg"}, {"download_url": "https://media.gettyimages.com/x.jpg"}):
        assert not usable(dict(good, **change)), change
    for size in ((2000, 1200), (900, 1400), (1000, 1000)):
        assert frame(Image.new("RGB", size, "navy")).size == (WIDTH, HEIGHT)
    assert credit(dict(good, subject="Cole Palmer")) == "Cole Palmer, pictured in 2026. Photo: A. Photographer / Wikimedia Commons (cropped)"
    print("PASS: people, licence, relevance, framing and credit checks")


if __name__ == "__main__":
    self_test()
