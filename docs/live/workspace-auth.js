"use strict";
// The vault lives here. Only public records and a device signature leave this client.
const signer = (() => {
  const encode = (v) => new TextEncoder().encode(v);
  const hex = (bytes) =>
    Array.from(new Uint8Array(bytes), (x) => x.toString(16).padStart(2, "0")).join("");
  const assert = (ok, msg = "Damaged or unsupported record") => {
    if (!ok) throw Error(msg);
  };
  const unhex = (s, size) => {
    assert(typeof s === "string" && /^(?:[0-9a-f]{2})+$/.test(s) && (!size || s.length === size * 2));
    return Uint8Array.from(s.match(/../g), (x) => parseInt(x, 16));
  };
  const random = (n = 32) => hex(crypto.getRandomValues(new Uint8Array(n)));
  const canonical = (v) => {
    if (Array.isArray(v)) return "[" + v.map(canonical).join(",") + "]";
    if (v && typeof v === "object")
      return (
        "{" +
        Object.keys(v)
          .sort()
          .map((k) => canonical(k) + ":" + canonical(v[k]))
          .join(",") +
        "}"
      );
    assert(typeof v !== "number" || Number.isSafeInteger(v));
    return JSON.stringify(v).replace(
      /[\u007f-\uffff]/g,
      (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
    );
  };
  const digest = async (bytes) => hex(await crypto.subtle.digest("SHA-256", bytes));
  const sha = async (v) => digest(encode(canonical(v)));
  const key = (seed) =>
    crypto.subtle.importKey(
      "pkcs8",
      unhex("302e020100300506032b657004220420" + seed, 48),
      "Ed25519",
      true,
      ["sign"],
    );
  async function pub(seed) {
    const { x } = await crypto.subtle.exportKey("jwk", await key(seed));
    return hex(Uint8Array.from(atob(x.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)));
  }
  async function sign(seed, body) {
    return {
      public: await pub(seed),
      body,
      signature: hex(await crypto.subtle.sign("Ed25519", await key(seed), encode(canonical(body)))),
    };
  }
  async function verify(doc, expected, purpose) {
    assert(doc.public === expected && doc.body.purpose === purpose);
    const k = await crypto.subtle.importKey("raw", unhex(expected, 32), "Ed25519", false, ["verify"]);
    assert(
      await crypto.subtle.verify("Ed25519", k, unhex(doc.signature, 64), encode(canonical(doc.body))),
    );
    return doc.body;
  }
  const suite = "siri.vault.v1.pbkdf2-sha256-600000.aes256gcm";
  async function derive(secret, salt = random(16)) {
    assert([...secret].length >= 12 && [...secret].length <= 1024, "Use 12 to 1024 characters");
    const base = await crypto.subtle.importKey("raw", encode(secret), "PBKDF2", false, ["deriveKey"]);
    return {
      salt,
      key: await crypto.subtle.deriveKey(
        { name: "PBKDF2", hash: "SHA-256", salt: unhex(salt, 16), iterations: 600000 },
        base,
        { name: "AES-GCM", length: 256 },
        false,
        ["encrypt", "decrypt"],
      ),
    };
  }
  function algo(meta) {
    return { name: "AES-GCM", iv: unhex(meta.nonce, 12), additionalData: encode(canonical(meta)) };
  }
  async function seal(data, keys, kind) {
    const meta = { suite, kind, salt: keys.salt, nonce: random(12) };
    return {
      ...meta,
      ciphertext: hex(await crypto.subtle.encrypt(algo(meta), keys.key, encode(JSON.stringify(data)))),
    };
  }
  async function open({ ciphertext, ...meta }, secret, kind) {
    assert(meta.kind === kind && meta.suite === suite && Object.keys(meta).length === 4);
    const keys = await derive(secret, meta.salt);
    try {
      return [await unseal({ ciphertext, ...meta }, keys, kind), keys];
    } catch {
      throw Error("Wrong passphrase or damaged file. Nothing changed.");
    }
  }
  async function unseal({ ciphertext, ...meta }, keys, kind) {
    assert(meta.kind === kind && meta.suite === suite && meta.salt === keys.salt && Object.keys(meta).length === 4);
    const raw = await crypto.subtle.decrypt(algo(meta), keys.key, unhex(ciphertext));
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
  }
  const now = () => Math.trunc(Date.now() / 1000);
  const read = [
    "profile.read",
    "jobs.read",
    "sensors.local",
    "workspace.write",
    "accounts.read",
    "market.read",
  ];
  const grant = (label, audience, scopes = read, days = 30) => ({
    label,
    audience,
    scopes,
    limit: "0",
    expires: now() + 86400 * days,
  });
  async function inspect({ chain, root, device }, expected) {
    assert(chain.length >= 2 && chain.length <= 128);
    let pk = chain[0].body.key,
      genesis = await verify(chain[0], pk, "siri.owner.v1"),
      owner = await sha(genesis),
      state,
      revoked = [];
    assert(
      genesis.algorithm === "Ed25519" && (!expected || expected === owner),
      "Owner fingerprint mismatch",
    );
    for (let epoch = 1; epoch < chain.length; epoch++) {
      state = await verify(chain[epoch], pk, "siri.authority.v1");
      const previous = await sha(chain[epoch - 1]);
      assert(
        state.owner === owner &&
          state.epoch === epoch &&
          state.previous === previous &&
          revoked.every((x) => state.revoked.includes(x)),
      );
      revoked = state.revoked;
      assert(!revoked.some((x) => Object.hasOwn(state.devices, x)));
      if (pk !== state.root) {
        const proof = await verify(state.replacement, state.root, "siri.rotate.v1");
        assert(proof.owner === owner && proof.previous === previous);
        pk = state.root;
      }
    }
    if (root) {
      assert((await pub(root)) === pk);
      await verify(
        await sign(root, { purpose: "siri.restore-check.v1", nonce: random() }),
        pk,
        "siri.restore-check.v1",
      );
    }
    if (device) assert(Object.hasOwn(state.devices, await pub(device)), "Device revoked");
    return state;
  }
  async function advance(profile, devices, remove = [], pending = false, rotate = false) {
    const { root, chain } = profile,
      next = rotate ? random() : root,
      owner = await sha(chain[0].body),
      previous = await sha(chain.at(-1));
    const body = {
      purpose: "siri.authority.v1",
      owner,
      previous,
      epoch: chain.length,
      devices,
      root: await pub(next),
      revoked: [...new Set([...(chain.at(-1).body.revoked || []), ...remove])].sort(),
      pending,
      replacement: rotate ? await sign(next, { purpose: "siri.rotate.v1", owner, previous }) : null,
    };
    const out = { ...profile, root: next, chain: [...chain, await sign(root, body)] };
    await inspect(out);
    return out;
  }
  async function create(label, ledger) {
    const root = random(),
      device = random(),
      genesis = await sign(root, {
        purpose: "siri.owner.v1",
        algorithm: "Ed25519",
        key: await pub(root),
      });
    return advance(
      { label, root, device, verified: false, chain: [genesis] },
      { [await pub(device)]: grant(label, ledger) },
    );
  }
  async function restore(envelope, secret, expected, ledger, checkOnly = false) {
    unhex(expected, 32);
    const [data] = await open(envelope, secret, "owner-kit"),
      state = await inspect(data, expected);
    assert(data.root);
    if (checkOnly) return state;
    const device = random();
    return advance(
      { ...data, device, verified: true },
      { [await pub(device)]: grant(data.label, ledger) },
      Object.keys(state.devices),
      true,
    );
  }
  async function backup({ root, chain, label }, secret) {
    assert(root);
    return seal({ root, chain, label }, await derive(secret), "owner-kit");
  }
  async function command(profile, ledger, session, op, args, signal) {
    const { chain, device } = profile;
    const proof = await sign(device, {
      purpose: "siri.command.v1",
      owner: chain.at(-1).body.owner,
      head: await sha(chain.at(-1)),
      audience: ledger,
      expires: now() + 90,
      nonce: random(18),
      session,
      op,
      args,
    });
    const res = await fetch(op==="node-chat"?"/api/v2/ask":"/api/v2/command", {
      signal,
      method: "POST",
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-SIRI-Workspace": "1" },
      body: JSON.stringify({ chain, proof }),
    });
    if (op==="node-chat") return res;
    const reply = await res.json();
    if (!res.ok) {
      const error = new Error(reply.message || reply.error || "Node unavailable");
      if (res.status >= 400 && res.status < 500 && reply.error) error.denial = reply.error;
      throw error;
    }
    return reply;
  }
  return {
    backup,
    create,
    advance,
    command,
    restore,
    derive,
    open,
    unseal,
    seal,
    sign,
    verify,
    inspect,
    grant,
    sha,
    random,
    pub,
    now,
    digest,
    assert,
  };
})();
