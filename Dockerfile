# ---- Stage 1: Build ----
FROM python:3.11-slim AS builder

WORKDIR /app

COPY requirements.txt .
# torch: cai ban CPU-only truoc (khong co GPU tren Render/GitHub Actions runner).
# requirements.txt van ghi "torch>=2.2.0" nhung pip thay ban CPU da thoa dieu kien
# nen se khong cai de len ban CUDA (nang hon vai GB, khong dung duoc o day).
RUN pip install --no-cache-dir --user torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir --user -r requirements.txt

# ---- Stage 2: Production ----
FROM python:3.11-slim

WORKDIR /app

# Security: run as non-root user. Tao truoc buoc COPY ben duoi vi --chown can
# user da ton tai.
RUN useradd -m appuser

# Copy installed packages from builder vao thu muc nha cua appuser (KHONG phai
# /root/.local): /root mac dinh permission 700, appuser khong doc noi nen
# uvicorn se bao "Permission denied" du file van ton tai (da gap that khi deploy).
COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local
ENV PATH=/home/appuser/.local/bin:$PATH

# stdout Python bi buffer khi khong gan terminal that (luon dung trong container) -
# scripts/rq_worker.py in bang print() thuong, khong phai logger; neu khong ep
# unbuffered thi "Worker san sang" co the nam ket trong buffer, khong bao gio len
# Render Logs, khien worker trong tuong chay tot nhung nhin tu ngoai giong nhu chet.
ENV PYTHONUNBUFFERED=1

# Copy application code
COPY --chown=appuser:appuser . .

# Create data directory with correct ownership
RUN mkdir -p /app/data && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
