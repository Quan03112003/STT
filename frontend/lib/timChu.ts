/**
 * Tìm một chữ của STT bên trong câu hiển thị, bỏ qua khác biệt vô hại.
 *
 * VÌ SAO CẦN: `words` đến từ bản STT THÔ, còn câu hiển thị đã qua bước thêm dấu câu và viết
 * hoa đầu câu. Dùng `indexOf` thẳng thì chỉ cần MỘT chữ lệch là cả đoạn mất tô màu — đo thật
 * trên production (đoạn 0%, 70 chữ): đúng 1 chữ không khớp (`"chức."` vs `"chức"`) và toàn
 * bộ 5 chữ đáng cảnh báo biến mất khỏi giao diện.
 *
 * Bỏ qua đúng hai loại khác biệt, không hơn:
 * - hoa/thường (`"mai"` vs `"Mai"` sau khi viết hoa đầu câu)
 * - dấu câu dính ở hai đầu (`"chức."` vs `"chức"`)
 *
 * KHÔNG bỏ qua khác biệt trong ruột chữ: `"hop"` không được khớp `"họp"`. Tô nhầm chỗ còn
 * tệ hơn không tô, vì người soát sẽ tin vào dấu hiệu sai.
 */

/** Dấu câu thường dính vào hai đầu một chữ sau bước chuẩn hoá transcript. */
const DAU_CAU = /^[.,!?;:"'“”‘’()\[\]…]+|[.,!?;:"'“”‘’()\[\]…]+$/g;

function chuanHoa(chu: string): string {
  return chu.replace(DAU_CAU, "").toLocaleLowerCase("vi");
}

/**
 * Vị trí của `chu` trong `cau`, bắt đầu dò từ `tu`. Trả `-1` nếu không tìm thấy.
 *
 * Trả về vị trí trong chuỗi GỐC (không phải chuỗi đã chuẩn hoá) để nơi gọi cắt đúng đoạn.
 */
export function timChu(cau: string, chu: string, tu: number): number {
  // Đường nhanh: khớp nguyên văn thì khỏi làm gì thêm — phần lớn chữ rơi vào đây.
  const thang = cau.indexOf(chu, tu);
  if (thang >= tu) return thang;

  const can = chuanHoa(chu);
  if (!can) return -1;

  // Dò từng vị trí, so bản đã chuẩn hoá của cùng độ dài. Câu transcript dài vài trăm ký tự
  // nên vòng lặp này rẻ; đổi lại không cần dựng bảng ánh xạ chỉ số phức tạp.
  for (let i = tu; i <= cau.length - can.length; i += 1) {
    for (let dai = can.length; dai <= can.length + 2 && i + dai <= cau.length; dai += 1) {
      if (chuanHoa(cau.slice(i, i + dai)) === can) return i;
    }
  }
  return -1;
}

/** Độ dài thực tế của chữ tại `viTri` trong `cau` — nơi gọi cần nó để dời con trỏ. */
export function doDaiChuTaiViTri(cau: string, chu: string, viTri: number): number {
  if (cau.startsWith(chu, viTri)) return chu.length;
  const can = chuanHoa(chu);
  for (let dai = can.length; dai <= can.length + 2 && viTri + dai <= cau.length; dai += 1) {
    if (chuanHoa(cau.slice(viTri, viTri + dai)) === can) return dai;
  }
  return chu.length;
}
