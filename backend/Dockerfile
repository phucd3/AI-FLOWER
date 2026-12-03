FROM python:3.12-slim
ARG COMMERCIAL_RUNTIME_SECURITY=false
RUN if [ "$COMMERCIAL_RUNTIME_SECURITY" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends --only-upgrade libzstd1 \
      && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libzstd1)" ge '1.5.7+dfsg-1+deb13u1' \
      && rm -rf /var/lib/apt/lists/*; \
    fi
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir pip==26.2 \
    && python -m pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY migrations ./migrations
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
