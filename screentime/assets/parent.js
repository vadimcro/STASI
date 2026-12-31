"use strict";

const el = (id) => document.getElementById(id);
const names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const modes = [
  ["network_only", "Cut Internet"],
  ["network_then_sign_out", "Cut Internet, then sign out"],
  ["sign_out", "Sign out after warning"],
];
const activityLabels = {
  active: "Counting Active Time", afk: "AFK", exempt: "Exempt app", gpu_idle: "Foreground GPU idle",
  signal_unavailable: "Activity signal unavailable", allowance_used: "Daily allowance used",
  outside_hours: "Outside allowed hours", parent_access: "Parent override active",
};
let signedIn = false;
let editing = false;
let scheduleKey = "";
let latestStatus = null;
let pending;
let refreshing = false;
let statsVersion = 0;
let eventsVersion = 0;
let lastTouch = -5000;
let latestStats = null;
let activeReportDay = null;
let timeRequest = null;
let resolvedRequest = null;
let deciding = false;
let requestAudio = null;
let lastPresentedId = null;
const chimeKey = "stasi.lastRequestChime";
const revealTimers = new Map();

async function request(path, data) {
  const options = {cache: "no-store", signal: AbortSignal.timeout(9000)};
  if (data !== undefined) {
    options.method = "POST";
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const payload = await response.json();
  if (response.status === 401) {
    if (signedIn) message("login-message", "Session expired. Sign in again.");
    session(false);
  }
  if (!response.ok) throw new Error(payload.error || "The dashboard could not complete the request.");
  return payload;
}

function message(id, text, error = false) {
  el(id).textContent = text;
  el(id).classList.toggle("error", error);
}

function session(enabled) {
  signedIn = enabled;
  document.body.classList.toggle("signed-out", !enabled);
  el("dashboard").hidden = !enabled;
  el("login").hidden = enabled;
  el("logout").hidden = !enabled;
  if (!enabled) {
    clearTimeRequest();
    if (requestAudio) {
      requestAudio.close().catch(() => {});
      requestAudio = null;
    }
    if (el("confirm").open) el("confirm").close();
    if (el("password-dialog").open) el("password-dialog").close();
    el("title").textContent = "Parent dashboard";
    el("current-app").textContent = "—";
    el("activity").textContent = "—";
    el("event-log").open = false;
    eventsVersion += 1;
    el("events").textContent = "";
    el("events").hidden = true;
    el("load-events").disabled = false;
    el("export-events").disabled = false;
    message("events-message", "");
    editing = false;
    latestStatus = null;
    el("status-strip").hidden = true;
    scheduleKey = "";
    el("usage-statistics").open = false;
    statsVersion += 1;
    latestStats = null;
    activeReportDay = null;
    el("stats-report").hidden = true;
    el("stats-range").textContent = "";
    el("stats-updated").textContent = "";
    el("retry-stats").hidden = true;
    el("retry-stats").disabled = false;
    message("stats-message", "");
    for (const id of ["stats-chart", "stats-apps", "stats-chunks", "stats-afk-events"]) el(id).replaceChildren();
  }
}

function duration(seconds) {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map((part) => String(part).padStart(2, "0")).join(":");
}

function timeField(minutes) {
  return [Math.floor(minutes / 60), minutes % 60].map((part) => String(part).padStart(2, "0")).join(":");
}

function weekdayOrder(zone) {
  return zone === "Israel Standard Time" ? [6, 0, 1, 2, 3, 4, 5] : [0, 1, 2, 3, 4, 5, 6];
}

function weekdayIndex(date) {
  // Dates are already local to the monitored PC. The parent's device may be
  // in another time zone. Match the service's Monday = 0 convention.
  return (new Date(date + "T12:00:00Z").getUTCDay() + 6) % 7;
}

function orderDays() {
  const parent = el("days");
  const rows = new Map(Array.from(parent.children, row => [Number(row.dataset.day), row]));
  for (const index of weekdayOrder(el("zone").value)) parent.append(rows.get(index));
}

function addField(row, name, field) {
  const label = document.createElement("label");
  label.textContent = name;
  label.append(field);
  row.append(label);
}

function minuteError(text, low, high) {
  if (!/^[0-9]+$/.test(text) || text.length > String(high).length || Number(text) < low || Number(text) > high) {
    return `Enter ${low}–${high} minutes using digits 0–9 only.`;
  }
  return "";
}

function minuteField(input, low, high, container, key) {
  input.type = "text";
  input.inputMode = "numeric";
  input.required = true;
  input.pattern = "[0-9]{1," + String(high).length + "}";
  const error = document.createElement("span");
  error.className = "minute-error";
  error.id = key + "-error";
  error.setAttribute("aria-live", "polite");
  container.append(error);
  input.setAttribute("aria-describedby", error.id);
  const check = () => {
    const problem = minuteError(input.value, low, high);
    input.setCustomValidity(problem);
    input.setAttribute("aria-invalid", String(Boolean(problem)));
    error.textContent = problem;
    return !problem;
  };
  input.addEventListener("input", check);
  input.addEventListener("invalid", check);
  input.addEventListener("paste", (event) => {
    // A single-line field would otherwise silently discard embedded line breaks.
    const text = event.clipboardData?.getData("text/plain");
    if (text && /[^0-9]/.test(text)) {
      event.preventDefault();
      input.value = "";
      check();
    }
  });
  return check;
}

const checkAdjust = minuteField(el("adjust"), 1, 1440, el("adjust").closest(".control-group"), "adjust");
const checkRestore = minuteField(el("restore"), 1, 120, el("restore").closest(".restore-group"), "restore");

function renderSchedule(data) {
  const key = JSON.stringify([data.time_zone, data.schedule]);
  if (editing || key === scheduleKey) return;
  el("zone").replaceChildren(...data.zones.map((zone) => new Option(zone === "Israel Standard Time" ? "Israel (Jerusalem)" : zone, zone)));
  el("zone").value = data.time_zone;
  const parent = el("days");
  parent.replaceChildren();
  data.schedule.forEach((day, index) => {
    const row = document.createElement("div");
    row.className = "day";
    row.dataset.day = index;
    const label = document.createElement("strong");
    label.textContent = names[index];
    row.append(label);
    const start = document.createElement("input");
    start.type = "time";
    start.required = true;
    start.value = timeField(day.start);
    addField(row, "From", start);
    const end = document.createElement("input");
    end.pattern = "(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00";
    end.required = true;
    end.value = timeField(day.end);
    addField(row, "Until (24-hour)", end);
    const allowance = document.createElement("input");
    allowance.value = day.allowance;
    addField(row, "Active minutes", allowance);
    minuteField(allowance, 0, 1440, allowance.parentElement, "allowance-" + index);
    const mode = document.createElement("select");
    mode.replaceChildren(...modes.map(([key, title]) => new Option(title, key)));
    mode.value = day.mode;
    mode.className = day.mode;
    mode.addEventListener("change", () => { mode.className = mode.value; });
    addField(row, "At expiry", mode);
    parent.append(row);
  });
  orderDays();
  scheduleKey = key;
}

const statusSymbols = {
  normal: "M12 2 3.5 5.4v5.4c0 5.1 3.8 9.1 8.5 11.2 4.7-2.1 8.5-6.1 8.5-11.2V5.4Z M8 11.5l2.7 2.7 5.4-5.4",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v6 M12 7v.3",
  warning: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 6v6l4 2",
  error: "M10.3 4a2 2 0 0 1 3.4 0l8 14A2 2 0 0 1 20 21H4a2 2 0 0 1-1.7-3Z M12 9v5 M12 17v.25",
};

function showStatus(tone, label, detail) {
  const strip = el("status-strip");
  // Avoid announcing unchanged text on every two-second status poll.
  if (!strip.hidden && strip.dataset.tone === tone && el("status-label").textContent === label
      && el("status").textContent === detail) return;
  strip.dataset.tone = tone;
  el("status-symbol").setAttribute("d", statusSymbols[tone]);
  el("status-label").textContent = label;
  el("status").textContent = detail;
  strip.hidden = false;
}

function renderStatus(data) {
  const issues = [data.network_error, ...(data.alerts || [])].filter(Boolean);
  if (data.network === "error" && !data.network_error) issues.push("Windows could not apply the Internet rule.");
  const cutoff = data.network === "blocked" ? "Internet is cut off. " : "";
  if (issues.length) return showStatus("error", "Needs attention", cutoff + issues.join(" "));
  if (data.verifying_sign_out) return showStatus("info", "Signing out", cutoff + "Checking whether the child’s Windows session has ended.");
  if (data.stopped) return showStatus("warning", "Kill Switch active",
    cutoff + (data.sign_out_status || "Choose Resume as Scheduled to return to the weekly schedule."));
  if (data.restore_until) return showStatus("info", "Temporary access",
    data.stop_after_restore ? "The Kill Switch resumes afterward if it’s still today."
      : "Previous restrictions return when this period ends.");
  if (data.paused) return showStatus("info", "Restrictions lifted", "The schedule resumes at local midnight.");
  if (data.network === "save_grace") return showStatus("warning", "Time to save", "Internet will pause after the save period or when the app closes.");
  if (data.state === "outside_hours") return showStatus("warning", "Outside allowed hours",
    cutoff + (data.sign_out_status || "The weekly schedule restricts access right now."));
  if (data.state === "allowance_used" || data.network === "blocked") return showStatus("warning",
    data.state === "allowance_used" ? "Daily allowance used" : "Internet paused",
    cutoff + (data.sign_out_status || "Use Restore Access for a temporary extension."));
  const today = data.schedule[weekdayIndex(data.date)];
  const hours = today ? `Today’s hours are ${timeField(today.start)}–${timeField(today.end)}.` : "";
  if (data.child_connected === false) return showStatus("info", "Waiting for the child’s desktop", hours);
  if (data.state === "signal_unavailable") return showStatus("warning", "Activity signal unavailable", "Check Diagnostics in the Admin app.");
  showStatus("normal", "On schedule", hours);
}

// Unlock audio during sign-in or a user gesture in an already signed-in tab.
// No sound is scheduled here: a later click must never replay a blocked alert.
async function prepareRequestAudio() {
  try {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return;
    if (!requestAudio || requestAudio.state === "closed") requestAudio = new Audio();
    if (requestAudio.state !== "running") await requestAudio.resume();
  } catch {
    // Audio is optional. Browser policy and missing output devices must not block sign-in.
  }
}
for (const eventName of ["click", "keydown"]) {
  document.addEventListener(eventName, event => {
    if (signedIn && event.isTrusted && requestAudio?.state !== "running") prepareRequestAudio();
  }, {capture: true, passive: true});
}

function claimRequestChime(id) {
  // Store only the last opaque ID for this dashboard origin, never the request details.
  for (const name of ["localStorage", "sessionStorage"]) {
    try {
      const store = window[name];
      if (store.getItem(chimeKey) === id) return false;
      store.setItem(chimeKey, id);
      return true;
    } catch {
      // With storage disabled, lastPresentedId still prevents repeats in this page.
    }
  }
  return true;
}

function playRequestChime(audio) {
  const start = audio.currentTime;
  for (const [frequency, offset, length] of [[660, 0, .43], [880, .30, .68]]) {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    const at = start + offset;
    tone.frequency.setValueAtTime(frequency, at);
    volume.gain.setValueAtTime(0, at);
    volume.gain.linearRampToValueAtTime(.14, at + .015);
    volume.gain.exponentialRampToValueAtTime(.035, at + .16);
    volume.gain.exponentialRampToValueAtTime(.0001, at + length);
    tone.connect(volume);
    volume.connect(audio.destination);
    tone.start(at);
    tone.stop(at + length);
  }
}

async function announceRequest(item) {
  if (lastPresentedId === item.id) return;
  lastPresentedId = item.id;
  // Give a newly created context a moment to start, without queuing sound for later.
  const until = Math.min(item.deadline, Date.now() + 500);
  if (requestAudio?.state !== "running") {
    await Promise.race([prepareRequestAudio(), new Promise(resolve => setTimeout(resolve, 500))]);
  }
  const play = () => {
    if (!signedIn || document.hidden || deciding || timeRequest !== item || item.minimized ||
        !el("time-request").open || Date.now() >= until || requestAudio?.state !== "running") return;
    if (claimRequestChime(item.id)) playRequestChime(requestAudio);
  };
  // Serialize the storage check across visible windows of the same browser profile.
  const locks = window.navigator?.locks;
  if (locks) await locks.request(chimeKey, play);
  else play();
}

function clearTimeRequest() {
  timeRequest = null;
  if (el("time-request").open) el("time-request").close();
  el("review-request").hidden = true;
  for (const id of ["request-title", "request-time", "request-balance", "request-countdown",
                    "request-hours", "request-error", "review-request"]) el(id).textContent = "";
}

function requestTick() {
  if (!timeRequest) return;
  const left = Math.ceil((timeRequest.deadline - Date.now()) / 1000);
  if (left <= 0) {
    resolvedRequest = timeRequest.id;
    clearTimeRequest();
    return;
  }
  const timer = duration(left).slice(3);
  el("request-countdown").textContent = timer;
  if (timeRequest.minimized) el("review-request").textContent = timeRequest.caption + " · Review (" + timer + ")";
}

function renderTimeRequest(data) {
  const item = data.time_request;
  if (!signedIn || document.hidden || !item || item.id === resolvedRequest) {
    if (timeRequest) clearTimeRequest();
    return;
  }
  const deadline = Date.now() + item.seconds_left * 1000;
  if (timeRequest?.id !== item.id) {
    clearTimeRequest();
    const caption = (data.child_name || data.device) + " asked for " + item.minutes + " extra minutes";
    timeRequest = {id: item.id, deadline, caption, minimized: false};
    el("request-title").textContent = caption;
    el("request-time").textContent = item.time;
  }
  // Polls and reopening the dialog must never restart the 15-minute clock.
  timeRequest.deadline = Math.min(timeRequest.deadline, deadline);
  requestTick();
  if (!timeRequest) return;
  el("request-balance").textContent = duration(data.remaining);
  const limited = item.window_left < data.remaining + item.minutes * 60;
  const end = timeField(item.closing);
  el("request-hours").textContent = !item.window_left
    ? "Outside allowed hours. Approval adds minutes but won’t unlock the PC."
    : limited ? "The schedule ends at " + end + ". There may be too little time to use all the minutes."
    : "Approval adds time for today. The schedule still ends at " + end + ".";
  el("request-hours").classList.toggle("warning", limited);
  if (!deciding && !timeRequest.minimized && el("splash").hidden && !el("time-request").open
      && !el("confirm").open && !el("password-dialog").open) {
    el("time-request").showModal();
    announceRequest(timeRequest).catch(() => {}); // Keep decisions usable even if audio fails.
  }
}

// Parents can still reach the emergency controls without deciding the request.
function minimizeRequest() {
  if (!timeRequest || deciding) return;
  timeRequest.minimized = true;
  el("time-request").close();
  el("review-request").hidden = false;
  requestTick();
}
el("time-request").addEventListener("cancel", event => { event.preventDefault(); minimizeRequest(); });
el("time-request").addEventListener("click", event => {
  if (event.target !== event.currentTarget) return;
  const box = event.currentTarget.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom) minimizeRequest();
});
el("review-request").addEventListener("click", () => {
  if (!timeRequest || !signedIn) return;
  timeRequest.minimized = false;
  el("review-request").hidden = true;
  renderTimeRequest(latestStatus);
});

