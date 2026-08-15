"""Tải và chuẩn hóa lexicon tên riêng cho PhoWhisper.

Đây là contextual vocabulary cho hotword, không phải audio-transcript để fine-tune
trọng số model.

Usage:
    python scripts/build_pho_lexicon.py
    python scripts/build_pho_lexicon.py --skip-wikidata
"""

import argparse
import json
import sys
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from src.services.meeting_lexicon import normalize_lookup  # noqa: E402

ROOT = Path(__file__).parents[1]
DATA_ROOT = ROOT / "data" / "pho_lexicon"
RAW_ROOT = DATA_ROOT / "raw"
PROCESSED_ROOT = DATA_ROOT / "processed"

ADMINISTRATIVE_URL = (
    "https://raw.githubusercontent.com/thanglequoc/vietnamese-provinces-database/"
    "refs/heads/master/json/"
    "vn_only_simplified_json_generated_data_vn_units_2026-07-25__20_49_07.json"
)
NAMEDB_ROOT = "https://raw.githubusercontent.com/duyet/vietnamese-namedb/master"
NAMEDB_FILES = ("boy.txt", "girl.txt", "uit_member.json")
WIKIDATA_ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "P-034-PhoWhisper-Lexicon/1.0 (meeting transcription research)"
SOURCE_WARNINGS: dict[str, list[str]] = defaultdict(list)

