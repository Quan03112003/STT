"""Trích cụm từ theo chủ đề cuộc họp từ transcript ViMD.

Dữ liệu sinh ra chỉ lưu cục bộ dưới ``data/`` (đã được .gitignore bỏ qua).
ViMD dùng giấy phép CC-BY-NC-ND-4.0: không phát hành lại corpus dẫn xuất
nếu chưa có sự cho phép của tác giả.

Mặc định script lấy tối đa 100 dòng xem trước của mỗi split từ Hugging Face,
không tải audio. Để xử lý toàn bộ metadata đã xuất cục bộ:

    uv run python scripts/extract_vimd_meeting_phrases.py
    uv run --with duckdb python scripts/extract_vimd_meeting_phrases.py --source full
    uv run python scripts/extract_vimd_meeting_phrases.py --input-jsonl vimd.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable


DATASET_ID = "nguyendv02/ViMD_Dataset"
DATASET_URL = f"https://huggingface.co/datasets/{DATASET_ID}"
DATASET_API = f"https://huggingface.co/api/datasets/{DATASET_ID}"
LICENSE = "CC-BY-NC-ND-4.0"
FIRST_ROWS_API = "https://datasets-server.huggingface.co/first-rows"
SPLITS = ("train", "valid", "test")
DEFAULT_OUTPUT = Path("data/vimd_meeting_phrases")
DEFAULT_METADATA_CACHE = DEFAULT_OUTPUT / "raw" / "metadata_63_provinces.jsonl"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

WORD_RE = re.compile(r"[0-9A-Za-zÀ-ỹĐđ]+(?:[-/.][0-9A-Za-zÀ-ỹĐđ]+)*", re.UNICODE)
SENTENCE_RE = re.compile(r"[.!?;:,\n]+")

# Nhãn là đa trị: một câu có thể vừa là kinh tế vừa là báo cáo/kế hoạch.
TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "chinh_phu_quoc_hoi_dang": (
        "chính phủ", "thủ tướng", "phó thủ tướng", "quốc hội", "chủ tịch nước",
        "bộ trưởng", "ban chấp hành trung ương", "bộ chính trị", "ban bí thư",
        "nghị định", "nghị quyết", "chỉ thị", "quản lý nhà nước",
    ),
    "hanh_chinh_chinh_sach": (
        "chính phủ", "ủy ban", "hội đồng", "sở", "ban ngành", "chính sách",
        "thủ tục hành chính", "văn bản", "chỉ đạo", "nghị quyết", "đề án",
    ),
    "kinh_te_tai_chinh": (
        "kinh tế", "tài chính", "ngân sách", "đầu tư", "tín dụng", "ngân hàng",
        "doanh thu", "chi phí", "lợi nhuận", "thuế", "giải ngân", "nguồn vốn",
    ),
    "dau_tu_cong_ngan_sach_mua_sam": (
        "đầu tư công", "ngân sách nhà nước", "giải ngân", "vốn đầu tư", "mua sắm công",
        "đấu thầu", "gói thầu", "chủ đầu tư", "kho bạc", "quyết toán",
    ),
    "kinh_doanh_marketing_ban_hang": (
        "marketing", "tiếp thị", "thị trường", "khách hàng", "thương hiệu",
        "sản phẩm", "dịch vụ", "bán hàng", "doanh số", "truyền thông", "quảng bá",
    ),
    "quan_tri_doanh_nghiep": (
        "doanh nghiệp", "công ty", "hội đồng quản trị", "ban điều hành", "cổ đông",
        "quản trị", "chiến lược", "kế hoạch kinh doanh", "chỉ tiêu", "kpi",
    ),
    "cong_nghe_chuyen_doi_so": (
        "công nghệ", "chuyển đổi số", "phần mềm", "hệ thống", "dữ liệu", "ứng dụng",
        "trí tuệ nhân tạo", "an toàn thông tin", "nền tảng", "khoa học kỹ thuật",
    ),
    "giao_duc_dao_tao": (
        "giáo dục", "đào tạo", "học sinh", "sinh viên", "giáo viên", "nhà trường",
        "trường học", "học tập", "kỳ thi", "chương trình học",
    ),
    "y_te_suc_khoe": (
        "y tế", "sức khỏe", "bệnh viện", "bệnh nhân", "khám bệnh", "điều trị",
        "dịch bệnh", "vắc xin", "thuốc", "bác sĩ", "bảo hiểm y tế",
    ),
    "giao_thong_logistics": (
        "giao thông", "vận tải", "đường bộ", "cao tốc", "cầu", "cảng", "sân bay",
        "phương tiện", "logistics", "an toàn giao thông", "hành lang", "làn đường",
    ),
    "xay_dung_ha_tang": (
        "xây dựng", "hạ tầng", "công trình", "quy hoạch", "đô thị", "nhà ở",
        "mặt bằng", "thi công", "nghiệm thu", "gói thầu", "nhà thầu",
    ),
    "nong_nghiep_moi_truong": (
        "nông nghiệp", "nông dân", "nông thôn", "cây trồng", "chăn nuôi", "thủy sản",
        "môi trường", "biến đổi khí hậu", "tài nguyên", "rác thải", "ô nhiễm",
    ),
    "cong_nghiep_nang_luong": (
        "công nghiệp", "sản xuất", "nhà máy", "năng lượng", "điện lực", "dầu khí",
        "khu công nghiệp", "chuỗi cung ứng", "nguyên liệu", "thiết bị",
    ),
    "lao_dong_nhan_su_an_sinh": (
        "lao động", "việc làm", "nhân sự", "tiền lương", "bảo hiểm xã hội",
        "an sinh", "hộ nghèo", "người lao động", "tuyển dụng", "đào tạo nghề",
    ),
    "phap_luat_an_ninh": (
        "pháp luật", "công an", "quốc phòng", "an ninh", "trật tự", "vi phạm",
        "điều tra", "phòng cháy", "cứu nạn", "biên giới", "tội phạm",
    ),
    "quoc_phong_phong_chay_cuu_nan": (
        "quốc phòng", "quân đội", "lực lượng vũ trang", "phòng cháy chữa cháy",
        "cứu nạn cứu hộ", "dân quân", "diễn tập", "sẵn sàng chiến đấu",
    ),
    "van_hoa_du_lich_the_thao": (
        "văn hóa", "du lịch", "thể thao", "di sản", "lễ hội", "nghệ thuật",
        "du khách", "giải đấu", "vận động viên", "điểm đến",
    ),
    "doi_ngoai_hop_tac": (
        "đối ngoại", "quốc tế", "hợp tác", "đối tác", "ký kết", "biên bản ghi nhớ",
        "đoàn công tác", "hội nhập", "xuất khẩu", "nhập khẩu",
    ),
    "thoi_tiet_thien_tai_khan_cap": (
        "thời tiết", "mưa bão", "thiên tai", "lũ", "sạt lở", "hạn hán", "cứu hộ",
        "khẩn cấp", "ứng phó", "phòng chống", "sơ tán",
    ),
    "quan_ly_du_an_van_hanh": (
        "dự án", "tiến độ", "kế hoạch", "triển khai", "thực hiện", "vận hành",
        "mục tiêu", "kết quả", "nhiệm vụ", "phương án", "giải pháp", "đánh giá",
    ),
}

MEETING_ACT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bao_cao_danh_gia": ("báo cáo", "kết quả", "đánh giá", "tổng kết", "rà soát"),
    "ke_hoach_muc_tieu": ("kế hoạch", "mục tiêu", "dự kiến", "định hướng", "lộ trình"),
    "quyet_dinh_phe_duyet": ("quyết định", "phê duyệt", "thống nhất", "biểu quyết", "đồng ý"),
    "nhiem_vu_phan_cong": ("nhiệm vụ", "phân công", "giao cho", "chịu trách nhiệm", "đầu mối"),
    "tien_do_thoi_han": ("tiến độ", "thời hạn", "đúng hạn", "hoàn thành", "deadline"),
    "ngan_sach_mua_sam": ("ngân sách", "kinh phí", "chi phí", "mua sắm", "đấu thầu"),
    "rui_ro_vuong_mac": ("rủi ro", "khó khăn", "vướng mắc", "tồn tại", "hạn chế", "sự cố"),
    "de_xuat_giai_phap": ("đề xuất", "kiến nghị", "giải pháp", "phương án", "xử lý"),
}

STOPWORDS = {
    "và", "là", "của", "có", "các", "những", "một", "được", "cho", "trong",
    "với", "đã", "đang", "sẽ", "thì", "mà", "này", "đó", "để", "từ", "về",
    "theo", "như", "khi", "do", "tại", "trên", "ra", "vào", "cũng", "rất",
    "cái", "việc", "số", "em", "nhiều",
}

GENERIC_PHRASES = {
    "bản thân", "chúng tôi", "chúng ta", "ở đây", "bây giờ", "cảm thấy", "cái này",
    "cái đó", "các bạn", "mọi người", "thời gian", "hiện nay", "đặc biệt",
    "thực hiện tốt", "triển khai thực hiện", "tổ chức thực hiện", "xây dựng kế hoạch",
}

FILLER_WORDS = {"cái", "à", "ờ", "ừ"}

NUMBER_WORDS = {
    "không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín",
    "mười", "trăm", "nghìn", "ngàn", "triệu", "tỷ", "linh", "lẻ",
}

# Cụm hai âm tiết chỉ đáng mồi decoder khi là thuật ngữ/tên thể chế dễ nghe nhầm.
# Các từ rất phổ biến như "thực hiện", "xây dựng", "kế hoạch" model đã biết.
SHORT_CONTEXT_TERMS = {
    "chính phủ", "quốc hội", "nghị quyết", "nghị định", "bộ trưởng", "thủ tướng",
    "công an", "quốc phòng", "cao tốc", "logistics", "vắc xin", "bảo hiểm",
    "đấu thầu", "giải ngân", "cổ đông", "tín dụng", "dầu khí", "điện lực",
    "di sản", "sạt lở", "cứu hộ", "sơ tán", "xuất khẩu", "nhập khẩu",
}

WEAK_CONTEXT_TERMS = {
    "thực hiện", "triển khai", "dự án", "kế hoạch", "mục tiêu", "kết quả", "nhiệm vụ",
    "phương án", "giải pháp", "đánh giá", "đề xuất", "xử lý", "khó khăn", "vướng mắc",
    "hoàn thành", "tiến độ", "chỉ đạo",
}


def normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def classify(text: str, taxonomy: dict[str, tuple[str, ...]]) -> list[str]:
    normalized = normalize_text(text)
    labels = [label for label, words in taxonomy.items() if any(word in normalized for word in words)]
    return labels


def matched_keywords(text: str, taxonomy: dict[str, tuple[str, ...]]) -> list[str]:
    normalized = normalize_text(text)
    return sorted({word for words in taxonomy.values() for word in words if word in normalized})


def iter_candidate_phrases(text: str, min_words: int, max_words: int) -> Iterable[str]:
    for sentence in SENTENCE_RE.split(unicodedata.normalize("NFC", text)):
        tokens = WORD_RE.findall(sentence)
        for size in range(min_words, max_words + 1):
            for start in range(0, len(tokens) - size + 1):
                words = tokens[start : start + size]
                normalized_words = [word.casefold() for word in words]
                if normalized_words[0] in STOPWORDS or normalized_words[-1] in STOPWORDS:
                    continue
                if all(word in STOPWORDS or word.isdigit() for word in normalized_words):
                    continue
                yield " ".join(words)


def is_quality_phrase(value: str) -> bool:
    """Loại cụm hội thoại chung, chuỗi số vụn và n-gram bị lặp từ."""
    words = normalize_text(value).split()
    if not words or " ".join(words) in GENERIC_PHRASES:
        return False
    if any(word in FILLER_WORDS for word in words):
        return False
    if any(left == right for left, right in zip(words, words[1:])):
        return False
    if words[0] in NUMBER_WORDS or words[-1] in NUMBER_WORDS:
        return False
    if all(word in NUMBER_WORDS or word.isdigit() for word in words):
        return False
    return True


def unwrap_row(item: dict) -> tuple[dict, str | None]:
    split = item.get("split")
    row = item.get("row", item)
    if isinstance(row, dict) and "row" in row and isinstance(row["row"], dict):
        row = row["row"]
    return row, split


def fetch_preview_rows() -> list[dict]:
    rows: list[dict] = []
    for split in SPLITS:
        query = urllib.parse.urlencode({"dataset": DATASET_ID, "config": "default", "split": split})
        request = urllib.request.Request(
            f"{FIRST_ROWS_API}?{query}",
            # CDN của datasets-server hiện trả 501 cho một số User-Agent tùy chỉnh.
            headers={"User-Agent": "Mozilla/5.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.load(response)
        except urllib.error.HTTPError as exc:
            # ViMD nhúng audio lớn trong Parquet; viewer có thể từ chối một số
            # split với 501/scan-limit. Giữ các split đọc được thay vì mất hết.
            print(f"Cảnh báo: bỏ qua split {split}, API trả HTTP {exc.code}")
            continue
        for item in payload.get("rows", []):
            rows.append({"split": split, "row": item.get("row", item)})
    return rows


def _list_parquet_files() -> dict[str, list[str]]:
    request = urllib.request.Request(DATASET_API, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.load(response)
    grouped: dict[str, list[str]] = {split: [] for split in SPLITS}
    for sibling in payload.get("siblings", []):
        filename = str(sibling.get("rfilename") or "")
        if not filename.startswith("data/") or not filename.endswith(".parquet"):
            continue
        for split in SPLITS:
            if filename.startswith(f"data/{split}-"):
                grouped[split].append(f"{DATASET_URL}/resolve/main/{filename}")
                break
    for files in grouped.values():
        files.sort()
    if not all(grouped.values()):
        counts = {split: len(files) for split, files in grouped.items()}
        raise RuntimeError(f"Thiếu shard ViMD: {counts}")
    return grouped


def fetch_full_rows(cache_path: Path, *, refresh: bool = False) -> list[dict]:
    """Đọc riêng metadata/text của toàn bộ shard bằng DuckDB HTTP Range.

    Cột audio không có trong SELECT nên không được tải vào corpus cục bộ.
    """
    if cache_path.exists() and not refresh:
        return read_jsonl(cache_path)
    try:
        import duckdb
    except ImportError as exc:
        raise RuntimeError(
            "Chế độ full cần duckdb; chạy bằng `uv run --with duckdb python ... --source full`"
        ) from exc

    grouped = _list_parquet_files()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = cache_path.with_suffix(cache_path.suffix + ".partial")
    rows: list[dict] = []
    connection = duckdb.connect()
    connection.execute("SET enable_progress_bar=false")
    connection.execute("SET threads=8")
    query = (
        "SELECT region, province_code, province_name, filename, text, speakerID, gender "
        "FROM read_parquet(?)"
    )
    with partial_path.open("w", encoding="utf-8") as destination:
        for split in SPLITS:
            files = grouped[split]
            print(f"Đang đọc {split}: {len(files)} shard (chỉ metadata/text)...")
            cursor = connection.execute(query, [files])
            while batch := cursor.fetchmany(500):
                for region, province_code, province_name, filename, text, speaker_id, gender in batch:
                    item = {
                        "split": split,
                        "row": {
                            "region": region,
                            "province_code": province_code,
                            "province_name": province_name,
                            "filename": filename,
                            "text": text,
                            "speakerID": speaker_id,
                            "gender": gender,
                        },
                    }
                    rows.append(item)
                    destination.write(json.dumps(item, ensure_ascii=False) + "\n")
    connection.close()
    partial_path.replace(cache_path)
    return rows


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSON không hợp lệ tại dòng {line_number}: {exc}") from exc
    return rows


def prune_nested_recommendations(items: list[dict]) -> None:
    """Bỏ n-gram cụt nếu gần như mọi lần xuất hiện đã nằm trong cụm đầy đủ hơn."""
    recommended = {
        item["normalized"]: item
        for item in items
        if item.get("recommended_for_context")
    }
    longer_items = sorted(
        (
            item
            for item in items
            if item.get("direct_topics") or item.get("direct_meeting_acts")
        ),
        key=lambda item: (item["word_count"], -item["document_frequency"]),
    )
    for longer in longer_items:
        words = longer["normalized"].split()
        if len(words) < 3:
            continue
        longer_signals = set(longer["direct_topics"]) | set(longer["direct_meeting_acts"])
        for size in range(2, len(words)):
            for start in range(len(words) - size + 1):
                short = recommended.get(" ".join(words[start : start + size]))
                if not short or not short.get("recommended_for_context"):
                    continue
                short_signals = set(short["direct_topics"]) | set(short["direct_meeting_acts"])
                if not (longer_signals & short_signals):
                    continue
                if longer["document_frequency"] < short["document_frequency"] * 0.75:
                    continue
                short["recommended_for_context"] = False
                short["superseded_by"] = longer["canonical"]


def extract(rows: Iterable[dict], min_count: int, min_words: int, max_words: int) -> tuple[list[dict], dict]:
    phrase_counts: Counter[str] = Counter()
    phrase_display: dict[str, str] = {}
    phrase_topics: dict[str, Counter[str]] = defaultdict(Counter)
    phrase_acts: dict[str, Counter[str]] = defaultdict(Counter)
    phrase_regions: dict[str, set[str]] = defaultdict(set)
    phrase_provinces: dict[str, set[str]] = defaultdict(set)
    phrase_speakers: dict[str, set[str]] = defaultdict(set)
    phrase_splits: dict[str, set[str]] = defaultdict(set)
    phrase_examples: dict[str, list[str]] = defaultdict(list)
    row_count = 0
    topic_counts: Counter[str] = Counter()
    act_counts: Counter[str] = Counter()
    region_counts: Counter[str] = Counter()
    province_counts: Counter[str] = Counter()
    split_counts: Counter[str] = Counter()
    all_speakers: set[str] = set()

    for item in rows:
        row, wrapped_split = unwrap_row(item)
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        row_count += 1
        region = str(row.get("region") or "unknown")
        province = str(row.get("province_code") or row.get("province_name") or "unknown")
        province_name = str(row.get("province_name") or province)
        split = str(wrapped_split or row.get("set") or "unknown")
        source_id = str(row.get("filename") or f"row-{row_count}")
        speaker = str(row.get("speakerID") or source_id)
        row_topics = classify(text, TOPIC_KEYWORDS) or ["tin_tuc_chung"]
        row_acts = classify(text, MEETING_ACT_KEYWORDS)
        topic_counts.update(row_topics)
        act_counts.update(row_acts)
        region_counts[region] += 1
        province_counts[f"{province}:{province_name}"] += 1
        split_counts[split] += 1
        all_speakers.add(speaker)

        # Gắn nhãn tại cấp câu, tránh việc một cụm chung thừa hưởng mọi chủ đề
        # xuất hiện ở nơi khác trong transcript dài.
        row_phrases: dict[str, dict[str, object]] = {}
        for sentence in SENTENCE_RE.split(text):
            if not sentence.strip():
                continue
            sentence_topics = set(classify(sentence, TOPIC_KEYWORDS) or ["tin_tuc_chung"])
            sentence_acts = set(classify(sentence, MEETING_ACT_KEYWORDS))
            for phrase in iter_candidate_phrases(sentence, min_words, max_words):
                phrase_key = normalize_text(phrase)
                if not is_quality_phrase(phrase) and phrase_key not in GENERIC_PHRASES:
                    continue
                key = phrase_key
                record = row_phrases.setdefault(
                    key,
                    {"display": phrase, "topics": set(), "acts": set()},
                )
                record["topics"].update(sentence_topics)  # type: ignore[union-attr]
                record["acts"].update(sentence_acts)  # type: ignore[union-attr]

        for key, record in row_phrases.items():
            phrase_counts[key] += 1
            phrase_display.setdefault(key, str(record["display"]))
            phrase_topics[key].update(record["topics"])  # type: ignore[arg-type]
            phrase_acts[key].update(record["acts"])  # type: ignore[arg-type]
            phrase_regions[key].add(region)
            phrase_provinces[key].add(province)
            phrase_speakers[key].add(speaker)
            phrase_splits[key].add(split)
            if len(phrase_examples[key]) < 3:
                phrase_examples[key].append(f"{split}:{source_id}")

    output: list[dict] = []
    for key, count in phrase_counts.items():
        if count < min_count:
            continue
        word_count = len(key.split())
        province_count = len(phrase_provinces[key])
        region_count = len(phrase_regions[key])
        speaker_count = len(phrase_speakers[key])
        topic_floor = max(1, math.ceil(count * 0.2))
        act_floor = max(1, math.ceil(count * 0.15))
        topics = [name for name, votes in phrase_topics[key].items() if votes >= topic_floor]
        acts = [name for name, votes in phrase_acts[key].items() if votes >= act_floor]
        if not topics and phrase_topics[key]:
            topics = [phrase_topics[key].most_common(1)[0][0]]
        direct_topics = classify(phrase_display[key], TOPIC_KEYWORDS)
        direct_acts = classify(phrase_display[key], MEETING_ACT_KEYWORDS)
        direct_terms = matched_keywords(phrase_display[key], TOPIC_KEYWORDS)
        direct_act_terms = matched_keywords(phrase_display[key], MEETING_ACT_KEYWORDS)
        strong_terms = [
            term
            for term in [*direct_terms, *direct_act_terms]
            if term not in WEAK_CONTEXT_TERMS
        ]
        topics = sorted(set(topics) | set(direct_topics))
        acts = sorted(set(acts) | set(direct_acts))
        recommended = (
            count >= max(5, min_count)
            and province_count >= 3
            and region_count >= 2
            and speaker_count >= 3
            and bool(direct_topics or direct_acts)
            and bool(strong_terms)
            and (word_count >= 3 or key in SHORT_CONTEXT_TERMS)
            and key not in GENERIC_PHRASES
        )
        if province_count >= 3 and region_count >= 2:
            quality_tier = "national"
        elif province_count >= 2:
            quality_tier = "cross_province"
        else:
            quality_tier = "local"
        diversity_boost = 1.0 + min(province_count, 5) * 0.15 + min(region_count, 3) * 0.1
        output.append(
            {
                "canonical": phrase_display[key],
                "normalized": key,
                "word_count": word_count,
                "frequency": count,
                "document_frequency": count,
                "speaker_count": speaker_count,
                "province_count": province_count,
                "region_count": region_count,
                "score": round(count * (1.0 + math.log2(word_count)) * diversity_boost, 3),
                "quality_tier": quality_tier,
                "recommended_for_context": recommended,
                "topics": topics,
                "direct_topics": sorted(direct_topics),
                "matched_terms": direct_terms,
                "topic_votes": dict(phrase_topics[key].most_common()),
                "meeting_acts": acts,
                "direct_meeting_acts": sorted(direct_acts),
                "matched_meeting_terms": direct_act_terms,
                "regions": sorted(phrase_regions[key]),
                "province_codes": sorted(phrase_provinces[key]),
                "splits": sorted(phrase_splits[key]),
                "source_examples": phrase_examples[key],
                "source": "ViMD_Dataset",
                "source_url": DATASET_URL,
                "license": LICENSE,
            }
        )
    prune_nested_recommendations(output)
    output.sort(key=lambda item: (-item["score"], item["normalized"]))
    statistics = {
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset": DATASET_ID,
        "license": LICENSE,
        "rows_processed": row_count,
        "phrases_kept": len(output),
        "phrases_recommended": sum(item["recommended_for_context"] for item in output),
        "min_frequency": min_count,
        "ngram_range": [min_words, max_words],
        "regions_covered": len(region_counts),
        "provinces_covered": len(province_counts),
        "speakers_covered": len(all_speakers),
        "by_split": dict(split_counts.most_common()),
        "by_region": dict(region_counts.most_common()),
        "by_province": dict(province_counts.most_common()),
        "by_topic": dict(topic_counts.most_common()),
        "by_meeting_act": dict(act_counts.most_common()),
        "notice": "Local non-commercial research corpus; do not redistribute derived data without permission.",
    }
    return output, statistics


def write_outputs(phrases: list[dict], statistics: dict, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    recommended = [item for item in phrases if item["recommended_for_context"]]
    (output_dir / "phrases_raw.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in phrases),
        encoding="utf-8",
    )
    (output_dir / "phrases.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in recommended),
        encoding="utf-8",
    )
    (output_dir / "statistics.json").write_text(
        json.dumps(statistics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for phrase in recommended:
        for topic in phrase["topics"]:
            by_topic[topic].append(phrase)
    topic_dir = output_dir / "topics"
    topic_dir.mkdir(exist_ok=True)
    for topic in [*TOPIC_KEYWORDS, "tin_tuc_chung"]:
        items = by_topic.get(topic, [])
        (topic_dir / f"{topic}.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items),
            encoding="utf-8",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Trích cụm từ cuộc họp từ transcript ViMD")
    parser.add_argument(
        "--source",
        choices=("preview", "full"),
        default="preview",
        help="preview: API 100 mẫu; full: đọc cột text của toàn bộ shard bằng DuckDB",
    )
    parser.add_argument("--input-jsonl", type=Path, help="Metadata ViMD JSONL cục bộ; bỏ qua API preview")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--metadata-cache", type=Path, default=DEFAULT_METADATA_CACHE)
    parser.add_argument("--refresh", action="store_true", help="Tải lại metadata full thay vì dùng cache")
    parser.add_argument("--min-count", type=int, default=3)
    parser.add_argument("--min-words", type=int, default=2)
    parser.add_argument("--max-words", type=int, default=6)
    args = parser.parse_args()
    if args.min_count < 1 or not 1 <= args.min_words <= args.max_words <= 8:
        parser.error("Cần min-count >= 1 và 1 <= min-words <= max-words <= 8")

    if args.input_jsonl:
        rows = read_jsonl(args.input_jsonl)
    elif args.source == "full":
        rows = fetch_full_rows(args.metadata_cache, refresh=args.refresh)
    else:
        rows = fetch_preview_rows()
    phrases, statistics = extract(rows, args.min_count, args.min_words, args.max_words)
    write_outputs(phrases, statistics, args.output)
    print(f"Đã xử lý {statistics['rows_processed']} transcript ViMD")
    print(
        f"Đã giữ {statistics['phrases_kept']} cụm thô; "
        f"khuyến nghị {statistics['phrases_recommended']} cụm vào {args.output}"
    )


if __name__ == "__main__":
    main()
