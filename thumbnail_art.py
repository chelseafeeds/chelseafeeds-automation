#!/usr/bin/env python3
"""Draw original ChelseaFeeds thumbnails from code.

Every picture is drawn here with Pillow: no photos, club crests, sponsor logos or
player likenesses, and no paid image service. The scene is chosen from the article's
own headline and the result is scored; anything under MIN_RELEVANCE is not used.
"""
from __future__ import annotations

import hashlib
import math
import random
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from story_dedupe import people, plain, title_terms

WIDTH, HEIGHT = 1200, 675
S = 2  # drawn at double size, then reduced for clean edges
MIN_RELEVANCE = 85
FONT = Path(__file__).resolve().parent / "assets" / "fonts" / "Anton-Regular.ttf"

NAVY, BLUE, SKY, WHITE = (7, 20, 38), (3, 70, 148), (96, 165, 235), (255, 255, 255)
GOLD, RED, GREEN, INK = (240, 190, 70), (214, 48, 49), (34, 139, 84), (18, 32, 52)
PALE, GREY = (226, 235, 246), (150, 168, 190)

CLUBS = {
    "arsenal": ((219, 0, 7), WHITE), "aston villa": ((103, 14, 54), (149, 191, 229)), "villa": ((103, 14, 54), (149, 191, 229)),
    "bournemouth": ((200, 20, 30), (20, 20, 20)), "brentford": ((205, 25, 35), WHITE), "brighton": ((0, 87, 184), WHITE),
    "burnley": ((108, 29, 69), (153, 214, 234)), "coventry": ((120, 190, 235), WHITE), "crystal palace": ((196, 18, 46), (27, 69, 143)),
    "palace": ((196, 18, 46), (27, 69, 143)), "derby": (WHITE, (20, 20, 20)), "everton": ((39, 68, 136), WHITE), "fulham": (WHITE, (20, 20, 20)),
    "leeds": (WHITE, (29, 66, 138)), "leicester": ((0, 83, 160), GOLD), "liverpool": ((200, 16, 46), WHITE),
    "manchester city": ((108, 171, 221), WHITE), "man city": ((108, 171, 221), WHITE), "manchester united": ((218, 41, 28), WHITE),
    "man utd": ((218, 41, 28), WHITE), "man united": ((218, 41, 28), WHITE), "newcastle": ((25, 25, 25), WHITE),
    "nottingham forest": ((221, 0, 0), WHITE), "forest": ((221, 0, 0), WHITE), "southampton": ((215, 25, 32), WHITE),
    "sunderland": ((235, 23, 43), WHITE), "tottenham": (WHITE, (19, 34, 87)), "spurs": (WHITE, (19, 34, 87)),
    "west ham": ((122, 38, 58), (27, 177, 231)), "wolves": ((253, 185, 19), (20, 20, 20)), "barcelona": ((165, 0, 68), (0, 77, 152)),
    "real madrid": (WHITE, GOLD), "bayern": ((220, 5, 45), WHITE), "psg": ((0, 65, 112), RED), "paris": ((0, 65, 112), RED),
    "juventus": (WHITE, (20, 20, 20)), "birmingham": ((0, 70, 173), WHITE), "bristol city": ((224, 40, 40), WHITE),
    "london city": ((60, 60, 70), GOLD), "strasbourg": ((0, 120, 200), WHITE),
}

