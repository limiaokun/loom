# GreenGate sandbox image: local coding CLIs + common test tooling.
# Build: docker build -f deploy/sandbox.Dockerfile -t greengate-sandbox:latest .
# Smoke: uv run python scripts/sandbox_smoke.py
FROM node:22-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git python3 python3-pip ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install the CLIs your team uses. Keep versions pinned and review upgrades.
RUN npm install -g @openai/codex@0.177.4

# Agents must never run as root inside the sandbox. The base image already ships
# an unprivileged `node` user at uid/gid 1000, which is also the default first
# user on most Linux hosts, so files the agent writes to the bind-mounted repo
# stay owned by whoever runs GreenGate.
WORKDIR /workspace
RUN chown node:node /workspace
USER node

ENTRYPOINT []
