#!/usr/bin/env node
// Optional DOM regression tests. Install jsdom separately, then run
//   node tools/check_report.cjs [local-report.json|local-report.html ...]
// With no arguments, run only the built-in synthetic cases. No browser or network.
"use strict";

const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const fs = require("node:fs");
const {spawnSync} = require("node:child_process");
const path = require("node:path");
const {JSDOM} = require("jsdom");

const cwd = path.resolve(__dirname, "..");
function render(report) {
  const setup = report == null ?
    "sys.path.insert(0,'tests'); from test_report import sample; data = sample()" :
    "data = json.load(sys.stdin)";
  const command = "import sys,json; from pintrace.report import render_html; "
    + setup + "; sys.stdout.write(render_html(data))";
  const result = spawnSync(process.env.PYTHON || "python", ["-B", "-X", "utf8", "-c", command], {
    cwd, encoding: "utf8", input: JSON.stringify(report ?? {}), maxBuffer: 64 * 1024 * 1024,
    windowsHide: true,
  });
  if (result.error) throw result.error;
  assert.equal(result.status, 0, result.stderr);
  return result.stdout;
}

const fixture = render();
const trusted = new JSDOM(fixture);
const source = trusted.window.document.querySelector("script:not([type])").textContent;
const example = JSON.parse(trusted.window.document.querySelector("#data").textContent);
trusted.window.close();

