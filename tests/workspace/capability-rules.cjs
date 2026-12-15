// Test the catalog without running any sensors or installing models.
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const assert = require("node:assert/strict");
const cap = vm.runInNewContext(
  fs.readFileSync(path.join(__dirname, "../../docs/live/capabilities.js"), "utf8") + ";SiriCapabilities",
  { URL, document: { currentScript: { src: "https://siri.invalid/live/capabilities.js" } } },
);
const input = (id, at, end, session = id) => ({
  id,
  session,
  adapter: "manual",
  instrument: "P1",
  site: "inlet",
  name: "Pressure",
  unit: "kPa",
  systemId: "pump",
  retain: "Private history",
  origin: "Reported",
  samples: [19, 20, 20, 21, 20, end].map((value, sequence) => ({ at: at + sequence, sequence, value })),
});
const reading = input("x", 1000, 30);
const mixed = [
  reading,
  input("same", 950, 25),
  input("older", -10, 25),
  { ...reading, id: "location", adapter: "location" },
  { ...reading, id: "preview", retain: "Erase on stop" },
  { ...reading, id: "other", systemId: "different" },
];
const event = cap.freeze({ sensors: mixed }, reading, 5);
assert.equal(event.evidence.length, 2);
assert.equal(event.change.direction, "Above");
assert.throws(() => cap.freeze({ sensors: mixed }, mixed[3], 5));
assert.throws(() => cap.freeze({ sensors: mixed }, mixed[4], 5));
reading.samples[5].value = 2;
assert.equal(event.evidence[0].sample.value, 30);
assert.throws(() => cap.freeze({ sensors: mixed }, reading, 20));
assert.equal(cap.trend(reading.samples, 1), null);
assert.equal(cap.catalog("mic").find((c) => c.id === "speech").input, "live media");
assert(!cap.catalog("other").some((c) => c.id === "speech"));
assert(cap.catalog("other").some((c) => c.id === "changes"));
function observation(i, end, text, session = String(i)) {
  const s = input(String(i), 100 * i, end, session);
  return cap.annotate(cap.freeze({ sensors: [s] }, s, 5), text, "Observed", "guest", 100 * i + 10);
}
const events = [
  observation(1, 10, "Stop"),
  observation(2, 10, "Stop"),
  observation(3, 10, "Stop"),
  observation(4, 30, "Start"),
  observation(5, 30, "Start"),
];
const before = cap.evaluation(events);
const later = cap.evaluation([...events, observation(6, 30, "Start")]);
assert.equal(later.matches, before.matches + 1);
assert.equal(later.baseline, before.baseline);
assert.equal(later.scored, before.scored + 1);
const same = [1, 2, 3].map((i) => observation(i, 10, "Stop", "one"));
assert.equal(cap.evaluation(same).scored, 0);
const revised = cap.annotate(events[4], "incorrect", "Retracted", "guest", 900);
assert.equal(revised.revisions.length, 2);
assert.equal(events[4].revisions.length, 1);
assert.equal(
  cap.evaluation([...events.slice(0, 4), revised, observation(6, 30, "Start")]).scored,
  before.scored,
);
const state = {
  used: 70e6,
  groups: {
    speech: { used: 40e6 },
    vision: { used: 10e6 },
    language: { used: 0, need: 130e6 },
    runtime: { used: 20e6 },
  },
};
assert.throws(() => cap.plan(state, "language", 170, []));
assert.deepEqual([...cap.plan(state, "language", 170, ["speech"])], ["speech"]);
assert.deepEqual([...cap.plan(state, null, 0, ["speech", "vision"])], ["speech", "vision", "runtime"]);
assert.throws(() => cap.plan(state, null, 0, ["speech"]));
console.log("Evidence boundaries, corrections, comparison and pack dependencies passed");
