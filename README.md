# STASI

**v0.16.0 · Stable · Windows x64 · 2 January 2027**

<img width="1448" height="1086" alt="image" src="https://github.com/user-attachments/assets/1d2f965a-69ad-4803-910b-66c2c3f174c9" />

***

STASI lets a parent set a daily allowance for active PC use, warn a child before time runs out, and manage access from a browser on the home network. Each monitored PC runs its own Windows service and password-protected HTTPS dashboard. It works locally without a cloud account or an always-on server.

For example, a parent can allow use from 08:00 to 21:00 with 120 active minutes. A break pauses the active-time counter after the inactivity threshold. The 21:00 closing time still applies even if the child has minutes left.

***

### Before you install STASI

***

Do this once on **each child's PC**. You'll manage STASI from a separate Windows account. Your child can keep their usual sign-in, games and files.

### 1. Create and test a parent administrator account

If you already have a parent-only administrator account, skip to the sign-in check below. Otherwise, sign in with an existing administrator account and follow these Windows 10 steps.

1. Open **Settings → Accounts → Family & other users → Add someone else to this PC**.
2. To create a local account, choose **I don't have this person's sign-in information**, then **Add a user without a Microsoft account**. Pick a name such as `Parent` and a password only parents know.
3. Select the new account under **Other users** and choose **Change account type → Administrator → OK**.

