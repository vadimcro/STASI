// Exercise the shipped dashboard's event handlers without a live PC or LAN credentials.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const read = file => fs.readFileSync(__dirname + "/../screentime/assets/" + file, "utf8");
const html = read("parent.html");
const script = read("parent.js");

class Field {
  children = [];
  dataset = {};
  handlers = {};
  classList = {remove() {}, toggle() {}, add() {}};
  value = "";
  setAttribute(key, value) { this[key] = value; }
  addEventListener(key, fn) { this.handlers[key] = fn; }
  focus() {}
  closest() { return this; }
  append(...elements) {
    for (const node of elements) {
      this.children = this.children.filter(child => child !== node);
      node.parentElement = this;
      this.children.push(node);
    }
  }
  replaceChildren(...elements) { this.children = []; this.append(...elements); }
  setCustomValidity(error) { this.error = error; }
  reportValidity() { return !this.error; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  contains(node) { return !!node && (node === this || this.contains(node.parentElement)); }
  querySelectorAll(selector) {
    if (selector === "button") return this.children.flatMap(row => row.children.filter(child => child.type === "button"));
    return [];
  }
}

async function app() {
  const fields = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m => [m[1], new Field()]));
  const logo = {tracks: {}, decode: async () => {}, animate(frames, options) {
    this.tracks[frames[0].transform ? "scale" : "opacity"] = {frames, options};
    return {finished: Promise.resolve()};
  }};
  fields.splash.querySelector = () => logo;
  const data = {used: 3300, remaining: 300, date: "2026-12-20", child_connected: true, state: "active",
    child_name: "Test", time_zone: "Israel Standard Time",
    zones: ["UTC", "Israel Standard Time"], schedule: Array(7).fill({start: 480, end: 1260, allowance: 60, mode: "network_only"})};
  const document = Object.assign(new Field(), {
    body: new Field(), createElement: () => new Field(), getElementById: id => fields[id]
  });
  const env = vm.createContext({
    document, window: new Field(), Option: Field, setTimeout() {}, clearTimeout() {}, setInterval() {},
    AbortSignal, matchMedia: () => ({matches: false}),
    fetch: async path => ({ok: true, json: async () => path === "/splash.json" ? JSON.parse(read("splash.json")) : data})
  });
  vm.runInContext(script, env);
  await new Promise(resolve => setImmediate(resolve));
  return {env, fields, data, logo};
}

test("dashboard starts with a square viewBox per status, four-second splash and one-second still", async () => {
  const {fields, logo} = await app();
  assert.equal(fields.title.textContent, "Test");
  assert.equal(fields.splash.hidden, true);
  for (const [name, {frames, options}] of Object.entries(logo.tracks)) {
    assert.equal(options.duration, 4000);
    const values = Array.from(frames, f => name === "scale" ? Math.round(Number(f.transform.slice(6, -1)) * 100) : f.opacity * 100);
    assert.deepEqual(values, name === "scale" ? [65, 95, 110, 100, 100] : [0, 80, 100, 100]);
    assert.deepEqual(Array.from(frames, f => f.offset * options.duration),
      name === "scale" ? [0, 1500, 2200, 3000, 4000] : [0, 1500, 2200, 4000]);
    // Check continuity of velocity across every key, including the turn and final hold.
    let previousSlope;
    for (let i = 0; i < frames.length - 1; i++) {
      const ease = frames[i].easing;
      const [x1, y1, x2, y2] = ease === "linear" ? [0.25, 0.25, 0.75, 0.75]
        : ease.slice("cubic-bezier(".length, -1).split(",").map(Number);
      assert.ok(0 < x1 && x1 < x2 && x2 < 1 && y1 >= 0 && y1 <= y2 && y2 <= 1);
      const rate = (values[i + 1] - values[i]) / (frames[i + 1].offset - frames[i].offset);
      if (i) assert.ok(Math.abs(rate * y1 / x1 - previousSlope) < .001);
      previousSlope = rate * (1 - y2) / (1 - x2);
    }
  }
  assert.equal(Object.keys(logo.tracks).length, 2);
  assert.equal(html.match(/<svg class="stat-icon" viewBox="0 0 24 24"/g).length, 3);
  assert.match(read("parent.css"), /flex: 0 0 var\(--size\);\s*width: var\(--size\);\s*height: var\(--size\)/);
});

