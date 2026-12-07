#!/usr/bin/env python3
"""Build the public postcard catalog and preserved collection exports."""
import concurrent.futures, csv, json, pathlib, re, shutil, urllib.request, urllib.error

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


# Reverse files belong to photographed specimens; never show an unrelated template.
import hashlib
from zipfile import ZipFile
from io import BytesIO
from urllib.parse import urlparse
PAIR_ROOT = SOURCE / "verified_pairs"
review = json.loads((SOURCE / "reverse_examples" / "review.json").read_text(encoding="utf-8"))
pair_data = json.loads((PAIR_ROOT / "manifest.json").read_text(encoding="utf-8"))
pair_pack = ZipFile(BytesIO(b"".join(part.read_bytes() for part in sorted(PAIR_ROOT.glob("part-*.bin")))))
pair_dir = IMAGE_DIR / "lots"
pair_dir.mkdir(exist_ok=True)
all_pair_ids = set()
back_audit = {"hidden": [], "swapped": []}
unused_reverse_paths = set()

def exact_lot(url):
    return bool(re.search(r"/lot/|/offer/|/item/|pic\.php\?id=|filocartist\.ru/[^/]+\.html|litfund\.ru/auction/\d+/\d+/|dvaveka\.ru/bumazhnaja-kollekcija/otkrytki/[^/]+/$", url or ""))

def listing_key(raw):
    try:
        p = urlparse(raw or "")
    except ValueError:
        return ""
    if p.scheme != "https" or not p.netloc:
        return ""
    host = p.netloc.lower().removeprefix("www.")
    if host == "meshok.net":
        m = re.match(r"/item/(\d+)", p.path)
        if m:
            return f"meshok.net/item/{m[1]}"
    return host + p.path.rstrip("/")

def attach_specimens(entry):
    # The existing gallery's own specimen remains selectable, without implying
    # it is a separate merchant offer. A market row can only open its own pair.
    photos = []
    if entry.get("image"):
        named = next((s for s in entry.get("scanSources",[]) if s.get("localFront")==entry["image"]), {})
        photos.append({
            "key":"catalogue", "source":entry.get("imageSource") or entry["ref"],
            "credit":entry.get("imageCredit") or named.get("name") or "Каталожный источник",
            "inventory":named.get("inventory",""),
            "image":entry["image"], "reverse":entry.get("reverse",""),
            "kind":"catalogue",
        })
    for record in pair_data.get(entry["id"],[]):
        ident, source = record["id"], record["source"]
        if not re.fullmatch(r"mesh-\d+", ident) or listing_key(source)!=f"meshok.net/item/{ident.split('-')[1]}":
            raise ValueError(f"Bad lot photo source: {ident}")
        if ident in all_pair_ids:
            raise ValueError(f"Lot mapped to multiple entries: {ident}")
        all_pair_ids.add(ident)
        obj = {"key":ident,"source":source,"credit":"Мешок · лот № "+ident.split("-")[1],"kind":"lot"}
        for side,field in (("front","image"),("reverse","reverse")):
            file = ident+"-"+side+".webp"
            data = pair_pack.read(file)
            if data[:4]!=b"RIFF" or data[8:12]!=b"WEBP" or len(data)>500_000:
                raise ValueError(f"Invalid WebP: {file}")
            (pair_dir / file).write_bytes(data)
            obj[field] = "images/lots/"+file
        duplicate = next((x for x in photos if listing_key(x["source"])==listing_key(source)), None)
        if duplicate:
            photos.remove(duplicate)
        photos.append(obj)
        if record.get("default"):
            photos.remove(obj)
            photos.insert(0,obj)
    if not photos:
        return
    if not photos[0].get("reverse"):
        usable = next((p for p in photos if p.get("reverse")), None)
        if usable:
            photos.remove(usable)
            photos.insert(0,usable)
    sources = {}
    for pair in photos:
        python_key = listing_key(pair["source"])
        if python_key:
            sources[python_key] = pair["key"]
    for obs in entry.get("observations",[]):
        if (key:=sources.get(listing_key(obs["source"]))) and exact_lot(obs["source"]):
            obs["photoSpecimen"] = key
    entry["photoSpecimens"] = photos
    p=photos[0]
    entry["image"],entry["imageSource"],entry["imageCredit"] = p["image"],p["source"],p["credit"]
    entry["reverse"] = p.get("reverse","")
    if entry["reverse"]:
        entry["reverseSource"],entry["reverseCredit"] = p["source"],p["credit"]
        entry["reverseStatus"] = "same_source"
    else:
        entry.pop("reverseSource",None)
        entry.pop("reverseCredit",None)