# Order matters: the more specific subject is listed first.
SCENES = [
    ("crime", "Off the pitch", r"burgl|robb(?:ed|ery)|break-?in|police|arrest|court\b"),
    ("contract", "Contract", r"contract|new (?:\w+[- ]){0,3}deal|extends? (?:his |her )?stay|commits? (?:his|her)? ?future|long-term|seven-year|until 20\d\d|tie[sd]? down|lock(?:s|ed)? (?:up|down)"),
    ("watch", "How to watch", r"tv channel|live stream|how to watch|broadcast|where to watch|on tv|tv coverage|streamed"),
    ("tickets", "Tickets", r"\btickets?\b|membership|hospitality"),
    ("christmas", "Christmas", r"christmas|festive|boxing day|new year"),
    ("draw", "Cup draw", r"(?:round|cup|knockout|quarter-?final) draw|draw (?:in full|ball|huge)|ball numbers|drawn against|pitted against|discover .*opponents|face trip to"),
    ("kit", "Kit", r"\bkit\b|\bshirt\b|jersey|\bstrip\b"),
    ("suspension", "Discipline", r"suspen|\bban(?:ned|s)?\b|red card|sent off|\bfined?\b|charged"),
    ("var", "Refereeing", r"\bvar\b|referee|ref watch|controversial decision|handball|penalty (?:call|review|decision)"),
    ("lineup", "Team news", r"line-?ups?\b|predicted (?:xi|team)|starting xi|\bxi\b|formation|tactic|team news|selection|who should|dream xi|start(?:s|ing)? (?:against|vs)|axed|dropped"),
    ("injury", "Injury news", r"injur|fitness|sidelined|ruled out|hamstring|\bknee\b|\bankle\b|surgery|setback|return date|returns? to training|limps|recover|comeback from|training return"),
    ("award", "Awards", r"award|(?:goal|save|player|manager) of the|star of the match|team of the (?:year|season|week)|nominat|trophy|title race|ballon|vote for|\bwinner revealed|honou?r"),
    ("fixtures", "Fixtures", r"fixtures?\b|schedule|calendar|next (?:five|six|three|four) games|dates? (?:confirmed|announced)|run of games|games selected"),
    ("finance", "Money", r"richest|richer|worth|finance|financial|ownership|owners?\b|\bbudget|wage|revenue|profit|\bpsr\b|\bffp\b|investor|takeover|sponsor|supplier|\bpartners?\b"),
    ("stadium", "Stamford Bridge", r"stadium|stamford bridge|\bvenue\b|redevelop|\bground\b"),
    ("preview", "Match preview", r"preview|prediction|predict|\bvs\b|\bversus\b|clash|\btips\b|bet builder|showdown|trip to"),
    ("transfer", "Transfer news", r"transfer|\bbid\b|sign(?:s|ing|ed)?\b|re-?sign|re-?join|target|swoop|loan|\bmove\b|hijack|\brace\b|interest|linked|\bexit\b|\bfee\b|\bdeal\b|scout|pursuit|monitor|\beye(?:s|ing)?\b|\bsell(?:ing)?\b|\bsold\b|gossip|circle|departure|leave[s]?\b|january|[£€]\d"),
    ("goalkeeper", "Goalkeepers", r"goalkeeper|keeper|clean sheet|\bsaves?\b"),
    ("result", "Match report", r"match report|\breport:|\bbeat(?:s|en)?\b|\bwins?\b|victory|defeat|\bloss\b|\blose[s]?\b|\blost\b|\bdr[ae]ws?\b|thrash|\d+\s?-\s?\d+|late winner|unbeaten|full-time|top of|standings|table\b|final score|finish"),
    ("academy", "Academy", r"academy|under-?\d\d|\bu(?:18|19|21)s?\b|youngster|wonderkid|youth|cobham|teenager"),
    ("history", "Club history", r"histor|anniversary|years on|remember|legend|classic|last visit|25-year|debut|former|\bex-|icon"),
    ("goal", "Goals", r"\bgoals?\b|scor(?:es?|ed|er|ers|ing)|strike[r]?|hat-?trick|\bbrace\b|\bdouble\b|penalt|backflip|celebrat"),
    ("stats", "Analysis", r"stat(?:s|istics)|data|analysis|numbers|ranked|ranking|ratings?|compare[sd]?|top scorers|key facts|supercomputer|review"),
    ("fans", "Supporters", r"\bfans?\b|supporters?|protest|\bboo(?:s|ed)?\b|atmosphere"),
    ("pressure", "Manager", r"\bsack(?:ed)?\b|pressure|scrutiny|lose his job|writing is on the wall|manager|head coach|\bboss\b|managerial|under fire|crisis|bosses"),
    ("press", "Reaction", r"\bon (?:why|how|life|growing|coping)\b|press conference|every word|\bsays?\b|\bsaid\b|tells?|told|insists?|admits?|admission|interview|reveals?|explains?|responds?|reacts?|reaction|speaks|praises?|slams?|claims?|warns?|vow|urges?|questions?|hints?|message|verdict|updates?|outlines?|thankful|dismiss|speaking|^[\w' .-]{4,28}: "),
]
CUP_BADGES = (("champions league", "Champions League"), ("fa cup", "FA Cup"), ("carabao", "Carabao Cup"), ("wsl", "WSL"))


def font(size):
    return ImageFont.truetype(str(FONT), int(size * S))


def pick_scene(title, context=""):
    """Best scene for the headline: (name, badge, where it matched, matched words)."""
    named = sorted(people(title))
    for where, text in (("headline", title), ("article", context)):
        low = plain(text).lower()
        hits = []
        for order, (name, badge, pattern) in enumerate(SCENES):
            found = [m.group(0) for m in re.finditer(pattern, low)]
            if found:
                hits.append((order, name, badge, found))
        if hits:
            order, name, badge, found = hits[0]
            return name, badge, where, found
        if where == "headline" and named:
            return "spotlight", "In focus", "person", named
    return "stadium", "Chelsea news", "none", []


def relevance(title, printed, where):
    """0-100: does the finished picture show this article's subject?

    40 the illustration matches the headline's topic (30 for a player spotlight on the
       person it names, 20 if only the article text matches, 0 for a generic picture)
    60 how much of the headline's meaning is readable on the picture
    """
    terms = title_terms(title)
    shown = title_terms(printed)
    coverage = len(terms & shown) / len(terms) if terms else 0
    return round({"headline": 40, "person": 30, "article": 20, "none": 0}[where] + 60 * coverage)


