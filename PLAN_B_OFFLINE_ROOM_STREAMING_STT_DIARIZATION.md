# PLAN B — Offline Physical Meeting Streaming STT + Diarization

## 0. Mục tiêu

Thêm chế độ **họp offline ngoài đời nhưng xử lý streaming bằng P-034**.

Một laptop trong phòng dùng **một microphone chung** để thu nhiều người.

```text
Người A
Người B
Người C
   │
   └──── cùng một microphone
                     │
                     ↓
                  P-034
                     │
          ┌──────────┴──────────┐
          │                     │
          ↓                     ↓
   Durable Recording       Live AI Stream
          │                     │
          │              PhoWhisper + Dia
          │                     │
          │              speaker-separated
          │                live transcript
          │                     │
          └──────────┬──────────┘
                     ↓
                  END
                     ↓
             flush final tail
                     ↓
             TRANSCRIPT_READY
                     ↓
            Người dùng bấm Tóm tắt
                     ↓
             Multi-Agent hiện có
                     ↓
            Summary + Facts
                     ↓
              Xuất biên bản
```

### Yêu cầu cốt lõi

Trong lúc họp:

```text
STT chạy
+
diarization chạy
+
recording chạy
```

Khi bấm `End Meeting`:

```text
không được bắt đầu xử lý lại toàn bộ cuộc họp từ đầu
```

Phần lớn computation phải được dàn vào thời gian cuộc họp.

---

# 1. Scope thành viên B

Chỉ làm:

```text
Offline physical room
→ one mixed microphone
→ streaming audio
→ PhoWhisper
→ diarization
→ stable anonymous speaker labels
→ durable recording
→ End barrier
→ final transcript
→ reuse summary/minutes
```

Không làm:

- LiveKit participant-track attribution.
- Online Meeting streaming.
- QueryRewriter.
- Fact Extractor.
- Viết lại Multi-Agent.
- Viết lại Minutes Export.

---

# 2. Thành phần hiện có cần REUSE

## [REUSE] Meeting lifecycle

Dùng `Meeting` làm offline streaming session.

Không cần tạo `AudioJob`.

Reuse:

```text
Meeting.status
Meeting.progress_stage
Meeting.progress_pct
Meeting.rq_job_id
Meeting.recording_object_key
```

## [REUSE] Browser audio

Đã có:

```text
getUserMedia()
AudioContext
MediaRecorder
```

Current `MediaRecorder` đã gọi:

```javascript
recorder.start(1000)
```

nhưng vẫn giữ Blob trong RAM tới khi stop.

## [REUSE] PhoWhisper

Core:

```python
transcribe_array(audio, time_offset)
```

Input:

```text
float32
mono
16 kHz
word timestamps
VAD
```

## [REUSE] Diarization + alignment

Current sherpa diarization là batch-only:

```text
OfflineSpeakerDiarization
engine.process(pcm)
```

Reuse:

```text
diarize_audio()
SpeakerEmbeddingExtractor
_assign_words_to_turns()
```

## [REUSE] TranscriptSegment

```text
TranscriptSegment(meeting_id=...)
```

V1:

```text
partial/live → Redis/runtime/frontend
final        → DB
```

## [REUSE] Redis + RQ

Redis hiện tại hỗ trợ Redis Streams:

```text
XADD
XREADGROUP
XACK
consumer groups
pending replay
```

RQ chỉ giữ cho:

```text
final conversion
batch fallback
summary
durable batch jobs
```

Không dùng RQ cho từng audio chunk.

## [REUSE] Multi-Agent + Minutes

Sau `TRANSCRIPT_READY`:

```text
TranscriptSegment(meeting_id)
→ existing summary pipeline
→ Curator
→ Analyst
→ Fact Extractor
→ Critic
→ Highlighter
```

Minutes:

```text
meeting
→ ContractFillService
→ MinutesFieldResolver
→ DocumentExporter
```

---

# 3. Vấn đề khó nhất: Speaker consistency

Current diarization không stateful.

