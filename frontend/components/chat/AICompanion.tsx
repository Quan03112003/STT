"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";

export function AICompanion() {
  const [question, setQuestion] = useState("");

  return (
    <aside className="panel ai-side">

      {/* Header */}

      <div className="ai-header">

        <div className="ai-avatar">
          <Icon
            name="sparkles"
            size={28}
          />
        </div>

        <div>

          <h3>AI Companion</h3>

          <p>
            Hỗ trợ phân tích và xử lý cuộc trò chuyện.
          </p>

        </div>

      </div>

      {/* Quick Actions */}

      <div className="ai-section">

        <span className="ai-title">
          Gợi ý nhanh
        </span>

        <button className="ai-card">

          <Icon
            name="sparkles"
            size={16}
          />

          <div>

            <strong>
              Tóm tắt cuộc trò chuyện
            </strong>

            <small>
              Sinh bản tóm tắt nhanh.
            </small>

          </div>

        </button>

        <button className="ai-card">

          <Icon
            name="check"
            size={16}
          />

          <div>

            <strong>
              Tạo danh sách công việc
            </strong>

            <small>
              AI sẽ tách các task cần làm.
            </small>

          </div>

        </button>

        <button className="ai-card">

          <Icon
            name="calendar"
            size={16}
          />

          <div>

            <strong>
              Lập kế hoạch
            </strong>

            <small>
              Sinh kế hoạch theo ngày hoặc tuần.
            </small>

          </div>

        </button>

        <button className="ai-card">

          <Icon
            name="mail"
            size={16}
          />

          <div>

            <strong>
              Soạn Email
            </strong>

            <small>
              Viết email từ nội dung cuộc trò chuyện.
            </small>

          </div>

        </button>

        <button className="ai-card">

          <Icon
            name="globe"
            size={16}
          />

          <div>

            <strong>
              Dịch nội dung
            </strong>

            <small>
              Chuyển đổi sang ngôn ngữ khác.
            </small>

          </div>

        </button>

      </div>

      {/* AI Chat */}

      <div className="ai-section">

        <span className="ai-title">
          Hỏi AI
        </span>

        <textarea
          rows={4}
          value={question}
          onChange={(e) =>
            setQuestion(e.target.value)
          }
          placeholder="Đặt câu hỏi về cuộc trò chuyện..."
        />

        <Button
          className="w-full mt-3"
          disabled={!question.trim()}
        >

          <Icon
            name="send"
            size={16}
          />

          Gửi tới AI

        </Button>

      </div>

      {/* History */}

      <div className="ai-section">

        <span className="ai-title">
          Lịch sử AI
        </span>

        <div className="ai-history">

          <div className="history-item">

            <Icon
              name="sparkles"
              size={15}
            />

            <span>
              Tóm tắt cuộc họp
            </span>

          </div>

          <div className="history-item">

            <Icon
              name="calendar"
              size={15}
            />

            <span>
              Lập kế hoạch tuần
            </span>

          </div>

          <div className="history-item">

            <Icon
              name="mail"
              size={15}
            />

            <span>
              Soạn Email khách hàng
            </span>

          </div>

        </div>

      </div>

    </aside>
  );
}