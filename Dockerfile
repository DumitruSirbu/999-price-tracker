FROM python:3.12-slim
WORKDIR /app
# supercronic: a cron made for containers (logs to stdout, no root/syslog needed)
ARG SUPERCRONIC_VERSION=v0.2.33
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates tzdata \
 && curl -fsSL -o /usr/local/bin/supercronic \
    "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH:-amd64}" \
 && chmod +x /usr/local/bin/supercronic \
 && apt-get purge -y curl && rm -rf /var/lib/apt/lists/*
# Dependencies first, from the lock file: exact versions, every download checked against its sha256.
COPY requirements/scraper.txt ./requirements/
RUN pip install --no-cache-dir --require-hashes -r requirements/scraper.txt
COPY pyproject.toml README.md ./
COPY tracker ./tracker
# pyproject packages the dashboard too; the scraper image carries its files but not its web extras
COPY dashboard ./dashboard
# The project itself: no new downloads (deps and setuptools come from the lock above).
RUN pip install --no-cache-dir --no-deps --no-build-isolation .
COPY scripts ./scripts
ENV TZ=Europe/Chisinau PYTHONUNBUFFERED=1 TRACKER_IN_DOCKER=1
CMD ["/bin/sh", "-c", "tracker init && exec /usr/local/bin/supercronic /app/scripts/crontab"]
