#!/usr/bin/env python3
"""Government GOLD Stage B runner - audio-truth labeling with Gemini.

Audio is the highest source of truth. Official Government text is a REFERENCE ONLY.
Produces `gemini_audio_candidate` - never a final `text_gold`.

Safety: --dry-run, --resume (default-safe), --max-batches, key-slot rotation, bounded
retries, atomic persistence after EVERY batch, SIGINT-safe. API keys are never written
to disk or logged.

Resume:
    export GEMINI_API_KEY='NEW_AUTHORIZED_KEY'
    python scripts/run_government_gold_stage_b.py --resume
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import gov_stage_b_lib as L  # noqa: E402

OUT = L.STAGE_B
FILES = {
    "A_needs_audio_gold": OUT / "audio_gold_candidates.jsonl",
    "B_review_required": OUT / "review_resolutions.jsonl",
    "C_auto_accept_audit": OUT / "auto_accept_audit.jsonl",
}
FAILED = OUT / "failed_audio_labels.jsonl"
REVIEWQ = OUT / "stage_b_review_queue.jsonl"
PROGRESS = OUT / "progress.json"
RUNLOG = OUT / "api_run_log.jsonl"

EXIT_QUOTA = 3
_stop = {"flag": False}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_run(**kw) -> None:
    """Append-only execution log. Never contains a key value."""
    kw["timestamp"] = now()
    L.append_jsonl(RUNLOG, [kw])


# ------------------------------------------------------------------ key handling
def load_keys(provider: str = "google") -> list[str]:
    """<PREFIX>_API_KEYS (comma list) takes precedence; else <PREFIX>_API_KEY; else .env."""
    pre = "OPENROUTER" if provider == "openrouter" else "GEMINI"
    pool = os.environ.get(f"{pre}_API_KEYS", "")
    keys = [k.strip() for k in pool.split(",") if k.strip()]
    if not keys:
        one = os.environ.get(f"{pre}_API_KEY", "").strip()
        if one:
            keys = [one]
    if not keys:
        env = REPO_ROOT / ".env"
        if env.is_file():
            for line in env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith(f"{pre}_API_KEYS="):
                    keys = [k.strip().strip('"\'') for k in line.split("=", 1)[1].split(",") if k.strip()]
                    break
                if line.startswith(f"{pre}_API_KEY=") and not keys:
                    keys = [line.split("=", 1)[1].strip().strip('"\'')]
    return [k for k in keys if k]


def classify_error(exc: Exception) -> tuple[str, int | None]:
    """-> (kind, http_status). kind in {quota, auth, transient, fatal}."""
    s = f"{type(exc).__name__}: {exc}"
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    for c in (429, 402, 401, 403, 500, 502, 503, 504):
        if f" {c}" in s or f"'{c}'" in s or f"[{c}]" in s or code == c:
            code = c
            break
    low = s.lower()
    if (code in (429, 402) or "resource_exhausted" in low or "quota" in low
            or "rate limit" in low or "requires at least" in low
            or "insufficient" in low or "add credits" in low):
        # 402 = insufficient balance. Treat as a billing/quota condition so the work stays
        # PENDING_QUOTA and is never mis-recorded as a failed label (spec 23.14).
        return "quota", (code if code in (429, 402) else 429)
    if code in (401, 403) or "unauthenticated" in low or "permission_denied" in low \
            or "api key not valid" in low or "api_key_invalid" in low:
        return "auth", code
    if code in (500, 502, 503, 504) or "deadline" in low or "timeout" in low \
            or "unavailable" in low or "connection" in low:
        return "transient", code
    return "fatal", code


# ------------------------------------------------------------------ progress
def load_progress() -> dict:
    if PROGRESS.is_file():
        try:
            return json.loads(PROGRESS.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"version": L.RUNNER_VERSION, "total_jobs": 0, "completed_jobs": 0,
            "pending_jobs": 0, "failed_jobs": 0, "completed_sample_ids": [],
            "failed_sample_ids": [], "batches_completed": 0, "active_key_slot": 0,
            "last_completed_batch_id": None, "updated_at": now()}


def persisted_ids() -> set[str]:
    """Ground truth = the actual saved candidate outputs, not progress.json alone."""
    ids: set[str] = set()
    for p in FILES.values():
        for r in L.jl(p):
            if r.get("gemini_audio_candidate"):
                ids.add(r["sample_id"])
    return ids


def save_progress(prog: dict, jobs, done: set[str], failed: set[str], slot: int, last: str | None) -> None:
    prog.update(total_jobs=len(jobs), completed_jobs=len(done), pending_jobs=len(jobs) - len(done),
                failed_jobs=len(failed), completed_sample_ids=sorted(done),
                failed_sample_ids=sorted(failed), active_key_slot=slot,
                last_completed_batch_id=last, updated_at=now())
    L.write_json_atomic(PROGRESS, prog)


# ------------------------------------------------------------------ audio clip
def make_clip(batch, tmpdir: Path) -> tuple[Path, float]:
    import soundfile as sf
    lo, hi = L.batch_audio_span(batch)
    src = REPO_ROOT / batch[0].audio_file
    x, sr = sf.read(str(src), dtype="int32")
    if x.ndim > 1:
        x = x[:, 0]
    clip = tmpdir / f"{L.batch_id(batch)}.flac"
    sf.write(str(clip), x[int(lo * sr):int(hi * sr)], sr, subtype="PCM_24")
    return clip, lo


# ------------------------------------------------------------------ gemini call
def call_openrouter(api_key: str, model: str, batch, clip: Path, clip_lo: float,
                    audio_format: str = "flac", timeout_s: int = 300) -> dict:
    """OpenAI-compatible chat/completions with an `input_audio` part.

    Same model string as the direct Google route (google/gemini-3.5-flash), so this is a
    transport change, not a model change - but it is recorded as api_provider=openrouter
    so the dataset stays auditable.
    """
    import base64
    import urllib.error
    import urllib.request

    body = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": L.SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "input_audio", "input_audio": {
                    "data": base64.b64encode(clip.read_bytes()).decode(), "format": audio_format}},
                {"type": "text", "text": L.build_user_prompt(batch, clip_lo)},
            ]},
        ],
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "segments", "strict": True, "schema": L.RESPONSE_SCHEMA}},
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="ignore")[:300]
        raise RuntimeError(f"openrouter HTTP {e.code}: {detail}") from None
    if "error" in payload and payload.get("error"):
        raise RuntimeError(f"openrouter error: {str(payload['error'])[:300]}")
    return json.loads(payload["choices"][0]["message"]["content"])


def call_gemini(client, model: str, batch, clip: Path, clip_lo: float, timeout_s: int = 300):
    from google.genai import types
    audio = clip.read_bytes()
    resp = client.models.generate_content(
        model=model,
        contents=[
            types.Part.from_bytes(data=audio, mime_type="audio/flac"),
            L.build_user_prompt(batch, clip_lo),
        ],
        config=types.GenerateContentConfig(
            system_instruction=L.SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=L.RESPONSE_SCHEMA,
            temperature=0.0,
            http_options=types.HttpOptions(timeout=timeout_s * 1000),
        ),
    )
    return json.loads(resp.text)


# ------------------------------------------------------------------ result build
def build_records(batch, segs, model: str, slot: int, attempts: int,
                  provider: str = "google") -> list[dict]:
    out = []
    for j, s in zip(batch, segs):
        gem = str(s["text"]).strip()
        rec = {
            "sample_id": j.sample_id,
            "source_id": j.source_event_id,
            "source_event_id": j.source_event_id,
            "dataset_split": j.dataset_split,
            "group": j.group,
            "audio_path": j.audio_file,
            "local_start_ms": j.local_start_ms,
            "local_end_ms": j.local_end_ms,
            "start_ms": j.stage_a_start_ms,
            "end_ms": j.stage_a_end_ms,
            "window_of": j.window_of,
            "window_index": j.window_index,
            "text_raw": j.text_raw,
            "official_text_candidate": j.official_text_candidate,
            "gemini_audio_candidate": gem,
            "label_source": "gemini_audio",
            "gemini_model": model,
            "api_provider": provider,
            "prompt_version": L.PROMPT_VERSION,
            "runner_version": L.RUNNER_VERSION,
            "gemini_key_slot": slot,
            "api_attempt_count": attempts,
            "created_at": now(),
            "uncertain": bool(s.get("uncertain", False)),
            "uncertain_spans": s.get("uncertain_spans") or [],
            "boundary_uncertain": bool(s.get("boundary_uncertain", False)),
            "stage_a_risk_flags": j.stage_a_risk_flags,
            "speech_style": j.speech_style,
            "transcript_class": j.transcript_class,
            "speaker": j.speaker,
            "gov_it_overlap": j.gov_it_overlap,
            "source_url": j.source_url,
            "official_source_url": j.official_source_url,
            "review_status": "pending_stage_c_adjudication",
        }
        rec["raw_vs_gemini_similarity"] = L.sim(j.text_raw, gem)
        rec["gemini_changed_from_raw"] = rec["raw_vs_gemini_similarity"] < 0.995
        rec["gemini_change_risk_flags"] = L.change_flags(j.text_raw, gem)
        if j.official_text_candidate:
            o = L.sim(j.official_text_candidate, gem)
            r = rec["raw_vs_gemini_similarity"]
            rec["official_vs_gemini_similarity"] = o
            rec["official_vs_gemini_change_flags"] = L.change_flags(j.official_text_candidate, gem)
            if s.get("uncertain"):
                verdict = "UNCERTAIN"
            elif o >= 0.90 and o > r:
                verdict = "AUDIO_SUPPORTS_OFFICIAL"
            elif r >= 0.90 and r > o:
                verdict = "AUDIO_SUPPORTS_RAW"
            elif max(o, r) < 0.75:
                verdict = "AUDIO_SUPPORTS_NEITHER"
            else:
                verdict = "UNCERTAIN"
            rec["audio_verdict"] = verdict
            if j.group == "C_auto_accept_audit":
                rec["audit_result"] = ("AUDIT_UNCERTAIN" if s.get("uncertain") else
                                       "AUDIT_MATCH" if o >= 0.97 else
                                       "AUDIT_MINOR_DIFFERENCE" if o >= 0.88 else
                                       "AUDIT_MAJOR_DIFFERENCE")
        # any high-risk Government field changed -> must be reviewed, however confident
        risk = sorted(set(rec["gemini_change_risk_flags"]) |
                      set(rec.get("official_vs_gemini_change_flags") or []))
        needs = bool(risk) or rec["uncertain"] or rec["boundary_uncertain"] \
            or rec["raw_vs_gemini_similarity"] < 0.70 \
            or rec.get("audio_verdict") in ("AUDIO_SUPPORTS_NEITHER", "UNCERTAIN") \
            or rec.get("audit_result") == "AUDIT_MAJOR_DIFFERENCE"
        rec["high_value_review"] = bool(risk)
        rec["needs_stage_b_review"] = needs
        rec["stage_b_review_reasons"] = (
            ([f"changed_field:{f}" for f in risk]) +
            (["gemini_uncertain"] if rec["uncertain"] else []) +
            (["boundary_uncertain"] if rec["boundary_uncertain"] else []) +
            (["large_raw_edit"] if rec["raw_vs_gemini_similarity"] < 0.70 else []) +
            ([f"verdict:{rec['audio_verdict']}"] if rec.get("audio_verdict") in
             ("AUDIO_SUPPORTS_NEITHER", "UNCERTAIN") else []) +
            ([f"audit:{rec['audit_result']}"] if rec.get("audit_result") == "AUDIT_MAJOR_DIFFERENCE" else [])
        )
        out.append(rec)
    return out


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--force", action="store_true", help="re-label records that already succeeded")
    ap.add_argument("--max-batches", type=int, default=None)
    ap.add_argument("--start-from-pending", action="store_true")
    ap.add_argument("--smoke", action="store_true",
                    help="curated 2-4 batch mix: needs-audio, review, Gov+IT, number/date")
    ap.add_argument("--model", default=None)
    ap.add_argument("--provider", choices=["google", "openrouter"], default=None,
                    help="google = direct Gemini API; openrouter = same model via OpenRouter")
    ap.add_argument("--audio-format", choices=["flac", "wav"], default="flac")
    ap.add_argument("--audit-fraction", type=float, default=0.08)
    ap.add_argument("--audit-min", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    provider = a.provider or os.environ.get("STAGE_B_PROVIDER") or "google"
    default_model = ("google/gemini-3.5-flash" if provider == "openrouter" else L.DEFAULT_MODEL)
    model = a.model or os.environ.get("GEMINI_MODEL") or default_model

    jobs = L.build_jobs(a.audit_fraction, a.audit_min, a.seed)
    batches = L.batch_jobs(jobs)

    done = set() if a.force else (persisted_ids() if a.resume else set())
    prog = load_progress()
    pending_batches = [b for b in batches if any(j.sample_id not in done for j in b)]

    # ---------------- dry run
    if a.dry_run:
        import numpy as np
        print("=" * 72)
        print(f"STAGE B DRY RUN  (provider: {provider} | model: {model})")
        print("=" * 72)
        for g, label in (("A_needs_audio_gold", "NEEDS_AUDIO_GOLD"),
                         ("B_review_required", "REVIEW_REQUIRED"),
                         ("C_auto_accept_audit", "AUTO_ACCEPT AUDIT")):
            js = [j for j in jobs if j.group == g]
            secs = sum(j.duration_s for j in js)
            print(f"{label:20s} segments={len(js):4d}  audio={secs/3600:.4f} h ({secs/60:.2f} min)")
        spans = [L.batch_audio_span(b) for b in batches]
        au = [hi - lo for lo, hi in spans]
        print(f"\nestimated requests (batches) : {len(batches)}")
        print(f"already completed (resume)   : {len(done)} segments")
        print(f"batches still pending        : {len(pending_batches)}")
        print(f"total audio uploaded         : {sum(au)/60:.2f} min")
        print(f"per-batch audio  p50/p95/max : {np.percentile(au,50):.1f}s / "
              f"{np.percentile(au,95):.1f}s / {max(au):.1f}s")
        print(f"segments per batch p50/max   : {np.percentile([len(b) for b in batches],50):.0f} / "
              f"{max(len(b) for b in batches)}")
        cnt = {}
        for j in jobs:
            cnt[j.dataset_split] = cnt.get(j.dataset_split, 0) + 1
        print(f"by split                     : {cnt}")
        print("\nNo Gemini call was made.")
        return 0

    # ---------------- live
    keys = load_keys(provider)
    if not keys:
        pre = "OPENROUTER" if provider == "openrouter" else "GEMINI"
        print(f"No {pre}_API_KEY / {pre}_API_KEYS configured.", file=sys.stderr)
        return 2
    genai = None
    if provider == "google":
        from google import genai

    if a.smoke:
        picked, why = [], []
        def take(pred, label):
            for b in pending_batches:
                if b in picked:
                    continue
                if pred(b):
                    picked.append(b); why.append(label); return True
            return False
        # Gov+IT / technical terminology, from the needs-audio group
        take(lambda b: b[0].group == "A_needs_audio_gold" and any(j.gov_it_overlap for j in b),
             "A/needs-audio + Gov+IT")
        # review batch carrying NUMBER or DATE risk
        take(lambda b: b[0].group == "B_review_required"
             and any({"NUMBER", "DATE"} & set(j.stage_a_risk_flags) for j in b),
             "B/review + NUMBER|DATE")
        # a second needs-audio batch from a different event (spontaneous ministerial)
        take(lambda b: b[0].group == "A_needs_audio_gold"
             and b[0].source_event_id not in {x[0].source_event_id for x in picked},
             "A/needs-audio (different event)")
        # one auto-accept audit batch
        take(lambda b: b[0].group == "C_auto_accept_audit", "C/auto-accept audit")
        pending_batches = picked
        print("Smoke-test batch selection:")
        for b, lab in zip(picked, why):
            lo, hi = L.batch_audio_span(b)
            print(f"  {L.batch_id(b):40s} {lab:32s} segs={len(b)} audio={hi-lo:.1f}s")
        print()
    if a.max_batches is not None:
        pending_batches = pending_batches[:a.max_batches]
    if not pending_batches:
        print("Nothing pending. All Stage-B jobs already have persisted labels.")
        return 0

    signal.signal(signal.SIGINT, lambda *_: _stop.__setitem__("flag", True))

    slot = 0
    exhausted: set[int] = set()
    client = genai.Client(api_key=keys[slot]) if provider == "google" else None
    failed_ids = set(prog.get("failed_sample_ids") or [])
    last_batch = prog.get("last_completed_batch_id")
    rotations = 0
    audio_done_s = 0.0
    import tempfile
    tmpdir = Path(tempfile.mkdtemp(prefix="gov_stage_b_"))

    try:
        for bi, batch in enumerate(pending_batches, 1):
            if _stop["flag"]:
                print("\nInterrupted - completed work is saved.")
                break
            bid = L.batch_id(batch)
            todo = [j for j in batch if j.sample_id not in done]
            if not todo:
                continue
            clip, clip_lo = make_clip(todo, tmpdir)
            attempts, saved, malformed_retried = 0, False, False

            while not saved:
                if _stop["flag"]:
                    break
                attempts += 1
                try:
                    payload = (call_gemini(client, model, todo, clip, clip_lo)
                               if provider == "google"
                               else call_openrouter(keys[slot], model, todo, clip, clip_lo,
                                                    a.audio_format))
                    ok, why, segs = L.validate_response(payload, todo)
                    if not ok:
                        log_run(batch_id=bid, model=model, key_slot=slot, status="malformed",
                                attempt=attempts, error_type=why,
                                sample_ids=[j.sample_id for j in todo])
                        if malformed_retried:
                            L.append_jsonl(FAILED, [{
                                "sample_id": j.sample_id, "source_event_id": j.source_event_id,
                                "dataset_split": j.dataset_split, "group": j.group,
                                "batch_id": bid, "failure": "structured_output_invalid",
                                "detail": why, "gemini_model": model, "key_slot": slot,
                                "api_attempt_count": attempts, "state": "FAILED_TECHNICAL",
                                "created_at": now()} for j in todo])
                            failed_ids.update(j.sample_id for j in todo)
                            break
                        malformed_retried = True
                        continue

                    recs = build_records(todo, segs, model, slot, attempts, provider)
                    # PERSIST FIRST, then advance
                    L.append_jsonl(FILES[todo[0].group], recs)
                    rq = [r for r in recs if r["needs_stage_b_review"]]
                    L.append_jsonl(REVIEWQ, rq)
                    done.update(r["sample_id"] for r in recs)
                    last_batch = bid
                    prog["batches_completed"] = prog.get("batches_completed", 0) + 1
                    save_progress(prog, jobs, done, failed_ids, slot, last_batch)
                    log_run(batch_id=bid, model=model, key_slot=slot, status="ok",
                            attempt=attempts, sample_ids=[r["sample_id"] for r in recs])
                    audio_done_s += sum(j.duration_s for j in todo)
                    saved = True

                except Exception as exc:  # noqa: BLE001
                    kind, http = classify_error(exc)
                    log_run(batch_id=bid, model=model, key_slot=slot, status="error",
                            attempt=attempts, error_type=kind, http_status=http,
                            detail=f"{type(exc).__name__}: {exc}"[:200],
                            sample_ids=[j.sample_id for j in todo])
                    if kind == "transient" and attempts < 3:
                        time.sleep(min(30, 2 ** attempts) + random.random())
                        continue
                    if kind in ("quota", "auth"):
                        exhausted.add(slot)
                        nxt = next((i for i in range(len(keys)) if i not in exhausted), None)
                        if nxt is None:
                            save_progress(prog, jobs, done, failed_ids, slot, last_batch)
                            print("\nALL_CONFIGURED_GEMINI_KEYS_EXHAUSTED")
                            print("Gemini quota exhausted. Completed results are safely stored.")
                            print(f"  completed segments : {len(done)}")
                            print(f"  pending segments   : {len(jobs)-len(done)}  (state: PENDING_QUOTA)")
                            print("\nTo continue:")
                            print("  export GEMINI_API_KEY='NEW_AUTHORIZED_KEY'")
                            print("  .venv/bin/python scripts/run_government_gold_stage_b.py --resume")
                            return EXIT_QUOTA
                        rotations += 1
                        slot = nxt
                        client = genai.Client(api_key=keys[slot]) if provider == "google" else None
                        print(f"  [key rotation] slot -> {slot}; retrying current batch only")
                        continue
                    L.append_jsonl(FAILED, [{
                        "sample_id": j.sample_id, "source_event_id": j.source_event_id,
                        "dataset_split": j.dataset_split, "group": j.group, "batch_id": bid,
                        "failure": kind, "detail": f"{type(exc).__name__}: {exc}"[:300], "http_status": http,
                        "gemini_model": model,
            "api_provider": provider, "key_slot": slot, "api_attempt_count": attempts,
                        "state": "FAILED_TECHNICAL", "created_at": now()} for j in todo])
                    failed_ids.update(j.sample_id for j in todo)
                    break

            clip.unlink(missing_ok=True)
            print(f"[Stage B] Completed : {len(done)} / {len(jobs)} | Pending : {len(jobs)-len(done)} | "
                  f"Failed : {len(failed_ids)} | Key slot : {slot} | Audio done: {audio_done_s/60:.1f} min")
    finally:
        save_progress(prog, jobs, done, failed_ids, slot, last_batch)
        for f in tmpdir.glob("*"):
            f.unlink(missing_ok=True)
        tmpdir.rmdir()

    print(f"\nbatches processed this run : {min(len(pending_batches), prog.get('batches_completed', 0))}")
    print(f"key rotations              : {rotations}")
    print(f"completed / total          : {len(done)} / {len(jobs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