def prepare_back(entry):
    path = entry.get("reverse")
    found = None
    rejected = False
    if path:
        raw = ROOT / "public" / path
        h = hashlib.sha256(raw.read_bytes()).hexdigest() if path.startswith("images/") and raw.is_file() else ""
        front = entry.get("image","")
        for scan in entry.get("scanSources",[]):
            if scan.get("localFront") == front and scan.get("localReverse") == path and (scan.get("inventory") or exact_lot(scan.get("url"))):
                found = scan
                break
        a, b = entry.get("imageSource"), entry.get("reverseSource")
        credit = str(entry.get("imageCredit",""))+" "+str(entry.get("reverseCredit",""))
        verified = bool(h and front.startswith("images/") and (found or (a == b and exact_lot(a))) and not re.search(r"общий вид лота|с тем же|из комплекта|одной открытки", credit, re.I))
        if h and found and h == review.get("swap",{}).get(entry["id"]):
            swapped_front = IMAGE_DIR / ("corrected-"+entry["id"]+"-front.webp")
            swapped_back = IMAGE_DIR / ("corrected-"+entry["id"]+"-reverse.webp")
            shutil.copyfile(raw, swapped_front)
            shutil.copyfile(DEST / front, swapped_back)
            unused_reverse_paths.update((path, front))
            entry["image"] = found["localFront"] = "images/"+swapped_front.name
            entry["reverse"] = found["localReverse"] = "images/"+swapped_back.name
            found["front"] = found.pop("reverse", None)
            found["reverse"] = None
            back_audit["swapped"].append(entry["id"])
            verified = True
        elif not verified or h == review.get("hide",{}).get(entry["id"]):
            rejected = True
            unused_reverse_paths.add(path)
            entry["reverse"] = ""
            entry.pop("reverseSource",None)
            entry.pop("reverseCredit",None)
            back_audit["hidden"].append(entry["id"])
        if verified and not rejected:
            entry["reverseStatus"] = "same_source"
            if found:
                entry["reverseSource"] = found.get("url")
                entry["reverseCredit"] = found.get("name") or "Фото из карточки источника"
    if not entry.get("reverse"):
        entry["reverseStatus"] = "unverified" if rejected else "missing"
    for scan in entry.get("scanSources",[]):
        if not entry.get("reverse") or scan is not found:
            if "localReverse" in scan:
                unused_reverse_paths.add(scan["localReverse"])
            scan.pop("localReverse",None)
            scan.pop("reverse",None)
    attach_specimens(entry)

# Keep legacy Zhukov exports stable while exposing the broader catalog separately.
for entry in catalog["entries"]:
    prepare_back(entry)
export_json("zhukov_catalog.json", catalog)
raw = json.loads((SOURCE / "zarubin.json").read_text(encoding="utf-8"))
zarubin = {"entries": [], "lots": raw.get("lots", []), "sources": raw.get("sources", []),
           "asof": raw["asof"], "coverage": raw.get("coverage", {}), "aliases": raw.get("aliases", {})}
# The ZIP is versioned as numbered parts: the build never needs a photo provider.
from io import BytesIO
from zipfile import ZipFile
parts = sorted((SOURCE / "zarubin_photos").glob("part-*.bin"))
if not parts:
    raise RuntimeError("Zarubin photo assets are missing")
photo_pack = ZipFile(BytesIO(b"".join(part.read_bytes() for part in parts)))
photo_manifest = json.loads(photo_pack.read("manifest.json"))
photo_additions = SOURCE / "zarubin_extra"
extra_manifest = json.loads((photo_additions / "manifest.json").read_text(encoding="utf-8"))
for entry_id, sides in extra_manifest.items():
    photo_manifest.setdefault(entry_id, {}).update(sides)
