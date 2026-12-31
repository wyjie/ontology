# Stage 1: 构建 React + TypeScript 静态产物
FROM node:22-alpine AS builder

WORKDIR /app

ARG VITE_DOCS_URL=http://localhost:5175
ARG VITE_ENABLE_DEMO_LOGIN=false
ENV VITE_DOCS_URL=$VITE_DOCS_URL
ENV VITE_ENABLE_DEMO_LOGIN=$VITE_ENABLE_DEMO_LOGIN

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
RUN npm run build

# Stage 2: Nginx 托管静态资源并反向代理双后端（含 SSE 零缓冲配置）
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
