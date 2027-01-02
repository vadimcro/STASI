# STASI changelog

## [v0.16.0](https://github.com/vadimcro/STASI/releases/tag/v0.16.0) · 2 January 2027

### Fixed

- Controller-only gaming could appear as AFK. Recent input from a connected XInput or WinMM controller now counts when the foreground game uses the GPU. The meter counts each interval once, even with simultaneous keyboard, mouse and controller input.
- The same 30-second inactivity window applies to all three input types. Small stick movements near rest are filtered, and disconnecting the active controller clears its contribution even if another idle controller stays connected.

### Added

- **Diagnostics → Meter readings** now shows whether the controller is recent, idle or undetected alongside keyboard, mouse and foreground GPU activity.
- **Overlay sounds** in the child's daily and weekly tray views. The switch defaults to On and saves the choice per PC across restarts. Muting keeps the visual warnings, sign-out countdown and parent dashboard chime intact.

[Upgrade from an earlier version](docs/INSTALL.md#upgrade-from-a-test-build-or-an-older-release) · [Compare with v0.15.2](https://github.com/vadimcro/STASI/compare/v0.15.2...v0.16.0)

## [v0.15.2](https://github.com/vadimcro/STASI/releases/tag/v0.15.2) · 31 December 2026

This stable release includes the changes below since the [v0.13.1 Windows download](https://github.com/vadimcro/STASI/releases/tag/v0.13.1). The intermediate headings show when each feature was introduced.

**Upgrading** — Open the new Admin launcher and choose **Restart protection**. This clears temporary overrides. The existing schedule, usage and dashboard identity are retained on the same PC. See the [upgrade guide](docs/INSTALL.md#upgrade-from-a-test-build-or-an-older-release).

### v0.15.2 · Extra-time request chime

- The signed-in parent dashboard plays a short two-tone chime when a new request first appears. The browser generates the sound locally.
- The dashboard remembers the last request ID in browser storage and coordinates tabs so polling, refreshing and reopening the card stay quiet. Other parent devices can each sound once.
- The visible request and its controls continue working if the browser blocks audio. The Windows service, request deadlines and certificate setup are unchanged.

### v0.15.1 · Dashboard alignment

- Active time left, Current Status and Local date now use the same typography. On wider screens the labels, bold values and captions align across the three cards, even when a long status wraps.

### v0.15.0 · Dashboard requests for extra time

- Added a choice of 5, 10, 15 or 30 minutes to both child tray views. The local service accepts one pending request per PC.
- Signed-in parent dashboards show a timed dialog with the balance and any closing-hour warning. Approve is on the left and Decline on the right. The existing dashboard connection handles requests without push registration or new certificates.
- Saved each decision together with the allowance adjustment so only the first parent response can grant minutes. Approving leaves the closing time unchanged.
- Added child notices for approval, decline and expiry. The event log records the request and its outcome. Usage statistics count approved grants once.
- Preserved the original 15-minute deadline across reboots. Declining sets a 15-minute wait, expiry sets a five-minute wait, and midnight or Kill Switch cancels pending requests. Stop and restore clears request data for rollback.

### v0.14.3 · Current status and app history

**Changed**

- The middle dashboard card now shows **Current Status**, the timer state and the foreground app. It refreshes every two seconds. The status strip still reports Internet cutoffs and network errors.
- During AFK the card labels the app **Foreground app**. Locking the desktop, losing the connection or signing out clears the app name.
- The child's tooltip and both tray views now say **SCREEN TIME**. The parent dashboard and Admin retain the STASI name.

**Added**

- The event log and both text exports include observed foreground app changes with local timestamps and executable names. Switching among windows of the same app does not repeat the entry. Background launches, window titles and file paths are excluded.
- Foreground changes have their own 256 KB monthly log so frequent switches preserve space for enforcement events. Local **Clear log** clears all three text logs without resetting usage statistics.

### v0.14.2 · Child tray appearance

**Changed**

- Replaced the filled clock with an outlined monitor and clock in the Windows notification area and on both child popup views.
- The outline follows the child's Windows system mode. It is white on dark taskbars and dark grey on light taskbars. The white popup header always uses the dark outline.
- Moved the six existing status colors to a dot inside the monitor. The balance, status text, warning thresholds and access rules are unchanged.

**Added**

- Automatic refresh when Windows reports a theme change. A periodic check catches missed changes while the timer is paused. If Windows settings are unavailable, STASI keeps the previous outline and defaults to white on first use.
- Tests for the icon shape, transparency, theme switching, color independence, unavailable settings and cached icon reuse. Updated the installation guide and Windows release checklist.

### v0.14.1 · Sign-out verification

**Fixed**

- A temporary failure to look up the child's login could display a red dashboard error during a successful sign-out. The service now checks the Windows session list when that lookup fails and gives an inconclusive result up to 15 seconds from the request before raising an alert.
- A fresh child login cancels retries for the previous login. If restrictions still apply, the new login receives its own full warning.

**Added**

- A neutral **Signing out** dashboard status and separate log entries for pending checks, retries, confirmed sign-outs and new logins.
- Regression tests for rapid sign-out and re-entry, lifting restrictions during the new countdown, persistent lookup failures and recovery.

### v0.14.0 · Read-only child tray

**Added**

- A child-only tray icon with a balance tooltip. Left-click shows today's balance, usage, adjusted allowance, permitted hours, Internet status and expiry action. Right-click shows all seven scheduled days.
- The popup follows the saved week order and highlights today. Parent changes appear while it is open. Reading the popup is exempt from metering.
- Keyboard navigation, automatic icon recovery after Explorer restarts, and a child tray status in Admin diagnostics. **Request extra time** was disabled in v0.14.0 and became available in v0.15.0.
- Parent setup guidance covering separate administrator and child accounts, a private setup folder and a reserved LAN address.

**Fixed**

- Improved icon rendering across display scales. Smoothed popup buttons and replaced the rectangular mouse-click focus artifact with a rounded keyboard focus cue.
