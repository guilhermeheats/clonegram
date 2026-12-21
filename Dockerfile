# syntax=docker/dockerfile:1
FROM python:3.13-slim AS tdl

ARG TDL_VERSION=0.20.4
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/tdl_Linux_64bit.tar.gz \
      "https://github.com/iyear/tdl/releases/download/v${TDL_VERSION}/tdl_Linux_64bit.tar.gz" \
    && curl -fsSL -o /tmp/tdl_checksums.txt \
      "https://github.com/iyear/tdl/releases/download/v${TDL_VERSION}/tdl_checksums.txt" \
    && cd /tmp \
    && sha256sum -c --ignore-missing tdl_checksums.txt \
    && tar -xzf tdl_Linux_64bit.tar.gz tdl

FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends jq curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=tdl /tmp/tdl /usr/local/bin/tdl
RUN useradd --create-home --uid 1000 --user-group clonegram

WORKDIR /app
COPY clonegram /app/clonegram

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    CLONEGRAM_DIR=/data \
    HOME=/home/clonegram

USER clonegram
ENTRYPOINT ["python", "-m", "clonegram"]
CMD ["worker"]