public_scan_dir = IMAGE_DIR / "zarubin"
if public_scan_dir.exists():
    shutil.rmtree(public_scan_dir)
public_scan_dir.mkdir()

def local_zarubin_photos(entry_id):
    pictures = {}
    for side, field in (("front", "image"), ("reverse", "reverse")):
        record = photo_manifest.get(entry_id, {}).get(side)
        if record is None:
            continue
        if not record["source"].startswith("https://") or not record["attribution"]:
            raise ValueError(f"Missing photo source for {entry_id} {side}")
        filename = f"{entry_id}-{side}.webp"
        raw_image = (photo_additions / filename).read_bytes() if side in extra_manifest.get(entry_id, {}) else photo_pack.read(filename)
        if len(raw_image) > 500_000 or raw_image[:4] != b"RIFF" or raw_image[8:12] != b"WEBP":
            raise ValueError(f"Invalid WebP: {filename}")
        (public_scan_dir / filename).write_bytes(raw_image)
        pictures[field] = f"images/zarubin/{filename}"
        pictures[field + "Source"] = record["source"]
        pictures[field + "Credit"] = record["attribution"]
    return pictures

ids = {entry["id"] for entry in catalog["entries"]}
for i, row in enumerate(raw["entries"]):
    id_ = row["id"]
    year = row["year"]
    if id_ in ids or not re.fullmatch(r"Z-\d{4}-[A-Z0-9-]+", id_) or (year is not None and not 1962 <= year <= 2026):
        raise ValueError(f"Bad Zarubin catalog ID or year: {id_!r}, {year}")
    ids.add(id_)
    observations = row["observations"]
    if not row.get("ref", observations[0]["source"] if observations else "").startswith("https://") or any(not o["source"].startswith("https://")
            or o["price_rub"] <= 0 or o["type"] not in ("Продажа", "Предложение", "Архивное предложение", "Финальная ставка")
            for o in observations):
        raise ValueError(f"Missing or invalid price source: {id_}")
    ask = [o["price_rub"] for o in observations if o["type"] in ("Предложение", "Архивное предложение")]
    sold = [o["price_rub"] for o in observations if o["type"] == "Продажа"]
    era = row.get("era", "soviet")
    decade = year // 10 * 10 if year else None
    periods = {"soviet": "СССР", "russia": "Россия", "reprint": "Переиздания", "undated": "Эпоха не уточнена"}
    if era not in periods:
        raise ValueError(f"Unknown period: {era}")
    period = periods[era] + (f" · {decade}-е" if decade else " · год не установлен")
    genre = row.get("genre") or "Поздравительные"
    zarubin["entries"].append({
        "id": id_, "number": None, "title": row["title"], "years": str(year) if year else "Год не установлен",
        "era": era, "collection": "zarubin", "genre": genre, "year": year,
        "section": period, "edition": row["edition"], "notes": row.get("notes", ""),
        "sort": 100000 + ((year or 2999) - 1960) * 1000 + i,
        "ref": row.get("ref") or observations[0]["source"],
        "issue_date": row.get("date", ""), "print_order": row.get("order", ""), "print_run": row.get("print_run"),
        "image": "", "reverse": "", **local_zarubin_photos(id_), "scanSources": row.get("scanSources", []),
        "ask_min": min(ask, default=None), "ask_max": max(ask, default=None), "ask_count": len(ask),
        "sold_min": min(sold, default=None), "sold_max": max(sold, default=None), "sold_count": len(sold),
        "observations": [{"entry_id": id_, **o} for o in observations],
    })
if unknown_scan_ids := set(photo_manifest) - {entry["id"] for entry in zarubin["entries"]}:
    raise ValueError(f"Unknown Zarubin photo ID: {sorted(unknown_scan_ids)}")
for entry in zarubin["entries"]:
    prepare_back(entry)