class Canvas:
    """Drawing helpers that take 1200x675 coordinates."""
    def __init__(self, image):
        self.image, self.d = image, ImageDraw.Draw(image, "RGBA")

    def rect(self, x, y, w, h, fill, r=0, outline=None, width=0):
        self.d.rounded_rectangle([x * S, y * S, (x + w) * S, (y + h) * S], r * S, fill, outline, int(width * S))

    def circle(self, x, y, r, fill=None, outline=None, width=0):
        self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill, outline, int(width * S))

    def oval(self, x, y, rx, ry, fill=None, outline=None, width=0):
        self.d.ellipse([(x - rx) * S, (y - ry) * S, (x + rx) * S, (y + ry) * S], fill, outline, int(width * S))

    def poly(self, points, fill):
        self.d.polygon([(x * S, y * S) for x, y in points], fill)

    def line(self, points, fill, width):
        self.d.line([(x * S, y * S) for x, y in points], fill, int(width * S), joint="curve")

    def arc(self, x, y, r, a, b, fill, width):
        self.d.arc([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], a, b, fill, int(width * S))

    def text(self, x, y, value, size, fill, anchor="mm"):
        self.d.text((x * S, y * S), value, fill, font(size), anchor)

    def ball(self, x, y, r):
        self.circle(x, y, r, WHITE, INK, r * 0.05)
        def pent(cx, cy, pr, turn):
            return [(cx + pr * math.sin(turn + k * 2 * math.pi / 5), cy - pr * math.cos(turn + k * 2 * math.pi / 5)) for k in range(5)]
        layer = Image.new("L", self.image.size, 0)
        ImageDraw.Draw(layer).ellipse([(x - r * .97) * S, (y - r * .97) * S, (x + r * .97) * S, (y + r * .97) * S], fill=255)
        marks = Image.new("RGBA", self.image.size, (0, 0, 0, 0))
        m = Canvas(marks)
        m.poly(pent(x, y, r * .34, 0), INK)
        for k in range(5):
            a = k * 2 * math.pi / 5
            m.line([(x + r * .34 * math.sin(a), y - r * .34 * math.cos(a)), (x + r * .72 * math.sin(a), y - r * .72 * math.cos(a))], INK, r * .05)
            m.poly(pent(x + r * .95 * math.sin(a), y - r * .95 * math.cos(a), r * .32, a + math.pi), INK)
        self.image.paste(marks, (0, 0), Image.composite(marks.getchannel("A"), Image.new("L", marks.size, 0), layer))

    def shirt(self, x, y, k, body, trim, number=""):
        pts = [(-46, -100), (-120, -66), (-162, 14), (-104, 44), (-84, 8), (-84, 128), (84, 128), (84, 8), (104, 44), (162, 14), (120, -66), (46, -100), (26, -78), (-26, -78)]
        self.poly([(x + (a * 1.0 + 7) * k, y + (b + 9) * k) for a, b in pts], (0, 0, 0, 70))
        self.poly([(x + a * k, y + b * k) for a, b in pts], body)
        for side in (-1, 1):
            self.line([(x + side * 162 * k, y + 14 * k), (x + side * 104 * k, y + 44 * k)], trim, 11 * k)
        self.line([(x - 46 * k, y - 100 * k), (x - 26 * k, y - 78 * k), (x + 26 * k, y - 78 * k), (x + 46 * k, y - 100 * k)], trim, 11 * k)
        self.line([(x - 84 * k, y + 122 * k), (x + 84 * k, y + 122 * k)], trim, 10 * k)
        if number:
            self.text(x, y + 28 * k, number, 88 * k, trim)


def pitch(c, x, y, w, h):
    for i in range(6):
        c.rect(x + i * w / 6, y, w / 6 + .5, h, (38, 142, 86) if i % 2 else (30, 124, 74))
    lines = (255, 255, 255, 220)
    c.rect(x + 8, y + 8, w - 16, h - 16, None, 0, lines, 3)
    c.line([(x + w / 2, y + 8), (x + w / 2, y + h - 8)], lines, 3)
    c.circle(x + w / 2, y + h / 2, h * .16, None, lines, 3)
    for left in (x + 8, x + w - 8 - w * .15):
        c.rect(left, y + h * .25, w * .15, h * .5, None, 0, lines, 3)


def person(c, x, y, k, color):
    """A faceless figure; never a likeness."""
    c.circle(x, y - 62 * k, 26 * k, color)
    c.rect(x - 42 * k, y - 30 * k, 84 * k, 110 * k, color, 34 * k)


def find_clubs(title):
    low, found = plain(title).lower(), []
    for name in sorted(CLUBS, key=len, reverse=True):
        spot = re.search(r"\b" + re.escape(name) + r"\b", low)
        if spot and not any(name in other or CLUBS[name] == CLUBS[other] for _, other in found):
            found.append((spot.start(), name))
    return [name for _, name in sorted(found)]


# Scenes are drawn around X, Y (the middle of the right-hand side).
X, Y = 925, 330