test("weekly and quick actions reject non-digits, pasted line breaks and invalid bounds", async () => {
  const {fields} = await app();
  assert.equal(fields.days.children.length, 7);
  assert.equal(fields.days.children[0].dataset.day, 6);
  const weekly = fields.days.children.map(row => row.children[3].children[0]);
  for (const input of [fields.adjust, fields.restore, ...weekly]) {
    assert.equal(input.inputMode, "numeric");
    assert.ok(input.required);
    for (const bad of ["", "1e2", "1_5", " 15", "-1", "1.0", "+5", "1441", "00001", "١٥"]) {
      input.value = bad;
      input.handlers.input();
      assert.ok(input.error, bad);
    }
    input.handlers.paste({clipboardData: {getData: () => "1\n5"}, preventDefault() {}});
    assert.ok(input.error);
    input.value = "0";
    input.handlers.input();
    assert.equal(!input.error, weekly.includes(input));
    input.value = input === fields.restore ? "120" : "1440";
    input.handlers.input();
    assert.ok(!input.error);
  }
  for (const id of ["add", "subtract", "restore-button"]) {
    fields.adjust.value = "";
    fields.restore.value = "121";
    fields[id].handlers.click();
    assert.ok(!fields.confirm.open);
  }
});

test("confirmations show the amount, estimated balance and restoration policy", async () => {
  const {fields, env, data} = await app();
  fields.adjust.value = "15";
  fields.subtract.handlers.click();
  assert.match(fields["confirm-title"].textContent, /Subtract 15/);
  assert.match(fields["confirm-description"].textContent, /00:05:00.*00:00:00/);
  assert.equal(vm.runInContext("pending.value", env), -15);
  fields.cancel.handlers.click();
  fields.add.handlers.click();
  assert.match(fields["confirm-description"].textContent, /00:20:00/);
  fields.cancel.handlers.click();
  env.render({...data, stopped: true, alerts: ["Test warning"]});
  assert.equal(fields.status.textContent, "Test warning");
  fields.restore.value = "1";
  fields["restore-button"].handlers.click();
  assert.match(fields["confirm-description"].textContent, /Kill Switch/);
  assert.equal(vm.runInContext("pending.value", env), 1);
  env.session(false);
  assert.equal(fields.confirm.open, false);
  assert.equal(fields.dashboard.hidden, true);
});

test("daily activity uses the saved week start and preserves rolling dates, amounts and selection", async () => {
  const {env, fields, data} = await app();
  const chart = fields["stats-chart"];
  const panel = fields["usage-statistics"];
  const weekdays = fields["stats-weekdays"];
  for (const sundayFirst of [true, false]) {
    panel.open = false;
    const zone = sundayFirst ? "Israel Standard Time" : "UTC";
    env.render({...data, time_zone: zone, weekday_order: sundayFirst ? [6, 0, 1, 2, 3, 4, 5] : [0, 1, 2, 3, 4, 5, 6]});
    // An unsaved schedule edit must not alter the report's interpretation.
    fields.zone.value = sundayFirst ? "UTC" : "Israel Standard Time";
    fields.zone.handlers.change();
    panel.open = true;
    for (const length of [3, 7, 14, 30]) {
      for (let start = 0; start < 7; start++) {
        const first = Date.UTC(2026, 11, 27 + start); // Sunday through Saturday across New Year's Day.
        const daily = Array.from({length}, (_, i) => ({
          date: new Date(first + i * 86400000).toISOString().slice(0, 10), seconds: 3661 * (i % 8)
        }));
        const report = {daily: [...daily].reverse(), apps: [], chunks: [], afk: [], active_seconds: 0,
          afk_seconds: 0, grants: 0, granted_seconds: 0, pauses: 0};
        env.fetch = async () => ({ok: true, json: async () => report});
        await env.loadStats();
        assert.equal(fields["stats-message"].textContent, "No usage recorded for this period.");
        assert.equal(weekdays.children.map(x => x.textContent).join(" "),
          sundayFirst ? "Sun Mon Tue Wed Thu Fri Sat" : "Mon Tue Wed Thu Fri Sat Sun");
        const buttons = chart.querySelectorAll("button");
        assert.deepEqual(buttons.map(b => b.dataset.day), daily.map(d => d.date));
        const leading = (start + (sundayFirst ? 0 : 6)) % 7;
        assert.equal(chart.children.length, leading + length);
        buttons.forEach((button, i) => {
          assert.equal(chart.children[leading + i].children[0], button);
          assert.equal(button.children[1].value, daily[i].seconds);
        });
        assert.equal(buttons.at(-1)["aria-current"], "date");
        assert.equal(buttons[1].children[2].textContent, "1h 1m 1s");
        buttons[1].handlers.click();
        assert.match(fields["stats-day-detail"].textContent, /1 h 1 min 1 sec active/);
        await env.loadStats();
        assert.equal(chart.querySelectorAll("button")[1]["aria-pressed"], "true");
      }
    }
  }
});