async function decideTime(action) {
  requestTick();
  if (!signedIn || !timeRequest || deciding || !el("time-request").open) return;
  const value = timeRequest.id;
  deciding = el("approve").disabled = el("decline").disabled = true;
  message("request-error", "");
  try {
    await request("/api/action", {action, value});
    resolvedRequest = value;
    if (timeRequest?.id === value) clearTimeRequest();
  } catch (error) {
    if (timeRequest?.id === value) message("request-error", error.message, true);
  } finally {
    deciding = el("approve").disabled = el("decline").disabled = false;
    await refresh();
  }
}
for (const action of ["approve", "decline"]) el(action).addEventListener("click", () => decideTime(action));
setInterval(requestTick, 500);
document.addEventListener("visibilitychange", () => {
  // Revalidate the session after the browser has suspended a background tab.
  if (document.hidden) clearTimeRequest();
  else refresh();
});

function render(data) {
  if (data.remaining === undefined) return;
  const zoneChanged = latestStatus && latestStatus.time_zone !== data.time_zone;
  latestStatus = data;
  el("title").textContent = data.child_name || data.device;
  el("remaining").textContent = duration(data.remaining);
  el("used").textContent = `${duration(data.used)} used today`;
  el("local-date").textContent = data.date;
  el("time-zone").textContent = data.time_zone;
  const access = data.stopped ? "Stopped by parent" : data.paused || data.restore_until ? "Timer paused" : null;
  el("activity").textContent = access || (data.child_connected ? activityLabels[data.state] : "Child session unavailable") || "—";
  const app = data.child_connected && data.foreground;
  const description = data.state === "afk" ? "Foreground app" : "Currently using";
  const icon = app && Object.hasOwn(games, app.toLowerCase()) ? "🎮 " : "";
  el("current-app").textContent = app ? `${description}: ${icon}${friendlyApp(app)}` : "No foreground app";
  renderStatus(data);
  renderTimeRequest(data);
  renderSchedule(data);
  if (zoneChanged) loadStats();
}

