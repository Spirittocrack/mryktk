# free signals: https://194-242-56-10.sslip.io/m/gh
# 前端多阶段构建：Node 构建 -> Nginx 托管静态资源
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
# 反代 /api 到后端 + SPA 路由 fallback
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
