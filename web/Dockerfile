FROM node:20-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
# 可选的 npm 镜像（例如 https://registry.npmmirror.com）；留空按 lockfile 走 registry.npmjs.org。
ARG NPM_REGISTRY=
RUN if [ -n "$NPM_REGISTRY" ]; then npm ci --registry="$NPM_REGISTRY"; else npm ci; fi
COPY . .
ARG VITE_API_BASE=/api
ENV VITE_API_BASE=$VITE_API_BASE
RUN npm run build

FROM caddy:2-alpine
COPY --from=build /src/dist /usr/share/caddy
COPY Caddyfile /etc/caddy/Caddyfile
EXPOSE 80
