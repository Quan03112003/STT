"use client";

/**
 * Render bản `.docx` THẬT ngay trong trình duyệt bằng `docx-preview` (đọc thẳng OOXML: style,
 * bảng, canh lề, ngắt trang).
 *
 * VÌ SAO KHÔNG DÙNG TRÌNH XEM CỦA MICROSOFT (`view.officeapps.live.com`): nó là dịch vụ của
 * bên thứ ba và phải TẢI FILE LÊN mới xem được — tức mỗi lần liếc bản nháp là gửi trọn biên
 * bản nội bộ ra ngoài. Với văn bản có hiệu lực pháp lý thì đó là cái giá không đáng, trong khi
 * `docx-preview` chạy hoàn toàn trong máy người dùng.
 *
 * KHÁC `MinutesPreview`: chỗ kia sửa được nhưng là bản dựng lại; chỗ này giống hệt file tải về
 * nhưng CHỈ ĐỌC. Hai cái bù nhau, nên để cạnh nhau dưới dạng tab chứ không thay thế nhau.
 *
 * === VÌ SAO PHẢI TỰ THU PHÓNG ===
 *
 * `docx-preview` dựng trang theo đúng khổ giấy trong file (A4 = 21cm ≈ 794px ở 96dpi) và ghi
 * chiều rộng CỨNG vào `section.docx`. Cột phải của màn duyệt hẹp hơn thế, nên để nguyên thì
 * trang bị cắt mất mép phải — đúng lỗi người dùng báo 2026-08-26 ("nó bị mất 1 nửa").
 *
 * Dùng `zoom` chứ không `transform: scale()`: `transform` chỉ vẽ lại chứ không tính lại luồng,
 * nên khung cuộn vẫn chừa đúng chiều cao của trang GỐC — thu nhỏ 70% thì thừa ra một mảng
 * trắng bằng 30% chiều cao tài liệu. `zoom` reflow thật nên khung ôm sát nội dung.
 *
 * === ĐO CHIỀU RỘNG TỪ STYLE, KHÔNG TỪ offsetWidth ===
 *
 * `offsetWidth` trả về kích thước ĐÃ BỊ ZOOM. Đo bằng nó thì sinh vòng lặp: thu còn 0,9 ->
 * đo lại thấy trang hẹp đi -> tưởng vừa khung -> trả về 1,0 -> lại tràn -> thu tiếp. Chiều
 * rộng THẬT nằm ở inline style `docx-preview` ghi ra (`width: 595.3pt`), tất định và không
 * phụ thuộc zoom hiện tại.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";

type Props = {
  filledDocumentId: string;
  /** Đổi số này để buộc render lại sau khi người dùng sửa trường. */
  khoaLamMoi: number;
  /** Tab đang được xem. Ẩn thì `clientWidth` bằng 0, đo lúc đó ra tỉ lệ vô nghĩa. */
  dangHien: boolean;
};

/** Chừa chỗ cho thanh cuộn dọc + padding hai bên của khung. */
const _DEM_LE = 34;

/** 1pt = 1/72 inch, màn hình quy ước 96px/inch. */
const _PT_SANG_PX = 96 / 72;
const _CM_SANG_PX = 96 / 2.54;
const _IN_SANG_PX = 96;

/** Đổi một trị CSS có đơn vị (`"595.3pt"`) sang px. `0` nếu không đọc được. */
function sangPx(khai: string): number {
  const so = Number.parseFloat(khai);
  if (!Number.isFinite(so) || so <= 0) return 0;
  if (khai.endsWith("pt")) return so * _PT_SANG_PX;
  if (khai.endsWith("cm")) return so * _CM_SANG_PX;
  if (khai.endsWith("in")) return so * _IN_SANG_PX;
  if (khai.endsWith("px")) return so;
  return so;
}

