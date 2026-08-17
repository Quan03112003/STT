import json
from pathlib import Path

from src.services.meeting_lexicon import (
    MAX_HOTWORDS,
    correct_meeting_entities,
    load_alias_index,
    normalize_lookup,
    resolve_meeting_hotwords,
    select_context_phrases,
    select_english_technical_terms,
)


def _write_lexicon(path: Path) -> Path:
    rows = [
        {
            "canonical": "Bến Lức",
            "aliases": ["ben luc"],
            "category": "administrative_ward",
            "source": "vietnamese_provinces_database",
        },
        {
            "canonical": "Tổng công ty Đầu tư phát triển đường cao tốc Việt Nam",
            "aliases": ["VEC", "vê e xê"],
            "category": "organization",
            "source": "wikidata",
        },
        {
            "canonical": "Nguyễn Minh Hùng",
            "aliases": [],
            "category": "person_name",
            "source": "vietnamese_namedb",
        },
        {
            "canonical": "Hợp",
            "aliases": [],
            "category": "person_name",
            "source": "vietnamese_namedb",
        },
        {
            "canonical": "Tập đoàn FPT",
            "aliases": [],
            "category": "organization",
            "source": "wikidata",
        },
    ]
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _write_phrases(path: Path) -> Path:
    rows = [
        {
            "canonical": "giải ngân vốn đầu tư công",
            "matched_terms": ["đầu tư công", "giải ngân"],
            "direct_topics": ["dau_tu_cong_ngan_sach_mua_sam"],
            "score": 100,
            "recommended_for_context": True,
        },
        {
            "canonical": "Thủ tướng Chính phủ",
            "matched_terms": ["chính phủ", "thủ tướng"],
            "direct_topics": ["chinh_phu_quoc_hoi_dang"],
            "score": 90,
            "recommended_for_context": True,
        },
        {
            "canonical": "an toàn giao thông",
            "matched_terms": ["giao thông"],
            "direct_topics": ["giao_thong_logistics"],
            "score": 1000,
            "recommended_for_context": True,
        },
    ]
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def test_normalize_lookup_ignores_case_and_diacritics() -> None:
    assert normalize_lookup("  BẾN   LỨC ") == "ben luc"


