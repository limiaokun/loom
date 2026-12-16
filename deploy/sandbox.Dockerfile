# GreenGate sandbox image: local coding CLIs + common test tooling.
# Build: docker build -f deploy/sandbox.Dockerfile -t greengate-sandbox:latest .
FROM node:22-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git python3 python3-pip ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install the CLIs your team uses. Keep versions pinned and review upgrades.
RUN npm install -g @openai/codex@0.177.4

WORKDIR /workspace
ENTRYPOINT []
