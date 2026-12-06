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
(DEST / "zhukov_catalog.json").write_text(
    json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
image_urls = sorted({entry[k] for entry in catalog["entries"] for k in ("image", "reverse") if entry.get(k, "").startswith("https://")})
(DEST / "images").mkdir(exist_ok=True)
def get_image(index_url):
    index, url = index_url
    filename = f"zhukov-{index:03d}.jpg"
    path = DEST / "images" / filename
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
newdata = "const D=" + json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + ";const E="
html = html[:match.start()] + newdata + html[match.end():]
html = html.replace("</head>", '<meta name="description" content="Иллюстрированный каталог почтовых открыток Иннокентия Жукова: выпуски, изображения, цены предложений и ссылки на источники."></head>')
(DEST / "index.html").write_text(html, encoding="utf-8")
for filename in ("zhukov_registry.csv", "zhukov_observations.csv"):
    shutil.copyfile(SOURCE / filename, DEST / filename)
print("Published items:", len(catalog["entries"]), "images cached:", sum(bool(v) for v in downloaded.values()), "of", len(image_urls))
