# Default image solver scripts run in (ghcr.io/polycyber/challenge-ci-solver).
# See docs/solver-spec.md for what is available and how to customise it.
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      netcat-openbsd curl ca-certificates socat jq binutils file git \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

ENV PYTHONUNBUFFERED=1 PWNLIB_NOTERM=1 TERM=dumb
WORKDIR /challenge
