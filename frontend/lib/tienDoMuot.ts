/**
 * Làm mượt thanh tiến độ: bò dần qua các số trung gian thay vì nhảy một phát.
 *
 * VÌ SAO CẦN: backend chỉ ghi tiến độ khi Modal bắn ra, mà file ngắn thì nó bắn vài lần là
 * xong. Đo thật trên production (file 73 giây): STT nhảy thẳng lên 100, diarization chỉ
 * hiện `1` rồi `100` — tổng cộng 2 lần đổi số. Người dùng thấy thanh đứng im rồi nhảy phát
 * một, tưởng hệ thống treo.
 *
 * Ở đây KHÔNG bịa tiến độ: đích luôn là con số thật từ server. Chỉ là quãng đường tới đích
 * được đi qua từng bước nhỏ thay vì nhảy cóc, giống cách một thanh tải file hoạt động.
 */

/** Bao nhiêu phần khoảng cách còn lại được đi trong MỘT khung hình. */
const HE_SO_BAM_DUOI = 0.08;

/** Dưới ngưỡng này thì coi như đã tới đích — tránh bò mãi không bao giờ chạm số cuối. */
const NGUONG_CHAM_DICH = 0.5;

/**
 * Giá trị hiển thị tiếp theo, tiến dần từ `hienTai` về `dich`.
 *
 * Dùng kiểu tiệm cận (mỗi bước đi một PHẦN của khoảng còn lại) chứ không cộng đều: khoảng
 * xa thì nhảy nhanh, gần đích thì chậm lại — mắt người đọc thấy tự nhiên hơn nhiều so với
 * tốc độ cố định.
 *
 * Trả về `dich` ngay khi:
 * - đã đủ gần (chênh < `NGUONG_CHAM_DICH`), hoặc
 * - `dich` NHỎ HƠN `hienTai`: tiến độ tụt chỉ xảy ra khi job chạy lại từ đầu, lúc đó phải
 *   nhảy về ngay chứ không bò ngược cho có vẻ mượt.
 */
export function buocTienDo(hienTai: number, dich: number): number {
  if (dich <= hienTai) return dich;
  const conLai = dich - hienTai;
  if (conLai < NGUONG_CHAM_DICH) return dich;
  return hienTai + conLai * HE_SO_BAM_DUOI;
}

/**
 * Số đem đi hiển thị. Làm tròn XUỐNG để không bao giờ hiện quá con số thật của server —
 * hiện 79% trong khi server mới báo 78% là nói dối người dùng, dù chỉ một đơn vị.
 */
export function soHienThi(gia_tri: number): number {
  return Math.max(0, Math.min(100, Math.floor(gia_tri)));
}
