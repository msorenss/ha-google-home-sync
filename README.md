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

Version 0.1.0 shares Home Assistant entities with Google Home.
Bringing Google Home devices into Home Assistant is planned for a later version.

## Development

```sh
pip install aiohttp pyyaml pytest pytest-aiohttp
python -m pytest
```
