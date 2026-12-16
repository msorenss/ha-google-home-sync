# Google Home Sync

Shares your Home Assistant entities with Google Home and "Hey Google", without Nabu Casa.
It uses Home Assistant's built-in `google_assistant` integration and does its setup for you:
Google sign-in, the Google Cloud key, the YAML, and a page to pick entities instead of hand-written config.

Plan on about 30 minutes the first time. Afterwards you only use the entity list.

## What you need

- Home Assistant OS, reachable from the internet over HTTPS with a valid certificate,
  for example the DuckDNS app with Let's Encrypt.
- That address set under **Settings → System → Network → Home Assistant URL → Internet**.
- A Google account with a Google Cloud project. A free project is enough. Below, `PROJECT_ID` is its ID.

Test the address on your phone with Wi-Fi turned off. The Home Assistant login page should open
without a certificate warning.

## 1. Prepare Google Cloud (once, about 10 minutes)

All of this is in [Google Cloud Console](https://console.cloud.google.com/), in project `PROJECT_ID`.

### Turn on three APIs

Under **APIs & Services → Library**, search for and enable:

- **Cloud Resource Manager API**
- **Service Usage API**
- **Identity and Access Management (IAM) API**

Without them the sign-in works, but the app cannot list your projects or create the key.

### Create the OAuth client for the sign-in button

Open **Google Auth Platform** in the menu.

1. **Branding**: fill in only the app name (for example `HA Google Home Sync`), your email as
   user support email, and your email under developer contact information. Leave the logo,
   app domain and authorized domain fields **empty**. A logo or a domain makes Google require verification.
2. **Audience**: choose **External**, leave the status on **Testing**, and add your own Gmail address under **Test users**.
3. **Clients → Create client**: choose application type **Desktop app**, give it a name and select **Create**.
4. Copy the **Client ID** and **Client secret**.

"Your branding needs to be verified" can be ignored. It only matters for apps published to other people.

If you created a **Web application** client by mistake, sign-in fails with `redirect_uri_mismatch`.
Either create a Desktop app client, or add `http://127.0.0.1:8765/` (with the trailing slash) under
**Authorized redirect URIs** and wait a few minutes.

## 2. Install and configure the app

1. **Settings → Apps → App store → ⋮ → Repositories**, add `https://github.com/msorenss/ha-google-home-sync`.
2. Install **Google Home Sync**.
3. Start it and open **Google Home** in the sidebar.
4. Under **OAuth client for the sign-in**, paste the client ID and secret and select **Save the client**.
   (The fields on the app's **Configuration** tab still work too; a client saved in the app wins.)

## 3. Sign in with Google

1. Select **Sign in with Google** and choose your account.
2. Google warns that the app is not verified. Select **Continue**: the client is your own.
3. You end up on a page at `http://127.0.0.1:8765/…` that says the site can't be reached.
   **That is expected.** Copy the whole address from the address bar, paste it into the app and select **Continue**.
4. Pick `PROJECT_ID` (or type it) and select **Prepare project**. The app turns on HomeGraph API,
   creates a service account and saves its key.

Signing in again later is safe: the app deletes the service account's older keys, so only the
newest key works. Versions before 0.3.0 also gave the service account the *Service Account Token
Creator* role on the whole project; it is not needed, and the app removes it the next time you
select **Prepare project**.

The code in that address works once and expires after a few minutes. If it fails, sign in again
and paste the new address straight away.

No OAuth client? Under **Upload the key yourself** you can upload a service account JSON key
that you created in Google Cloud Console, with HomeGraph API enabled.

## 4. Create the integration in Google Home Developer Console (about 5 minutes)

Google has no API for this step, so it is done by hand. The app shows every value with a copy button.

1. Open [Google Home Developer Console](https://console.home.google.com/projects), select
   **Create a Project** and connect it to `PROJECT_ID`.
2. Select **Add a Cloud-to-Cloud integration → Next: Develop → Next: Setup**.
3. **Integration name**: anything. It shows in the Google Home app as `[test] <name>`.
4. **Device type**: pick the types you use, such as Light, Switch, Outlet, Scene, Thermostat, Fan.
   If the list does not open, zoom out, save the rest of the page first and reload, or try a private window.
5. **App icon**: a transparent PNG of exactly 144 × 144 pixels, and the file **must be named `PROJECT_ID.png`**.
6. **Account Linking**:

   | Field | Value |
   | --- | --- |
   | OAuth Client ID | `https://oauth-redirect.googleusercontent.com/r/PROJECT_ID` |
   | Client secret | Any text without special characters, for example `homeassistant` |
   | Authorization URL | `https://YOUR_ADDRESS/auth/authorize` |
   | Token URL | `https://YOUR_ADDRESS/auth/token` |
   | Cloud fulfillment URL | `https://YOUR_ADDRESS/api/google_assistant` |
   | Scopes | `email` and `name` |

   The OAuth Client ID here is **not** the Desktop client from step 1; it is Google's own address for your project.
7. Leave Local fulfillment, App Flip and "transmit Client ID and secret via HTTP basic auth header" empty.
   Select **Save**. The project stays in **Draft**, which is correct.

## 5. Choose what Google sees, and link

1. In the app, tick the domains to share. Untick single entities you don't want, and set names or aliases if you like.
   Start small, for example only `light` and `switch`.
2. Select **Save and sync**. The first time, select **Restart now**.
3. Check that `https://YOUR_ADDRESS/api/google_assistant` now answers **405** (not 404).
4. In the Google Home app: **Devices → Add → Works with Google Home**, choose **[test] <name>**
   and sign in with your Home Assistant account. Remove any Home Assistant shortcut from your
   phone's home screen first, or the sign-in opens the wrong app.

Later changes: tick or untick in the app and select **Save and sync**. No restart is needed.
The entity list is grouped by domain and starts collapsed; select a domain to open it. Shared
entities are listed first.

The Developer Console and linking steps turn green in the app once Google has linked: Home Assistant records the Google
account the first time Google syncs. Reload the page after linking.

### Check what Google sees

**What Google Home sees right now**, under the entity list, fetches the device list straight from
Google (HomeGraph) with the app's key. Entities that Google has are marked **in Google** in the list,
and the app tells you if a shared entity is missing there. **Sync now** asks Google to fetch the list
from Home Assistant again, without changing anything.

To sync on a schedule, open **More settings** and pick an interval under **Sync the device list
automatically** (off, every 15 minutes up to once a day), then select **Save and sync**. This only
matters for the device list (new entities, names, aliases, rooms): states already reach Google
right away with **Report changes to Google**. The last automatic sync and its result are shown there.

## From Google Home to Home Assistant

Google has no API that hands out every device in Google Home, so this direction goes through
Home Assistant's own integrations. The app's section **From Google Home to Home Assistant** shows
the steps with your values, and a green mark when the integration is running:

- **Matter** (recommended): devices with the Matter logo can be shared from the Google Home app to
  Home Assistant and work in both, locally. Add the Matter integration, install the Home Assistant
  app on your Android phone, then in the Google Home app open the device → Settings →
  Linked Matter apps & services → Home Assistant.
- **Nest** (thermostats, cameras, doorbells, smoke alarms): through Google's Smart Device Management
  API, which costs a one-time USD 5 for Device Access. **Turn on the APIs** enables Smart Device
  Management, Pub/Sub and Google Assistant API in the app's project (sign in with Google first). You
  still create a **Web application** OAuth client with redirect URI
  `https://my.home-assistant.io/redirect/oauth`, set the Audience to **In production** (in Testing,
  Nest signs you out every 7 days), create the Device Access project and add the Nest integration.
  See the [Nest integration docs](https://www.home-assistant.io/integrations/nest/).
- **Google Assistant SDK**: for devices that only exist in Google Home. Home Assistant sends text
  commands to Google Assistant (`google_assistant_sdk.send_text_command`) and can broadcast to
  Nest speakers, but does not see their state.

## Rooms

Home Assistant sends each entity's **area** to Google as the suggested room, so a light in the area
Attic lands in Attic. The room column in the app shows that area in grey; fill it in only to use a
different room in Google. Google uses the suggestion when a device is first added, so moving it in
Home Assistant later does not move it in Google.

## Assist and Home Assistant Voice Preview Edition

Google Home and Assist (which Voice PE uses) run side by side without conflicts: a light can be
switched by "Hey Google" and by Voice PE. The app keeps them consistent:

- **Aliases**: aliases you set on an entity in Home Assistant (**Settings → Entities → the entity →
  ⚙ → Voice assistants → Aliases**, the ones Assist understands) are sent to Google by Home Assistant
  itself. The app shows them as labels in the entity list. The alias field in the app adds extra
  aliases for Google only. After changing aliases in Home Assistant, say "Hey Google, sync my devices".
- **Same selection as Assist**: the button above the entity list picks exactly the entities that
  are exposed to Assist (**Settings → Voice assistants → Expose**). Select **Save and sync** to use it.
- Entities exposed to Assist are marked **Assist** in the list.

The selection is copied when you press the button; it does not follow later changes in Assist automatically.

## Troubleshooting

| What you see | Cause and fix |
| --- | --- |
| `redirect_uri_mismatch` when signing in | The OAuth client is a Web application. See step 1. |
| "This site can't be reached" at `127.0.0.1` | Expected. Copy that address into the app. |
| Sign-in works but no projects are listed | Cloud Resource Manager API is off. Turn it on, or type the project ID. |
| `/api/google_assistant` answers 404 | Home Assistant has not loaded the integration. Select **Save and sync** and restart Home Assistant. |
| `/api/google_assistant` does not load at all | Google cannot reach Home Assistant either. Check DuckDNS, port forwarding and the certificate. |
| "Could not reach [test] …" in the Google Home app | Usually the 404 above. If the address answers 405, turn on debug logging (below) and link again. |
| Devices don't update in Google | HomeGraph API is off, or the key is missing. Sign in again and select **Prepare project**. |
| The app says it is not linked, but Google Home shows the integration | Select **Check the link** in step 5. The app asks Google directly, and repairs Home Assistant's record if Google knows the link. If Google does not know it either, remove the [test] integration in the Google Home app and link again. |
| An entity is shared but missing in **What Google Home sees** | Select **Sync now**. If it is still missing, its domain or device class may not be supported by Google. |

Debug logging, in `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    homeassistant.components.google_assistant: debug
```

The app's own errors are in its **Log** tab.

## What the app changes in Home Assistant

- `google_home_sync/google_assistant.yaml` and `google_home_sync/service_account.json` in your config folder.
- One line at the end of `configuration.yaml`:
  `google_assistant: !include google_home_sync/google_assistant.yaml`.
  A backup is saved as `configuration.yaml.google_home_sync.bak` the first time.

If `google_assistant:` is already set up somewhere else, in `configuration.yaml`, a package or
another included file, the app stops and names the file and line, so you can remove it first.

Before anything is loaded, the app asks Home Assistant to check the configuration. If the check
fails, the app puts its files and `configuration.yaml` back the way they were, so a restart never
picks up a broken configuration.