function check(html, name, extra) {
  // Never execute scripts from supplied files. Evaluate only the script produced
  // by our own local renderer against inert markup in an isolated jsdom window.
  const dom = new JSDOM(html, {runScripts: "outside-only"});
  const {window} = dom;
  try {
    const doc = window.document;
    const one = selector => doc.querySelector(selector);
    const all = selector => Array.from(doc.querySelectorAll(selector));
    const text = selector => one(selector).textContent;
    const data = JSON.parse(text("#data"));
    const csp = one('meta[http-equiv="Content-Security-Policy"]').content;
    for (const element of all("script:not([type]),style")) {
      const fingerprint = createHash("sha256").update(element.textContent).digest("base64");
      assert.ok(csp.includes("sha256-" + fingerprint));
    }
    const items = data.snapshots || [], checks = data.replay?.checks || [];
    const errors = [];
    window.addEventListener("error", ev => errors.push(ev.message));
    assert.equal(text("script:not([type])"), source, "Regenerate the HTML with the current renderer");
    assert.equal(all("script").length, 2);
    window.eval(source);
    assert.ok(!one("#app").hidden);
    assert.equal(text("h1"), data.title || "原理图连通复核");
    assert.equal(one("[href],[src],[onerror],[onclick],iframe,object"), null);
    const revisions = all("#timeline button"), replays = all("#checks button");
    assert.equal(revisions.length, items.length);
    assert.equal(replays.length, checks.length);
    assert.equal(one("#replay").hidden, !data.replay);
    const active = () => all('button[aria-pressed="true"]');
    const first = items.findIndex(row => row.id === data.summary?.first_fail);
    if (items.length) assert.equal(active()[0], revisions[Math.max(first, 0)]);
    if (data.summary?.last_pass)
      assert.ok(text("noscript").includes("首次失败前最近通过　" + data.summary.last_pass));
    function evidence(item, button) {
      assert.equal(active().length, 1);
      assert.equal(active()[0], button);
      assert.ok(one("#proofTitle .status." + item.state));
      const physical = pin => item.endpoints?.find(e => e.pin === pin)?.physical || pin;
      const steps = item.state === "pass" ? item.path || [] : [];
      assert.deepEqual(all("#proof .edge code").map(e => e.textContent), steps.map(s => s.via_physical || s.via));
      if (steps.length) {
        assert.deepEqual(all("#proof .route .pin code").map(e => e.textContent),
          [steps[0].from_physical || physical(steps[0].from), ...steps.map(s => s.to_physical || physical(s.to))]);
      }
      if (item.state === "fail" && item.islands?.length === 2) {
        assert.deepEqual(all("#proof .bank .pin code").map(e => e.textContent),
          item.islands.map(s => s.physical_pins?.[s.pins.indexOf(s.pin)] || physical(s.pin)));
      }
      if (item.state === "unknown") assert.equal(one("#proof .diagram"), null);
      assert.equal(new Set(all("[id]").map(e => e.id)).size, all("[id]").length);
    }
    items.forEach((row, i) => {
      revisions[i].click();
      evidence(row, revisions[i]);
      assert.ok(text("#proofTitle").includes(row.id));
      for (const e of row.endpoints || []) {
        if (e.physical) assert.ok(text("#proof").includes(e.physical));
      }
      if (row.note) assert.ok(text("#focus").includes(row.note));
      for (const ref of row.change?.replaced || []) {
        assert.ok(text("#proof details:last-child summary").includes("替换"));
        assert.ok(text("#proof details:last-child").includes(ref));
      }
      if (row.state === "fail") {
        let prev = i - 1;
        while (prev >= 0 && items[prev].state !== "pass") prev--;
        if (prev >= 0) {
          const gap = items.slice(prev + 1, i).some(s => s.state === "unknown");
          assert.equal(Boolean(one("#focus .gap-note")), gap);
          assert.ok(text("#focus button").includes(items[prev].id));
          one("#focus button").click();
          evidence(items[prev], revisions[prev]);
          assert.ok(text("#focus button").includes(row.id));
          one("#focus button").click();
          evidence(row, revisions[i]);
        }
      }
    });
    checks.forEach((ch, i) => {
      replays[i].click();
      evidence(ch, replays[i]);
      assert.equal(one("#timeline [aria-pressed=true]"), null);
    });
    for (const buttons of [revisions, replays]) {
      if (buttons.length < 2) continue;
      buttons[0].focus();
      for (const [key, target] of [["End", -1], ["ArrowRight", 0], ["ArrowDown", 1],
                                   ["ArrowUp", 0], ["ArrowLeft", -1], ["Home", 0]]) {
        doc.activeElement.dispatchEvent(new window.KeyboardEvent("keydown", {key, bubbles: true}));
        assert.equal(doc.activeElement, buttons.at(target));
        assert.equal(active()[0], buttons.at(target));
      }
    }
    if (extra) extra({one, all, text, revisions, replays});
    assert.deepEqual(errors, []);
    assert.equal(one("[href],[src],[onerror],[onclick],iframe,object"), null);
    console.log("OK  %s  (%d snapshots, %d replay checks)", name, items.length, checks.length);
  } finally {
    window.close();
  }
}

check(fixture, "parallel branches", ({one, all, text, revisions, replays}) => {
  assert.deepEqual(all("#summary dd").map(e => e.textContent), ["v3", "v3", "v4、v8", "v5"]);
  assert.ok(text("#replay").includes("任一项均恢复"));
  assert.deepEqual(all("#checks small").map(e => e.textContent), ["经 JP1 桥接", "经 JP2 桥接"]);
  revisions[2].click();
  assert.ok(text(".broken").includes("JP1"));
  assert.ok(text("#proof details:last-child summary").includes("移除 JP1、JP2"));
  one("#focus button").click();
  assert.ok(text("#proofTitle").includes("v2"));
  assert.ok(text("#proof").includes("连接分区相同"));
  assert.ok(text("#proof details:last-child summary").includes("SRC → IN"));
  assert.ok(text("#proof").includes("SRC"));
  for (const idx of [1, 2]) {
    replays[idx].click();
    assert.equal(all(".edge code")[1].textContent, "JP" + idx);
    assert.equal(one(".broken"), null);
    one("#focus button").click();
    assert.equal(revisions[2].getAttribute("aria-pressed"), "true");
  }
});

