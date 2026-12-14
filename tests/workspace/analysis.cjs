// Run with node tests/workspace/analysis.cjs. Synthetic signals only.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const analysis = vm.runInNewContext(
  fs.readFileSync(path.join(__dirname, "../../docs/live/analysis.js"), "utf8") + ";SiriAnalysis",
);
const now = 100000,
  car = { kind: "Vehicle", id: "truck", name: "Truck" };
const reading = (name, value, unit = "", age = 0) => ({
  systemId: car.id,
  name,
  unit,
  status: "Manual",
  calibration: "Unknown",
  samples: [{ value, at: now - age }],
});
const rest = {
  ...reading("Speed", 0, "km/h"),
  samples: Array.from({ length: 7 }, (_, i) => ({ value: 0, at: now - (6 - i) * 5000 })),
};
const park = reading("Gear in park", 1),
  brake = reading("Parking brake", 1),
  off = reading("Ignition on", 0);
const moving = reading("Speed", 3, "mph");
const state = (...s) => analysis.state(s, car, now).label;
assert.equal(state(moving), "Moving");
assert.equal(state({ ...moving, samples: [{ value: 3, at: now - 6000 }] }), "Vehicle state unknown");
assert.equal(state(rest), "Stopped · parking uncertain");
assert.equal(state(rest, park), "Likely parked");
assert.equal(state(rest, off, brake), "Likely parked");
assert.equal(state(park), "Vehicle state unknown");
assert.equal(state(rest, brake), "Stopped · parking uncertain");
assert.equal(state({ ...rest, samples: rest.samples.slice(1) }, park), "Temporary stop");
assert.equal(state({ ...rest, samples: rest.samples.filter((_, i) => i !== 4) }, park), "Temporary stop");
assert.equal(state(moving, park), "Conflicting signals");
assert.equal(state(rest, moving), "Conflicting signals");
assert.equal(state(rest, park, reading("Gear in park", 0)), "Conflicting signals");
assert.equal(state(rest, reading("Gear in park", 3)), "Invalid signal");
assert.equal(state({ ...rest, unit: "rpm" }, park), "Speed units uncertain");
for (const bad of [
  { closed: now },
  { calibration: "Expired" },
  { until: now },
  { status: "Stopped" },
  { adapter: "replay" },
  { systemId: "bus" },
  { samples: [{ value: 1, at: now - 15001 }] },
]) {
  assert.equal(state(rest, { ...park, ...bad }), "Stopped · parking uncertain");
}
assert.equal(analysis.resetsStop(rest, { value: 0.9 }), false);
assert.equal(analysis.resetsStop(rest, { value: 0.9, max: 2 }), true);
const motion = {
  ...reading("motion", 0, "m/s²"),
  adapter: "acceleration",
  samples: [
    { at: now - 1000, value: 1 },
    { at: now, value: 0 },
  ],
};
assert.equal(state(rest, park, motion), "Stopped · parking uncertain");
assert.equal(analysis.state([motion], { kind: "General" }, now).label, "Device moving");
car.mark = { label: "Parked", at: now - 1000 };
assert.equal(state(rest), "Parked · reported");
assert.equal(state(moving), "Moving");
car.mark.at = now - 60001;
assert.equal(state(rest), "Stopped · parking uncertain");

const file = {
  name: "prices.csv",
  digest: "a",
  text: "header\n".repeat(4400) + "Freight, $12.10\r\nTax, $7\nFreight, $7.20\n",
};
const refs = (text, question = "What is the total freight in this document?") =>
  analysis.passages({ ...file, text }, question).refs;
const sum = refs(file.text)[0];
assert.equal(sum.kind, "Calculated");
assert.deepEqual(Array.from(sum.lines), [4401, 4403]);
assert.match(sum.quote, /\$19\.30 \(\$12\.10 \+ \$7\.20\)/);
for (const bad of ["Freight: $12\nFreight: €3", "Freight: $12\nFreight total: $12", "Tax: $5\nVAT: $1"]) {
  assert(!refs(bad).some((r) => r.kind === "Calculated"));
}
const scope = {
  systems: [car, { name: "Bus", id: "bus" }],
  files: [file],
  sensors: [rest, { ...moving, systemId: "bus" }, { ...park, retain: "Erase on stop" }],
};
const select = (q, options) => analysis.selectSources(scope, q, options);
assert.equal(select("Capital of Spain?").docs.length, 0);
assert.equal(select("Capital of Spain?").inputs.length, 0);
assert(select("What is the speed?").clarify);
assert.equal(select("What is the speed of the bus?").inputs[0].systemId, "bus");
assert.equal(select("Compare Truck and Bus speed").inputs.length, 2);
assert.equal(select("", { group: "truck", preview: true }).inputs.length, 2);
assert.equal(select("", { group: "truck" }).inputs.length, 1);
scope.files.push({ ...file, name: "budget.csv", digest: "b" });
assert(select("What is total freight in the file?").clarify);
assert(select("What is total freight in prices.csv?").docs.every((r) => r.digest === "a"));
assert.equal(new Set(select("Compare both files").docs.map((r) => r.digest)).size, 2);
assert(analysis.contextFor(refs(file.text)).length <= 4000);
const log = (question, refs = []) => ({
  localAnswer: true,
  question,
  refs,
  parts: [{ kind: "Interpretation", model: "local", text: "answer" }],
});
const room = {
  logs: [
    ...Array.from({ length: 5 }, (_, n) => log(String(n))),
    log("other scope", [sum]),
    { ...log("canceled"), pending: true },
    { ...log("guide"), localAnswer: false },
  ],
};
assert.deepEqual(
  Array.from(analysis.recent(room, []), (t) => t.question),
  ["1", "2", "3", "4"],
);
assert.deepEqual(
  Array.from(analysis.recent(room, [sum]), (t) => t.question),
  ["other scope"],
);
room.memoryStart = room.logs.length;
assert.equal(analysis.recent(room, []).length, 0);
room.logs.push(log("latest"));
room.memory = false;
assert.equal(analysis.recent(room, []).length, 0);
console.log("State, vehicle, evidence isolation, document and chat memory checks passed.");
