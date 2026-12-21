ARG FLOWER_TEST_API_BASE
FROM ${FLOWER_TEST_API_BASE}
ARG FLOWER_TEST_REVISION
LABEL org.opencontainers.image.revision=${FLOWER_TEST_REVISION} org.aiflower.scope=self-hosted-test
COPY --chmod=0444 ws_guard.py /app/ws_guard.py
ENTRYPOINT ["python", "-B", "-m", "uvicorn"]
