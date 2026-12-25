import json, logging, collections, requests, time
from pathlib import Path
import generate_featured_images as g, publisher_sources as p, process_news as n, commons_photos as cp
out = Path("trial-output"); out.mkdir(exist_ok=True)
h = json.load(open("seen_stories.json"))["events"].values()
R = sorted((r for r in h if r.get("status") in ("scheduled", "published") and r.get("last_processed_at")), key=lambda r: r["last_processed_at"], reverse=True)
seen, picks = set(), []
for r in R:
    if r["title"] not in seen: seen.add(r["title"]); picks.append(r)
picks = picks[:30]
s = requests.Session(); used = set(); rows = []
pages_ok = 0
for i, r in enumerate(picks):
    snap = r["candidate_snapshot"]
    page = n.fetch_sources(n.ranked_source_urls(snap, 3))
    text = " ".join(x["excerpt"][:3500] for x in page if x.get("accessible"))
    pages_ok += bool(len(text) >= n.MIN_SOURCE_MATERIAL_CHARS)
    t0 = time.time()
    a = g.process_one({"title": r["title"]}, {"title": n.re.sub(r"\s*\|.*", "", r["title"]), "excerpt": snap.get("best_summary") or "", "article_html": "<p>" + text + "</p>"}, out, s, str(i), used)
    used.add(a.get("commons_title", ""))
    rows.append({k: a.get(k) for k in ("subject", "relevance_score", "score_parts", "matched_in", "source_type", "credit_text", "license_name", "license_url", "source_page", "filename")} | {"title": r["title"], "chars": len(text), "secs": round(time.time() - t0, 1)})
    print("ROW", json.dumps(rows[-1], ensure_ascii=False))
json.dump(rows, open(out / "rows.json", "w"), ensure_ascii=False, indent=1)
import base64, io
from PIL import Image, ImageDraw
sheet=Image.new("RGB",(1500,1200))
for j,r in enumerate(rows):
    x,y=(j%6)*250,(j//6)*240; sheet.paste(Image.open(out/r["filename"]).resize((246,138)),(x,y)); d=ImageDraw.Draw(sheet)
    d.text((x+2,y+140),f"{j} {r['relevance_score']} {r['subject']}",fill="white")
    for k in range(4): d.text((x+2,y+154+k*13),r["title"][k*40:(k+1)*40].encode("latin-1","ignore").decode("latin-1"),fill="#bbb")
b=io.BytesIO(); sheet.save(b,"JPEG",quality=70); e=base64.b64encode(b.getvalue()).decode()
for k in range(0,len(e),3000): print("IMG64",e[k:k+3000])
print("ENOUGH_TEXT", pages_ok, "of", len(picks))
