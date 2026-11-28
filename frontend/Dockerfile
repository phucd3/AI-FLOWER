FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html mis-demo.html ecommerce-demo.html vite.config.js ./
COPY public ./public
COPY src ./src
ARG VITE_ACADEMIC_DEMO=false
ARG VITE_COMMERCIAL_LIVE=false
RUN VITE_API_BASE=/api/v1 VITE_ACADEMIC_DEMO=$VITE_ACADEMIC_DEMO VITE_COMMERCIAL_LIVE=$VITE_COMMERCIAL_LIVE npm run build

FROM caddy:2.11-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
