FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html mis-demo.html ecommerce-demo.html vite.config.js ./
COPY public ./public
COPY src ./src
ARG VITE_ACADEMIC_DEMO=false
ARG VITE_COMMERCIAL_LIVE=false
ARG VITE_COMMERCIAL_TERMS_APPROVED=false
ARG VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS=false
ARG VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED=false
ARG VITE_COMMERCIAL_OPERATOR_NAME
ARG VITE_COMMERCIAL_OPERATOR_ADDRESS
ARG VITE_COMMERCIAL_SUPPORT_EMAIL
ARG VITE_COMMERCIAL_MAP_TILE_URL
ARG VITE_COMMERCIAL_MAP_ATTRIBUTION
ARG VITE_COMMERCIAL_ORDERS_RETENTION_MONTHS
ARG VITE_COMMERCIAL_DELIVERY_EVIDENCE_RETENTION_MONTHS
ARG VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS
RUN VITE_API_BASE=/api/v1 VITE_ACADEMIC_DEMO=$VITE_ACADEMIC_DEMO VITE_COMMERCIAL_LIVE=$VITE_COMMERCIAL_LIVE npm run build \
    && if [ "$VITE_COMMERCIAL_LIVE" = "true" ]; then rm -rf /app/dist/academic /app/dist/mis-demo.html /app/dist/ecommerce-demo.html; fi

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
ARG VITE_COMMERCIAL_LIVE=false
ENV COMMERCIAL_BUILD=$VITE_COMMERCIAL_LIVE
RUN if [ "$VITE_COMMERCIAL_LIVE" = "true" ]; then \
      apk add --no-cache 'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' \
        'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' 'zlib>=1.4-r0'; \
    fi
RUN addgroup -S -g 10001 aiflower \
    && adduser -S -D -H -u 10001 -G aiflower aiflower \
    && chown -R aiflower:aiflower /config /data
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
USER 10001:10001