/**
 * Chiều rộng THẬT của cả tờ giấy, đọc từ inline style — không phụ thuộc zoom đang áp.
 *
 * `docx-preview` ghi `style.width` là bề rộng VÙNG CHỮ, còn lề trang nằm ở `padding`. Chỉ lấy
 * `width` là thiếu mất hai bên lề (A4 lề 2cm mỗi bên = 151px, tức ~19% khổ giấy) — đo được
 * 2026-08-26: thu về 96% mà trang vẫn tràn mép phải.
 */
function rongThatCuaTrang(trang: HTMLElement, zoomDangAp: number): number {
  const vungChu = sangPx(trang.style.width);
  if (vungChu > 0) {
    return (
      vungChu + sangPx(trang.style.paddingLeft) + sangPx(trang.style.paddingRight)
    );
  }
  // Mẫu không khai chiều rộng -> đành đo `offsetWidth` (đã gồm lề), nhưng phải chia lại cho
  // zoom đang áp, nếu không sẽ sinh vòng lặp thu-rồi-lại-nhả.
  const bu = zoomDangAp > 0 ? zoomDangAp : 1;
  return trang.offsetWidth / bu;
}

export function WordPreview({ filledDocumentId, khoaLamMoi, dangHien }: Props) {
  const khungCuon = useRef<HTMLDivElement>(null);
  const noiVe = useRef<HTMLDivElement>(null);
  const [dangTai, setDangTai] = useState(true);
  const [loi, setLoi] = useState<string | null>(null);
  const [vuaKhung, setVuaKhung] = useState(true);
  const [tyLe, setTyLe] = useState(1);
  /* Tỉ lệ đang thật sự áp trên DOM — đọc từ ref chứ không từ state để hàm đo không phải nằm
     trong deps của chính nó. */
  const tyLeDangAp = useRef(1);
  /* Số lần đã tự chỉnh cho LẦN RENDER hiện tại. Chặn ở 2 để không có khả năng lặp vô hạn nếu
     một mẫu nào đó đo mãi không hội tụ. */
  const soLanTuChinh = useRef(0);

  const tinhTyLe = useCallback(() => {
    const ngoai = khungCuon.current;
    const trang = noiVe.current?.querySelector<HTMLElement>("section.docx");
    if (!ngoai || !trang) return;

    if (!vuaKhung) {
      setTyLe(1);
      return;
    }
    const rongKhung = ngoai.clientWidth - _DEM_LE;
    const rongTrang = rongThatCuaTrang(trang, tyLeDangAp.current);
    // Khung đang ẩn (`clientWidth` = 0) hoặc chưa đo được trang -> giữ nguyên, đo lại sau.
    if (rongKhung <= 0 || rongTrang <= 0) return;
    // Chỉ THU, không phóng: cột rộng hơn khổ giấy mà phóng to lên trông rất giả, và cũng
    // không giống thứ người dùng sẽ thấy khi mở file bằng Word.
    setTyLe(Math.min(1, rongKhung / rongTrang));
  }, [vuaKhung]);

  /* Giữ hàm đo trong ref để effect TẢI FILE không phụ thuộc nó. Trước đây `tinhTyLe` nằm
     trong deps: bấm nút thu/phóng là kéo theo tải lại file và render lại cả tài liệu. */
  const doLai = useRef(tinhTyLe);
  useEffect(() => {
    doLai.current = tinhTyLe;
    tinhTyLe();
  }, [tinhTyLe]);

  useEffect(() => {
    let huy = false;

    async function ve() {
      setDangTai(true);
      setLoi(null);
      try {
        const blob = await api.getContractFillPreviewDocx(filledDocumentId);
        if (huy || !noiVe.current) return;

        /* Nạp động: `docx-preview` đụng tới `window`/`document` ngay khi import, nên bundle
           thẳng vào trang sẽ vỡ ở bước server-side render của Next. */
        const { renderAsync } = await import("docx-preview");
        if (huy || !noiVe.current) return;

        noiVe.current.innerHTML = "";
        soLanTuChinh.current = 0;
        await renderAsync(blob, noiVe.current, undefined, {
          className: "docx",
          inWrapper: true,
          ignoreWidth: false,
          ignoreHeight: true,
          breakPages: true,
          experimental: true,
        });
        if (!huy) doLai.current();
      } catch (err) {
        if (!huy) {
          setLoi(
            err instanceof Error ? err.message : "Không render được file Word",
          );
        }
      } finally {
        if (!huy) setDangTai(false);
      }
    }

    void ve();
    return function huyVe() {
      huy = true;
    };
  }, [filledDocumentId, khoaLamMoi]);

  /* Lượt TỰ CHỈNH: sau khi áp tỉ lệ, nếu khung vẫn cuộn ngang được nghĩa là phép đo hụt
     (mẫu khai đơn vị lạ, có bảng rộng hơn khổ giấy, viền/bóng cộng thêm...). Thu tiếp đúng
     theo tỉ lệ tràn thật thay vì tin vào con số đã tính. Đây là lưới an toàn cho MỌI cách
     `docx-preview` ghi style, không phải chỗ tính chính. */
  useEffect(() => {
    tyLeDangAp.current = tyLe;
    if (!dangHien || !vuaKhung || dangTai) return;
    const ngoai = khungCuon.current;
    if (!ngoai) return;

    // `scrollWidth` và `clientWidth` cùng gồm padding của khung, nên so THẲNG hai cái này
    // mới đúng chuẩn; trừ `_DEM_LE` chỉ dùng khi tính tỉ lệ mới (chừa lại chút thở).
    const noiDung = ngoai.scrollWidth;
    if (ngoai.clientWidth <= 0 || noiDung <= ngoai.clientWidth + 1) return;
    if (soLanTuChinh.current >= 2) return;

    soLanTuChinh.current += 1;
    const dich = ngoai.clientWidth - _DEM_LE;
    setTyLe((truoc) => Math.max(0.3, (truoc * dich) / noiDung));
  }, [tyLe, dangHien, vuaKhung, dangTai]);

  /* Cột co lại khi đổi kích thước cửa sổ / thu sidebar, và tab từ ẩn thành hiện (lúc ẩn
     `clientWidth` = 0 nên lần đo trước đã bỏ qua) -> đo lại. */
  useEffect(() => {
    if (!dangHien) return;
    doLai.current();
    const ngoai = khungCuon.current;
    if (!ngoai || typeof ResizeObserver === "undefined") return;
    const theoDoi = new ResizeObserver(function khiDoiKichThuoc() {
      // Khung đổi bề ngang -> phép đo cũ hết giá trị, cho phép tự chỉnh lại từ đầu.
      soLanTuChinh.current = 0;
      doLai.current();
    });
    theoDoi.observe(ngoai);
    return function thoiTheoDoi() {
      theoDoi.disconnect();
    };
  }, [dangHien]);

  return (
    <div className="word-preview">
      <div className="word-preview-bar">
        <span className="word-preview-status">
          {dangTai
            ? "Đang dựng bản Word..."
            : loi
              ? ""
              : `Giống hệt file tải về · chỉ đọc · ${Math.round(tyLe * 100)}%`}
        </span>
        <button
          type="button"
          className="word-preview-zoom-btn"
          onClick={() => setVuaKhung((truoc) => !truoc)}
          title={
            vuaKhung
              ? "Xem đúng khổ giấy thật (có thể phải cuộn ngang)"
              : "Thu cho vừa bề ngang khung"
          }
        >
          {vuaKhung ? "Khổ thật" : "Vừa khung"}
        </button>
      </div>

      {loi ? <p className="word-preview-status is-error">{loi}</p> : null}

      <div ref={khungCuon} className="word-preview-canvas">
        {/* `zoom` là thuộc tính không chuẩn nên React không có kiểu sẵn — ép qua CSSProperties. */}
        <div
          className="word-preview-zoom"
          style={{ zoom: tyLe } as React.CSSProperties}
        >
          <div ref={noiVe} className="word-preview-paper" />
        </div>
      </div>
    </div>
  );
}