Nếu chạy từng chunk độc lập:

```text
Chunk 1:
SPEAKER_00 = người A
SPEAKER_01 = người B

Chunk 2:
SPEAKER_00 = người B
SPEAKER_01 = người A
```

có thể xảy ra.

Vì vậy cần:

```text
within-meeting Speaker Registry
```

Ví dụ:

```text
Meeting M001

SPK_00 → centroid embedding A
SPK_01 → centroid embedding B
SPK_02 → centroid embedding C
```

Chunk mới:

```text
local diarization cluster
        ↓
speaker embedding
        ↓
compare meeting centroids
        ↓
reuse stable SPK_xx
hoặc tạo speaker mới
```

Không cần nhận diện danh tính thật.

Chỉ cần:

```text
Người nói 1
Người nói 2
Người nói 3
```

ổn định trong cùng meeting.

---

# 4. Kiến trúc đích

```text
                       ROOM MICROPHONE
                              │
                 ┌────────────┴────────────┐
                 │                         │
                 ↓                         ↓
          RECORDING BRANCH            AI BRANCH
                 │                         │
          MediaRecorder                AudioWorklet
          WebM / Opus                    PCM mono
                 │                        16 kHz
                 ↓                         │
       incremental durable persist         ↓
                 │                    ingestion API
                 │                         │
                 │                         ↓
                 │                    Redis Stream
                 │                         │
                 │           ┌─────────────┴────────────┐
                 │           ↓                          ↓
                 │      STT Worker                 Dia Worker
                 │     PhoWhisper GPU           Sherpa/Embedding
                 │           │                          │
                 │        TimedWord[]              local clusters
                 │           │                          │
                 │           └─────────────┬────────────┘
                 │                         ↓
                 │                  Speaker Registry
                 │                         ↓
                 │                 timestamp alignment
                 │                         ↓
                 │                  Live Transcript
                 │
                 └───────────────┐
                                 │
                                END
                                 ↓
                           final sequence N
                                 ↓
                          flush pending tail
                                 ↓
                     final small reconciliation
                                 ↓
                       TranscriptSegment[]
                                 ↓
                         TRANSCRIPT_READY
                                 ↓
                       Existing Multi-Agent
                                 ↓
                        Summary + Facts
                                 ↓
                        Existing Minutes
```

---

# 5. Stage 0 — Baseline

Trước khi code, đo current batch pipeline.

Test:

```text
5 phút mixed audio
15 phút
30 phút
```

Đo:

```text
STT RTF
diarization RTF
combined RTF
End → transcript ready
speaker consistency
```

Output:

```text
docs/OFFLINE_STREAMING_BASELINE.md
```

Chunk latency thực tế phải benchmark lại, không suy từ full-file benchmark.

---

# 6. Stage 1 — Offline Meeting mode

## [EXTEND]

Reuse `Meeting`.

UI có mode:

```text
Offline Room Meeting
```

Flow:

```text
Create
→ chọn microphone
→ Start
→ recording + AI streaming
→ End
```

Không cần LiveKit room cho mode này.

**Acceptance:** tạo/start/end được offline session độc lập.

---

# 7. Stage 2 — Tách recording và AI stream

Cùng microphone:

```text
microphone
      │
      ├── MediaRecorder → archive
      │
      └── AudioWorklet  → PCM AI
```

## [NEW] AudioWorklet / PCM extraction

Mục tiêu:

```text
mono PCM
16 kHz
```

Nếu browser sample rate khác thì resample.

Không spawn FFmpeg cho mỗi WebM timeslice.

**Acceptance:** Recording và PCM AI chạy độc lập.

---

# 8. Stage 3 — Durable incremental recording

Current recording giữ full Blob trong RAM tới End.

## [NEW/EXTEND]

Làm:

```text
MediaRecorder dataavailable
→ upload chunk
→ backend persist
→ ACK
→ browser release chunk đã lưu an toàn
```

Invariant:

```text
AI branch failure ≠ recording loss
```

Có thể dùng staging chunks trước khi làm multipart R2 hoàn chỉnh.