async function refresh() {
  if (!signedIn || refreshing) return;
  refreshing = true;
  try {
    const data = await request("/api/status");
    if (signedIn) render(data);
  } catch (error) {
    if (signedIn) {
      el("current-app").textContent = "—";
      el("activity").textContent = "Unavailable";
      showStatus("error", "Unable to update", "Showing the last known balance. Reconnecting…");
    }
  } finally {
    refreshing = false;
  }
}

function confirmAction(action, value, title, description) {
  pending = {action, value};
  el("confirm-title").textContent = title;
  el("confirm-description").textContent = description;
  message("confirm-message", "");
  el("confirm").showModal();
}

function minutes(value) {
  const [hours, mins] = value.split(":").map(Number);
  return hours * 60 + mins;
}

function adjust(direction) {
  const input = el("adjust");
  if (!checkAdjust() || !input.reportValidity()) {
    input.focus();
    return;
  }
  const amount = Number(input.value);
  const value = direction * amount;
  const unit = amount === 1 ? "minute" : "minutes";
  const label = (direction > 0 ? "Add " : "Subtract ") + amount + " " + unit + "?";
  let description = "This changes today’s active allowance.";
  if (latestStatus) {
    const {remaining, used} = latestStatus;
    const projected = Math.max(0, Math.min(86400 - used, remaining + value * 60));
    description = `${el("title").textContent} has ${duration(remaining)} left. Estimated balance after this change: ${duration(projected)}.`;
    if (value < 0 && projected === 0) description += " This will use up the remaining allowance.";
    if (latestStatus.stopped) description += " The Kill Switch stays active.";
  }
  confirmAction("adjust", value, label, description);
}

