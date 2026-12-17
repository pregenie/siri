#!/usr/bin/env node
"use strict";
// Local, observation-only adapter for an approved append-only record. No device
// commands, model scripts, URLs, credentials, or network service are accepted.
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const I = require("../docs/live/investigation.js");

const hash = (data) => crypto.createHash("sha256").update(data).digest("hex");
function read(file, maxBytes) {
  const stat = fs.lstatSync(file);
  if (!stat.isFile() || stat.size > maxBytes) throw Error("Use a regular local file within the size limit.");
  const bytes = fs.readFileSync(file);
  if (bytes.length > maxBytes) throw Error("File grew beyond limit.");
  return bytes;
}
function consume(s, bytes, at = Date.now()) {
  const cursor = s.feed?.offset ?? 0;
  if (
    !Number.isSafeInteger(cursor) ||
    cursor < 0 ||
    cursor > bytes.length ||
    (s.feed && hash(bytes.subarray(0, cursor)) !== s.feed.prefix)
  )
    throw Error("Previously read evidence changed or disappeared. Review the source.");
  if (s.state !== "Active" || s.binding || s.watch || s.offers?.length)
    throw Error("Use an active study without other connected inputs, pending predictions or source checks.");
  const end = bytes.lastIndexOf(10) + 1;
  if (end < cursor) throw Error("Invalid record boundary.");
  if (s.deadline && s.deadline <= at) return I.tick(s, null, at);
  if (end === cursor) return I.tick(s, null, at);
  // Consume only complete lines. A partial final write stays pending until the next pass.
  let next = s,
    offset = cursor;
  while (offset < end && next.state === "Active") {
    const stop = bytes.indexOf(10, offset);
    if (stop - offset > 16384) throw Error("Observation line exceeds 16 KiB.");
    const row = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(offset, stop)));
    if (
      row?.type !== "observe" ||
      row.version !== s.versions.length ||
      row.study !== s.id ||
      row.channel !== I.current(s).channel
    )
      throw Error("Expected an observation matching the study, evidence kind and test version.");
    next = I.transition(next, row, at);
    offset = stop + 1;
  }
  return { ...next, feed: { offset, prefix: hash(bytes.subarray(0, offset)) } };
}
function publish(directory, s) {
  for (const [name, data] of [
    ["Investigation.json", JSON.stringify(s, null, 2)],
    ["Investigation.md", I.report(s)],
  ]) {
    const file = path.join(directory, name),
      temp = file + ".new";
    fs.writeFileSync(temp, data, { flag: "wx", mode: 0o600 });
    fs.renameSync(temp, file);
  }
  const a = I.assess(s);
  console.log(new Date().toISOString(), s.state, s.cases.length, "cases", a.finding);
}
function run([record, feed, directory, option, ...other]) {
  if (!directory || (option && option !== "--watch") || other.length)
    throw Error(
      "Use node scripts/investigation.cjs Investigation.json observations.jsonl NEW_DIRECTORY [--watch]",
    );
  let s = JSON.parse(read(record, 32 * 1024 * 1024).toString("utf8"));
  if (
    s.schema !== 1 ||
    !Number.isSafeInteger(s.interval) ||
    s.interval < 1 ||
    s.interval > 525600 ||
    !Number.isSafeInteger(s.limit) ||
    s.limit < 1 ||
    s.limit > 1000
  )
    throw Error("Supply a saved investigation with valid limits.");
  const poll = () => consume(s, read(feed, 16 * 1024 * 1024));
  const initial = poll();
  fs.mkdirSync(directory, { mode: 0o700 });
  s = initial;
  publish(directory, s);
  function schedule() {
    if (option !== "--watch" || s.state !== "Active") return;
    const wake = Math.min(s.next, Date.now() + s.interval * 60000);
    setTimeout(
      () => {
        try {
          const next = poll();
          if (s !== next) publish(directory, next);
          s = next;
          schedule();
        } catch (e) {
          fail(e);
        }
      },
      Math.max(1, Math.min(2147483647, wake - Date.now())),
    );
  }
  schedule();
}
function fail(e) {
  console.error(
    "Stopped.",
    e instanceof SyntaxError ? "Check the JSON record at the next observation." : e.message,
  );
  process.exitCode = 1;
}
if (require.main === module) {
  try {
    run(process.argv.slice(2));
  } catch (e) {
    fail(e);
  }
}
module.exports = { consume };
