# 16 — Chẩn đoán audio cuộc họp thật (IOT-NQU.mp3)

> Cập nhật: **2026-08-17**. Ghi lại kết quả **phân tích chất lượng audio đầu vào** — thứ
> phải làm TRƯỚC khi tiếp tục chỉnh model, hotword hay prompt.
>
> Bài học chính: suốt các đợt trước đều tối ưu ở tầng model/hậu xử lý, trong khi với cuộc
> họp thật thì **chất lượng thu âm mới là ràng buộc lớn nhất**.

---

## 1. Vì sao phải phân tích audio trước

`data/testaudio` là 9 file **bản tin thời sự thu trong studio**. Cuộc họp thật
(`data/IOT-NQU.mp3`, 14,6 phút) thu bằng micro phòng họp. Đo bằng
`.tmp/phan_tich_audio.py`:

| Chỉ số | test4.mp3 (studio) | **IOT-NQU.mp3** (họp thật) | Ngưỡng tốt |
|---|---|---|---|
| SNR | 43,3 dB | **18,7 dB** | >25 dB |
| **Vọng phòng** | 0,478 | **0,795** | **<0,35** |
| Băng thông | 7.246 Hz | **5.117 Hz** | >7.000 Hz |
| Sibilance 6-8 kHz | 5,5% | **1,9%** | — |
| Peak / clip | −1,6 dBFS / 0 | −0,4 dBFS / 0 | không clip |
| Crest factor | 19,3 dB | 19,5 dB | 12–20 dB |

**Mức tín hiệu hoàn toàn ổn** (không clip, crest tự nhiên, RMS đúng dải). Vấn đề nằm ở
ba chỗ khác.

---

## 2. Ba lỗi thu âm, theo mức nghiêm trọng

### 2.1. Vọng phòng 0,795 — nghiêm trọng nhất

Cao gấp **2,3 lần ngưỡng xấu** (0,35). Nguyên nhân vật lý: phòng họp trống, tường phẳng,
micro đặt xa người nói.

Vì sao hại tiếng Việt đặc biệt nặng: vọng làm **đuôi âm tiết chồng lên âm tiết kế tiếp**.
Tiếng Việt phân biệt nghĩa bằng *thanh điệu* và *phụ âm cuối* — đúng hai thứ nằm ở đuôi âm
tiết. Tiếng Anh chịu vọng tốt hơn nhiều vì thông tin nằm ở phần đầu từ.

### 2.2. Băng thông chỉ 5.117 Hz

Nguồn đã bị lọc/nén trước khi tới ta (mic kém, codec thoại, hoặc nén mp3 bitrate thấp).
Dải 5–8 kHz là nơi chứa phụ âm xát `s / x / ch / tr / th`.

Hệ quả quan sát được trực tiếp trong transcript:

| Người nói | Model nghe thành |
|---|---|
| `stack công nghệ` | `sách công nghệ` |
| `solution` | `tơn giải` |
| `Java Spring Boot` | `java steve moot` / `java súng bút` |

### 2.3. Nói liên tục, không ngắt nghỉ

Đo trên 90 giây đầu: 13 vùng tiếng nói, **5/12 khoảng lặng giữa các vùng = 0,00 giây**.
Trung bình đoạn nói 6,5s, khoảng lặng 0,44s.

Kết hợp với vọng phòng: âm tiết chồng liên tục, không có khoảng trống để đuôi vọng tắt.

---

## 3. Đã thử xử lý — cải thiện chỉ số KỸ THUẬT nhưng KHÔNG cải thiện transcript

`.tmp/thu_nghiem_audio.py` — 6 biến thể, đo transcript thật trên Modal:

| Biến thể | SNR | Vọng | Băng thông | Transcript |
|---|---|---|---|---|
| gốc | 18,2 | 0,795 | 5.117 | — |
| `dereverb` | 18,6 | **0,668** | 5.628 | không khá hơn |
| `dereverb+tilt` | 18,6 | 0,691 | **7.594** | không khá hơn |
| `dereverb+tilt+gate` | **26,5** | 0,739 | 7.592 | không khá hơn |
| `preemph` | 18,5 | 0,790 | **8.000** | không khá hơn |
| `tilt` | 18,2 | 0,807 | 7.416 | không khá hơn |