el("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button[type=submit]");
  if (button.disabled) return;
  prepareRequestAudio();
  const input = el("login-password");
  const password = input.value;
  input.value = "";
  button.disabled = true;
  message("login-message", "Signing in…");
  try {
    await request("/api/login", {password});
    session(true);
    await refresh();
  } catch (error) {
    message("login-message", error.message, true);
    input.focus();
  } finally {
    button.disabled = false;
  }
});

el("logout").addEventListener("click", async () => {
  try {
    await request("/api/logout", {});
    session(false);
    message("login-message", "Signed out.");
  } catch (error) {
    showStatus("error", "Sign-out failed", error.message);
  }
});

el("confirm-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const command = pending;
  const button = el("confirm-form").querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  el("cancel").disabled = true;
  message("confirm-message", "Applying change…");
  try {
    const result = await request("/api/action", command);
    if (command.action === "schedule") editing = false;
    el("confirm").close();
    message("action-message", result.message);
    await refresh();
  } catch (error) {
    message("confirm-message", error.message, true);
  } finally {
    button.disabled = false;
    el("cancel").disabled = false;
  }
});

el("cancel").addEventListener("click", () => el("confirm").close());
el("confirm").addEventListener("cancel", (event) => {
  if (el("cancel").disabled) event.preventDefault();
});
el("add").addEventListener("click", () => adjust(1));
el("subtract").addEventListener("click", () => adjust(-1));
el("restore-button").addEventListener("click", () => {
  const input = el("restore");
  if (!checkRestore() || !input.reportValidity()) {
    input.focus();
    return;
  }
  const amount = Number(input.value);
  const unit = amount === 1 ? "minute" : "minutes";
  const detail = latestStatus?.stopped || latestStatus?.stop_after_restore
    ? "The Kill Switch will resume when temporary access ends, unless it has expired at midnight."
    : "Previous restrictions return when temporary access ends.";
  confirmAction("restore", amount, `Restore access for ${amount} ${unit}?`, detail);
});
el("pause").addEventListener("click", () => confirmAction("pause", null, "Lift Restrictions", "The weekly schedule resumes at midnight in its configured time zone."));
el("resume").addEventListener("click", () => confirmAction("resume", null, "Resume as Scheduled", "Apply the current schedule and remaining allowance."));
el("stop").addEventListener("click", (event) => {
  const seconds = event.currentTarget.dataset.saveSeconds;
  confirmAction("stop", null, "Kill Switch", "Cut Internet now and give the child " + seconds + " seconds to save before sign-out.");
});
el("schedule").addEventListener("input", () => { editing = true; });
el("zone").addEventListener("change", orderDays);
el("schedule").addEventListener("submit", (event) => {
  event.preventDefault();
  const schedule = Array(7);
  for (const row of el("days").children) {
    const [start, end, allowance, mode] = row.querySelectorAll("input, select");
    const problem = minuteError(allowance.value, 0, 1440);
    if (problem) {
      allowance.setCustomValidity(problem);
      allowance.reportValidity();
      return;
    }
    schedule[Number(row.dataset.day)] = {start: minutes(start.value), end: minutes(end.value), allowance: Number(allowance.value), mode: mode.value};
  }
  confirmAction("schedule", {schedule, zone: el("zone").value}, "Save weekly schedule", "Apply these hours and allowances to this PC.");
});

