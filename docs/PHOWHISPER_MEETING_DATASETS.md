# Bộ dữ liệu từ vựng tiếng Việt cho PhoWhisper trong cuộc họp

> Cập nhật: 2026-08-15
> Phạm vi giai đoạn đầu: địa danh hành chính Việt Nam, tổ chức/thương hiệu và tên người Việt từ nguồn mở.

## 1. Mục tiêu

Tạo một kho từ vựng hỗ trợ PhoWhisper nhận đúng các thực thể thường xuất hiện trong cuộc họp:

- Tỉnh, thành phố, xã, phường và tên hành chính cũ sau sáp nhập.
- Tên công ty, cơ quan, tổ chức, trường học và thương hiệu tại Việt Nam.
- Họ, tên đệm và tên gọi phổ biến của người Việt.
- Tên viết tắt, tên không dấu và cách đọc thường dùng trong hội thoại.

Kho này dùng để tìm và xếp hạng từ ứng viên. Không truyền toàn bộ kho từ vào một lần nhận dạng. Với mỗi cuộc họp, hệ thống chỉ nên chọn khoảng **4–6 hotword liên quan nhất** từ tiêu đề, lịch họp, danh sách người tham gia, tài liệu đính kèm và nội dung các đoạn đã nhận dạng.

## 2. Nguồn dữ liệu dùng trước mắt

### 2.1. Đơn vị hành chính Việt Nam