**Acceptance:** Meeting dài không chỉ tồn tại trong browser RAM.

---

# 9. Stage 4 — Streaming ingestion

V1 ưu tiên authenticated HTTP chunk upload:

```text
browser
→ backend
→ ACK
```

Lý do:

```text
retry
sequence
idempotency
multi-instance
```

Metadata:

```text
meeting_id
stream_session_id
sequence
start_ms
end_ms
audio_format
sample_rate
```

Sau benchmark mới cân nhắc dedicated binary WebSocket.

**Acceptance:** reconnect resume từ ACK cuối.

---

# 10. Stage 5 — Redis Streams

## [REUSE]

Redis 7 + redis-py hiện có.

## [NEW]

Implement:

```text
XADD
XREADGROUP
XACK
consumer group
pending recovery
stream trim
backpressure
END marker
```

Runtime state:

```text
stream_session_id
last_received_sequence
last_processed_sequence
last_stt_sequence
last_dia_sequence
```

Không:

```text
1 chunk = 1 RQ job
```

### Payload

Có thể dùng PCM trong Redis Stream cho V1 nếu:

- retention ngắn;
- ACK xong trim;
- concurrency thấp;
- benchmark memory.

Nếu tải tăng mới chuyển sang metadata + chunk reference.

Không over-engineer object-storage tiny chunks trước benchmark.

---

# 11. Stage 6 — PhoWhisper streaming

## [REUSE]

```python
transcribe_array(audio, time_offset)
```

## [EXTEND]

Phân biệt:

```text
transport chunk ≠ inference window
```

Ví dụ:

```text
browser gửi PCM ~1s
worker buffer
→ STT window 5/10/15s
```

Benchmark:

```text
5s
10s
15s
```

Đo:

```text
latency
RTF
boundary error
ASR quality
GPU utilization
```

Nếu cần:

```text
overlap
→ timestamp/text dedup
```

### TimedWord

Giữ `TimedWord[]` tới finalization để có thể reconcile speaker mà không rerun PhoWhisper.

---

# 12. Stage 7 — Incremental diarization

Đây là phần NEW lớn nhất.

Flow:

```text
audio window
    ↓
Sherpa diarization trên window
    ↓
local speaker clusters
    ↓
SpeakerEmbeddingExtractor
    ↓
Meeting Speaker Registry
    ↓
stable SPK_00 / SPK_01 / ...
```

Runtime registry tối thiểu:

```text
speaker_id
centroid_embedding
sample_count
last_seen_ms
```

Không cần DB table V1 nếu Redis/runtime đủ.

Matching threshold phải benchmark, không tự hardcode rồi coi là đúng.

Nếu confidence thấp:

```text
new candidate speaker
hoặc needs_review
```

không ép map sai.

**Acceptance:** một người nói ở phút 2 và phút 25 vẫn được map ổn định tương đối.

---

# 13. Stage 8 — STT ↔ Diarization alignment

Reuse architecture hiện tại:

```text
Audio
├── PhoWhisper → TimedWord[]
└── Diarization → DiarizationSegment[]
                     ↓
             _assign_words_to_turns()
```

Không đổi sang:

```text
diarize first
→ transcribe từng speaker turn
```

nếu chưa có benchmark chứng minh tốt hơn.

Output:

```text
00:02 Người nói 1: ...
00:08 Người nói 2: ...
```

---

# 14. Stage 9 — Periodic reconciliation

Không chờ tới End mới diarize cả 60 phút.

Mục tiêu:

```text
phần lớn speaker computation
được xử lý ngay trong meeting
```

Benchmark reconciliation window:

```text
5 phút
10 phút
15 phút
```

Concept:

```text
0–10 phút
→ process live
→ reconcile speaker state

10–20 phút
→ process live
→ reconcile

...
```

STT vẫn chạy theo window nhỏ.

Periodic reconciliation dùng để:

- ổn định speaker registry;
- merge duplicate centroids;
- giảm label drift;
- checkpoint state.