async function loadEvents() {
  if (!signedIn || !el("event-log").open) return;
  const version = ++eventsVersion;
  const button = el("load-events");
  button.disabled = true;
  message("events-message", "Loading events…");
  try {
    const data = await request("/api/events");
    if (!signedIn || version !== eventsVersion) return;
    el("events").hidden = false;
    el("events").textContent = data.events || "No events recorded.";
    message("events-message", "");
  } catch (error) {
    if (signedIn && version === eventsVersion) message("events-message", error.message, true);
  } finally {
    if (version === eventsVersion) button.disabled = false;
  }
}
el("event-log").addEventListener("toggle", loadEvents);
el("load-events").addEventListener("click", loadEvents);
el("export-events").addEventListener("click", async () => {
  const button = el("export-events");
  button.disabled = true;
  try {
    const data = await request("/api/events");
    if (!signedIn) return;
    if (!data.events) {
      message("events-message", "No events recorded.");
      return;
    }
    message("events-message", "");
    const url = URL.createObjectURL(new Blob(["\ufeff", data.events, "\n"], {type: "text/plain;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = data.filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  } catch (error) {
    if (signedIn) message("events-message", error.message, true);
  } finally {
    button.disabled = false;
  }
});

function hidePassword(button) {
  clearTimeout(revealTimers.get(button));
  revealTimers.delete(button);
  el(button.dataset.reveal).type = "password";
  button.classList.remove("revealed");
  button.setAttribute("aria-pressed", "false");
}

for (const button of document.querySelectorAll("[data-reveal]")) {
  button.setAttribute("aria-pressed", "false");
  button.addEventListener("click", () => {
    if (revealTimers.has(button)) {
      hidePassword(button);
    } else {
      el(button.dataset.reveal).type = "text";
      button.classList.add("revealed");
      button.setAttribute("aria-pressed", "true");
      revealTimers.set(button, setTimeout(() => hidePassword(button), 3000));
    }
  });
}

for (const form of [el("login"), el("password-form")]) {
  form.addEventListener("submit", () => form.querySelectorAll("[data-reveal]").forEach(hidePassword));
}
el("open-password").addEventListener("click", () => {
  message("password-message", "");
  el("password-dialog").showModal();
});
el("cancel-password").addEventListener("click", () => el("password-dialog").close());
el("password-dialog").addEventListener("close", () => {
  el("password-form").reset();
  el("password-form").querySelectorAll("[data-reveal]").forEach(hidePassword);
});
el("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget?.querySelector("button[type=submit]");
  if (button.disabled) return;
  const payload = {current: el("current-password").value, new: el("new-password").value};
  el("current-password").value = "";
  el("new-password").value = "";
  button.disabled = true;
  el("cancel-password").disabled = true;
  try {
    const result = await request("/api/password", payload);
    el("password-dialog").close();
    message("action-message", result.message);
  } catch (error) {
    message("password-message", error.message, true);
  } finally {
    button.disabled = false;
    el("cancel-password").disabled = false;
  }
});
el("password-dialog").addEventListener("cancel", (event) => {
  if (el("cancel-password").disabled) event.preventDefault();
});

for (const eventName of ["pointerdown", "keydown", "wheel"]) {
  document.addEventListener(eventName, (event) => {
    if (!signedIn || !event.isTrusted || performance.now() - lastTouch < 5000) return;
    lastTouch = performance.now();
    request("/api/touch", {}).catch(() => {});
  }, {passive: true});
}

const dayFormat = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"});
const fullDayFormat = new Intl.DateTimeFormat(undefined, {weekday: "long", month: "short", day: "numeric", year: "numeric", timeZone: "UTC"});
const games = {
  "robloxplayerbeta.exe": "Roblox", "robloxplayer.exe": "Roblox",
  "minecraft.windows.exe": "Minecraft", "minecraft.exe": "Minecraft",
  "geometrydash.exe": "Geometry Dash", "rainbowsix.exe": "Rainbow Six Siege",
  "rainbowsix_vulkan.exe": "Rainbow Six Siege", "rainbowsix_dx11.exe": "Rainbow Six Siege",
};
const appLabels = {
  ...games, "minecraftlauncher.exe": "Minecraft Launcher", "explorer.exe": "Windows Explorer",
  "firefox.exe": "Firefox", "discord.exe": "Discord", "whatsapp.exe": "WhatsApp",
  "steam.exe": "Steam", "spotify.exe": "Spotify", "vlc.exe": "VLC",
};

function prettyTime(seconds, compact = false) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remainder = seconds % 60;
  const units = compact ? ["h", "m", "s"] : [" h", " min", " sec"];
  return [hours, minutes, remainder].map((value, index) => value && value + units[index])
    .filter(Boolean).join(" ") || "0" + units[2];
}

function counted(number, label) {
  return number + " " + label + (number === 1 ? "" : "s");
}

function displayDay(day, format = dayFormat) {
  return format.format(new Date(day + "T12:00:00Z"));
}

function friendlyApp(name) {
  return appLabels[name.toLowerCase()] || name.replace(/\.exe$/i, "") || "Unnamed app";
}

function make(tag, content, className) {
  const element = document.createElement(tag);
  if (content !== undefined) element.textContent = content;
  if (className) element.className = className;
  return element;
}

function renderPeriods(id, periods) {
  const container = el(id);
  container.replaceChildren();
  if (!periods.length) {
    container.append(make("p", "No periods recorded.", "report-muted"));
    return;
  }
  let previousDay;
  let list;
  for (const period of periods) {
    const day = period.start.slice(0, 10);
    const endDay = period.end.slice(0, 10);
    if (day !== previousDay) {
      list = make("ul", undefined, "period-rows");
      container.append(make("h4", displayDay(day)), list);
      previousDay = day;
    }
    const start = period.start.slice(11, 19);
    const end = period.end.slice(11, 19) + (endDay === day ? "" : " · " + displayDay(endDay));
    const row = make("li");
    row.append(make("span", start + " – " + end), make("strong", prettyTime(period.seconds)));
    list.append(row);
  }
}

function scaleFor(max) {
  const unit = max <= 60 ? 15 : max <= 600 ? 60 : max <= 3600 ? 600 : 1800;
  return Math.max(unit, Math.ceil(max / unit) * unit);
}

function makeMeter(value, max) {
  const meter = make("meter");
  meter.setAttribute("aria-hidden", "true");
  meter.max = max;
  meter.value = value;
  return meter;
}

function selectReportDay(day) {
  activeReportDay = day;
  const selected = latestStats.daily.find((entry) => entry.date === day);
  if (!selected) {
    el("stats-day-detail").textContent = "";
    return;
  }
  const periods = latestStats.chunks.filter((period) => period.start.slice(0, 10) <= day && period.end.slice(0, 10) >= day);
  const idle = latestStats.afk.filter((period) => period.start.slice(0, 10) <= day && period.end.slice(0, 10) >= day);
  el("stats-day-detail").textContent = displayDay(day, fullDayFormat) + " · " + prettyTime(selected.seconds)
    + " active · " + counted(periods.length, "activity period") + " · " + counted(idle.length, "idle period");
  for (const button of el("stats-chart").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.day === day));
  }
}