**Sign-in check** — Sign out, then sign in as the parent. Open **Settings → Accounts → Your info**. Only continue if you see **Administrator**. This ensures you can still manage the PC after the next step. [Microsoft's Windows account guide](https://support.microsoft.com/en-us/windows/security/identity-signin/manage-user-accounts-in-windows)

### 2. Check the child's account

From the parent account, open **Settings → Accounts → Family & other users** and select the child's existing account. If it says **Administrator**, choose **Change account type → Standard User → OK**. If it already says **Standard User**, leave it as it is.

You don't need to delete or recreate the child's account. An administrator can change or disable STASI, so keep the parent password and PIN private.

### 3. Keep the setup files in the parent's private folder

Stay signed in as the parent. Download [STASI-v0.16.0-win-x64.zip](https://github.com/vadimcro/STASI/releases/download/v0.16.0/STASI-v0.16.0-win-x64.zip) to your own **Downloads** folder. Right-click the ZIP and choose **Extract All**. If you prepared the files on another computer, copy the **entire extracted STASI folder** into the parent's Downloads folder.

Keep the ZIP and extracted folder out of shared folders and the child's account. Put away any USB drive you used. The Git source ZIP lacks the Windows components needed to run STASI.

### 4. Reserve the PC's home network address for the web dashboard

**Using only the controls on the child's PC?** You can skip this step.

Your router usually runs **DHCP**, the service that assigns home network addresses. A **DHCP reservation** gives the PC the same address after the PC or router restarts. This matters because your dashboard bookmark and HTTPS certificate both use that address.

1. Connect the PC as usual, using Ethernet or Wi-Fi. Open **Settings → Network & Internet → Status → Properties** and write down the **IPv4 address** for that connection, for example `192.168.1.50`. [Find your IP address in Windows](https://support.microsoft.com/en-us/windows/experience/connectivity-networking/essential-network-settings-and-tasks-in-windows)
2. Open your router's app or settings page. Look for **DHCP Reservation** or **Address Reservation**. Select the child's PC from the connected devices, match its current address and save the reservation. [Example from TP-Link](https://www.tp-link.com/us/support/faq/1795/)
3. Check that the PC and address appear in the saved reservations. Reserve a different address for each PC. Leave Windows set to obtain its address automatically.

Router menus vary. Find the brand and exact model on the router's label, then ask your preferred AI assistant a question like this.

> My router is a [brand and exact model]. How do I set up a DHCP reservation so my child's PC keeps its current IPv4 address? Walk me through the menus and show me how to check that it worked.

Keep router passwords and Wi-Fi keys private.

## Get started

**New in v0.16.0** — STASI now [counts controller-only play](#what-counts-as-active-time) when the game is using the GPU. Children can also turn **Overlay sounds** on or off from the Windows tray. Each PC remembers its own setting. [See all changes](CHANGELOG.md).

[Download STASI for Windows x64](https://github.com/vadimcro/STASI/releases/download/v0.16.0/STASI-v0.16.0-win-x64.zip) · [SHA-256 checksums](https://github.com/vadimcro/STASI/releases/download/v0.16.0/STASI-v0.16.0-SHA256SUMS.txt)

1. While signed in as the parent, open the extracted **STASI** folder and double-click **Open STASI Admin.cmd**.
2. Select the child's standard account. Set **Weekly schedule**, then choose **Save** and **Back**.
3. For local control, select **Start protection**. For first-time browser access, use **LAN dashboard → Enable and start**, then **Export certificate**. Follow the device instructions before entering a password in the browser.

The Windows ZIP includes the full parent guide in **START HERE.txt**. No separate Python installation or routine PowerShell commands are required.

- [Installation, upgrades, checks and recovery](docs/INSTALL.md)
- [Export, verify, install and renew HTTPS certificates](docs/HTTPS.md)
- [Build from source and verify the release](docs/BUILD.md)
- [Optional full release test checklist](docs/RELEASE-CHECKS.txt)

**Existing installation?** Close the old Admin panel, open the new launcher from the freshly extracted ZIP and choose **Restart protection**. The dashboard address and certificate normally stay the same. An explicit restart clears temporary overrides, including the Kill Switch. Review the [upgrade steps](docs/INSTALL.md) first.

## Checking time from the child's account

Look for the monitor with a small clock next to the Windows clock. If it is hidden, open the **^** menu. It appears automatically for the selected child while weekly protection is running, including when the parent dashboard is disabled. Its outline follows the Windows system theme. The popup uses a dark outline on its white header.

- **Hover** to see **SCREEN TIME**, the active balance, timer status and today's scheduled hours.
- **Left-click** for the live balance, time used, adjusted allowance, Internet status and today's limits. The closing time still applies even if there are active minutes left.
- **Right-click** or choose **Weekly schedule** to see all seven days. Today is highlighted. Changes made with Add or Subtract affect today's balance and leave the saved weekly plan intact.
- **Overlay sounds** turns the child’s Windows notice sounds on or off. The switch appears in both the daily and weekly views. It defaults to On and saves the last successful choice on this PC, including across restarts. Visual warnings, sign-out timing and the parent dashboard chime stay the same.
- **Request extra time** offers 5, 10, 15 or 30 minutes when the LAN dashboard is running. Choose **Send request** or **Cancel**. Asking leaves the timer and restrictions unchanged.
- Press **Esc**, click **×** or click elsewhere to dismiss the popup. Looking at it does not consume active time.

The dot inside the monitor is green while counting, grey when idle, yellow at ten minutes and orange at five. Warnings use the earlier of the active allowance and closing time. Red signals a restriction or a problem, and blue indicates parent-granted access. The popup also explains the state in words.

## Answering an extra-time request

Sign in to the requesting child's dashboard within 15 minutes. The card shows the child's name, the time on that PC, the minutes requested, the remaining balance and a countdown. A closed browser receives no notification. You can sign in later during the same 15 minutes.

The dashboard plays a short two-tone chime when the request first appears. A hidden tab waits until you return and the request is still pending. Each browser profile remembers the last request ID for that dashboard, so refreshing or reviewing it stays quiet. If you reopened a saved session, tap or click the dashboard once to enable audio for the next request. Browser audio restrictions can silence the chime. The card and both decisions still work.

**Approve** adds minutes to today's balance. The usual closing time still applies. **Decline** leaves the balance unchanged. Only the first decision takes effect across parent devices. Press Esc or tap outside the card to keep using the controls. Select **Review** to return to the request.

One request can be pending per PC. After a decline, the child waits 15 minutes before asking again. An unanswered request expires after 15 minutes, followed by a five-minute wait. A reboot preserves the original deadline. A new day or the Kill Switch cancels a pending request. The event log records requests and outcomes. Approved minutes also count in Usage statistics.

## What counts as active time

STASI counts active time when the foreground app is using the GPU and there has been keyboard, mouse or connected controller input in that window within the past 30 seconds. It counts each interval once, even if several devices are in use. A connected but idle controller does not keep the timer running. Spotify and VLC remain exempt.

**Controller support.** STASI reads controllers that Windows exposes through XInput or its joystick interface (WinMM). It checks buttons, the directional pad, sticks and triggers where available. It filters small movements near rest. On some generic controllers, holding a secondary stick or trigger still may register only the initial movement. STASI records no button history.

**Still seeing AFK while playing?** Open **Diagnostics → Meter readings** in the local Admin app and check the controller and foreground GPU readings together. See [controller checks and troubleshooting](docs/INSTALL.md#check-controller-activity-and-overlay-sounds).

A browser that draws through a separate GPU process may register less time than expected. Recent input in a browser can also count during video playback.

## When time runs out

The dashboard and the local editor use the PC's saved schedule time zone. Israel starts the week on Sunday. Other zones start on Monday. The daily balance resets at local midnight.

Short visual warnings appear at 10, 5 and 2 minutes before the earlier limit. Each lasts about 12.5 seconds. The desktop helper requests a Windows sound for a new notice and leaves game volume alone. A true exclusive-fullscreen game can hide the overlay. Try borderless or windowed mode.

| Scheduled action | What happens at the allowance limit |
| --- | --- |
| Cut Internet | When a running app can be tracked, the child has up to five minutes to save. Closing it starts the cutoff earlier. |
| Cut Internet, then sign out | The same save period, followed by a cutoff and normally ten minutes offline. The final minute shows a sign-out countdown. |
| Sign out after warning | A one-minute save countdown precedes Windows sign-out. |

Outside allowed hours, STASI restricts the child's network access and shows a one-minute warning before sign-out. Signing in again while restrictions apply does not reset usage. If the PC starts with an exhausted allowance, a network cutoff can apply immediately.

The dashboard shows **Signing out** while Windows confirms the session has ended. STASI records temporary verification errors in the event log. If the result is still unclear after 15 seconds, the dashboard asks you to check the PC. A new child login gets its own warning while restrictions apply.

## Parent controls

**Current Status** refreshes every two seconds. It shows the timer state and the app in front, for example **Currently using: 🎮 Roblox**. During AFK, **Foreground app** identifies the window left open. The status strip reports Internet cutoffs and network errors.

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
- **Download log** on the web and **Export log** in Admin save searchable text. The log records changes of foreground app with the local time and executable name, even when the timer is paused. These entries show when an app came into focus. They cannot establish launch or exit times or identify background-only apps. The current month's service, foreground and Admin text logs are capped at 256 KB each. Only local Admin can clear them. Clearing text logs leaves usage history intact.
- A missing helper on the same verified, unlocked child desktop can trigger a temporary child network block after 30 seconds. Ordinary inactivity with a responding helper does not. A pending sign-out has a three-attempt limit.
- The running service compares clock changes with elapsed time. It trusts Windows time at startup. Persistent disk errors can leave recent usage in memory until a successful save. Check **Diagnostics** before rebooting if an alert appears.
- Protection depends on Windows permissions. The Python source is readable and a Windows administrator can change the installation. This release has no Authenticode signature. The HTTPS certificate is for the local dashboard only.

## Release and repository

The [v0.16.0 release](https://github.com/vadimcro/STASI/releases/tag/v0.16.0) includes the Windows package, checksums, a source archive and a Git bundle. The existing service ID and data location are retained for upgrades. The repository includes developer tests and earlier diagnostics that are excluded from the Windows distribution.

The tested target is Windows 10 Pro 22H2 x64. Standard Windows 10 Home and Pro support ended on 14 October 2025. Keep the host covered by security updates and restrict dashboard access to trusted devices on your home network. [Microsoft lifecycle information](https://learn.microsoft.com/en-us/lifecycle/products/windows-10-home-and-pro)