export_json("zarubin_catalog.json", zarubin)
with (DEST / "zarubin_registry.csv").open("w", newline="", encoding="utf-8-sig") as file:
    writer = csv.writer(file, delimiter=";")
    writer.writerow(["ID", "Название", "Год", "Период", "Тема", "Издание", "Дата издания", "Заказ", "Тираж",
                     "Предложения от", "Предложения до", "Продажи от", "Продажи до", "Наблюдений продаж", "Источник"])
    for entry in zarubin["entries"]:
        writer.writerow([entry[k] for k in ("id", "title", "year", "section", "genre", "edition", "issue_date",
                        "print_order", "print_run", "ask_min", "ask_max", "sold_min", "sold_max", "sold_count", "ref")])
with (DEST / "zarubin_observations.csv").open("w", newline="", encoding="utf-8-sig") as file:
    writer = csv.writer(file, delimiter=";")
    writer.writerow(["ID", "Название", "Статус", "Цена, ₽", "Продавец/площадка", "Дата наблюдения", "Источник", "Примечание"])
    for entry in zarubin["entries"]:
        for o in entry["observations"]:
            writer.writerow([entry["id"], entry["title"]] + [o.get(k, "") for k in ("type", "price_rub",
                            "seller", "date", "source", "note")])

for entry in catalog["entries"]:
    entry.update(collection="zhukov", genre="Художественные · скульптура",
                 era="soviet" if entry["section"].startswith("СССР") else "imperial")
for lot in catalog["lots"]:
    lot.update(collection="zhukov", era="imperial")
catalog["entries"].extend(zarubin["entries"])
catalog["lots"].extend(dict(lot, collection="zarubin", era="soviet") for lot in zarubin["lots"])
catalog["sources"].extend(zarubin["sources"])
catalog["zarubin_coverage"] = zarubin["coverage"]
# Elisabeth Böhm: all image bytes are supplied by the versioned source archive.
bem_raw = json.loads((SOURCE / "bem.json").read_text(encoding="utf-8"))
bem_dir = IMAGE_DIR / "bem"
bem_dir.mkdir(exist_ok=True)
bem_parts = sorted((SOURCE / "bem_photos").glob("part-*.bin"))
if not bem_parts:
    raise RuntimeError("Böhm photo assets are missing")
bem_pack = ZipFile(BytesIO(b"".join(part.read_bytes() for part in bem_parts)))
bem = {"entries": [], "asof": bem_raw["asof"], "coverage": bem_raw["coverage"], "sources": bem_raw["sources"]}
for i, row in enumerate(bem_raw["entries"]):
    item_id = row["id"]
    if item_id in ids or not re.fullmatch(r"B-[A-Z0-9-]+", item_id):
        raise ValueError(f"Invalid Böhm ID: {item_id}")
    ids.add(item_id)
    row["collection"] = "bem"
    row["sort"] = 10000 + i
    row.setdefault("number", None)
    photo_records = {k: row.pop(k, None) for k in ("front", "reverse")}
    row["image"], row["reverse"] = "", ""
    for side, field in (("front", "image"), ("reverse", "reverse")):
        rec = photo_records[side]
        if rec is None:
            continue
        fname = f"{item_id}-{side}.webp"
        raw_image = bem_pack.read(fname)
        if raw_image[:4] != b"RIFF" or raw_image[8:12] != b"WEBP" or len(raw_image) > 500_000:
            raise ValueError(f"Invalid Böhm WebP: {fname}")
        (bem_dir / fname).write_bytes(raw_image)
        row[field] = f"images/bem/{fname}"
        row[field+"Source"], row[field+"Credit"] = rec["source"], rec["credit"]
    row["observations"] = [dict(o, entry_id=item_id) for o in row.get("observations", [])]
    for prefix, statuses in (("ask", ("Предложение", "Архивное предложение")), ("sold", ("Продажа",))):
        vals = [o["price_rub"] for o in row["observations"] if o["type"] in statuses]
        row.update({prefix+"_min": min(vals, default=None), prefix+"_max": max(vals, default=None), prefix+"_count": len(vals)})
    prepare_back(row)
    bem["entries"].append(row)
