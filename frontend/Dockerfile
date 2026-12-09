FROM node:22-bookworm-slim@sha256:e9f565d32859f0cbfb52125eafe8be39390f24dac302dc3cdf566e8ba3ab21ee AS build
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

FROM golang:1.27.5-alpine3.24@sha256:b06f2e2c1335c73a9a528db388690cf5190e2d93d1352bfe962ddd2cfc21b968 AS caddy-build
WORKDIR /caddy
ENV GOTOOLCHAIN=local CGO_ENABLED=0 GOAMD64=v1 GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org
ADD --checksum=sha256:49de1f8c7648455636cae3c02830307ff49a37cf5526a10ef7d4ce0f440601fa https://codeload.github.com/caddyserver/caddy/tar.gz/23ef0d17ecbf79da414e48e2918886d4d1356d34 /tmp/caddy.tar.gz
RUN tar -xzf /tmp/caddy.tar.gz --strip-components=1
COPY caddy/go.mod caddy/go.sum ./
RUN go mod download && go mod verify
RUN --network=none set -eu; \
    mkdir /release; \
    go build -buildvcs=false -mod=readonly -trimpath -o /release/caddy ./cmd/caddy; \
    printf '%s\n' '015642816cacc8e0494941d9174a2538c1952f2eba1b7a934231df0432c45747  /release/caddy' | sha256sum -c -; \
    go version -m /release/caddy > /release/build-info.txt; \
    cp LICENSE /release/LICENSE; \
    mkdir -p /release/licenses/golang.org/go; \
    cp /usr/local/go/LICENSE /release/licenses/golang.org/go/; \
    go list -deps -mod=readonly -f '{{with .Module}}{{.Path}} {{.Dir}}{{end}}' ./cmd/caddy | sort -u > /tmp/module-dirs; \
    awk '$1 == "dep" {print $2}' /release/build-info.txt | while read -r module; do \
      dir="$(awk -v module="$module" '$1 == module {print $2}' /tmp/module-dirs)"; \
      test -n "$dir"; \
      target="/release/licenses/$module"; \
      mkdir -p "$target"; \
      find "$dir" -maxdepth 1 -type f \( -iname 'license*' -o -iname 'licence*' -o -iname 'copying*' -o -iname 'notice*' \) -exec cp {} "$target/" \;; \
      test -n "$(ls -A "$target")" || echo "$module" >> /release/modules-without-root-license.txt; \
    done; \
    touch /release/modules-without-root-license.txt

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
LABEL org.aiflower.caddy.source="https://github.com/caddyserver/caddy/commit/23ef0d17ecbf79da414e48e2918886d4d1356d34"
ENV XDG_CONFIG_HOME=/config XDG_DATA_HOME=/data XDG_CACHE_HOME=/cache
ARG VITE_COMMERCIAL_LIVE=false
ENV COMMERCIAL_BUILD=$VITE_COMMERCIAL_LIVE
RUN apk add --no-cache ca-certificates mailcap \
      'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' \
      'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' 'zlib>=1.4-r0' \
    && addgroup -S -g 10001 aiflower \
    && adduser -S -D -H -u 10001 -G aiflower aiflower \
    && mkdir -p /config/caddy /data/caddy /cache/caddy /etc/caddy \
    && chown -R 10001:10001 /config /data /cache \
    && chmod 0700 /config/caddy /data/caddy /cache/caddy
COPY --from=caddy-build --chmod=0555 /release/caddy /usr/bin/caddy
COPY --from=caddy-build /release/LICENSE /release/build-info.txt /release/modules-without-root-license.txt /usr/share/doc/caddy/
COPY --from=caddy-build /release/licenses/ /usr/share/doc/caddy/licenses/
COPY Caddyfile /etc/caddy/Caddyfile
COPY --chmod=0555 healthcheck.sh /usr/local/bin/aiflower-frontend-healthcheck
COPY --from=build /app/dist /srv
EXPOSE 8080 8081
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD ["/usr/local/bin/aiflower-frontend-healthcheck"]
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