**Acceptance:** End không cần full 1-hour diarization trong normal path.

---

# 15. Stage 10 — Live Transcript UI

Partial/current transcript:

```text
Redis/runtime
→ frontend
```

UI:

```text
Người nói 1
...

Người nói 2
...
```

Có thể gắn trạng thái:

```text
live / approximate
```

vì speaker label có thể được chỉnh nhẹ ở finalization.

---

# 16. Stage 11 — End Meeting barrier

Flow:

```text
User bấm END
      ↓
stop capture
      ↓
flush chunk cuối
      ↓
END(final_sequence=N)
      ↓
recording flush
      ↓
wait last_received_sequence == N
      ↓
wait STT processed == N
      ↓
wait DIA processed == N
      ↓
reconcile tail / recent window
      ↓
stable final speaker mapping
      ↓
transactionally write TranscriptSegments
      ↓
finalize MP3/archive
      ↓
progress_stage = transcript_ready
      ↓
TRANSCRIPT_READY
```

Không chuyển thẳng `ENDED` rồi hy vọng transcript hoàn chỉnh.

---

# 17. Stage 12 — Final reconciliation

Normal path:

```text
KHÔNG rerun full PhoWhisper
```

Ưu tiên xử lý:

```text
unprocessed tail
uncertain boundaries
recent speaker window
speaker registry merge
```

Không mặc định:

```text
END
→ full 60-minute diarization
```

### Fallback

Nếu streaming speaker state hỏng:

```text
durable recording
→ full-file diarization
→ align existing TimedWord[]
```

Vẫn không rerun STT nếu word-level state còn.

Chỉ khi cả STT state hỏng:

```text
full recording
→ batch PhoWhisper + diarization
```

Đây là recovery, không phải normal path.

---

# 18. Stage 13 — Persist final transcript

Finalization:

```text
sort TimedWord
apply final speaker mapping
build TranscriptSegments
transaction
write/replace meeting transcript
```

Reuse:

```text
meeting_id
start_ms
end_ms
speaker_label
text_raw
confidence
needs_review
```

V1 có thể tránh migration idempotency mới nếu chỉ persist final transcript một lần.

---

# 19. Stage 14 — Multi-Agent

Sau:

```text
TRANSCRIPT_READY
```

enable:

```text
[Tóm tắt cuộc họp]
```

Click:

```text
existing POST /meetings/{id}/summary
→ meeting_summary_service
→ existing LangGraph
```

Không thay graph.

---

# 20. Stage 15 — Minutes

Reuse:

```text
meeting
→ ContractFillService
→ MinutesFieldResolver
→ DocumentExporter
```

Không tạo offline-minutes pipeline riêng.

---

# 21. CPU/GPU

## V1/prototype

```text
PhoWhisper         → Modal T4 GPU
Sherpa diarization → CPU
Speaker embedding  → CPU
clustering          → CPU
resample/VAD        → CPU
alignment           → CPU
```

Có thể cùng warm Modal container ở prototype nếu muốn giảm số service.

## Production

Nếu concurrency tăng:

```text
STT worker → GPU container
Dia/Speaker worker → CPU process/container
```

để tránh GIL contention và không trả tiền GPU cho CPU diarization.

---

# 22. Stage 16 — Failure recovery

Bắt buộc test:

```text
network disconnect → resume last ACK
duplicate chunk → sequence dedup
lost chunk → detect gap + retry/recover
Redis worker restart → pending replay
Modal cold start → buffer/backpressure
STT timeout → retry window
Diarization fail → text vẫn có, speaker unknown/review rồi retry
browser crash → giữ phần recording đã ACK
total AI fail → durable recording + full-file fallback
```

---

# 23. Stage 17 — Benchmark

Không khóa tham số trước khi đo.

### STT window

```text
5s
10s
15s
```

### Reconciliation window

```text
5 phút
10 phút
15 phút
```

### Metrics

```text
ASR latency
STT RTF
diarization RTF
combined RTF
speaker consistency
speaker error rate nếu có labeled audio
boundary errors
End → transcript ready
Redis memory
GPU utilization
CPU utilization
```

