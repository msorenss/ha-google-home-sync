# Google Home Sync

Shares your Home Assistant entities with Google Home and "Hey Google", without Nabu Casa.
It uses Home Assistant's built-in `google_assistant` integration and takes care of its setup:
Google sign-in, the Google Cloud key, the YAML, and an entity picker instead of hand-written config.

## Before you start

- Home Assistant must be reachable from the internet over HTTPS, for example with the DuckDNS app
  and Let's Encrypt. Set the address under **Settings → System → Network → Internet**.
- You need a Google account with a Google Cloud project (a free one is enough).

## One-time: an OAuth client for the sign-in button

The **Sign in with Google** button needs an OAuth client. You create it once, in any Google Cloud project you own:

1. In [Google Cloud Console](https://console.cloud.google.com/), open **Google Auth Platform**.
2. **Branding**: enter an app name and your email as support email, and save.
3. **Audience**: choose **External**, leave it in **Testing**, and add your own Gmail address under **Test users**.
4. **Clients → Create client**: choose **Desktop app** as application type and select **Create**.
5. Copy the client ID and client secret into this app's **Configuration** tab and restart the app.

Google shows an "unverified app" warning on sign-in, because the client is yours and in testing. That is expected.

Without an OAuth client you can still use the app: upload a service account key that you create yourself.

## Setup in the app

1. **External address**: the app shows the address Google will use.
2. **Sign in with Google**: after sign-in your browser lands on a page at `http://127.0.0.1` that does not load.
   Copy that whole address into the app. Pick your project and the app enables HomeGraph API,
   creates a service account and saves its key.
3. **Google Home Developer Console**: this is the one step Google does not offer an API for.
   The app shows every value to paste, with your address and project ID filled in.
4. **Save and sync**, restart Home Assistant the first time, then in the Google Home app choose
   **Devices → Add → Works with Google Home → [test] your project**.

## What the app changes

- `google_home_sync/google_assistant.yaml` and `google_home_sync/service_account.json` in your config folder.
- One line at the end of `configuration.yaml`:
  `google_assistant: !include google_home_sync/google_assistant.yaml`.
  A backup is saved as `configuration.yaml.google_home_sync.bak` the first time.

If `configuration.yaml` already has a `google_assistant:` section, the app stops and asks you to remove it first.