def test_resolve_hotwords_canonicalizes_names_and_preserves_acronyms(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = resolve_meeting_hotwords(
        title="Họp tiến độ Bến Lức với VEC.mp3",
        explicit="ben luc, VEC, J3-1",
        path=path,
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result == "Bến Lức, VEC, J3-1"


def test_resolve_hotwords_falls_back_without_dataset_and_stays_bounded(tmp_path: Path) -> None:
    explicit = ",".join(f"Mã-{index}" for index in range(20))

    result = resolve_meeting_hotwords(
        title="Không có dataset",
        explicit=explicit,
        path=tmp_path / "missing.jsonl",
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result is not None
    assert len(result.split(", ")) == MAX_HOTWORDS


def test_title_can_add_exact_dataset_entities(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = resolve_meeting_hotwords(
        title="Biên bản VEC tại Bến Lức",
        path=path,
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result == "VEC, Bến Lức"


def test_title_does_not_infer_person_names_from_common_unaccented_words(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = resolve_meeting_hotwords(
        title="Hop VEC tai Ben Luc",
        path=path,
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result == "VEC, Bến Lức"


def test_title_extracts_uppercase_organization_alias_from_canonical_name(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = resolve_meeting_hotwords(
        title="Trao đổi với FPT",
        path=path,
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result == "FPT"


def test_selects_two_distinct_vimd_contexts_from_title(tmp_path: Path) -> None:
    phrase_path = _write_phrases(tmp_path / "phrases.jsonl")

    result = select_context_phrases(
        "Họp Chính phủ về đầu tư công",
        path=phrase_path,
    )

    assert result == ["đầu tư công", "Chính phủ"]


def test_probe_transcript_selects_context_without_filename(tmp_path: Path) -> None:
    phrase_path = _write_phrases(tmp_path / "phrases.jsonl")

    result = resolve_meeting_hotwords(
        title="audio_00041.mp3",
        context_text="Cuộc họp bàn về giải ngân vốn đầu tư công trong quý ba.",
        phrase_path=phrase_path,
        path=tmp_path / "missing-entities.jsonl",
    )

    # Thực thể suy từ probe phải được chọn và ĐỨNG ĐẦU (quý hơn từ vựng nền, thêm sau).
    assert result is not None
    assert result.split(", ")[0] == "đầu tư công"


def test_probe_transcript_overrides_misleading_filename(tmp_path: Path) -> None:
    phrase_path = _write_phrases(tmp_path / "phrases.jsonl")

    result = resolve_meeting_hotwords(
        title="hop_marketing.mp3",
        context_text="Thủ tướng yêu cầu Chính phủ đẩy nhanh giải ngân đầu tư công.",
        phrase_path=phrase_path,
        path=tmp_path / "missing-entities.jsonl",
    )

    assert result is not None
    # Nội dung nghe được thắng tên file: hai cụm này phải đứng trước từ vựng nền.
    assert result.split(", ")[:2] == ["Chính phủ", "đầu tư công"]
    assert "marketing" not in result


def test_probe_recovers_repeated_near_match_place_name(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = resolve_meeting_hotwords(
        context_text=(
            "Cao tốc Bến Lưng đi Long Thành. Dự án cao tốc Bến Lưng sắp hoàn thành."
        ),
        path=path,
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    assert result is not None
    assert result.split(", ")[:2] == ["cao tốc", "Bến Lức"]


def test_selects_only_english_terms_heard_in_probe() -> None:
    result = select_english_technical_terms(
        "Đội backend triển khai REST API bằng FastAPI và PostgreSQL database."
    )

    assert result == ["REST API", "FastAPI"]


def test_single_english_acronym_must_be_uppercase() -> None:
    assert select_english_technical_terms("Không biết ai phụ trách api này") == []
    assert select_english_technical_terms("Tích hợp API và KPI") == ["API", "KPI"]


def test_english_terms_share_two_slot_context_budget(tmp_path: Path) -> None:
    result = resolve_meeting_hotwords(
        context_text=(
            "Cuộc họp chuyển đổi số: backend triển khai REST API bằng FastAPI."
        ),
        path=tmp_path / "missing-entities.jsonl",
        phrase_path=tmp_path / "missing-phrases.jsonl",
    )

    # Thuật ngữ nghe được trong probe chiếm hai chỗ đầu, trước từ vựng nền.
    assert result is not None
    assert result.split(", ")[:2] == ["REST API", "FastAPI"]


def test_resolved_hotwords_prioritize_explicit_then_add_context(tmp_path: Path) -> None:
    phrase_path = _write_phrases(tmp_path / "phrases.jsonl")

    result = resolve_meeting_hotwords(
        title="Họp Chính phủ về đầu tư công",
        explicit="VEC",
        path=tmp_path / "missing-entities.jsonl",
        phrase_path=phrase_path,
    )

    assert result == "VEC, đầu tư công, Chính phủ"


def test_context_respects_global_six_hotword_limit(tmp_path: Path) -> None:
    phrase_path = _write_phrases(tmp_path / "phrases.jsonl")

    result = resolve_meeting_hotwords(
        title="Họp Chính phủ về đầu tư công",
        explicit="A1,A2,A3,A4,A5",
        path=tmp_path / "missing-entities.jsonl",
        phrase_path=phrase_path,
    )

    assert result is not None
    assert result.split(", ") == ["A1", "A2", "A3", "A4", "A5", "đầu tư công"]


def test_domain_fallback_works_without_local_phrase_corpus(tmp_path: Path) -> None:
    result = select_context_phrases(
        "Họp marketing và bán hàng",
        path=tmp_path / "missing-phrases.jsonl",
    )

    assert result == ["bán hàng", "marketing"]


def test_accented_title_does_not_confuse_so_with_so(tmp_path: Path) -> None:
    phrase_path = tmp_path / "phrases.jsonl"
    phrase_path.write_text(
        json.dumps(
            {
                "canonical": "phối hợp với Sở",
                "matched_terms": ["sở"],
                "direct_topics": ["hanh_chinh_chinh_sach"],
                "score": 999,
                "recommended_for_context": True,
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    assert select_context_phrases("Họp chuyển đổi số", path=phrase_path) == ["chuyển đổi số"]


def test_accented_uppercase_words_are_not_inferred_as_acronyms(tmp_path: Path) -> None:
    path = tmp_path / "entities.jsonl"
    path.write_text(
        json.dumps(
            {
                "canonical": "BỆNH VIỆN LÊ VĂN VIỆT",
                "aliases": [],
                "category": "organization",
                "source": "test",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    aliases = load_alias_index(path)

    assert normalize_lookup("BỆNH") not in aliases
    assert normalize_lookup("VIỆN") not in aliases


def test_corrects_expected_names_and_spoken_acronyms(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")
    text = "Cao tốc Bến Lưng - Long Thành, vê e xê cho biết"

    result = correct_meeting_entities(
        text,
        "Bến Lức, Long Thành, VEC",
        path=path,
    )

    assert result == "Cao tốc Bến Lức - Long Thành, VEC cho biết"


def test_corrects_second_close_ben_luc_variant(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")

    result = correct_meeting_entities(
        "Tuyến Bến Nước - Long Thành",
        "Bến Lức, Long Thành",
        path=path,
    )

    assert result == "Tuyến Bến Lức - Long Thành"


def test_does_not_fuzzy_rewrite_common_single_words(tmp_path: Path) -> None:
    path = _write_lexicon(tmp_path / "entities.jsonl")
    text = "kết nối đồng và tây nam bộ"

    assert correct_meeting_entities(text, "Đông", path=path) == text


def test_generates_spoken_acronym_without_dataset(tmp_path: Path) -> None:
    result = correct_meeting_entities(
        "đại diện vê e xê phát biểu",
        "VEC",
        path=tmp_path / "missing.jsonl",
    )

    assert result == "đại diện VEC phát biểu"
