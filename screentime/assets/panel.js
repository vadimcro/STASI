"use strict";

const call = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="panel-token"]').content;
const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const fullNames = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const states = {
  active: "Counting active time",
  afk: "Paused · AFK",
  gpu_idle: "Paused · no GPU activity for the foreground app",
  exempt: "Paused · exempt app",
  outside_hours: "Outside allowed hours",
  allowance_used: "Daily allowance used",
  signal_unavailable: "Activity signal unavailable",
};
const statusText = "The trial tracks activity and shows warnings only.";
let schedule = null;
let selected = 0;

function duration(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const rest = String(seconds % 60).padStart(2, "0");
  return hours + ":" + String(minutes).padStart(2, "0") + ":" + rest;
}

function clock(minutes) {
  return String(Math.floor(minutes / 60)).padStart(2, "0") + ":" + String(minutes % 60).padStart(2, "0");
}

function minutes(time) {
  if (!time) return null;
  const [hours, mins] = time.split(":").map(Number);
  return hours * 60 + mins;
}

function takeEdits() {
  const allowance = call("allowance").value;
  schedule[selected] = {
    start: minutes(call("start").value),
    end: call("midnight").checked ? 1440 : minutes(call("end").value),
    allowance: allowance === "" ? null : Number(allowance),
    mode: call("mode").value,
  };
}

function setDay(index) {
  selected = index;
  const row = schedule[index];
  call("start").value = row.start === null ? "" : clock(row.start);
  call("end").value = row.end === 1440 || row.end === null ? "" : clock(row.end);
  call("midnight").checked = row.end === 1440;
  call("end").disabled = row.end === 1440;
  call("allowance").value = row.allowance === null ? "" : row.allowance;
  call("mode").value = row.mode;
  Array.from(call("days").children).forEach((button, day) => {
    button.setAttribute("aria-pressed", String(index === day));
  });
}

function setupDays(state) {
  schedule = state.schedule;
  names.forEach((name, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.setAttribute("aria-label", fullNames[index]);
    button.addEventListener("click", () => {
      takeEdits();
      setDay(index);
    });
    call("days").append(button);
  });
  setDay(state.reading?.weekday ?? (new Date().getDay() + 6) % 7);
  call("save").disabled = false;
}

function health(message, error) {
  call("health").textContent = message;
  call("health").classList.toggle("error", error);
}

function feedback(message, error = false) {
  call("feedback").textContent = message;
  call("feedback").classList.toggle("error", error);
}

function render(state) {
  if (!schedule) setupDays(state);
  health(state.storage_error || statusText, Boolean(state.storage_error));
  const reading = state.reading;
  if (!reading) return;
  const allowance = state.schedule[reading.weekday].allowance;
  call("remaining").textContent = duration(reading.remaining);
  call("used").textContent = Math.floor(reading.used / 60) + " of " + allowance + " active minutes used";
  call("budget").max = Math.max(1, allowance * 60);
  call("budget").value = reading.remaining;
  call("activity").textContent = states[reading.state];
  call("foreground").textContent = reading.foreground || "—";
  call("keyboard").textContent = reading.keyboard_recent ? "Recent" : "Idle";
  call("mouse").textContent = reading.mouse_recent ? "Recent" : "Idle";
  call("gpu").textContent = reading.gpu === null ? "Unavailable" : reading.gpu.toFixed(1) + "%";
}

async function request(path, body) {
  const options = { signal: AbortSignal.timeout(5000) };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-Panel-Token": token };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The local monitor could not complete the request.");
  return data;
}

async function refresh() {
  try {
    render(await request("/api/state"));
  } catch {
    health("Connection to the local monitor lost. Retrying…", true);
  } finally {
    setTimeout(refresh, 1000);
  }
}

call("midnight").addEventListener("change", () => {
  call("end").disabled = call("midnight").checked;
});

call("schedule").addEventListener("submit", async (event) => {
  event.preventDefault();
  takeEdits();
  const index = schedule.findIndex((row) =>
    row.start === null || row.end === null || row.allowance === null || row.start >= row.end
  );
  if (index !== -1) {
    setDay(index);
    feedback(fullNames[index] + " needs valid hours and an allowance.", true);
    return;
  }
  call("save").disabled = true;
  try {
    render(await request("/api/schedule", schedule));
    feedback("Schedule saved.");
  } catch (error) {
    feedback(error.message, true);
  } finally {
    call("save").disabled = false;
  }
});

call("preview").addEventListener("click", async () => {
  try {
    render(await request("/api/preview", {}));
    feedback("Warning appears in 5 seconds. Switch to a game or another window now.");
  } catch (error) {
    feedback(error.message, true);
  }
});

refresh();