**Nguồn sử dụng chính:** [Vietnamese Provinces Database](https://github.com/thanglequoc/vietnamese-provinces-database)

- Dữ liệu JSON hiện hành có 34 tỉnh/thành phố và 3.321 xã/phường/đặc khu.
- Có tên đầy đủ, mã hành chính và quan hệ xã/phường với tỉnh.
- Repository phát hành theo giấy phép **MIT**, phù hợp với giai đoạn đầu chưa xin quyền truy cập dataset hạn chế.
- Dữ liệu được tác giả tổng hợp từ API của cơ quan thống kê và cập nhật theo các nghị quyết hành chính.
- Không gọi nguồn từ xa trong lúc chạy STT. Script tải snapshot định kỳ và lưu vào kho từ cục bộ.

Tài liệu API:

- [Snapshot JSON tiếng Việt](https://github.com/thanglequoc/vietnamese-provinces-database/tree/master/json)
- [Giấy phép MIT của dataset](https://github.com/thanglequoc/vietnamese-provinces-database/blob/master/LICENSE)
- [Danh mục hành chính của Cục Thống kê](https://danhmuchanhchinh.nso.gov.vn/Default.aspx) dùng để đối chiếu tên và mã chính thức.

Các biến thể cần sinh:

```text
Thành phố Hồ Chí Minh
TP. Hồ Chí Minh
TP Hồ Chí Minh
Hồ Chí Minh
TPHCM
thanh pho ho chi minh
```

Không nên dùng riêng các từ quá chung như `thành phố`, `tỉnh`, `xã`, `phường` làm hotword.

### 2.2. Tổ chức và thương hiệu

**Nguồn sử dụng chính:** [Wikidata](https://www.wikidata.org/)

- Dữ liệu có cấu trúc được phát hành theo giấy phép **CC0**.
- Có thể lấy tên tiếng Việt, tên tiếng Anh, tên viết tắt, tên thay thế và mã thực thể.
- Phù hợp để thu thập doanh nghiệp, cơ quan nhà nước, tổ chức, trường đại học và thương hiệu có liên hệ với Việt Nam.
- Dữ liệu do cộng đồng đóng góp nên phải lọc bản ghi thiếu tên, trùng lặp hoặc đã lỗi thời.

Tài liệu liên quan:

- [Giấy phép dữ liệu Wikidata](https://www.wikidata.org/wiki/Wikidata:Licensing)
- [Cách truy cập và SPARQL endpoint](https://www.wikidata.org/wiki/Help:Data_access)

Truy vấn SPARQL khởi đầu:

```sparql
SELECT DISTINCT ?item ?itemLabel ?itemDescription WHERE {
  {
    ?item wdt:P31/wdt:P279* wd:Q43229;
          wdt:P17 wd:Q881.
  }
  UNION
  {
    ?item wdt:P31/wdt:P279* wd:Q167270;
          wdt:P495 wd:Q881.
  }

  SERVICE wikibase:label {
    bd:serviceParam wikibase:language "vi,en".
  }
}
```

Sau khi tải cần bổ sung các biến thể cách nói trong cuộc họp. Ví dụ:

```text
Tổng công ty Đầu tư phát triển đường cao tốc Việt Nam
Vietnam Expressway Corporation
VEC
vê e xê
```

Không tự ý thay tên thương hiệu thành từ thông thường. Tên thương hiệu chỉ là dữ liệu hỗ trợ nhận dạng, không phải căn cứ xác nhận pháp nhân hoặc quyền sở hữu nhãn hiệu.

### 2.3. Tên người Việt

**Nguồn sử dụng chính:** [Vietnamese Name Database](https://duyet.github.io/vietnamese-namedb/)

- Có hơn 6.000 mục tên và các phiên bản có dấu/không dấu.
- Có danh sách tên nam, tên nữ, thành phần tên một từ và một tập họ tên đầy đủ.
- Giấy phép **MIT**, có thể dùng, sửa đổi và phân phối nếu giữ lại thông báo bản quyền và giấy phép.
- Đây là dữ liệu tổng hợp từ Internet nên chỉ dùng làm từ điển ứng viên, không xem giới tính hoặc cách viết trong dữ liệu là kết luận tuyệt đối.

Tên người trong danh sách người tham gia cuộc họp có độ ưu tiên cao hơn tên phổ biến trong bộ dữ liệu. Không đưa danh sách người tham gia nội bộ, email, số điện thoại hoặc dữ liệu định danh riêng tư vào Git.

## 3. Cấu trúc bản ghi thống nhất

Mỗi mục sau khi nhập và chuẩn hóa nên có dạng logic như sau:

```json
{
  "canonical": "Tổng công ty Đầu tư phát triển đường cao tốc Việt Nam",
  "normalized": "tổng công ty đầu tư phát triển đường cao tốc việt nam",
  "ascii": "tong cong ty dau tu phat trien duong cao toc viet nam",
  "aliases": ["VEC", "Vietnam Expressway Corporation", "vê e xê"],
  "category": "organization",
  "parent": null,
  "source": "wikidata",
  "source_id": "Q...",
  "license": "CC0-1.0",
  "updated_at": "2026-08-15"
}
```

Các `category` ban đầu:

- `administrative_province`
- `administrative_ward`
- `administrative_legacy_name`
- `organization`
- `government_agency`
- `university`
- `brand`
- `person_name`
- `abbreviation`

## 4. Quy tắc làm sạch và chuẩn hóa

1. Chuẩn hóa Unicode về NFC và loại khoảng trắng thừa.
2. Giữ bản có dấu làm `canonical`; sinh thêm bản chữ thường và không dấu để tìm kiếm.
3. Không loại bỏ dấu gạch ngang hoặc chữ số khỏi mã dự án như `J3-1`, `XL-NG51`.
4. Gộp trùng theo tên chuẩn, nguồn và mã nguồn; không gộp chỉ dựa vào bản không dấu.
5. Giữ tên hành chính cũ dưới dạng alias, không ghi đè tên hiện hành.
6. Với chữ viết tắt, lưu cả dạng viết và cách đọc tiếng Việt nếu cách đọc ổn định.
7. Loại bản ghi rỗng, chỉ có một ký tự hoặc chỉ chứa từ loại chung.
8. Gắn ngày tải dữ liệu để có thể cập nhật và tái tạo thống kê.

## 5. Thống kê cần tạo sau mỗi lần nhập dữ liệu

- Số bản ghi thô theo từng nguồn.
- Số tên chuẩn duy nhất sau khi loại trùng.
- Số alias có dấu, không dấu và tên viết tắt.
- Số mục theo từng `category`.
- Số tên hành chính hiện hành và tên cũ.
- Số xung đột: nhiều tên có cùng phiên bản không dấu.
- Phân bố số âm tiết và độ dài tên.
- Tỷ lệ phủ trên transcript kiểm thử: bao nhiêu thực thể đúng có trong kho từ.
- Precision/recall của bước chọn hotword.
- WER/CER của PhoWhisper khi không dùng hotword và khi dùng 4–6 hotword.
- Tỷ lệ hotword gây chèn sai vào transcript.

Kết quả benchmark hiện tại cho thấy chọn từ đúng ngữ cảnh quan trọng hơn số lượng:

- Không hotword: WER 14,71%.
- 4 hotword đúng ngữ cảnh: WER 13,38%.
- 10 hotword: WER tăng lên 15,44%.

Vì vậy, **không dùng tổng số mục trong dataset làm thước đo chất lượng duy nhất**.

## 6. Cách chọn hotword cho một cuộc họp

Thứ tự ưu tiên đề xuất:

1. Tên người tham gia và tổ chức của họ.
2. Tên dự án, mã gói thầu, mã hợp đồng hoặc tên sản phẩm trong lịch họp.
3. Tên tỉnh/xã/phường xuất hiện trong tiêu đề hoặc tài liệu họp.
4. Tên tổ chức/thương hiệu tìm thấy trong tài liệu đính kèm.
5. Từ trong kho dữ liệu có độ tương đồng cao với transcript tạm thời.

Mỗi chunk chỉ nhận danh sách ngắn, ưu tiên khoảng 4–6 mục. Có thể thay đổi hotword giữa các chunk khi chủ đề cuộc họp chuyển sang nội dung khác.

## 7. Lưu trữ đề xuất

Khi triển khai bước tải dữ liệu, nên lưu theo cấu trúc:

```text
data/pho_lexicon/
├── raw/
│   ├── administrative/
│   ├── wikidata/
│   └── vietnamese_namedb/
├── processed/
│   ├── entities.jsonl
│   ├── aliases.jsonl
│   └── statistics.json
└── README.md
```

- `raw/`: snapshot nguyên bản và thông tin nguồn/giấy phép.
- `processed/`: dữ liệu đã chuẩn hóa để lập chỉ mục.
- Dữ liệu riêng của một cuộc họp hoặc khách hàng phải lưu ngoài Git và tách khỏi dataset công khai.

## 8. Phạm vi chưa làm trong giai đoạn đầu

- Chưa dùng UIT-ViNames hoặc VLSP vì cần đăng ký/thỏa thuận quyền truy cập.
- Chưa thu thập tiếng lóng mạng xã hội vì độ tin cậy và điều khoản nguồn không đồng nhất.
- Chưa dùng OpenStreetMap để tránh phải xử lý thêm nghĩa vụ ODbL trong bản đầu.
- Chưa fine-tune PhoWhisper: ba nguồn trên chủ yếu là dữ liệu văn bản, phù hợp cho từ điển và hotword chứ không thay thế audio có transcript.
- Chưa cam kết độ chính xác gần 100%; phải đánh giá trên audio cuộc họp thật theo từng ngành và điều kiện thu âm.

## 9. Tiêu chí hoàn thành giai đoạn đầu

- Có snapshot tái tạo được của cả ba nhóm nguồn.
- Mỗi bản ghi giữ được nguồn, mã nguồn và giấy phép.
- Sinh được tên có dấu, không dấu, alias và cách đọc chữ viết tắt.
- Có báo cáo thống kê và kiểm tra trùng/xung đột.
- Bộ chọn trả tối đa 4–6 hotword phù hợp cho từng cuộc họp.
- Benchmark WER/CER không kém hơn cấu hình không hotword trên tập kiểm thử chung.