def scene_crime(c, title, rng):
    c.circle(1080, 130, 44, PALE)
    c.poly([(745, 300), (925, 175), (1105, 300)], INK)
    c.rect(775, 298, 300, 210, (46, 66, 96))
    for wx in (805, 985):
        c.rect(wx, 335, 62, 62, GOLD, 4); c.line([(wx + 31, 335), (wx + 31, 397)], INK, 5); c.line([(wx, 366), (wx + 62, 366)], INK, 5)
    c.rect(895, 395, 62, 113, INK, 4); c.circle(945, 455, 5, GOLD)
    for k, col in ((-1, RED), (1, SKY)):
        for r in (90, 64, 40):
            c.circle(925 + k * 120, 548, r, col + (45,))
        c.rect(925 + k * 120 - 28, 530, 56, 36, col, 12)
    for off in range(-240, 260, 60):
        c.poly([(925 + off, 588), (925 + off + 30, 588), (925 + off + 10, 618), (925 + off - 20, 618)], GOLD)


def scene_contract(c, title, rng):
    c.poly([(775, 150), (1050, 120), (1095, 520), (820, 552)], (0, 0, 0, 80))
    c.poly([(765, 135), (1040, 105), (1085, 505), (810, 535)], WHITE)
    for i in range(6):
        y = 215 + i * 34
        c.line([(805 + i * 4, y), ((1010 if i % 3 else 960) + i * 4, y - 22)], (196, 208, 224), 9)
    c.text(905, 158, "CONTRACT", 34, BLUE)
    c.line([(850, 478), (1040, 457)], GREY, 4)
    sig = [(862 + i * 4.2, 456 - i * .45 + 17 * math.sin(i * .72) * (1 - i / 55)) for i in range(38)]
    c.line(sig, BLUE, 6)
    c.line([(1026, 434), (1130, 285)], INK, 24); c.line([(1104, 322), (1130, 285)], GOLD, 24)
    c.poly([(1014, 452), (1016, 427), (1037, 441)], GOLD)


