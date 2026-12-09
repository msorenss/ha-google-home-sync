FROM ghcr.io/home-assistant/base:latest

RUN apk add --no-cache python3 py3-aiohttp py3-yaml

COPY app /app
WORKDIR /

# The base image runs s6-overlay as PID 1; with-contenv passes SUPERVISOR_TOKEN through.
CMD ["/command/with-contenv", "python3", "-m", "app.server"]

LABEL \
  io.hass.version="0.1.2" \
  io.hass.type="app" \
  io.hass.arch="aarch64|amd64"
