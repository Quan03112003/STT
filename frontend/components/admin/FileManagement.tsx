"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { ManagedFile } from "@/types/admin";
import { Icon } from "@/components/ui/Icon";
import { Modal } from "@/components/ui/Modal";
import { StatusBadge } from "@/components/ui/StatusBadge";

const statusLabel = { success: "Hoàn thành", processing: "Đang xử lý", failed: "Thất bại", cancelled: "Đã hủy" };

export function FileManagement() {
  const [files, setFiles] = useState<ManagedFile[]>([]);
  const [query, setQuery] = useState("");
  const [type, setType] = useState("ALL");
  const [status, setStatus] = useState("ALL");
  const [selected, setSelected] = useState<ManagedFile | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => { api.getFiles().then(setFiles).finally(() => setLoading(false)); }, []);

  const filtered = useMemo(() => files.filter((file) => {
    const matches = `${file.name} ${file.owner} ${file.ownerEmail}`.toLowerCase().includes(query.toLowerCase());
    return matches && (type === "ALL" || file.type === type) && (status === "ALL" || file.status === status);
  }), [files, query, type, status]);

  async function remove(file: ManagedFile) {
    if (!window.confirm(`Xóa file ${file.name}?`)) return;
    await api.deleteFile(file.id);
    setFiles((current) => current.filter((item) => item.id !== file.id));
    if (selected?.id === file.id) setSelected(null);
  }

  return <div>
    <section className="page-heading"><div><span className="eyebrow">FILE LIBRARY</span><h1>Quản lý file</h1><p>Kiểm tra file đã upload, kết quả AI và xử lý sự cố khi cần.</p></div></section>
    <section className="panel table-panel">
      <div className="table-toolbar"><div className="search-box wide"><Icon name="search" size={17}/><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Tìm theo tên file hoặc người tải..."/></div><select value={type} onChange={(e) => setType(e.target.value)}><option value="ALL">Tất cả định dạng</option><option value="Audio">Audio</option><option value="Video">Video</option></select><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="ALL">Tất cả trạng thái</option><option value="success">Hoàn thành</option><option value="processing">Đang xử lý</option><option value="failed">Thất bại</option></select></div>
      <div className="table-scroll"><table><thead><tr><th>File</th><th>Chủ sở hữu</th><th>Kích thước</th><th>Thời lượng</th><th>Ngày tải lên</th><th>Trạng thái AI</th><th/></tr></thead><tbody>
        {loading && <tr><td colSpan={7} className="empty-cell">Đang tải danh sách file...</td></tr>}
        {!loading && filtered.length === 0 && <tr><td colSpan={7} className="empty-cell">Không có file phù hợp.</td></tr>}
        {filtered.map((file) => <tr key={file.id}><td><div className="file-cell"><span className="file-icon"><Icon name={file.type === "Video" ? "video" : "audio"}/></span><span><b>{file.name}</b><small>{file.type} · {file.id}</small></span></div></td><td><b>{file.owner}</b><br/><small>{file.ownerEmail}</small></td><td>{file.size}</td><td>{file.duration}</td><td>{file.uploadedAt}</td><td><StatusBadge status={file.status === "cancelled" ? "neutral" : file.status} label={statusLabel[file.status]}/></td><td><div className="row-actions"><button title="Nghe file" onClick={() => setSelected(file)}><Icon name="play" size={17}/></button><button title="Xem chi tiết" onClick={() => setSelected(file)}><Icon name="files" size={17}/></button><button title="Xóa" onClick={() => remove(file)}><Icon name="trash" size={17}/></button></div></td></tr>)}
      </tbody></table></div>
      <div className="pagination"><small>{filtered.length} file được hiển thị</small></div>
    </section>

    <Modal open={Boolean(selected)} title="Chi tiết file và kết quả AI" onClose={() => setSelected(null)}>
      {selected && <div className="detail-stack"><div className="detail-grid"><div><small>Tên file</small><b>{selected.name}</b></div><div><small>Chủ sở hữu</small><b>{selected.owner}</b></div><div><small>Kích thước</small><b>{selected.size}</b></div><div><small>Thời lượng</small><b>{selected.duration}</b></div></div><div className="fake-player"><button><Icon name="play"/></button><div><b>{selected.name}</b><div className="progress"><span style={{ width: "42%" }}/></div></div><time>00:00 / {selected.duration}</time></div>{selected.error && <div className="error-box"><b>Lỗi xử lý</b><p>{selected.error}</p></div>}<section><h4>Tóm tắt AI</h4><p>{selected.summary ?? "Kết quả tóm tắt chưa sẵn sàng."}</p></section><section><h4>Transcript</h4><div className="transcript-box">{selected.transcript ?? "Transcript chưa sẵn sàng."}</div></section></div>}
    </Modal>
  </div>;
}
