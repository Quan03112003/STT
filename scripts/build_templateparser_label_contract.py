#!/usr/bin/env python3
"""Freeze the TemplateParser V5 canonical label contract and the canonicalised benchmark.

Read-only with respect to every existing dataset.  The original GOLDEN CSV is never
rewritten; a JSONL benchmark is emitted beside it that carries BOTH the original gold
labels and the canonical ones, plus the provenance of every transformation applied.

The canonical vocabulary is NOT invented here.  It is lifted from artefacts that predate
the deployed checkpoint:

  * field_key   -> V5_FIELD_REGISTRY.csv (36 keys, 35 KNOWN35 + 1 OPENWORLD)
  * field_type  -> the registry's per-key field_type, whose value set is exactly the
                   production Literal in src/services/modal_templateparser_v5.py
  * person_role -> the role vocabulary observed across TRAIN/DEV/GOLDEN, whose alias
                   targets are already implemented by ROLE_ALIASES in production
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

PREP = Path("/Users/hunggoodboy/Documents/qwen_v5_prep_v3_web_augmented")
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "FINAL_AI_EVIDENCE/TemplateParser_FINAL_RESULT"

REGISTRY = PREP / "V5_FIELD_REGISTRY.csv"
GOLD = PREP / "TemplateParser_Golden_V5_FINAL.csv"
TRAIN = PREP / "Qwen_V5_Train_FINAL.csv"
DEV = PREP / "Qwen_V5_Dev_FINAL.csv"

# Everything checkpoint-77 was observed to emit on this benchmark that is not a canonical
# label.  Listing it is a finding, not a mapping: see REPORT.md.
OBSERVED_MODEL_FIELD_KEYS = [
    "case_number", "company_name", "date", "document_number", "incident_location",
    "location", "meeting_attendee_count", "meeting_attendees", "meeting_date",
    "meeting_information", "meeting_minutes_attendance", "meeting_minutes_attendee",
    "meeting_president_name", "meeting_purpose", "meeting_time", "meeting_topic",
    "number_of_participants", "person_name", "person_statement", "project_manager",
    "project_name", "shareholder_representative", "total_selected_households",
]
OBSERVED_MODEL_PERSON_ROLES = [
    "ATTENDEE", "MEETING_ATTENDEE", "MEETING_PRESIDENT", "PRESIDENT",
    "PROJECT_MANAGER", "SHAREHOLDER",
]
OBSERVED_MODEL_FIELD_TYPES = ["date_time"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [{k: (v or "") for k, v in r.items()} for r in csv.DictReader(fh)]


def main() -> int:
    reg = rows(REGISTRY)
    gold = rows(GOLD)
    train = rows(TRAIN)
    dev = rows(DEV)

    key_to_type = {r["field_key"]: r["field_type"] for r in reg}
    key_to_group = {r["field_key"]: r["semantic_group"] for r in reg}
    canonical_keys = sorted(key_to_type)
    canonical_types = sorted(set(key_to_type.values()))

    role_values: set[str] = set()
    for split in (train, dev, gold):
        role_values |= {r["person_role"].strip() for r in split if r["person_role"].strip()}
    canonical_roles = sorted(role_values)

    party_values: set[str] = set()
    for split in (train, dev, gold):
        party_values |= {r["party_role"].strip() for r in split if r["party_role"].strip()}

    def counts(split: list[dict], col: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in split:
            v = r[col].strip()
            if v:
                out[v] = out.get(v, 0) + 1
        return out

    tr_fk, dv_fk, gd_fk = (counts(s, "gold_field_key") for s in (train, dev, gold))
    tr_pr, dv_pr, gd_pr = (counts(s, "person_role") for s in (train, dev, gold))

    contract = {
        "version": "templateparser_v5_contract_v1",
        "frozen_at_utc": "2026-08-29",
        "authority": (
            "The canonical vocabulary is the one the V5 data-preparation pipeline and the "
            "P-034 production code agree on. It is NOT derived from checkpoint-77 output."
        ),
        "canonical": {
            "is_placeholder": [True, False],
            "field_key": canonical_keys,
            "field_type": canonical_types,
            "person_role": canonical_roles,
            "party_role": sorted(party_values),
        },
        "field_key_to_field_type": key_to_type,
        "field_key_to_semantic_group": key_to_group,
        "aliases": {
            "is_placeholder": {},
            "field_key": {},
            "field_type": {},
            # The only alias table proven by production source code.
            "person_role": {
                "MEETING_SECRETARY": "MINUTES_RECORDER",
                "MINUTES_TAKER": "MINUTES_RECORDER",
                "AUTHOR": "DOCUMENT_AUTHOR",
                "MEETING_MINUTES_AUTHOR": "DOCUMENT_AUTHOR",
            },
        },
        "alias_evidence": {
            "person_role:MEETING_SECRETARY->MINUTES_RECORDER":
                ["src/services/modal_templateparser_v5.py:ROLE_ALIASES"],
            "person_role:MINUTES_TAKER->MINUTES_RECORDER":
                ["src/services/modal_templateparser_v5.py:ROLE_ALIASES"],
            "person_role:AUTHOR->DOCUMENT_AUTHOR":
                ["src/services/modal_templateparser_v5.py:ROLE_ALIASES"],
            "person_role:MEETING_MINUTES_AUTHOR->DOCUMENT_AUTHOR":
                ["src/services/modal_templateparser_v5.py:ROLE_ALIASES"],
        },
        "canonical_evidence": {
            "field_key": [
                f"{REGISTRY.name} (sha256={sha(REGISTRY)}) — 36 field_key rows, "
                "each with label_vi, semantic_group, field_type, KNOWN35/OPENWORLD flag",
                "Qwen_V5_Train_FINAL.csv / Qwen_V5_Dev_FINAL.csv / "
                "TemplateParser_Golden_V5_FINAL.csv — every non-empty gold_field_key in all "
                "three splits is a member of the registry (0 out-of-registry values)",
                "src/services/minutes_field_resolver.py:58 NGAY_HOP = \"ngay_hop\" and "
                "src/services/minutes_template_builder.py — downstream production consumes "
                "the Vietnamese snake_case keys",
                "docs/CODEX_PLAN.md:896 — \"ánh xạ sang field_key chuẩn (ho_va_ten, "
                "ngay_hop, …)\"",
            ],
            "field_type": [
                "src/services/modal_templateparser_v5.py — "
                "Literal['text','date','currency','number']",
                "src/modal/templateparser_v5.py — _ALLOWED_FIELD_TYPES",
                "src/agents/nodes/template_parser.py:94,108 — same Literal",
                f"{REGISTRY.name} field_type column uses exactly this value set",
            ],
            "person_role": [
                "V5_ROLE_DISTRIBUTION.json — the 11-value role distribution over the 444 "
                "production-shaped positives",
                "src/services/modal_templateparser_v5.py:ROLE_ALIASES — production already "
                "normalises variants onto MINUTES_RECORDER / DOCUMENT_AUTHOR, i.e. onto "
                "this same vocabulary",
                "V5_FIELD_REGISTRY.csv person_role_default / observed_person_roles columns",
            ],
        },
        "unresolved": [
            {
                "space": "field_key",
                "values": OBSERVED_MODEL_FIELD_KEYS,
                "reason": (
                    "checkpoint-77 emits an open English vocabulary that exists in no "
                    "registry, training artefact, mapping script or production module in "
                    "either workspace. It is empirically not a renaming of the canonical "
                    "space: it is neither injective (meeting_date was emitted for both "
                    "ngay_hop and ten_cong_ty; person_name for both chuc_vu and "
                    "nguoi_lap_bien_ban; date for both ngay_hop and ngay_thang) nor "
                    "functional (so_luong drew 4 distinct English keys across 4 rows). "
                    "No alias can therefore be defined without fitting it to the "
                    "evaluation set."
                ),
            },
            {
                "space": "person_role",
                "values": OBSERVED_MODEL_PERSON_ROLES,
                "reason": (
                    "PRESIDENT / MEETING_PRESIDENT are semantically close to MEETING_CHAIR "
                    "but no repository artefact establishes the equivalence; production's "
                    "ROLE_ALIASES deliberately does not contain them."
                ),
            },
            {
                "space": "person_role",
                "values": ["", None],
                "reason": (
                    "checkpoint-77 returns JSON null for person_role on most positive rows. "
                    "Canonical NONE (there is no person) and UNKNOWN (a person may exist "
                    "but context does not say) are distinct labels; an empty emission "
                    "cannot be assigned to either. Scored as not-emitted."
                ),
            },
            {
                "space": "field_type",
                "values": OBSERVED_MODEL_FIELD_TYPES,
                "reason": (
                    "date_time is outside the production Literal. Mapping it to date would "
                    "hide a live schema violation, so it is scored as schema_invalid."
                ),
            },
        ],
        "vocabulary_census": {
            "field_key": {
                k: {
                    "canonical": True,
                    "registry_field_type": key_to_type[k],
                    "known35_or_openworld": next(
                        r["known35_or_openworld"] for r in reg if r["field_key"] == k),
                    "train": tr_fk.get(k, 0),
                    "dev": dv_fk.get(k, 0),
                    "gold": gd_fk.get(k, 0),
                    "production_schema": "open string (no server-side enum)",
                    "aliases_found": [],
                }
                for k in canonical_keys
            },
            "person_role": {
                k: {
                    "canonical": True,
                    "train": tr_pr.get(k, 0),
                    "dev": dv_pr.get(k, 0),
                    "gold": gd_pr.get(k, 0),
                    "production_schema": "open string, normalised through ROLE_ALIASES",
                }
                for k in canonical_roles
            },
            "field_type": {
                t: {
                    "canonical": True,
                    "registry_keys": sorted(k for k, v in key_to_type.items() if v == t),
                    "train": "not labelled (no gold_field_type column in any split)",
                    "gold": "derived from registry via gold_field_key",
                    "production_schema": "Literal member",
                }
                for t in canonical_types
            },
            "is_placeholder": {
                "True": {"train": sum(r["gold_is_placeholder"] == "True" for r in train),
                         "dev": sum(r["gold_is_placeholder"] == "True" for r in dev),
                         "gold": sum(r["gold_is_placeholder"] == "True" for r in gold)},
                "False": {"train": sum(r["gold_is_placeholder"] == "False" for r in train),
                          "dev": sum(r["gold_is_placeholder"] == "False" for r in dev),
                          "gold": sum(r["gold_is_placeholder"] == "False" for r in gold)},
            },
        },
        "source_hashes": {
            "V5_FIELD_REGISTRY.csv": sha(REGISTRY),
            "TemplateParser_Golden_V5_FINAL.csv": sha(GOLD),
            "Qwen_V5_Train_FINAL.csv": sha(TRAIN),
            "Qwen_V5_Dev_FINAL.csv": sha(DEV),
        },
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "label_contract.json").write_text(
        json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # --- canonicalised benchmark ------------------------------------------------
    bench = []
    for r in gold:
        fk = r["gold_field_key"].strip()
        role = r["person_role"].strip()
        is_ph = r["gold_is_placeholder"].strip() == "True"
        ftype = key_to_type.get(fk, "") if fk else ""
        bench.append({
            "sample_id": r["fingerprint"],
            "original_filename": r["original_filename"],
            "family": r["family"],
            "provenance": r["provenance"],
            "source": r["source"],
            "input": {
                "raw": r["raw"],
                "context_before": r["context_before"],
                "previous_line": r["previous_line"],
                "context_after": r["context_after"],
            },
            "model_input_reference": r["model_input"],
            "gold_original": {
                "is_placeholder": is_ph,
                "field_key": fk,
                "field_type": None,
                "person_role": role,
                "party_role": r["party_role"].strip(),
            },
            "gold_canonical": {
                "is_placeholder": is_ph,
                "field_key": fk,
                "field_type": ftype or None,
                "person_role": role,
                "party_role": r["party_role"].strip(),
            },
            "mapping_applied": {
                "is_placeholder": "identity",
                "field_key": "identity (already canonical: member of V5_FIELD_REGISTRY)"
                             if fk else "n/a (negative row)",
                "field_type": (f"derived: V5_FIELD_REGISTRY.csv[{fk}].field_type={ftype}"
                               if fk else "n/a (negative row)"),
                "person_role": "identity (already canonical)" if role else "n/a",
                "party_role": "identity (already canonical)" if r["party_role"].strip() else "n/a",
            },
            "applicability": {
                "field_key_scored": is_ph and bool(fk),
                "field_type_scored": is_ph and bool(ftype),
                "person_role_scored": is_ph and role not in ("", "NONE", "UNKNOWN"),
            },
        })

    with (OUT / "templateparser_benchmark_v1.jsonl").open("w", encoding="utf-8") as fh:
        for row in bench:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"canonical field_key={len(canonical_keys)} field_type={canonical_types}")
    print(f"canonical person_role={len(canonical_roles)}: {canonical_roles}")
    print(f"benchmark rows={len(bench)} "
          f"fk_scored={sum(b['applicability']['field_key_scored'] for b in bench)} "
          f"ft_scored={sum(b['applicability']['field_type_scored'] for b in bench)} "
          f"role_scored={sum(b['applicability']['person_role_scored'] for b in bench)}")
    print(f"-> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
