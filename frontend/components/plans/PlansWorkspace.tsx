"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Modal } from "@/components/ui/Modal";
import { Scene3D } from "@/components/visual/Scene3D";

type Task = { id: string; day: number; title: string; time: string; duration: string; done: boolean };
const days = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "CN"];
const seed: Task[] = [
  { id: "1", day: 0, title: "Hoàn thiện UI đăng nhập", time: "09:00", duration: "1 giờ", done: true },
  { id: "2", day: 1, title: "Review API auth", time: "10:00", duration: "45 phút", done: false },
  { id: "3", day: 2, title: "Test voice-to-text", time: "13:30", duration: "1 giờ", done: false },
  { id: "4", day: 3, title: "Họp nhóm P-034", time: "14:00", duration: "45 phút", done: false },
  { id: "5", day: 4, title: "Demo sprint 1", time: "16:00", duration: "1 giờ", done: false },
];

export function PlansWorkspace() {
  const [tasks, setTasks] = useState(seed);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ day: 0, title: "", time: "09:00", duration: "1 giờ" });
  const completed = tasks.filter((task) => task.done).length;
  const score = useMemo(() => tasks.length ? Math.round((completed / tasks.length) * 100) : 0, [completed, tasks.length]);

  function addTask(event: React.FormEvent) {
    event.preventDefault();
    setTasks((current) => [...current, { ...form, id: crypto.randomUUID(), done: false }]);
    setOpen(false); setForm({ day: 0, title: "", time: "09:00", duration: "1 giờ" });
  }
  function generatePlan() {
    setTasks((current) => [...current,
      { id: crypto.randomUUID(), day: 1, title: "Kiểm thử luồng upload", time: "15:00", duration: "45 phút", done: false },
      { id: crypto.randomUUID(), day: 5, title: "Tổng hợp báo cáo tuần", time: "09:30", duration: "1 giờ", done: false },
    ]);
  }

  return <div>
    <section className="page-heading"><div><span className="eyebrow">AI PLANNER</span><h1>Kế hoạch của tôi</h1><p>Lập kế hoạch tuần thông minh dựa trên mục tiêu và khối lượng công việc.</p></div><Button onClick={generatePlan}><Icon name="sparkles" size={17}/>Tạo kế hoạch bằng AI</Button></section>
    <section className="panel plan-hero"><Scene3D kind="plan"/><div><span className="hero-kicker"><Icon name="sparkles" size={15}/>AI RECOMMENDATION</span><h2>Tuần này, hãy ưu tiên<br/>3 mục tiêu quan trọng.</h2><p>AI đã phân tích các cuộc họp gần đây và đề xuất lịch làm việc cân bằng.</p></div><div className="plan-score"><strong>{score}</strong><span>Điểm hoàn thành</span><small>{completed}/{tasks.length} công việc</small></div></section>
    <section className="week-grid">{days.map((day, index) => <article className={`day-card ${index === 4 ? "today" : ""}`} key={day}><header><span>{day}</span><b>{28 + index}</b></header>{tasks.filter((task) => task.day === index).map((task) => <button key={task.id} className={`task-chip task-button ${task.done ? "muted-task completed-task" : ""}`} onClick={() => setTasks((current) => current.map((item) => item.id === task.id ? { ...item, done: !item.done } : item))}><span className={`task-dot dot-${index % 3}`}/><b>{task.title}</b><small>{task.time} · {task.duration}</small></button>)}<button className="add-task" onClick={() => { setForm((current) => ({ ...current, day: index })); setOpen(true); }}><Icon name="plus" size={15}/>Thêm công việc</button></article>)}</section>
    <Modal open={open} title="Thêm công việc" onClose={() => setOpen(false)}><form className="modal-form" onSubmit={addTask}><label>Ngày<select value={form.day} onChange={(e) => setForm({ ...form, day: Number(e.target.value) })}>{days.map((day, index) => <option value={index} key={day}>{day}</option>)}</select></label><label>Tên công việc<input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="Nhập công việc..."/></label><div className="form-row"><label>Giờ bắt đầu<input type="time" value={form.time} onChange={(e) => setForm({ ...form, time: e.target.value })}/></label><label>Thời lượng<select value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })}><option>30 phút</option><option>45 phút</option><option>1 giờ</option><option>2 giờ</option></select></label></div><div className="modal-actions"><Button type="button" variant="secondary" onClick={() => setOpen(false)}>Hủy</Button><Button>Thêm công việc</Button></div></form></Modal>
  </div>;
}
