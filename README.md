# STASI

**v0.13.1 · Stable · Windows x64 · 22 December 2026**


<img width="1448" height="1086" alt="image" src="https://github.com/user-attachments/assets/1d2f965a-69ad-4803-910b-66c2c3f174c9" />

***

STASI lets a parent set a daily allowance for active PC use, warn a child before time runs out, and manage access from a browser on the home network. Each monitored PC runs its own Windows service and password-protected HTTPS dashboard. It works locally without a cloud account or an always-on server.

For example, a parent can allow use from 08:00 to 21:00 with 120 active minutes. A break pauses the active-time counter after the inactivity threshold. The 21:00 closing time still applies even if the child has minutes left.

## Get started

1. Get **STASI-v0.13.1-win-x64.zip** from the release. The Git source archive is for developers and omits the Windows runtime and native renderer.
2. Sign into the child's PC using a separate parent administrator account. Extract the entire ZIP into a private folder. Open **STASI → Open STASI Admin.cmd**.
3. Select the child's standard account. Set **Weekly schedule**, then choose **Save** and **Back**.
4. For local control, select **Start protection**. For first-time browser access, use **LAN dashboard → Enable and start**, then **Export certificate**. Follow the device instructions before entering a password in the browser.

The Windows ZIP includes the full parent guide in **START HERE.txt**. No separate Python installation or routine PowerShell commands are required.

- [Installation, upgrades, checks and recovery](docs/INSTALL.md)
- [Export, verify, install and renew HTTPS certificates](docs/HTTPS.md)
- [Build from source and verify the release](docs/BUILD.md)
- [Optional full release test checklist](docs/RELEASE-CHECKS.txt)

**Existing installation?** Close the old Admin panel, open the new launcher from the freshly extracted ZIP and choose **Restart protection**. The dashboard address and certificate normally stay the same. An explicit restart clears temporary overrides, including the Kill Switch. Review the [upgrade steps](docs/INSTALL.md) first.

## What counts as active time

STASI checks for keyboard **or** mouse activity within the past 30 seconds and GPU activity associated with the foreground process. It counts time between consecutive qualifying samples of the same window. The timer pauses when input goes idle, even if a game continues rendering. Spotify and VLC are exempt. Controller-only play is outside this meter.

This measures a combination of input and rendering activity. A browser that draws through a separate GPU process may register less time than expected. Recent input in a browser can also count during video playback. **Diagnostics → Meter readings** shows how the PC classified recent samples.

## When time runs out

The dashboard and the local editor use the PC's saved schedule time zone. Israel starts the week on Sunday. Other zones start on Monday. The daily balance resets at local midnight.

Short visual warnings appear at 10, 5 and 2 minutes before the earlier limit. Each lasts about 12.5 seconds. The desktop helper requests a Windows sound for a new notice and leaves game volume alone. A true exclusive-fullscreen game can hide the overlay. Try borderless or windowed mode.

| Scheduled action | What happens at the allowance limit |
| --- | --- |
| Cut Internet | When a running app can be tracked, the child has up to five minutes to save. Closing it starts the cutoff earlier. |
| Cut Internet, then sign out | The same save period, followed by a cutoff and normally ten minutes offline. The final minute shows a sign-out countdown. |
| Sign out after warning | A one-minute save countdown precedes Windows sign-out. |

Outside allowed hours, STASI restricts the child's network access and shows a one-minute warning before sign-out. Signing in again while restrictions apply does not reset usage. If the PC starts with an exhausted allowance, a network cutoff can apply immediately.

## Parent controls

| Control | Effect |
| --- | --- |
| Add / Subtract | Adjust today's active allowance by 1–1440 whole minutes. The balance cannot become negative. |
| Restore Access | Temporarily grant access for 1–120 minutes. A same-day Kill Switch resumes when the grant expires. |
| Lift Restrictions | Suspend restrictions and metering until local midnight. |
| Resume as Scheduled | Clear temporary overrides and apply the saved schedule and remaining balance. |
| Kill Switch | Cut access immediately and give the active child session 25 seconds to save before sign-out. A new sign-in gets a one-minute warning. |
| Stop and restore | From local Admin, stop enforcement, release STASI network rules and disable automatic startup. |

**Kill Switch can close applications with unsaved work.** Use **Stop and restore** from the parent Windows account if remote access fails. Closing the Admin window alone leaves protection running.

## Data, privacy and limits

- The service applies policy to one selected standard Windows account per PC. A different Windows login has its own identity. Keep administrator credentials private and check which other accounts can sign in.
- The dashboard uses HTTPS on the local subnet, normally on port 8443. Sessions expire after ten idle minutes. The protected settings contain a salted scrypt password verifier. Each PC generates its own certificate locally.
- **Usage statistics** shows daily activity, app totals, active and idle periods, and parent grants and pauses. Reports cover 3, 7, 14 or 30 days. The local activity ledger retains roughly 31 days. It records timing and executable names, without keystroke contents, visited URLs or window titles.
- **Download log** on the web and **Export log** in Admin save searchable text. The current month's service and Admin text logs are capped at 256 KB each. Only local Admin can clear them. Clearing text logs leaves usage history intact.
- A missing helper on the same verified, unlocked child desktop can trigger a temporary child network block after 30 seconds. Ordinary inactivity with a responding helper does not. A pending sign-out has a three-attempt limit.
- The running service compares clock changes with elapsed time. It trusts Windows time at startup. Persistent disk errors can leave recent usage in memory until a successful save. Check **Diagnostics** before rebooting if an alert appears.
- Protection depends on Windows permissions. The Python source is readable and a Windows administrator can change the installation. This release has no Authenticode signature. The HTTPS certificate is for the local dashboard only.

## Release and repository

This stable package promotes the tested v0.13.1 build. The launchers and service display name use STASI branding. The existing service ID and data location are retained for upgrades. The repository includes developer tests and earlier diagnostics that are excluded from the Windows distribution.

The tested target is Windows 10 Pro 22H2 x64. Standard Windows 10 Home and Pro support ended on 14 October 2025. Keep the host covered by security updates and restrict dashboard access to trusted devices on your home network. [Microsoft lifecycle information](https://learn.microsoft.com/en-us/lifecycle/products/windows-10-home-and-pro)
