1. Những điểm hợp lý
Chặn dữ liệu ở tầng truy vấn (SQL-Level HITL & ACL): Việc hệ thống lồng ghép trực tiếp điều kiện NOT facts.needs_review vào chung với logic phân quyền (ACL) ngay trong câu lệnh truy vấn cơ sở dữ liệu là một tư duy bảo mật rất chuẩn xác (Defense in Depth). Nó triệt tiêu hoàn toàn rủi ro dữ liệu chưa được kiểm duyệt lọt qua các bộ lọc trên tầng Application (Python).
MD+ 1
Chiến lược Local STT bảo vệ quyền riêng tư: Việc quyết định sử dụng mô hình mã nguồn mở PhoWhisper chạy hoàn toàn trên máy chủ nội bộ (Local) thay vì đẩy các file ghi âm họp nhạy cảm lên API của bên thứ ba (như OpenAI) là một quyết định kiến trúc xuất sắc, giải quyết triệt để bài toán bảo mật dữ liệu doanh nghiệp.
MD
Bảo mật thông tin hệ thống (Sanitization): Các kỹ thuật như trả về lỗi 500 chung chung thay vì lộ Stack Trace, dùng mã lỗi 404 thay vì 403 để che giấu sự tồn tại của tài nguyên, và ép LLM trả về cấu trúc Pydantic nghiêm ngặt là những "thói quen vệ sinh mã nguồn" rất chuyên nghiệp.
MD
2. Những điểm chưa hợp lý và rủi ro tiềm ẩn
Đánh giá thấp độ nguy hiểm của Prompt Injection:
Vấn đề: Tài liệu thừa nhận việc nối trực tiếp {query} hoặc {message} của người dùng vào hệ thống là một điểm yếu. Tuy nhiên, lập luận rằng "ACL hạn chế blast radius" (nghĩa là dù bị hack thì user cũng chỉ phá được dữ liệu của chính họ) là tư duy an toàn thụ động.
MD+ 1
Rủi ro: Kẻ tấn công (malicious user) hoàn toàn có thể dùng kỹ thuật Jailbreak để ép LLM xuất ra các mã độc (XSS payload), link phishing, hoặc sinh ra các JSON rác cực lớn để tấn công từ chối dịch vụ (DoS) ứng dụng của bạn.
Lưu trữ dữ liệu cực kỳ nhạy cảm trên Local Disk:
Vấn đề: Mặc dù tài liệu có nhận thức được đây là rủi ro và khuyên dùng S3/R2 presigned URL, nhưng kiến trúc hiện tại vẫn đang ghi các file .mp3 và file transcript.json trực tiếp lên ổ cứng máy chủ ở thư mục data/meeting_recordings/.
MD+ 1
Rủi ro: Trong phân loại dữ liệu của chính bạn, file ghi âm là cấp độ "Rất nhạy cảm". Nếu máy chủ bị lỗ hổng (ví dụ: Path Traversal), toàn bộ bí mật kinh doanh của các cuộc họp sẽ bị kẻ xấu tải về dễ dàng vì chúng không được mã hóa ở trạng thái nghỉ (Data at Rest Encryption).
MD
Sự thiếu đồng bộ trong cơ chế Human-In-The-Loop (HITL):
Vấn đề: Bạn đang áp dụng HITL cực kỳ khắt khe ở tầng dưới cùng (duyệt từng fact trích xuất), nhưng lại bỏ ngỏ hoàn toàn khâu duyệt transcript gốc của cuộc họp.
MD+ 1
Rủi ro: Nếu mô hình STT nhận diện sai lệch một con số nghiêm trọng (ví dụ: 50 triệu thành 500 triệu), và bản transcript đó không được ai soát lỗi, các Agent phía sau có thể bị tiêm nhiễm dữ liệu sai lệch ngay từ đầu nguồn.