Sau benchmark mới freeze config.

---

# 24. Stage 18 — Load test

Test:

```text
1 offline meeting 30 phút
1 offline meeting 1 giờ
2 offline meetings đồng thời
5 offline meetings đồng thời
```

Theo dõi:

```text
Redis depth
PCM throughput
GPU backlog
CPU dia backlog
speaker registry size
recording upload lag
End latency
data loss
```

---

# 25. Definition of Done

Plan B hoàn thành khi:

```text
1. Một laptop mở được Offline Meeting mode.
2. Một mic chung thu nhiều người.
3. Recording chạy liên tục.
4. STT chạy trong lúc họp.
5. Diarization chạy trong lúc họp.
6. Speaker labels ổn định tương đối xuyên meeting.
7. UI có live transcript theo speaker.
8. End chỉ flush/reconcile phần còn lại.
9. Normal path không rerun full PhoWhisper.
10. Normal path không bắt buộc full 1-hour diarization sau End.
11. Final TranscriptSegments có timestamp + speaker.
12. Tóm tắt dùng Multi-Agent hiện có.
13. Biên bản dùng Minutes flow hiện có.
14. AI streaming fail vẫn có durable recording fallback.
```

---

# 26. Thứ tự commit

```text
Commit 1: offline meeting mode
Commit 2: AudioWorklet PCM capture
Commit 3: durable incremental recording
Commit 4: ingestion + sequencing
Commit 5: Redis Streams
Commit 6: PhoWhisper streaming worker
Commit 7: incremental diarization prototype
Commit 8: speaker registry
Commit 9: STT-dia alignment + live transcript
Commit 10: periodic reconciliation
Commit 11: End barrier
Commit 12: final transcript persistence
Commit 13: fallback/recovery
Commit 14: benchmark + load tests
```

---

# 27. File dự kiến thay đổi

Codex phải inspect lại code thật trước khi sửa.

Dự kiến:

```text
frontend/components/meetings/MeetingWorkspace.tsx
src/api/endpoints/meeting.py
src/services/meeting_service.py
src/services/transcription.py
src/services/diarization.py
src/services/diarize_stt.py
src/services/speaker_embedding.py
src/services/stt_modal.py
src/modal/modal_app.py
src/queue.py
src/services/job_progress.py
TranscriptSegment model
Meeting model
recording_store.py
```

Có thể thêm:

```text
offline_meeting_stream_service.py
streaming_audio_ingest.py
streaming_stt_worker.py
streaming_diarization_worker.py
meeting_speaker_registry.py
meeting_stream_finalizer.py
```

Tên cuối theo convention repo.

---

# 28. Không được làm

```text
❌ Không dùng RQ cho từng PCM chunk.
❌ Không transcribe lại toàn bộ meeting sau END trong normal path.
❌ Không coi SPEAKER_00 của mọi chunk là cùng một người.
❌ Không diarize từng chunk độc lập mà không speaker registry.
❌ Không spawn FFmpeg cho từng WebM timeslice.
❌ Không giữ toàn bộ recording 1–2 giờ chỉ trong browser RAM.
❌ Không để AI failure làm mất recording.
❌ Không ghi partial transcript thành final DB rows.
❌ Không tạo AudioJob duplicate khi Meeting đã là source.
❌ Không viết lại Multi-Agent.
❌ Không viết lại Minutes Export.
```

---

# 29. Báo cáo bắt buộc trước khi merge production

Member B phải báo:

```text
1. STT window đã chọn + benchmark.
2. Diarization/reconciliation strategy.
3. Speaker matching threshold + cách benchmark.
4. End → transcript ready latency.
5. Redis memory/retention.
6. GPU/CPU RTF.
7. Recovery khi network/browser/worker lỗi.
8. Recording 1 giờ có an toàn không.
9. Bao nhiêu meeting phải dùng full-file fallback.
```

Chỉ tối ưu sâu hơn sau khi có số đo.
