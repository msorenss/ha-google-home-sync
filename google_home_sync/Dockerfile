# Pinned so every install gets the same base; Dependabot proposes updates.
FROM ghcr.io/home-assistant/base:3.24-2026.11.1

# hadolint ignore=DL3018
RUN apk add --no-cache python3 py3-aiohttp py3-yaml py3-cryptography

COPY app /app
WORKDIR /

# The base image runs s6-overlay as PID 1; with-contenv passes SUPERVISOR_TOKEN through.
CMD ["/command/with-contenv", "python3", "-m", "app.server"]

LABEL \
  io.hass.name="Google Home Sync" \
  io.hass.description="Free sync between Home Assistant and Google Home" \
  io.hass.url="https://github.com/msorenss/ha-google-home-sync" \
  io.hass.version="0.4.1" \
  io.hass.type="app" \
  io.hass.arch="aarch64|amd64" \
  org.opencontainers.image.title="Google Home Sync" \
  org.opencontainers.image.source="https://github.com/msorenss/ha-google-home-sync"