function renderCalendar(days) {
  // The server reports a rolling window. Keep the dates in chronological
  // order and align them under fixed headings using the saved PC schedule.
  const daily = [...days].sort((a, b) => a.date.localeCompare(b.date));
  const first = daily[0]?.date;
  const last = daily.at(-1)?.date;
  const order = latestStatus.weekday_order || weekdayOrder(latestStatus.time_zone);
  el("stats-range").textContent = first ? displayDay(first) + " – " + displayDay(last) : "";
  el("stats-weekdays").replaceChildren(...order.map(index => make("span", names[index].slice(0, 3))));
  const chart = el("stats-chart");
  const focusedDay = chart.contains(document.activeElement) ? document.activeElement.dataset.day : null;
  chart.replaceChildren();
  const scale = scaleFor(Math.max(0, ...daily.map((day) => day.seconds)));
  el("stats-scale").textContent = "Scale from 0 to " + prettyTime(scale);
  for (const day of daily) {
    const column = order.indexOf(weekdayIndex(day.date));
    const gap = (column - chart.children.length % 7 + 7) % 7;
    for (let i = 0; i < gap; i++) {
      const blank = make("li");
      blank.setAttribute("aria-hidden", "true");
      chart.append(blank);
    }
    const row = make("li");
    const button = make("button", undefined, "calendar-day");
    button.type = "button";
    button.dataset.day = day.date;
    const date = make("time", String(Number(day.date.slice(-2))));
    date.dateTime = day.date;
    button.title = displayDay(day.date, fullDayFormat) + " · " + prettyTime(day.seconds) + " active";
    button.setAttribute("aria-label", button.title);
    if (day.date === last) button.setAttribute("aria-current", "date");
    button.append(date, makeMeter(day.seconds, scale), make("span", prettyTime(day.seconds, true)));
    button.addEventListener("click", () => selectReportDay(day.date));
    row.append(button);
    chart.append(row);
    if (day.date === focusedDay) button.focus({preventScroll: true});
  }
  selectReportDay(daily.some((day) => day.date === activeReportDay) ? activeReportDay : last);
}