export_json("bem_catalog.json", bem)
with (DEST / "bem_registry.csv").open("w", newline="", encoding="utf-8-sig") as file:
    writer = csv.writer(file, delimiter=";")
    fields = ("id","title","edition","years","genre","image","reverse","ask_min","ask_max","sold_min","sold_max","ref")
    writer.writerow(["ID","Название","Издательство","Период","Тема","Лицевая","Оборот","Предложения от","Предложения до","Продажи от","Продажи до","Источник"])
    for row in bem["entries"]:
        writer.writerow([row.get(k,"") for k in fields])
with (DEST / "bem_observations.csv").open("w", newline="", encoding="utf-8-sig") as file:
    w = csv.writer(file, delimiter=";")
    w.writerow(["ID","Название","Статус","Цена, ₽","Продавец/площадка","Дата","Источник","Примечание"])
    for row in bem["entries"]:
        for o in row["observations"]:
            w.writerow([row["id"],row["title"]]+[o.get(k,"") for k in ("type","price_rub","seller","date","source","note")])
catalog["entries"].extend(bem["entries"])
catalog["sources"].extend(bem["sources"])
catalog["bem_coverage"] = bem["coverage"]
catalog["lots"].extend(dict(lot, collection="bem") for lot in bem_raw.get("lots", []))
# Artists and publishers are separate axes: a single item can appear in both views.
def collection_tags(entry):
    tags = {entry.get("collection")}
    if entry.get("publisher_eugenia"):
        tags.add("eugenia")
    if entry.get("artist") == "Сергей Соломко":
        tags.add("solomko")
    return sorted(tag for tag in tags if tag)

for entry in bem["entries"]:
    entry["artist"] = "Елизавета Бём"
    entry["publisher_eugenia"] = entry.get("edition") == "Община св. Евгении"

import gzip
theme_data = SOURCE / "imperial_expansion.json.gz"
if theme_data.is_file():
    thematic = json.loads(gzip.decompress(theme_data.read_bytes()))
else:
    thematic = json.loads((SOURCE / "imperial_expansion.json").read_text(encoding="utf-8"))
# Independently checked image pairs and archive evidence from later passes.
theme_add_dir = SOURCE / "historical_additions"
theme_add_file = theme_add_dir / "manifest.json"
theme_add = json.loads(theme_add_file.read_text(encoding="utf-8")) if theme_add_file.is_file() else {}
thematic["entries"].extend(theme_add.get("entries",[]))
thematic.setdefault("lots",[]).extend(theme_add.get("lots",[]))
theme_dir = IMAGE_DIR / "imperial"
theme_dir.mkdir(exist_ok=True)
theme_parts = sorted((SOURCE / "imperial_photos").glob("part-*.bin"))
if not theme_parts:
    raise RuntimeError("Historical photo assets are missing")
theme_pack = ZipFile(BytesIO(b"".join(part.read_bytes() for part in theme_parts)))
allowed_obs = {"Предложение", "Архивное предложение", "Финальная ставка", "Продажа"}
for i, row in enumerate(thematic["entries"]):
    item_id = row["id"]
    if item_id in ids or not re.fullmatch(r"[SE]-[A-Z0-9-]+", item_id):
        raise ValueError(f"Bad historical catalog ID: {item_id}")
    ids.add(item_id)
    row["sort"] = 20000 + i
    row.setdefault("number", None)
    row.setdefault("scanSources", [])
    row.setdefault("notes", "")
    photo_records = {k: row.pop(k, None) for k in ("front", "reverse")}
    addition = theme_add.get("photos",{}).get(item_id, {})
    if addition:
        if addition.get("front"):
            photo_records = {k: addition.get(k) for k in ("front","reverse")}
        for key in ("title", "publisher_number"):
            if key in addition:
                row[key] = addition[key]
        if addition.get("sourceRef"):
            row["scanSources"].append(addition["sourceRef"])
        row.setdefault("observations",[]).extend(addition.get("observations",[]))
    row["image"], row["reverse"] = "", ""
    for side, field in (("front", "image"), ("reverse", "reverse")):
        rec = photo_records[side]
        if not rec:
            continue
        fname = f"{item_id}-{side}.webp"
        if rec.get("file"):
            if rec["file"] != fname.lower():
                raise ValueError(f"Bad supplemental scan file: {item_id}")
            raw_image = (theme_add_dir / rec["file"]).read_bytes()
        else:
            raw_image = theme_pack.read(fname)
        if raw_image[:4] != b"RIFF" or raw_image[8:12] != b"WEBP" or len(raw_image)>500_000:
            raise ValueError(f"Not a local WebP: {fname}")
        (theme_dir / fname).write_bytes(raw_image)
        row[field] = f"images/imperial/{fname}"
        row[field+"Source"], row[field+"Credit"] = rec["source"], rec["credit"]
    row["observations"] = [dict(o, entry_id=item_id) for o in row.get("observations", [])]
    if any(o["type"] not in allowed_obs or o["price_rub"]<=0 or not o["source"].startswith("https://") for o in row["observations"]):
        raise ValueError(f"Unverified or malformed pricing: {item_id}")
    for prefix, statuses in (("ask", ("Предложение", "Архивное предложение")), ("sold", ("Продажа",))):
        vals = [o["price_rub"] for o in row["observations"] if o["type"] in statuses]
        row.update({prefix+"_min": min(vals, default=None), prefix+"_max": max(vals, default=None), prefix+"_count": len(vals)})
    prepare_back(row)
    catalog["entries"].append(row)
