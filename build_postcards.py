#!/usr/bin/env python3
"""Build the public postcard catalog and preserved collection exports."""
import concurrent.futures, json, pathlib, re, shutil, urllib.request, urllib.error

ROOT = pathlib.Path(__file__).resolve().parent
SOURCE = ROOT / "postcards_src"
DEST = ROOT / "public"
DEST.mkdir(parents=True, exist_ok=True)
html = (SOURCE / "index.html").read_text(encoding="utf-8")
match = re.search(r'const D=(\{.*?\});const E=', html, flags=re.DOTALL)
if match is None:
    raise RuntimeError("Could not locate catalog data")
catalog = json.loads(match.group(1))
IMAGE_DIR = DEST / "images"
IMAGE_DIR.mkdir(exist_ok=True)


def publish_scan(scan):
    """Copy the matching local scans and return their public paths."""
    museum = re.fullmatch(r"Ф\.СЖ\.О\.(\d+)", scan.get("inventory", ""))
    market = re.fullmatch(r"https://meshok\.net/item/(\d+)", scan["url"])
    bidspirit = re.fullmatch(
        r"https://ru\.bidspirit\.com/ui/lotPage/oldpaper/source/catalog/auction/\d+/lot/(\d+)/view",
        scan["url"],
    )
    litfund = re.fullmatch(r"https://www\.litfund\.ru/auction/(\d+)/(\d+)/", scan["url"])
    if museum:
        stem = f"museum-{int(museum[1]):03d}"
    elif market:
        stem = f"market-{market[1]}"
    elif bidspirit:
        stem = f"bidspirit-{bidspirit[1]}"
    elif litfund:
        stem = f"litfund-{litfund[1]}-{litfund[2]}"
    else:
        return {}

    paths = {}
    for side in ("front", "reverse"):
        filename = f"{stem}-{side}.webp"
        original = SOURCE / "scans" / filename
        if original.is_file():
            shutil.copyfile(original, IMAGE_DIR / filename)
            paths[side] = f"images/{filename}"
    return paths


for entry in catalog["entries"]:
    for scan in entry.get("scanSources", []):
        photos = publish_scan(scan)
        if "front" in photos:
            scan["localFront"] = photos["front"]
        if "reverse" in photos:
            scan["localReverse"] = photos["reverse"]

    primary = next((scan for scan in entry.get("scanSources", []) if scan.get("localFront")), None)
    if primary:
        entry["image"] = primary["localFront"]
        entry["reverse"] = primary.get("localReverse", "")
        entry["imageSource"] = primary["url"]

image_urls = sorted({
    entry[key]
    for entry in catalog["entries"]
    for key in ("image", "reverse")
    if entry.get(key, "").startswith("https://")
})


def get_image(index_url):
    index, url = index_url
    filename = f"zhukov-{index:03d}.jpg"
    path = IMAGE_DIR / filename
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; PostcardCatalog/1.0; research archive)"})
    try:
        with urllib.request.urlopen(req, timeout=9) as resp:
            ct = resp.headers.get("Content-Type", "")
            payload = resp.read(6 * 1024 * 1024)
        if not ct.startswith("image/") or len(payload) < 400:
            return url, None
        path.write_bytes(payload)
        return url, "images/" + filename
    except Exception as exc:
        print("Image download unavailable:", url, str(exc)[:110])
        return url, None

with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
    downloaded = dict(pool.map(get_image, enumerate(image_urls, 1)))
for entry in catalog["entries"]:
    for k in ("image", "reverse"):
        if entry.get(k) in downloaded and downloaded[entry[k]]:
            entry[k] = downloaded[entry[k]]
def export_json(filename, value):
    (DEST / filename).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


# Keep legacy Zhukov exports stable while exposing the broader catalog separately.
export_json("zhukov_catalog.json", catalog)
raw = json.loads((SOURCE / "zarubin.json").read_text(encoding="utf-8"))
zarubin = {"entries": [], "lots": raw.get("lots", []), "sources": raw.get("sources", []),
           "asof": raw["asof"]}
ids = {entry["id"] for entry in catalog["entries"]}
for i, row in enumerate(raw["entries"]):
    id_ = row["id"]
    year = row["year"]
    if id_ in ids or not re.fullmatch(r"Z-\d{4}-[A-Z0-9-]+", id_) or not 1960 <= year <= 1991:
        raise ValueError(f"Bad Zarubin catalog ID or year: {id_!r}, {year}")
    ids.add(id_)
    observations = row["observations"]
    if not observations or any(not o["source"].startswith("https://")
            or o["price_rub"] <= 0 or o["type"] not in ("Продажа", "Предложение", "Архивное предложение", "Финальная ставка")
            for o in observations):
        raise ValueError(f"Missing or invalid price source: {id_}")
    ask = [o["price_rub"] for o in observations if o["type"] in ("Предложение", "Архивное предложение")]
    sold = [o["price_rub"] for o in observations if o["type"] == "Продажа"]
    decade = year // 10 * 10
    zarubin["entries"].append({
        "id": id_, "number": None, "title": row["title"], "years": str(year),
        "era": "soviet", "collection": "zarubin", "genre": "Поздравительные",
        "section": f"СССР · {decade}-е", "edition": row["edition"], "notes": row.get("notes", ""),
        "sort": 1000 + (year - 1960) * 1000 + i, "ref": row.get("ref", observations[0]["source"]),
        "image": "", "reverse": "", "scanSources": row.get("scanSources", []),
        "ask_min": min(ask, default=None), "ask_max": max(ask, default=None), "ask_count": len(ask),
        "sold_min": min(sold, default=None), "sold_max": max(sold, default=None), "sold_count": len(sold),
        "observations": [{"entry_id": id_, **o} for o in observations],
    })
export_json("zarubin_catalog.json", zarubin)
for entry in catalog["entries"]:
    entry.update(collection="zhukov", genre="Художественные · скульптура",
                 era="soviet" if entry["section"].startswith("СССР") else "imperial")
for lot in catalog["lots"]:
    lot.update(collection="zhukov", era="imperial")
catalog["entries"].extend(zarubin["entries"])
catalog["lots"].extend(dict(lot, collection="zarubin", era="soviet") for lot in zarubin["lots"])
catalog["sources"].extend(zarubin["sources"])
export_json("catalog.json", catalog)
newdata = "const D=" + json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + ";const E="
html = html[:match.start()] + newdata + html[match.end():]
html = html.replace("</head>", '<meta name="description" content="Каталог дореволюционных и советских открыток: Иннокентий Жуков, Владимир Зарубин, цены предложений и завершённых продаж."></head>')
(DEST / "index.html").write_text(html, encoding="utf-8")
for filename in ("zhukov_registry.csv", "zhukov_observations.csv"):
    shutil.copyfile(SOURCE / filename, DEST / filename)
print(
    "Published items:", len(catalog["entries"]),
    "with front images:", sum(bool(entry.get("image")) for entry in catalog["entries"]),
    "with reverse images:", sum(bool(entry.get("reverse")) for entry in catalog["entries"]),
    "external images cached:", sum(bool(path) for path in downloaded.values()), "of", len(image_urls),
)