WIKIDATA_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?shortName WHERE {
  ?item wdt:P31/wdt:P279* ?root.
  { ?item wdt:P17 wd:Q881. }
  UNION
  { ?item wdt:P495 wd:Q881. }
  ?item rdfs:label ?itemLabel.
  FILTER(LANG(?itemLabel) = "vi")
  OPTIONAL {
    ?item wdt:P1813 ?shortName.
    FILTER(LANG(?shortName) IN ("", "vi", "en"))
  }
}
LIMIT 500
"""

WIKIDATA_ROOTS = {
    "Q43229": "organization",
    "Q4830453": "organization",
    "Q167270": "brand",
    "Q3918": "university",
}


def fetch_bytes(url: str, *, accept: str = "application/json") -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read()


def write_raw(name: str, payload: bytes) -> Path:
    RAW_ROOT.mkdir(parents=True, exist_ok=True)
    path = RAW_ROOT / name
    path.write_bytes(payload)
    return path


def ascii_alias(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value)
    return (
        "".join(char for char in normalized if unicodedata.category(char) != "Mn").replace("Đ", "D").replace("đ", "d")
    )


def clean_aliases(canonical: str, values: list[str]) -> list[str]:
    seen = {normalize_lookup(canonical)}
    output: list[str] = []
    for raw in values:
        value = " ".join(raw.split()).strip(" |")
        key = normalize_lookup(value)
        if not value or not key or key in seen:
            continue
        seen.add(key)
        output.append(value)
    no_accent = ascii_alias(canonical)
    if no_accent != canonical and normalize_lookup(no_accent) not in seen:
        output.append(no_accent)
    return output


def entity(
    canonical: str,
    *,
    aliases: list[str],
    category: str,
    source: str,
    source_id: str,
    license_name: str,
    parent: str | None = None,
) -> dict:
    canonical = " ".join(canonical.split())
    return {
        "canonical": canonical,
        "normalized": canonical.casefold(),
        "ascii": ascii_alias(canonical).casefold(),
        "aliases": clean_aliases(canonical, aliases),
        "category": category,
        "parent": parent,
        "source": source,
        "source_id": source_id,
        "license": license_name,
        "updated_at": datetime.now(UTC).date().isoformat(),
    }


def build_administrative() -> list[dict]:
    payload = fetch_bytes(ADMINISTRATIVE_URL)
    write_raw("vietnamese_provinces_database.json", payload)
    provinces = json.loads(payload)
    output: list[dict] = []
    for province in provinces:
        canonical = province["FullName"]
        short = canonical.removeprefix("Tỉnh ").removeprefix("Thành phố ")
        aliases = [short]
        if canonical.startswith("Thành phố "):
            aliases.extend([f"TP {short}", f"TP. {short}"])
        if short == "Hồ Chí Minh":
            aliases.extend(["TPHCM", "Sài Gòn"])
        output.append(
            entity(
                canonical,
                aliases=aliases,
                category="administrative_province",
                source="vietnamese_provinces_database",
                source_id=str(province["Code"]),
                license_name="MIT",
            )
        )
        for ward in province.get("Wards") or []:
            ward_name = ward["FullName"]
            ward_short = ward_name.removeprefix("Xã ").removeprefix("Phường ").removeprefix("Đặc khu ")
            output.append(
                entity(
                    ward_name,
                    aliases=[ward_short],
                    category="administrative_ward",
                    source="vietnamese_provinces_database",
                    source_id=str(ward["Code"]),
                    license_name="MIT",
                    parent=canonical,
                )
            )
    return output


def build_names() -> list[dict]:
    raw: dict[str, bytes] = {}
    for filename in NAMEDB_FILES:
        raw[filename] = fetch_bytes(f"{NAMEDB_ROOT}/{filename}", accept="text/plain")
        write_raw(filename, raw[filename])

    names: set[str] = set()
    for filename in ("boy.txt", "girl.txt"):
        names.update(line.strip() for line in raw[filename].decode("utf-8-sig").splitlines() if line.strip())

    members = json.loads(raw["uit_member.json"])
    for member in members:
        for key in ("first_name", "last_name_group", "full_name"):
            value = " ".join(str(member.get(key, "")).split())
            if value:
                names.add(value)

    return [
        entity(
            name,
            aliases=[],
            category="person_name",
            source="vietnamese_namedb",
            source_id=normalize_lookup(name),
            license_name="MIT",
        )
        for name in sorted(names, key=normalize_lookup)
    ]


def build_wikidata() -> list[dict]:
    rows: list[tuple[str, dict]] = []
    raw_by_root: dict[str, list[dict]] = {}
    errors: list[str] = []
    for root, category in WIKIDATA_ROOTS.items():
        query = WIKIDATA_QUERY.replace("?root", f"wd:{root}")
        body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
        request = urllib.request.Request(
            WIKIDATA_ENDPOINT,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/sparql-results+json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                bindings = json.load(response)["results"]["bindings"]
        except Exception as exc:
            warning = f"{root}: {type(exc).__name__}: {exc}"
            errors.append(warning)
            SOURCE_WARNINGS["wikidata"].append(warning)
            print(f"  Nhóm {root} lỗi, tiếp tục nhóm khác: {exc}")
            continue
        raw_by_root[root] = bindings
        rows.extend((category, row) for row in bindings)
    if not rows:
        raise RuntimeError("; ".join(errors) or "Wikidata không trả bản ghi")
    write_raw(
        "wikidata_organizations.json",
        json.dumps(raw_by_root, ensure_ascii=False).encode("utf-8"),
    )

    output: list[dict] = []
    for category, row in rows:
        canonical = row.get("itemLabel", {}).get("value", "").strip()
        item_url = row.get("item", {}).get("value", "")
        if not canonical or canonical.startswith("Q") or not item_url:
            continue
        aliases: list[str] = []
        short_name = row.get("shortName", {}).get("value", "").strip()
        if short_name:
            aliases.append(short_name)
        output.append(
            entity(
                canonical,
                aliases=aliases,
                category=category,
                source="wikidata",
                source_id=item_url.rsplit("/", 1)[-1],
                license_name="CC0-1.0",
            )
        )
    return output


def deduplicate(entries: list[dict]) -> list[dict]:
    merged: dict[tuple[str, str], dict] = {}
    for item in entries:
        key = (item["category"], normalize_lookup(item["canonical"]))
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
            continue
        existing["aliases"] = clean_aliases(
            existing["canonical"],
            [*existing["aliases"], item["canonical"], *item["aliases"]],
        )
    return sorted(merged.values(), key=lambda item: (item["category"], normalize_lookup(item["canonical"])))


def build_statistics(entries: list[dict], source_status: dict[str, str]) -> dict:
    collisions: dict[str, set[str]] = defaultdict(set)
    for item in entries:
        collisions[item["ascii"]].add(item["canonical"])
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "total_unique": len(entries),
        "aliases": sum(len(item["aliases"]) for item in entries),
        "by_source": dict(Counter(item["source"] for item in entries)),
        "by_category": dict(Counter(item["category"] for item in entries)),
        "ascii_collision_keys": sum(len(values) > 1 for values in collisions.values()),
        "source_status": source_status,
        "source_warnings": dict(SOURCE_WARNINGS),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tạo lexicon tên riêng cho PhoWhisper")
    parser.add_argument("--skip-wikidata", action="store_true", help="Không gọi Wikidata SPARQL")
    args = parser.parse_args()

    entries: list[dict] = []
    source_status: dict[str, str] = {}
    builders = [
        ("vietnamese_provinces_database", build_administrative),
        ("vietnamese_namedb", build_names),
    ]
    if not args.skip_wikidata:
        builders.append(("wikidata", build_wikidata))

    for source_name, builder in builders:
        print(f"Đang tải {source_name}...")
        try:
            built = builder()
        except Exception as exc:  # Mỗi nguồn độc lập; giữ snapshot còn lại nếu một API lỗi.
            source_status[source_name] = f"error: {type(exc).__name__}: {exc}"
            print(f"  Bỏ qua do lỗi: {exc}")
            continue
        entries.extend(built)
        source_status[source_name] = f"ok: {len(built)} records"
        print(f"  {len(built)} bản ghi")

    entries = deduplicate(entries)
    PROCESSED_ROOT.mkdir(parents=True, exist_ok=True)
    entity_path = PROCESSED_ROOT / "entities.jsonl"
    entity_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in entries),
        encoding="utf-8",
    )
    statistics = build_statistics(entries, source_status)
    stats_path = PROCESSED_ROOT / "statistics.json"
    stats_path.write_text(json.dumps(statistics, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nĐã ghi {len(entries)} mục: {entity_path}")
    print(f"Thống kê: {stats_path}")


if __name__ == "__main__":
    main()
