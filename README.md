# Google Home Sync for Home Assistant

A Home Assistant OS app (add-on) that shares your entities with Google Home for free.
It sets up Home Assistant's built-in `google_assistant` integration for you and gives you
a simple page to pick which domains and entities Google sees.

## Install

1. In Home Assistant: **Settings → Apps → App store → ⋮ → Repositories**, add
   `https://github.com/msorenss/ha-google-home-sync`.
2. Install **Google Home Sync**, start it and open it from the sidebar.

See [DOCS.md](google_home_sync/DOCS.md) for the full setup (about 30 minutes the first time) and troubleshooting.

## Status

Shares Home Assistant entities with Google Home (see the [changelog](google_home_sync/CHANGELOG.md)).
For the other direction, Google Home to Home Assistant, the app guides you through Matter sharing,
the Nest integration and the Google Assistant SDK (Google has no API that hands out every device).

This is a Home Assistant OS app (add-on). HACS does not distribute apps, so you install it by adding
this repository in the app store as above.

## Development

```sh
pip install aiohttp pyyaml cryptography pytest pytest-aiohttp
python -m pytest
```

GitHub Actions runs the tests, the Home Assistant app linter and hadolint on every push and pull
request, and builds the image for amd64 and aarch64. Pushes to `main` publish it to
`ghcr.io/msorenss/google-home-sync`.
