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
ARG VITE_COMMERCIAL_OPERATOR_NAME
ARG VITE_COMMERCIAL_OPERATOR_ADDRESS
ARG VITE_COMMERCIAL_SUPPORT_EMAIL
ARG VITE_COMMERCIAL_ORDERS_RETENTION_MONTHS
ARG VITE_COMMERCIAL_DELIVERY_EVIDENCE_RETENTION_MONTHS
ARG VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS
RUN VITE_API_BASE=/api/v1 VITE_ACADEMIC_DEMO=$VITE_ACADEMIC_DEMO VITE_COMMERCIAL_LIVE=$VITE_COMMERCIAL_LIVE npm run build \
    && if [ "$VITE_COMMERCIAL_LIVE" = "true" ]; then rm -rf /app/dist/academic /app/dist/mis-demo.html /app/dist/ecommerce-demo.html; fi

FROM caddy:2.11-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