test("Current Status follows the foreground app and clears stale names", async () => {
  const {env, fields, data} = await app();
  const render = change => env.render({...data, foreground: "RobloxPlayerBeta.exe", ...change});
  assert.match(html, />Current Status</);
  render({});
  assert.equal(fields.activity.textContent, "Counting Active Time");
  assert.equal(fields["current-app"].textContent, "Currently using: 🎮 Roblox");
  render({state: "afk", foreground: "firefox.exe"});
  assert.equal(fields.activity.textContent, "AFK");
  assert.equal(fields["current-app"].textContent, "Foreground app: Firefox");
  render({paused: true, foreground: "other-app.exe"});
  assert.equal(fields.activity.textContent, "Timer paused");
  assert.equal(fields["current-app"].textContent, "Currently using: other-app");
  render({state: "outside_hours", network: "blocked"});
  assert.match(fields.status.textContent, /Internet is cut off/);
  render({network: "error"});
  assert.equal(fields["status-label"].textContent, "Needs attention");
  render({child_connected: false});
  assert.doesNotMatch(fields["current-app"].textContent, /Roblox/);
  render({});
  env.fetch = async () => { throw new Error("disconnected"); };
  await env.refresh();
  assert.equal(fields["current-app"].textContent, "—");
  render({});
  env.session(false);
  assert.equal(fields["current-app"].textContent, "—");
});

test("status strip handles normal, temporary, cutoff, alert and offline states", async () => {
  const {env, fields, data} = await app();
  const strip = fields["status-strip"];
  const label = fields["status-label"];
  assert.equal(label.textContent, "On schedule");
  assert.match(fields.status.textContent, /08:00–21:00/);
  for (const [change, tone, expected] of [
    [{paused: true}, "info", "Restrictions lifted"],
    [{restore_until: 1, stop_after_restore: true}, "info", "Temporary access"],
    [{network: "save_grace"}, "warning", "Time to save"],
    [{stopped: true}, "warning", "Kill Switch active"],
    [{state: "outside_hours"}, "warning", "Outside allowed hours"],
    [{state: "allowance_used"}, "warning", "Daily allowance used"],
    [{state: "outside_hours", verifying_sign_out: true}, "info", "Signing out"],
    [{stopped: true, verifying_sign_out: true, alerts: ["Check the PC."]}, "error", "Needs attention"],
    [{stopped: true, network_error: "An error", alerts: ["Check the PC."]}, "error", "Needs attention"],
  ]) {
    env.render({...data, ...change});
    assert.equal(strip.dataset.tone, tone);
    assert.equal(label.textContent, expected);
    assert.ok(fields["status-symbol"].d);
  }
  assert.equal(fields.status.textContent, "An error Check the PC.");
  env.fetch = async () => {throw new Error("Network error");};
  await env.refresh();
  assert.equal(label.textContent, "Unable to update");
  env.render(data);
  assert.equal(strip.dataset.tone, "normal");
  env.session(false);
  assert.equal(strip.hidden, true);
});
