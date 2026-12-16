# Changelog

## 0.5.0

- The entity list is grouped by domain, and every group starts collapsed with a count of what is shared. When you open a group, the shared entities come first. A search opens the groups with matches, and "Expand all" / "Collapse all" open or close every group.
- Automatic sync: under "More settings" you can have the app ask Google to fetch the device list again every 15 minutes up to once a day (off by default). The time and result of the last automatic sync is shown there.

## 0.4.4

- Aliases set in Home Assistant now always reach Google as they are now: Home Assistant sends them itself on every sync, so the app no longer copies them into its file (where they were listed twice and did not follow later changes).
- The entity list shows each entity's Home Assistant aliases as labels, and the search finds them. The alias field is for extra aliases for Google only.
- The "Send aliases from Home Assistant" setting is gone, since Home Assistant always sends them.

## 0.4.3

- The link check also tries requestSync, the call Home Assistant itself makes, and shows Google's exact answer for each account, with the project and key it used.
- If Home Assistant has the link saved but Google does not know it, the app says so instead of "not linked".
- Fix: "What Google Home sees" read the device list from the wrong place in Google's answer.

## 0.4.2

- Fix: the app could say "not linked" although Google Home was linked. Home Assistant forgets a linked user if Google once answers "not found" to a sync, while the link in Google Home stays.
- "Check the link" button: asks Google directly which Home Assistant users are linked, and if Home Assistant has lost one, asks Google to sync so Home Assistant records it again.

## 0.4.1

- Installs and updates download a ready-built image instead of building it on your Home Assistant, which takes seconds instead of minutes.

## 0.4.0

- "Sync now" button, and "What Google Home sees right now": the device list straight from Google, with entities Google is missing.
- Fix: syncing named the app's own Home Assistant user, which Google does not know; it now names each linked Google user.
- New section "From Google Home to Home Assistant": guides for Matter sharing, Nest (with a button that turns on the APIs) and the Google Assistant SDK, with a status for each.

## 0.3.0

- Security: signing in again deletes the service account's older keys, so only the newest key works.
- Security: the service account no longer gets the Token Creator role on the whole project, and the role is removed from earlier installs.
- If Home Assistant rejects the configuration, the app puts its files and configuration.yaml back as they were.
- Finds google_assistant: in packages and other included files, and names the file and line.
- The OAuth client can be entered in the setup guide instead of the Configuration tab.
- Steps 4 and 5 turn green once Google Home has linked.
- The base image is pinned, field labels on the Configuration tab, and CI with tests, linters and image builds.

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