Các phép xử lý **có tác dụng vật lý thật**: vọng giảm 0,795 → 0,668, băng thông lấy lại
được tới 7.594 Hz (bằng mức file studio), SNR lên 26,5 dB (từ "khá" thành "tốt").

**Nhưng transcript vẫn sai ở đúng những chỗ cũ** (`sách công nghệ`, `nhăm nhăm nhìn`,
`java s… bút`).

### Kết luận rút ra

Khôi phục *chỉ số* không khôi phục được *thông tin đã mất*. Dải 5–8 kHz bị lọc từ khâu thu
— nâng gain lên chỉ khuếch đại phần nhiễu còn lại ở đó, không tái tạo được phụ âm gốc.
Tương tự, trừ phổ giảm được đuôi vọng nhưng phần âm tiết đã bị vọng che thì không lấy lại.

> **Xử lý hậu kỳ không cứu được thu âm hỏng.** Phải sửa ở khâu thu.

---

## 4. Việc nên làm — theo thứ tự hiệu quả

### 4.1. Sửa khâu thu âm (hiệu quả cao nhất, chi phí thấp nhất)

| Việc | Tác động |
|---|---|
| **Đặt micro gần người nói** (<1m) hoặc dùng mic cài áo | Giảm vọng mạnh nhất — tỉ lệ tín hiệu/vọng tăng theo bình phương khoảng cách |
| **Thu ở phòng có rèm/thảm/vách tiêu âm** | Giảm vọng trực tiếp |
| **Thu mỗi người một kênh** (nếu họp online: mỗi participant một track) | Vừa hết chồng lời, vừa cho diarization gần như miễn phí |
| **Không nén mp3 dưới 96 kbps**, giữ sample rate ≥16 kHz | Giữ dải 5–8 kHz chứa phụ âm |

Với LiveKit (module Meeting ở roadmap), **mỗi người một track là mặc định** — nên vấn đề
này sẽ tự hết ở luồng họp trực tuyến. Chỉ luồng upload file thu sẵn mới cần hướng dẫn.

### 4.2. Cảnh báo chất lượng audio cho người dùng

Chạy `.tmp/phan_tich_audio.py` ngay sau upload, hiện cảnh báo khi vượt ngưỡng:

```
SNR < 20 dB          -> "Âm thanh nhiều tạp âm, transcript có thể sai nhiều"
vọng phòng > 0,6     -> "Phòng thu vọng nhiều, nên đặt micro gần người nói hơn"
băng thông < 6 kHz   -> "Chất lượng nguồn thấp, phụ âm dễ bị nghe nhầm"
```

Đây là việc **đáng làm nhất** ở phía phần mềm: không sửa được audio đã hỏng, nhưng đặt
đúng kỳ vọng và hướng dẫn người dùng thu lần sau tốt hơn.

### 4.3. Hotword thủ công (vẫn còn giá trị, nhưng không cứu được ca này)

Đã thử trên 90 giây đầu của file này với hotword đúng ngành
(`IoT, Flutter, UAT, SRS, sensor, firmware…`): **không cải thiện**. Khi phụ âm đã mất ở
khâu thu, hotword không đủ để model đoán lại.

Đáng chú ý: hotword **sai** lại làm *tệ hơn* — bộ tự động sinh ra
`khoa học công nghệ, công ty chúng tôi` khiến model lặp `tạo ra sách giáo khoa học`.

---

## 5. Công cụ để lại

| Script | Việc |
|---|---|
| `.tmp/phan_tich_audio.py` | Chẩn đoán đầy đủ: mức tín hiệu, SNR, phổ tần, vọng phòng, ổn định theo thời gian |
| `.tmp/thu_nghiem_audio.py` | Thử các phép xử lý (dereverb/tilt/preemph/gate) và đo bằng transcript thật |

Dùng `phan_tich_audio.py` cho **mọi file họp mới** trước khi kết luận về chất lượng STT —
để phân biệt "model kém" với "audio hỏng".