function renderStats(data) {
  const {daily, apps, chunks, afk} = data;
  el("stats-active").textContent = prettyTime(data.active_seconds);
  el("stats-periods").textContent = counted(chunks.length, "activity period");
  el("stats-top-app").textContent = apps.length ? friendlyApp(apps[0].name) : "No app activity";
  el("stats-top-time").textContent = apps.length ? prettyTime(apps[0].seconds) : "";
  el("stats-afk").textContent = prettyTime(data.afk_seconds);
  el("stats-idle-count").textContent = counted(afk.length, "idle period");
  const granted = data.granted_seconds ?? data.granted_minutes * 60;
  el("stats-minutes").textContent = (granted % 60 ? prettyTime(granted) : granted / 60 + " min") + " added";
  el("stats-actions").textContent = counted(data.grants, "grant") + " · " + counted(data.pauses, "pause") + " until midnight";
  renderCalendar(daily);
  const appList = el("stats-apps");
  const expanded = new Set(Array.from(appList.querySelectorAll("details[open]"), (entry) => entry.dataset.app));
  appList.replaceChildren();
  if (!apps.length) appList.append(make("li", "No app activity recorded.", "report-muted"));
  for (const app of apps) {
    const item = make("li");
    const details = make("details", undefined, "app-detail");
    details.dataset.app = app.name;
    details.open = expanded.has(app.name);
    const caption = make("summary");
    caption.append(make("span", friendlyApp(app.name)), make("strong", prettyTime(app.seconds)));
    details.append(caption, make("p", app.name, "report-muted"));
    item.append(details, makeMeter(app.seconds, Math.max(1, data.active_seconds)));
    appList.append(item);
  }

  renderPeriods("stats-chunks", chunks);
  renderPeriods("stats-afk-events", afk);
  el("stats-report").hidden = false;
}