def scene_watch(c, title, rng):
    c.rect(735, 160, 390, 250, INK, 20); pitch(c, 755, 180, 350, 210)
    c.circle(930, 285, 48, (255, 255, 255, 235)); c.poly([(916, 260), (916, 310), (958, 285)], BLUE)
    c.rect(778, 196, 74, 30, RED, 6); c.text(815, 210, "LIVE", 19, WHITE)
    c.rect(905, 410, 50, 46, INK); c.rect(835, 450, 190, 18, INK, 9)
    c.rect(1010, 500, 58, 118, (40, 56, 82), 14); c.circle(1039, 526, 9, RED)
    for i in range(6): c.circle(1027 + (i % 2) * 24, 556 + (i // 2) * 20, 6, PALE)


def scene_tickets(c, title, rng):
    for dx, dy, col in ((38, 96, BLUE), (0, 0, GOLD)):
        x, y = 750 + dx, 215 + dy
        c.poly([(x, y + 40), (x + 320, y), (x + 338, y + 142), (x + 18, y + 182)], col)
        c.line([(x + 228, y + 14), (x + 246, y + 152)], WHITE, 4)
        if col == BLUE: continue
        c.text(x + 122, y + 82, "MATCHDAY", 38, INK if col == GOLD else WHITE)
        c.text(x + 126, y + 126, "ADMIT ONE", 22, INK if col == GOLD else WHITE)
    c.ball(1075, 520, 58)


def scene_christmas(c, title, rng):
    for _ in range(55): c.circle(rng.uniform(690, 1195), rng.uniform(20, 640), rng.uniform(2, 6), (255, 255, 255, 190))
    c.rect(903, 500, 44, 60, (110, 72, 44))
    for i, (w, y) in enumerate(((95, 270), (140, 370), (185, 505))):
        c.poly([(925, y - 145), (925 - w, y), (925 + w, y)], (24, 108 + i * 8, 68))
    for px, py, col in ((900, 235, GOLD), (955, 262, RED), (870, 345, SKY), (935, 330, GOLD), (990, 352, RED), (825, 480, GOLD), (900, 455, RED), (965, 478, SKY), (1040, 482, GOLD)):
        c.circle(px, py, 11, col)
    c.poly([(925 + (26 if k % 2 == 0 else 11) * math.sin(k * math.pi / 5), 128 - (26 if k % 2 == 0 else 11) * math.cos(k * math.pi / 5)) for k in range(10)], GOLD)
    for gx, w, h, col in ((735, 96, 80, BLUE), (1040, 100, 92, RED)):
        c.rect(gx, 580 - h, w, h, col, 5); c.rect(gx + w / 2 - 8, 580 - h, 16, h, GOLD); c.circle(gx + w / 2 - 14, 574 - h, 13, None, GOLD, 6); c.circle(gx + w / 2 + 14, 574 - h, 13, None, GOLD, 6)
    c.ball(985, 552, 38)


def scene_draw(c, title, rng):
    c.oval(925, 545, 150, 26, (0, 0, 0, 90))
    clubs = find_clubs(title)[:2]
    cols = [BLUE] + [CLUBS[x][0] for x in clubs] + [GOLD, RED, PALE, SKY]
    for i, (bx, by) in enumerate(((850, 350), (925, 338), (1000, 350), (810, 395), (888, 398), (965, 398), (1040, 395))):
        c.circle(bx, by, 40, cols[i % len(cols)], WHITE, 3); c.circle(bx, by, 19, WHITE); c.text(bx, by - 2, str(rng.randint(1, 32)), 22, INK)
    c.d.chord([735 * S, 210 * S, 1115 * S, 570 * S], 0, 180, (190, 216, 244, 150), WHITE, 5 * S)
    c.oval(925, 390, 190, 24, None, WHITE, 5); c.rect(865, 555, 120, 16, PALE, 8)
    c.circle(925, 190, 48, BLUE, WHITE, 4); c.circle(925, 190, 24, WHITE); c.text(925, 188, "?", 30, BLUE)


def scene_kit(c, title, rng):
    c.line([(925, 130), (925, 170)], GREY, 7); c.arc(925, 118, 18, 150, 400, GREY, 7)
    c.shirt(925, 340, 1.45, BLUE, WHITE, "")
    c.line([(925, 232), (925, 505)], (255, 255, 255, 40), 40)


def scene_suspension(c, title, rng):
    if re.search(r"\bfined?\b|charged", plain(title).lower()):
        return scene_gavel(c)
    c.poly([(850, 130), (1010, 100), (1060, 360), (900, 392)], (0, 0, 0, 80)); c.poly([(840, 118), (1000, 88), (1050, 348), (890, 380)], RED)
    c.poly([(905, 640), (890, 420), (930, 340), (985, 330), (1035, 400), (1040, 640)], (226, 180, 150)); c.rect(890, 560, 165, 110, INK, 10)
    for i in range(3): c.rect(930, 300 + i * 34, 96, 28, (226, 180, 150), 14)


def scene_gavel(c):
    c.poly([(800, 330), (840, 270), (1090, 440), (1060, 485)], (133, 84, 50)); c.poly([(770, 240), (870, 165), (960, 300), (860, 372)], (96, 58, 34))
    c.rect(960, 530, 190, 34, (96, 58, 34), 8); c.rect(985, 502, 140, 30, (133, 84, 50), 8)


def scene_var(c, title, rng):
    c.rect(745, 165, 360, 235, INK, 16); pitch(c, 763, 183, 324, 199)
    c.line([(985, 183), (985, 382)], RED, 5); c.line([(960, 183), (960, 382)], SKY, 5)
    c.rect(840, 215, 170, 74, (7, 20, 38, 235), 8); c.text(925, 249, "VAR", 52, WHITE)
    c.rect(900, 400, 50, 150, (40, 56, 82)); c.rect(820, 545, 210, 20, (40, 56, 82), 10)
    c.circle(1085, 500, 46, GOLD); c.rect(1080, 455, 90, 36, GOLD, 8); c.circle(1085, 500, 20, INK)


def scene_lineup(c, title, rng):
    c.rect(745, 90, 365, 500, INK, 14)
    for i in range(8): c.rect(757, 102 + i * 59.5, 341, 60, (38, 142, 86) if i % 2 else (30, 124, 74))
    ln = (255, 255, 255, 215)
    c.rect(770, 115, 315, 450, None, 0, ln, 3); c.line([(770, 340), (1085, 340)], ln, 3); c.circle(927, 340, 50, None, ln, 3)
    c.rect(850, 115, 155, 62, None, 0, ln, 3); c.rect(850, 503, 155, 62, None, 0, ln, 3)
    spots = [(927, 532), (805, 455), (885, 470), (970, 470), (1050, 455), (880, 385), (975, 385), (810, 285), (927, 290), (1045, 285), (927, 200)]
    for i, (px, py) in enumerate(spots):
        c.circle(px + 2, py + 4, 21, (0, 0, 0, 80)); c.circle(px, py, 21, GOLD if i == 0 else BLUE, WHITE, 3); c.text(px, py - 1, str(i + 1), 20, INK if i == 0 else WHITE)
    c.line([(1045, 262), (1030, 205), (985, 165)], GOLD, 6); c.poly([(972, 156), (1000, 158), (984, 182)], GOLD)


def scene_injury(c, title, rng):
    c.rect(870, 170, 110, 70, None, 22, PALE, 16)
    c.rect(755, 225, 340, 245, (0, 0, 0, 80), 26); c.rect(745, 212, 340, 245, WHITE, 26); c.rect(745, 330, 340, 10, (206, 218, 234))
    c.circle(915, 335, 78, GREEN); c.rect(897, 285, 36, 100, WHITE, 5); c.rect(865, 317, 100, 36, WHITE, 5)
    beat = [(720, 540), (835, 540), (860, 505), (890, 590), (920, 470), (950, 560), (972, 540), (1135, 540)]
    c.line(beat, SKY, 9)


def scene_award(c, title, rng):
    for r, a in ((215, 26), (165, 34), (115, 44)): c.circle(925, 285, r, GOLD + (a,))
    for side in (-1, 1): c.arc(925 + side * 92, 245, 50, 0, 360, GOLD, 17)
    c.poly([(822, 165), (1028, 165), (1005, 300), (960, 365), (890, 365), (845, 300)], GOLD); c.oval(925, 165, 103, 17, (255, 222, 130))
    c.poly([(850, 195), (872, 195), (890, 315), (872, 300)], (255, 236, 170))
    c.rect(908, 362, 34, 70, (206, 156, 48)); c.rect(868, 428, 114, 24, GOLD, 6); c.rect(835, 450, 180, 72, INK, 8)
    c.poly([(925 + (36 if k % 2 == 0 else 15) * math.sin(k * math.pi / 5), 258 - (36 if k % 2 == 0 else 15) * math.cos(k * math.pi / 5)) for k in range(10)], WHITE)


def scene_fixtures(c, title, rng):
    c.rect(760, 150, 340, 390, (0, 0, 0, 80), 18); c.rect(750, 138, 340, 390, WHITE, 18); c.rect(750, 138, 340, 84, BLUE, 18); c.rect(750, 190, 340, 32, BLUE)
    c.text(920, 178, "FIXTURES", 40, WHITE)
    for hx in (820, 1020): c.rect(hx - 8, 112, 16, 52, GREY, 8)
    picks = set(rng.sample(range(20), 5))
    for i in range(20):
        px, py = 772 + (i % 5) * 61, 240 + (i // 5) * 70
        c.rect(px, py, 52, 58, BLUE if i in picks else PALE, 8)
        if i in picks: c.ball(px + 26, py + 29, 18)


def scene_finance(c, title, rng):
    for i, h in enumerate((90, 150, 215, 300)): c.rect(765 + i * 88, 545 - h, 64, h, SKY if i < 3 else GOLD, 6)
    c.line([(755, 420), (860, 350), (950, 290), (1085, 165)], WHITE, 10); c.poly([(1110, 140), (1100, 192), (1062, 158)], WHITE)
    for i in range(4): c.oval(800, 210 - i * 17, 62, 21, GOLD, (176, 128, 36), 3)
    c.text(800, 157, "£", 28, (120, 84, 20))


def versus(c, title, rng, label):
    clubs = find_clubs(title)
    body, trim = CLUBS[clubs[0]] if clubs else ((236, 240, 246), INK)
    c.shirt(1035, 255, .92, body, trim); c.shirt(820, 405, .92, BLUE, WHITE)
    c.poly([(1000, 420), (1062, 480), (1000, 540), (938, 480)], GOLD); c.text(1000, 478, label, 42, INK)


def scene_preview(c, title, rng): versus(c, title, rng, "VS")


def scene_transfer(c, title, rng):
    clubs = find_clubs(title)
    body, trim = CLUBS[clubs[0]] if clubs else ((236, 240, 246), GREY)
    c.shirt(825, 240, .82, body, trim); c.shirt(1040, 430, .82, BLUE, WHITE)
    c.arc(935, 335, 178, 285, 352, GOLD, 15); c.poly([(1086, 318), (1140, 312), (1118, 362)], GOLD)
    c.arc(935, 335, 178, 105, 172, GOLD, 15); c.poly([(784, 352), (730, 358), (752, 308)], GOLD)


def scene_goalkeeper(c, title, rng):
    for side in (-1, 1):
        x = 925 + side * 100
        for i, h in enumerate((88, 108, 112, 96)): c.rect(x - 66 + i * 34, 290 - h, 30, h + 60, GOLD if side < 0 else SKY, 15)
        c.rect(x - 68, 280, 136, 130, GOLD if side < 0 else SKY, 34); c.line([(x - side * 62, 360), (x - side * 100, 300)], GOLD if side < 0 else SKY, 32)
        c.rect(x - 44, 300, 88, 66, INK, 18); c.rect(x - 56, 405, 112, 48, INK, 12)
    c.ball(925, 520, 62)


def scene_press(c, title, rng):
    c.rect(735, 470, 390, 130, INK, 12); c.rect(735, 470, 390, 16, BLUE, 8)
    for x, tilt, col in ((835, -26, SKY), (925, 0, GOLD), (1015, 26, RED)):
        c.line([(x - tilt * .4, 480), (x + tilt, 320)], GREY, 12); c.rect(x + tilt - 27, 232, 54, 100, (58, 74, 100), 27)
        for k in range(4): c.line([(x + tilt - 23, 252 + k * 16), (x + tilt + 23, 252 + k * 16)], (110, 128, 156), 3)
        c.rect(x + tilt - 30, 316, 60, 34, col, 7)
    c.rect(770, 105, 170, 84, WHITE, 20); c.poly([(830, 185), (870, 185), (838, 216)], WHITE)
    for k in range(3): c.circle(815 + k * 40, 147, 10, BLUE)


def scene_result(c, title, rng):
    goals = re.search(r"\b(\d{1,2})\s?[-–]\s?(\d{1,2})\b", plain(title))
    c.rect(745, 150, 360, 200, INK, 16, GREY, 5); c.line([(925, 165), (925, 335)], GREY, 4)
    if goals and int(goals[1]) < 12 and int(goals[2]) < 12:
        c.text(835, 248, goals[1], 130, GOLD); c.text(1015, 248, goals[2], 130, GOLD)
    else:
        c.text(835, 248, "FULL", 62, GOLD); c.text(1015, 248, "TIME", 62, GOLD)
    c.rect(780, 350, 18, 220, GREY); c.rect(1052, 350, 18, 220, GREY); c.ball(925, 480, 88)


def scene_goal(c, title, rng):
    for i in range(12): c.line([(735 + i * 34, 165), (735 + i * 34, 520)], (255, 255, 255, 70), 3)
    for i in range(11): c.line([(735, 165 + i * 34), (1118, 165 + i * 34)], (255, 255, 255, 70), 3)
    c.line([(728, 560), (728, 158), (1122, 158), (1122, 560)], WHITE, 16)
    for i in range(5): c.line([(690 + i * 14, 590 - i * 22), (840 + i * 12, 430 - i * 16)], (255, 255, 255, 34), 10)
    c.ball(940, 335, 92)


def scene_stats(c, title, rng):
    c.rect(745, 130, 370, 400, WHITE, 18); c.text(930, 172, "BY THE NUMBERS", 32, BLUE)
    for i in range(5):
        a = rng.uniform(.4, .95); y = 215 + i * 58
        c.rect(775, y, 310, 30, PALE, 15); c.rect(775, y, 310 * a, 30, BLUE if i % 2 == 0 else GOLD, 15)
    c.ball(1085, 545, 60)


def scene_fans(c, title, rng):
    for row in range(3):
        for i in range(7): person(c, 705 + i * 78 + (row % 2) * 38, 430 + row * 82, .92, [(22, 52, 96), (14, 40, 78), INK][row])
    for i in range(6):
        c.rect(765, 190 + 0, 330, 74, BLUE, 8)
    for i in range(5): c.rect(765 + i * 74, 190, 34, 74, WHITE)
    c.line([(772, 262), (790, 400)], (226, 180, 150), 22); c.line([(1088, 262), (1070, 400)], (150, 100, 70), 22)


def scene_pressure(c, title, rng):
    c.rect(745, 235, 370, 250, (190, 214, 240, 70), 34, PALE, 9); c.rect(745, 440, 370, 60, INK, 8)
    for i in range(4): c.rect(775 + i * 84, 370, 62, 84, BLUE if i != 2 else GOLD, 12)
    c.text(930, 288, "HOT SEAT", 46, WHITE); c.line([(700, 520), (1160, 520)], WHITE, 6)
    c.poly([(930, 110), (985, 205), (875, 205)], RED); c.text(930, 170, "!", 58, WHITE)


def scene_academy(c, title, rng):
    for i, h in enumerate((80, 150, 230)): c.rect(760 + i * 118, 545 - h, 110, h, (BLUE, (20, 96, 178), SKY)[i], 6)
    for i, (h, k) in enumerate(((80, .7), (150, .95), (230, 1.2))): person(c, 815 + i * 118, 545 - h - 76 * k, k, WHITE if i == 2 else PALE)
    c.poly([(1106 + (34 if k % 2 == 0 else 14) * math.sin(k * math.pi / 5), 110 - (34 if k % 2 == 0 else 14) * math.cos(k * math.pi / 5)) for k in range(10)], GOLD)


def scene_history(c, title, rng):
    c.poly([(765, 170), (1000, 140), (1030, 400), (795, 430)], WHITE); c.poly([(785, 190), (985, 164), (1006, 345), (806, 371)], (176, 148, 108))
    person(c, 895, 300, .85, (110, 86, 58))
    c.circle(1035, 440, 112, INK); c.circle(1035, 440, 98, PALE)
    for k in range(12): c.line([(1035 + 84 * math.sin(k * math.pi / 6), 440 - 84 * math.cos(k * math.pi / 6)), (1035 + 94 * math.sin(k * math.pi / 6), 440 - 94 * math.cos(k * math.pi / 6))], INK, 5)
    c.line([(1035, 440), (1035, 372)], BLUE, 9); c.line([(1035, 440), (988, 414)], BLUE, 9); c.arc(1035, 440, 134, 200, 318, GOLD, 10); c.poly([(900, 398), (930, 372), (934, 412)], GOLD)


def scene_stadium(c, title, rng):
    for x in (742, 1108):
        c.rect(x - 7, 180, 14, 300, GREY); c.rect(x - 38, 135, 76, 50, PALE, 6)
        for i in range(6): c.circle(x - 24 + (i % 3) * 24, 150 + (i // 3) * 21, 8, GOLD)
    c.oval(925, 440, 235, 120, (28, 64, 116)); c.oval(925, 432, 190, 88, BLUE)
    for i in range(60):
        a = rng.uniform(0, 2 * math.pi); r = rng.uniform(.82, .97); c.circle(925 + 190 * r * math.cos(a), 432 + 88 * r * math.sin(a), 3, PALE)
    c.oval(925, 444, 142, 60, (38, 142, 86)); c.oval(925, 444, 34, 15, None, WHITE, 3); c.line([(925, 385), (925, 503)], WHITE, 3)


def scene_spotlight(c, title, rng):
    for dx in (-190, 190): c.poly([(925 + dx, 0), (825, 600), (1025, 600)], (255, 255, 255, 30))
    c.oval(925, 592, 190, 26, (255, 255, 255, 60))
    c.rect(866, 455, 50, 130, INK, 14); c.rect(934, 455, 50, 130, INK, 14); c.rect(862, 410, 126, 84, BLUE, 14)
    c.shirt(925, 300, 1.05, BLUE, WHITE, ""); c.circle(925, 142, 52, PALE)
    c.ball(1068, 555, 42)


def wrap(text, size, width):
    face, lines, line = font(size), [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if face.getlength(trial) <= width * S:
            line = trial
        else:
            if line: lines.append(line)
            line = word
    return lines + ([line] if line else [])


def background(rng):
    top, bottom = rng.choice([((10, 92, 184), (4, 36, 86)), ((20, 110, 190), (6, 44, 92)), ((14, 74, 156), (18, 26, 72)), ((36, 104, 190), (3, 52, 112))])
    column = Image.new("RGB", (1, HEIGHT))
    for y in range(HEIGHT):
        t = y / HEIGHT
        column.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    image = column.resize((WIDTH * S, HEIGHT * S)).convert("RGBA")
    rays = Image.new("RGBA", image.size, (0, 0, 0, 0))
    r = Canvas(rays)
    turn = rng.uniform(0, .3)
    for k in range(14):
        a = turn + k * 2 * math.pi / 14
        r.poly([(X, Y), (X + 900 * math.cos(a), Y + 900 * math.sin(a)), (X + 900 * math.cos(a + .2), Y + 900 * math.sin(a + .2))], (255, 255, 255, 16))
    image.alpha_composite(rays.filter(ImageFilter.GaussianBlur(3)))
    return image.convert("RGB")  # RGB, so translucent shapes blend instead of overwriting


def render(title, context="", team_scope="", seed=""):
    """Return (image, details). details['relevance'] decides whether it may be used."""
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    name, badge, where, matched = pick_scene(title, context)
    rng = random.Random(hashlib.sha256((seed + title).encode()).digest())
    image = background(rng)
    globals()["scene_" + name](Canvas(image), title, rng)
    c = Canvas(image)
    c.poly([(0, 0), (690, 0), (610, HEIGHT), (0, HEIGHT)], NAVY)
    c.poly([(690, 0), (704, 0), (624, HEIGHT), (610, HEIGHT)], GOLD)
    headline = plain_case(title).upper()
    for size in range(78, 37, -2):
        lines = wrap(headline, size, 545)
        if len(lines) * size * 1.2 <= 420: break
    else:
        lines = lines[:int(420 // (size * 1.2))]
    label = badge.upper()
    low = plain(title).lower()
    if team_scope == "chelsea_women" or re.search(r"\bwomen\b|\bwsl\b|bompastor", low): label = "CHELSEA WOMEN · " + label
    else: label = next((cup.upper() + " · " + label for key, cup in CUP_BADGES if key in low), label)
    w = font(25).getlength(label) / S + 36
    c.rect(56, 62, w, 46, GOLD, 6); c.text(74, 84, label, 25, NAVY, "lm")
    block = len(lines) * size * 1.2
    y = 128 + (430 - block) / 2 + size * .6
    for line in lines:
        c.text(56, y, line, size, WHITE, "lm"); y += size * 1.2
    c.rect(56, 602, 34, 6, GOLD); c.text(102, 604, "CHELSEAFEEDS.COM", 24, PALE, "lm")
    details = {"scene": name, "scene_matched_in": where, "scene_terms": sorted(set(matched))[:6],
               "relevance": relevance(title, " ".join(lines), where),
               "alt_text": f"Illustration for the ChelseaFeeds story: {title}"[:250]}
    return image.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS), details


def plain_case(title):
    """Tidy characters the font may lack; keep accents, which it has."""
    return title.replace("‑", "-").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def self_test():
    cases = {
        "Chelsea tie down young goalkeeper Mike Penders to new seven-year deal": "contract",
        "Cole Palmer's Surrey mansion burgled during Chelsea's 2-0 loss to Aston Villa": "crime",
        "How to Watch Coventry City vs Chelsea - TV Channel and Live Stream": "watch",
        "Alonso flags double injury blow ahead of Coventry showdown": "injury",
        "Kevin Schade completes Chelsea medical ahead of January transfer": "transfer",
        "Chelsea lose 2-0 at Aston Villa as defensive problems return": "result",
    }
    for title, scene in cases.items():
        image, info = render(title)
        assert image.size == (WIDTH, HEIGHT) and info["scene"] == scene, (title, info)
        assert info["relevance"] >= MIN_RELEVANCE, (title, info)
    for name in [row[0] for row in SCENES] + ["spotlight"]:
        scene = globals()["scene_" + name]
        scene(Canvas(Image.new("RGB", (WIDTH * S, HEIGHT * S))), "Chelsea vs Leeds", random.Random(1))
    assert relevance("Chelsea sign Kevin Schade", "Something else entirely", "headline") < MIN_RELEVANCE
    assert relevance("Chelsea sign Kevin Schade", "Chelsea sign Kevin Schade", "none") < MIN_RELEVANCE
    print("PASS: every scene draws, headlines pick the right scene, weak matches score under 85")


if __name__ == "__main__":
    self_test()
