from scripts.extract_vimd_meeting_phrases import classify, extract, is_quality_phrase, iter_candidate_phrases
from scripts.extract_vimd_meeting_phrases import MEETING_ACT_KEYWORDS, TOPIC_KEYWORDS


def test_classify_supports_multiple_meeting_topics_and_acts() -> None:
    text = "Ủy ban phê duyệt kế hoạch ngân sách cho dự án chuyển đổi số."

    assert "hanh_chinh_chinh_sach" in classify(text, TOPIC_KEYWORDS)
    assert "kinh_te_tai_chinh" in classify(text, TOPIC_KEYWORDS)
    assert "cong_nghe_chuyen_doi_so" in classify(text, TOPIC_KEYWORDS)
    assert "quyet_dinh_phe_duyet" in classify(text, MEETING_ACT_KEYWORDS)


def test_candidate_phrases_drop_bad_stopword_boundaries() -> None:
    phrases = list(iter_candidate_phrases("Kế hoạch triển khai dự án và các nhiệm vụ.", 2, 4))

    assert "Kế hoạch triển khai" in phrases
    assert "các nhiệm vụ" not in phrases


def test_quality_filter_rejects_generic_number_and_repeated_fragments() -> None:
    assert not is_quality_phrase("bản thân")
    assert not is_quality_phrase("hai nghìn không trăm hai ba")
    assert not is_quality_phrase("cán bộ đoàn đoàn viên")
    assert not is_quality_phrase("thực hiện cái nghị quyết")
    assert is_quality_phrase("giải ngân vốn đầu tư công")


def test_extract_counts_once_per_transcript_and_keeps_provenance() -> None:
    rows = [
        {
            "split": "train",
            "row": {
                "text": "Kế hoạch triển khai dự án. Kế hoạch triển khai dự án.",
                "filename": "11_0001.wav",
                "region": "North",
            },
        },
        {
            "split": "valid",
            "row": {
                "text": "Thống nhất kế hoạch triển khai dự án.",
                "filename": "48_0001.wav",
                "region": "Central",
            },
        },
    ]

    phrases, stats = extract(rows, min_count=2, min_words=3, max_words=6)
    item = next(phrase for phrase in phrases if phrase["normalized"] == "kế hoạch triển khai dự án")

    assert item["frequency"] == 2
    assert item["regions"] == ["Central", "North"]
    assert item["license"] == "CC-BY-NC-ND-4.0"
    assert stats["rows_processed"] == 2


def test_topics_are_attached_at_sentence_level() -> None:
    rows = [
        {
            "row": {
                "text": "Kế hoạch triển khai dự án đúng tiến độ. Bệnh viện tổ chức khám bệnh.",
                "filename": "01.wav",
                "region": "North",
                "province_code": 1,
                "province_name": "HaNoi",
                "speakerID": "spk-1",
            }
        }
    ]

    phrases, stats = extract(rows, min_count=1, min_words=3, max_words=4)
    project_phrase = next(item for item in phrases if item["normalized"] == "kế hoạch triển khai")

    assert "quan_ly_du_an_van_hanh" in project_phrase["topics"]
    assert "y_te_suc_khoe" not in project_phrase["topics"]
    assert stats["provinces_covered"] == 1


def test_weak_context_fragment_is_not_recommended() -> None:
    rows = [
        {
            "row": {
                "text": "Triển khai thực hiện.",
                "filename": f"{index}.wav",
                "region": "North" if index < 3 else "South",
                "province_code": index,
                "speakerID": f"spk-{index}",
            }
        }
        for index in range(1, 6)
    ]

    phrases, _stats = extract(rows, min_count=1, min_words=2, max_words=3)
    fragment = next(item for item in phrases if item["normalized"] == "triển khai thực")

    assert not fragment["recommended_for_context"]
