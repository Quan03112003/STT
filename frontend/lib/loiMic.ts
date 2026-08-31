/**
 * Dịch lỗi microphone thành câu người dùng làm được gì đó.
 *
 * VÌ SAO CẦN: `getUserMedia` ném `DOMException`, không phải `ApiError`. Bản trước nuốt hết
 * thành "Không thể bắt đầu họp offline" — người dùng thấy mic không nhận mà không biết là
 * do chưa cấp quyền, hay đang bị ứng dụng khác chiếm, hay máy không có mic. Mỗi nguyên
 * nhân cần một hành động khác hẳn nhau.
 *
 * Tên lỗi theo chuẩn WebRTC (`MediaDevices.getUserMedia` exceptions).
 */

const THEO_TEN: Record<string, string> = {
  // Người dùng bấm "Chặn", hoặc đã chặn từ trước và trình duyệt nhớ lựa chọn đó.
  NotAllowedError:
    "Trình duyệt đang chặn microphone. Bấm vào biểu tượng ổ khoá cạnh thanh địa chỉ "
    + "→ cho phép Microphone → tải lại trang.",
  PermissionDeniedError:
    "Trình duyệt đang chặn microphone. Bấm vào biểu tượng ổ khoá cạnh thanh địa chỉ "
    + "→ cho phép Microphone → tải lại trang.",

  // Không tìm thấy thiết bị nào — máy không có mic, hoặc mic đã bị rút.
  NotFoundError:
    "Không tìm thấy microphone nào. Kiểm tra mic đã cắm chưa, hoặc chọn thiết bị khác "
    + "trong danh sách.",
  DevicesNotFoundError:
    "Không tìm thấy microphone nào. Kiểm tra mic đã cắm chưa, hoặc chọn thiết bị khác "
    + "trong danh sách.",

  // Thiết bị có nhưng hệ điều hành/ứng dụng khác đang giữ.
  NotReadableError:
    "Microphone đang bị ứng dụng khác chiếm (Zoom, Teams, Meet…). Đóng ứng dụng đó rồi "
    + "thử lại.",
  TrackStartError:
    "Microphone đang bị ứng dụng khác chiếm (Zoom, Teams, Meet…). Đóng ứng dụng đó rồi "
    + "thử lại.",

  // Thiết bị đã chọn không còn khớp — thường do rút mic hoặc id đã đổi.
  OverconstrainedError:
    "Microphone đã chọn không dùng được nữa. Chọn lại thiết bị trong danh sách rồi thử lại.",
  ConstraintNotSatisfiedError:
    "Microphone đã chọn không dùng được nữa. Chọn lại thiết bị trong danh sách rồi thử lại.",

  // Trang không chạy trong ngữ cảnh bảo mật (HTTP thường, không phải localhost).
  SecurityError:
    "Trình duyệt chỉ cho dùng microphone trên HTTPS. Mở trang bằng địa chỉ https:// rồi "
    + "thử lại.",
};

/** Câu mô tả lỗi mic; `null`/lỗi lạ thì trả câu chung nhưng vẫn kèm chi tiết gốc. */
export function moTaLoiMic(loi: unknown): string {
  if (loi && typeof loi === "object" && "name" in loi) {
    const ten = String((loi as { name: unknown }).name);
    const cau = THEO_TEN[ten];
    if (cau) return cau;
  }
  // Lỗi không thuộc nhóm trên (kể cả lỗi API lúc tạo phiên họp): giữ nguyên thông điệp
  // gốc thay vì nuốt — người đọc log cần nó để lần ra nguyên nhân.
  if (loi instanceof Error && loi.message) return loi.message;
  return "Không thể bắt đầu họp offline.";
}