for entry in catalog["entries"]:
    entry["collections"] = collection_tags(entry)
catalog["lots"].extend(thematic.get("lots", []))
for name in ("solomko", "eugenia"):
    rows = [r for r in catalog["entries"] if name in r["collections"]]
    data = {"entries":rows, "asof":thematic["asof"], "coverage":thematic["coverage"][name], "sources":thematic["sources"].get(name, [])}
    export_json(name + "_catalog.json", data)
    catalog[name + "_coverage"] = data["coverage"]
    with (DEST / (name + "_registry.csv")).open("w", newline="", encoding="utf-8-sig") as file:
        w = csv.writer(file, delimiter=";")
        keys=("id","title","artist","edition","years","genre","image","reverse","ask_min","ask_max","sold_min","sold_max","ref")
        w.writerow(["ID","Название","Автор","Издательство","Период","Тема","Лицевая","Оборот","Предложения от","Предложения до","Продажи от","Продажи до","Источник"])
        for row in rows:
            w.writerow([row.get(k,"") for k in keys])
    with (DEST / (name + "_observations.csv")).open("w", newline="", encoding="utf-8-sig") as file:
        w = csv.writer(file, delimiter=";")
        w.writerow(["ID","Название","Статус","Цена, ₽","Продавец/площадка","Дата","Источник","Примечание"])
        for row in rows:
            for o in row["observations"]:
                w.writerow([row["id"],row["title"]]+[o.get(k,"") for k in ("type","price_rub","seller","date","source","note")])
visible_images = {e.get(k) for e in catalog["entries"] for k in ("image","reverse")} | {s.get(k) for e in catalog["entries"] for s in e.get("photoSpecimens",[]) for k in ("image","reverse")}
for path in unused_reverse_paths - visible_images:
    if isinstance(path, str) and path.startswith("images/"):
        (DEST / path).unlink(missing_ok=True)
print("Reverse audit:", len(back_audit["hidden"]), "withheld;", len(back_audit["swapped"]), "swapped;", len(all_pair_ids), "specific lot pairs")
export_json("catalog.json", catalog)
newdata = "const D=" + json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c") + ";const E="
html = html[:match.start()] + newdata + html[match.end():]
html = html.replace("</head>", '<meta name="description" content="Каталог дореволюционных и советских открыток: Елизавета Бём, Сергей Соломко, Община святой Евгении, Жуков, Зарубин. Фото и цены."></head>')
(DEST / "index.html").write_text(html, encoding="utf-8")
for filename in ("zhukov_registry.csv", "zhukov_observations.csv"):
    shutil.copyfile(SOURCE / filename, DEST / filename)
print(
    "Published items:", len(catalog["entries"]),
    "with front images:", sum(bool(entry.get("image")) for entry in catalog["entries"]),
    "with reverse images:", sum(bool(entry.get("reverse")) for entry in catalog["entries"]),
    "external images cached:", sum(bool(path) for path in downloaded.values()), "of", len(image_urls),
)
