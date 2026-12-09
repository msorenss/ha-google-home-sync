# Changelog

## 0.2.0

- Sidebar icon fixed (mdi:google-home does not exist), plus an icon and logo in the app store.
- Aliases set in Home Assistant, the ones Assist and Voice PE use, are sent to Google too.
- "Same selection as Assist" button and an Assist marker in the entity list.

## 0.1.6

- Rewritten documentation based on the first real install: APIs to enable, Desktop OAuth client, icon file name, troubleshooting.
- Clearer hints in the Developer Console step.

## 0.1.5

- Fix: the app wrote its files to the wrong folder, so Home Assistant never loaded the Google configuration.
- The Google key is kept in the app's storage too and restored if needed.

## 0.1.4

- Sign-in continues even if Google will not list your projects; type the project ID instead.
- Errors are written to the app log.

## 0.1.3

- Google sign-in accepts the address from an earlier attempt and HTML-escaped addresses, with clearer errors.

## 0.1.2

- Fix "404: Not Found" when opening the app from the sidebar.

## 0.1.1

- Fix start-up error "s6-overlay-suexec: fatal: can only run as pid 1".

## 0.1.0

- First version: Google sign-in that prepares the Google Cloud project (HomeGraph API, service account, key).
- Guided Google Home Developer Console step with your own values filled in.
- Pick domains and entities to share, with names, aliases and rooms. Writes the YAML, reloads and syncs.
