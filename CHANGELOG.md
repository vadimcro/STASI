# STASI changelog

## Unreleased since v0.13.1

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
- Keyboard navigation, automatic icon recovery after Explorer restarts, and a child tray status in Admin diagnostics. **Request extra time** remains disabled.
- Parent setup guidance covering separate administrator and child accounts, a private setup folder and a reserved LAN address.

**Fixed**

- Improved icon rendering across display scales. Smoothed popup buttons and replaced the rectangular mouse-click focus artifact with a rounded keyboard focus cue.