async function loadStats() {
  const panel = el("usage-statistics");
  if (!signedIn || !panel.open) return;
  const version = ++statsVersion;
  const retry = el("retry-stats");
  retry.disabled = true;
  if (!latestStats) message("stats-message", "Loading usage…");
  try {
    const days = el("stats-days").value;
    const data = await request("/api/stats?days=" + days);
    if (!signedIn || !panel.open || version !== statsVersion) return;
    latestStats = data;
    renderStats(data);
    el("stats-updated").textContent = "Last refreshed " + new Intl.DateTimeFormat(undefined, {
      dateStyle: "short", timeStyle: "short",
    }).format(new Date());
    message("stats-message", data.chunks.length || data.afk.length || data.grants || data.pauses
      ? "" : "No usage recorded for this period.");
    retry.hidden = true;
  } catch {
    if (!signedIn || !panel.open || version !== statsVersion) return;
    message("stats-message", latestStats ? "Couldn’t refresh usage. Showing the last successful report."
      : "Couldn’t load usage. Try again.", true);
    retry.hidden = false;
  } finally {
    if (version === statsVersion) retry.disabled = false;
  }
}

el("stats-days").addEventListener("change", loadStats);
el("usage-statistics").addEventListener("toggle", loadStats);
el("retry-stats").addEventListener("click", loadStats);
window.addEventListener("blur", () => document.querySelectorAll("[data-reveal]").forEach(hidePassword));

async function playSplash() {
  const splash = el("splash");
  const logo = splash.querySelector("img");
  const finish = () => {
    splash.hidden = true;
    document.body.classList.remove("opening");
  };
  const showStill = async () => {
    logo.classList.add("visible");
    await new Promise((resolve) => setTimeout(resolve, 1000));
  };
  const deadline = setTimeout(finish, 8000);
  try {
    await logo.decode();
    if (splash.hidden) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      await showStill();
      return;
    }
    // Allow each Lottie track to carry its own timing and outgoing/incoming
    // tangents. Both animations start on the same browser timeline tick.
    const response = await fetch("/splash.json", {signal: AbortSignal.timeout(2000)});
    if (!response.ok) throw new Error("Splash animation unavailable.");
    const composition = await response.json();
    if (splash.hidden) return;
    const layer = composition.layers[0];
    const duration = (composition.op - composition.ip) / composition.fr * 1000;
    const scales = layer.ks.s.k;
    const finalScale = scales.at(-1).s[0];
    function animateTrack(track, style) {
      const frames = track.map(({t, s, o, i}) => ({
        offset: (t - composition.ip) / (composition.op - composition.ip),
        ...style(s[0]),
        easing: o && i ? `cubic-bezier(${o.x[0]}, ${o.y[0]}, ${i.x[0]}, ${i.y[0]})` : "linear",
      }));
      return logo.animate(frames, {duration, fill: "forwards"}).finished;
    }
    await Promise.all([
      animateTrack(scales, value => ({transform: `scale(${value / finalScale})`})),
      animateTrack(layer.ks.o.k, value => ({opacity: value / 100})),
    ]);
  } catch {
    if (!splash.hidden) await showStill();
  } finally {
    clearTimeout(deadline);
    finish();
  }
}

playSplash();
(async () => {
  try {
    const data = await request("/api/status");
    session(true);
    render(data);
  } catch (error) {
    if (signedIn) showStatus("error", "Unable to load status", error.message);
  }
  setInterval(refresh, 2000);
  setInterval(loadStats, 30000);
})();