const physical = structuredClone(example);
const [into, bridge, out] = physical.snapshots[1].path;
into.to_physical = "LK9.1";
Object.assign(bridge, {from_physical: "LK9.1", to_physical: "LK9.2", via_physical: "LK9"});
out.from_physical = "LK9.2";
physical.snapshots[1].change.replaced = ["R9"];
const bank = physical.snapshots[2].islands[0];
Object.assign(bank, {pins: ["J1.01", "R1.2"], count: 2, physical_pins: ["P7.01", "R9.2"]});
physical.replay.checks[1].path = [into, bridge, out];
check(render(physical), "physical path and replaced component", ({text, revisions, all}) => {
  revisions[1].click();
  assert.ok(text("#proof details:first-of-type").includes("规范 JP1.1"));
  assert.ok(text("#proof details:last-child summary").includes("替换 R9"));
  assert.ok(text("#proof details:last-child summary").includes("连接分区相同"));
  assert.equal(all("#checks small")[0].textContent, "经 LK9 桥接");
  revisions[2].click();
  assert.ok(text("#proof details:first-of-type").includes("P7.01、R9.2"));
  assert.ok(text("#proof details:first-of-type").includes("J1.01、R1.2"));
});

const gap = structuredClone(example);
gap.snapshots = gap.snapshots.slice(3, 6);
const marker = '</script><img src=x onerror="bad()"><&>\u2028\u2029';
gap.title = gap.snapshots[0].note = marker;
gap.snapshots[0].path[0].via = "网".repeat(1024);
gap.snapshots[0].endpoints[0].net = gap.snapshots[0].path[0].via;
gap.replay = null;
gap.metrics = null;
gap.summary = {...gap.summary, first_fail: "v6", first_break: null, first_is_exact: false,
  restored: [], last_pass: "v4"};
check(render(gap), "gap and unsafe text", ({one, all, text, revisions}) => {
  assert.equal(all("#summary dd")[1].textContent, "无");
  assert.ok(!one("#limits").hidden);
  assert.ok(text("#limits").includes("无法确定"));
  revisions[0].click();
  assert.ok(text("#focus").includes(marker));
  assert.equal(one("img"), null);
  assert.equal(text(".edge code"), "网".repeat(1024));
  assert.equal(text(".originals .ellipsis"), "网".repeat(1024));
  assert.ok(text("#proof details:last-child").includes("网".repeat(1024)));
});

const later = structuredClone(gap);
later.snapshots.push(...[7, 8].map(i => ({...example.snapshots[i === 7 ? 3 : 2], id: "v" + i})));
later.summary.first_break = "v8";
later.summary.restored = ["v7"];
check(render(later), "first observed failure earlier than confirmed transition", ({all, revisions, text}) => {
  assert.deepEqual(all("#summary dd").map(e => e.textContent), ["v6", "v8", "v7", "v5"]);
  revisions[2].click();
  assert.ok(text("#focus button").includes("v4"));
});

const uncertain = structuredClone(example);
uncertain.replay.state = "inconclusive";
uncertain.replay.reason = "一次单项撤回证据不足";
uncertain.replay.checks[2] = {...example.snapshots[4], omit: "g02"};
check(render(uncertain), "uncertain single rollback", ({text, replays, one}) => {
  assert.ok(!text("#replay").includes("任一项均恢复"));
  assert.ok(text("#replay").includes("证据不足"));
  replays[2].click();
  assert.ok(one("#proofTitle .unknown"));
});

check(render({...example, replay: {state: "unavailable", reason: "基准不可用"}}),
  "unavailable replay", ({text}) => assert.ok(text("#replay").includes("基准不可用")));
check(render({snapshots: [{id: "01", state: "unknown", reason: null}], summary: null}),
  "unknown without optional fields");
check(render({}), "empty");

for (const file of process.argv.slice(2)) {
  const raw = fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "");
  check(file.toLowerCase().endsWith(".json") ? render(JSON.parse(raw)) : raw, path.basename(file));
}
