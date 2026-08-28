"""Recover and archive official Government transcripts for Batch A.

Only official / public-institution domains are accepted (quochoi.vn, chinhphu.vn).
Stores the ORIGINAL official text verbatim; normalization happens later and separately.

CRITICAL RULE ENFORCED HERE: a page whose title is 'Tổng thuật trực tiếp' is live
running coverage in REPORTED speech, not a transcript. Such pages are classified
context_only and can never become GOLD or an alignment target.
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import unicodedata
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
AUDIT = REPO_ROOT / "Finetune/curator_finetune/data/government_audio_source_pack_v1/government_source_audit_v1"
STORE = GOV / "official_transcripts"
INV = GOV / "manifests/official_transcript_inventory.jsonl"
COOKIES = REPO_ROOT / ".cache_gov_cookies.txt"

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")
OFFICIAL_DOMAINS = ("quochoi.vn", "chinhphu.vn")
RETRIEVED = date.today().isoformat()

# Candidate official pages. Class-A entries come from the frozen source audit.
# Class-B entries are recovery attempts against official portals only.
CANDIDATES: dict[str, list[str]] = {
    "gov_001_qh9_open_2025": ["https://quochoi.vn/hoidongdantoc/cacphienhop/Pages/home.aspx?ItemID=93871"],
    "gov_002_qh6_open_2023": ["https://quochoi.vn/ct-vuong-dinh-hue/Pages/ct-vuong-dinh-hue.aspx?ItemID=81212"],
    "gov_003_qh6_qna_open_2023": ["https://quochoi.vn/tintuc/Pages/tin-hoat-dong-cua-quoc-hoi.aspx?ItemID=81770"],
    "gov_004_qh6_qna_close_2023": ["https://quochoi.vn/ct-vuong-dinh-hue/Pages/qua-trinh-cong-tac.aspx?ItemID=81892"],
    "gov_005_qh7_qna_open_2024": ["https://quochoi.vn/ct-tran-thanh-man/Pages/ct-tran-thanh-man.aspx?ItemID=87237"],
}


def fetch(url: str, dst: Path) -> str:
    """GET with the quochoi.vn JS cookie challenge replayed."""
    for _ in range(4):
        subprocess.run(["curl", "-sL", "--compressed", "--max-time", "50", "-A", UA,
                        "-b", str(COOKIES), "-c", str(COOKIES), "-o", str(dst), url],
                       capture_output=True)
        t = dst.read_text(errors="ignore") if dst.exists() else ""
        m = re.search(r'document\.cookie="([^"]+)"', t)
        if m:
            name, val = m.group(1).split(";")[0].split("=", 1)
            with open(COOKIES, "a") as f:
                f.write(f"quochoi.vn\tFALSE\t/\tFALSE\t0\t{name}\t{val}\n")
            continue
        return t
    return t


def page_title(h: str) -> str:
    m = re.search(r"<title>(.*?)</title>", h, re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(m.group(1))).strip() if m else ""


def _match_div(h: str, start: int) -> str:
    """Return the inner HTML of the <div> whose opening tag starts at `start`, honouring nesting."""
    open_end = h.index(">", start) + 1
    depth, i = 1, open_end
    tag = re.compile(r"<(/?)div\b", re.I)
    while depth > 0:
        m = tag.search(h, i)
        if not m:
            return h[open_end:]
        depth += -1 if m.group(1) else 1
        i = m.end()
    return h[open_end:m.start()]


def extract_body(h: str) -> str:
    """Pull the official speech body, preserving paragraph structure and original wording."""
    m = re.search(r'<div[^>]*id="anhnoidung"[^>]*>', h, re.I)
    if m:
        block = _match_div(h, m.start())
    else:
        m2 = re.search(r'<div[^>]*class="[^"]*newsDetails[^"]*"[^>]*>', h, re.I)
        block = _match_div(h, m2.start()) if m2 else h
    block = re.sub(r"<script.*?</script>|<style.*?</style>", " ", block, flags=re.S | re.I)
    block = re.sub(r"<(br|/p|/div|/h\d|/li|/tr)[^>]*>", "\n", block, flags=re.I)
    txt = html.unescape(re.sub(r"<[^>]+>", " ", block))
    lines = [re.sub(r"[ \t\u00a0]+", " ", l).strip() for l in txt.split("\n")]
    # drop image credits / boilerplate that are not part of the delivered speech
    drop = re.compile(r"^(ảnh|nguồn|xem thêm|cổng thông tin điện tử quốc hội|\*+)$", re.I)
    # related-article headlines embedded in the body are navigation, not delivered speech
    nav = re.compile(r"^(TỔNG THUẬT TRỰC TIẾP|TOÀN VĂN PHÁT BIỂU|CHỦ TỊCH QUỐC HỘI)\b.*$")
    return "\n".join(l for l in lines if l and not drop.match(l) and not nav.match(l))


def classify(title: str, text: str) -> tuple[str, str]:
    """Return (transcript_kind, reason).

    Classification keys on the PAGE TITLE. A body mention of 'Tổng thuật trực tiếp' is
    almost always a link to a RELATED live-coverage article, not a statement about this
    page - keying on the body misfiles genuine 'Toàn văn' pages as live coverage.
    """
    t = title.lower()
    if "tổng thuật" in t:
        return ("context_only_live_coverage",
                "Page title is 'Tổng thuật trực tiếp' - live running coverage written in REPORTED "
                "speech ('... cho biết, ...'). Usable for context/terminology/metadata ONLY. Never "
                "GOLD, never an alignment target.")
    if "toàn văn" in t:
        return ("official_prepared_script",
                "Official 'Toàn văn' full-text page. This is the PREPARED SCRIPT as published, not a "
                "verbatim transcript of the audio - the speaker may ad-lib, reorder or omit. Alignable, "
                "but not automatic audio truth.")
    if "phát biểu" in t:
        return ("official_prepared_script",
                "Official speech page published by the institution. Treated as prepared script, not "
                "verbatim audio truth.")
    if not title and text:
        return ("unknown", "Page fetched but no title recovered; cannot establish page type.")
    return ("unknown", "Could not establish that this page is an official full-text speech page.")


def main() -> int:
    STORE.mkdir(parents=True, exist_ok=True)
    INV.parent.mkdir(parents=True, exist_ok=True)
    if COOKIES.exists():
        COOKIES.unlink()
    COOKIES.write_text("")

    src = {r["id"]: r for r in [json.loads(l) for l in
           (AUDIT / "selected_sources.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]}

    rows = []
    for eid, meta in sorted(src.items()):
        urls = CANDIDATES.get(eid, [])
        tclass = meta.get("transcript_class_verified")
        if not urls:
            rows.append({
                "source_id": eid, "source_url": meta["video_url"], "transcript_url": None,
                "authority": None, "retrieved_date": RETRIEVED,
                "transcript_class": tclass, "transcript_kind": "none_found",
                "official_text_path": None, "official_text_chars": 0,
                "usable_for_alignment": False,
                "reason": ("No official full-text page is recorded for this event. Class-C spontaneous "
                           "question-time answers are not published verbatim by the institution."
                           if str(tclass).startswith("C") else
                           "Class-B: no official full-text page recovered from quochoi.vn / chinhphu.vn "
                           "within this pass. Routed to NEEDS_AUDIO_GOLD rather than aligned against a "
                           "non-official substitute."),
            })
            continue

        for url in urls:
            dom = next((d for d in OFFICIAL_DOMAINS if d in url), None)
            if not dom:
                continue
            tmp = STORE / f"_{eid}.html"
            h, title, body = "", "", ""
            for _attempt in range(4):
                h = fetch(url, tmp)
                title, body = page_title(h), extract_body(h)
                if title and len(body) > 500:
                    break
            kind, reason = classify(title, body)
            out = STORE / f"{eid}.official.txt"
            out.write_text(body, encoding="utf-8")
            meta_out = STORE / f"{eid}.official.json"
            meta_out.write_text(json.dumps({
                "source_id": eid, "transcript_url": url, "page_title": title,
                "authority": ("Quốc hội (National Assembly official portal)" if "quochoi" in dom
                              else "Chính phủ (Government portal / VGP News)"),
                "retrieved_date": RETRIEVED, "transcript_kind": kind,
                "official_text_original": body,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.unlink(missing_ok=True)
            rows.append({
                "source_id": eid, "source_url": meta["video_url"], "transcript_url": url,
                "page_title": title,
                "authority": ("Quốc hội (National Assembly official portal)" if "quochoi" in dom
                              else "Chính phủ (Government portal / VGP News)"),
                "retrieved_date": RETRIEVED, "transcript_class": tclass,
                "transcript_kind": kind,
                "official_text_path": f"official_transcripts/{out.name}",
                "official_text_chars": len(body),
                "usable_for_alignment": kind == "official_prepared_script",
                "reason": reason,
            })
            print(f"{eid:40s} {kind:32s} {len(body):6d} chars  {title[:60]}")
            break

    INV.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    COOKIES.unlink(missing_ok=True)
    usable = [r for r in rows if r["usable_for_alignment"]]
    print(f"\ninventory rows : {len(rows)}")
    print(f"usable         : {len(usable)}  -> {[r['source_id'] for r in usable]}")
    print(f"context_only   : {sum(1 for r in rows if r['transcript_kind']=='context_only_live_coverage')}")
    print(f"none_found     : {sum(1 for r in rows if r['transcript_kind']=='none_found')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
