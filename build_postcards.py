#!/usr/bin/env python3
"""Build standalone Zhukov postcard catalog for static hosting."""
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
(DEST / "zhukov_catalog.json").write_text(
    json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
newdata = "const D=" + json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + ";const E="
html = html[:match.start()] + newdata + html[match.end():]
html = html.replace("</head>", '<meta name="description" content="Иллюстрированный каталог почтовых открыток Иннокентия Жукова: выпуски, изображения, цены предложений и ссылки на источники."></head>')
(DEST / "index.html").write_text(html, encoding="utf-8")
for filename in ("zhukov_registry.csv", "zhukov_observations.csv"):
    shutil.copyfile(SOURCE / filename, DEST / filename)
print(
    "Published items:", len(catalog["entries"]),
    "with front images:", sum(bool(entry.get("image")) for entry in catalog["entries"]),
    "with reverse images:", sum(bool(entry.get("reverse")) for entry in catalog["entries"]),
    "external images cached:", sum(bool(path) for path in downloaded.values()), "of", len(image_urls),
)
