# ---- Stage 1: Build ----
FROM node:20-slim AS builder

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# NEXT_PUBLIC_* duoc Next.js inline vao JS bundle NGAY LUC BUILD, khong doc duoc
# luc chay container - phai truyen qua --build-arg khi `docker build`, khong
# phai qua Render Environment Variables (khong co tac dung voi bien NEXT_PUBLIC_*).
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

# ---- Stage 2: Production ----
FROM node:20-slim

WORKDIR /app

# Tao user khong phai root TRUOC, roi COPY thang voi --chown: rut kinh nghiem
# tu bug o backend Dockerfile (COPY vao /root/... roi doi user se bi Permission
# denied vi /root permission 700, non-root user khong vao noi).
RUN useradd -m appuser

# output: "standalone" (next.config.ts) gom san server.js + node_modules can
# thiet - khong can COPY node_modules/package.json rieng.
COPY --from=builder --chown=appuser:appuser /app/.next/standalone ./
COPY --from=builder --chown=appuser:appuser /app/.next/static ./.next/static
# `output: standalone` KHONG tu gom thu muc `public/` — Next.js yeu cau chep tay, va thieu
# buoc nay thi moi file tinh deu 404 trong am tham. Da dinh: `/worklets/pcm-processor.js`
# tra 404 tren production nen `audioWorklet.addModule()` nem loi, khong manh audio nao duoc
# gui len, va phu de truc tiep khong bao gio hien du worker hoan toan khoe.
COPY --from=builder --chown=appuser:appuser /app/public ./public

USER appuser

EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME=0.0.0.0

HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD node -e "require('http').get('http://localhost:3000', r => process.exit(r.statusCode < 500 ? 0 : 1)).on('error', () => process.exit(1))"

CMD ["node", "server.js"]
