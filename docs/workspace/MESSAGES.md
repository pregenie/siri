# Private messages and dictation

**Messages** is an experimental, one-to-one text service on the signed SIRI node. **Chat** is the separate AI workspace. Both composers can take English dictation. Each recording produces an editable draft. Press **Send** yourself after reviewing the text.

## Start a conversation

1. Start a configured node with `.venv/bin/siri start` and open [the node workspace](http://127.0.0.1:8420/) on that computer. The standalone site and the personal workspace on port 8421 support local AI and dictation only.
2. Each person unlocks their own **My SIRI ID** in their own browser profile. Complete [independent workspace verification](LOCAL_WORKSPACE_AND_NETWORK.md#what-opens-the-network) with the operator. The ledger must approve the current build. An owner enables **Exchange private messages with approved contacts** in **Devices & permissions → Edit permissions** and confirms with the device passphrase. This opt-in grant is separate from sharing readings, spending and node AI access.
3. In **Messages**, select **Invite a contact**, choose a local label and download the signed invitation. Give the intended person the file. Compare the six groups of characters in person or over a separate trusted call. The file contains public keys and ledger information. Keep the comparison code separate from the file.
4. The recipient selects **Open signed file**, chooses their own private label, enters the code and approves. They return the signed reply file and read its new code to the inviter independently. The inviter imports that reply and verifies its code. If either check fails, stop and confirm the other device. Files expire after one day.
5. Open the contact. The first confirmation from the remote person is their reply in the conversation. A queued message can still expire or be dropped before the other person sees it. There are no read receipts.

The open, visible conversation checks for new messages every 12 seconds. **Check messages** retries immediately. An unsent item stays in the encrypted outbox through reload. Reopen the conversation to resume retries. **Queued** means a mailbox accepted the ciphertext. Uncollected items expire seven days after composition. Expired queue rows are purged on the next mailbox operation. There are no background notifications.

**Contact → Block contact** stops future exchanges with that device key and discards unsent items after confirmation. It preserves local history. Previously queued or copied messages may remain elsewhere. A new device key requires a new invitation. Removing the device grant stops new signed operations.

## Use your voice

If SIRI detects a microphone and Web Audio worklet support, a microphone button appears by Send. For a device the browser has yet to reveal, use **Sensors** to check access. Connect the microphone, check site permissions and refresh detection if needed. Stop any separate microphone sensor session before dictating.

The first tap offers **Import speech files** if Whisper Tiny English is missing. Select the ten speech and runtime files listed in the [asset manifest](../live/assets.json) together. The shared pack manager checks sizes and SHA-256 values and applies your existing storage budget. Each browser profile and origin has its own model cache. Importing files does not start recording.

Tap the microphone, speak and pause for about a second, or press stop. Capture is limited to 20 seconds per turn. Hiding the page, closing the conversation, locking or switching away cancels the active capture. The browser processes the samples with the existing Live audio worklet and speech worker. Dictation does not upload audio, create a sensor report, or add audio to chat history. A transcript can be wrong. Edit the text before sending. Drafts in guest AI chat follow that workspace's unencrypted guest storage rules.

**Help with draft → Rewrite locally** sends only the current draft to an available on-device browser model. The proposed text stays separate until **Use suggestion**. No private message is automatically passed to AI, treated as verified evidence or executed as a command.

## Operator setup

Two independently admitted profiles on the same node use its own database. Different nodes need a configured direct path or a common message relay. Each node uses its own ledger identifier, shown in My SIRI ID. Configure [verified system sessions and admissions](LOCAL_WORKSPACE_AND_NETWORK.md#operator-setup) before enabling any route. The message transport accepts literal IPv4 or IPv6 origins. Use HTTPS with a valid IP certificate outside loopback. A contact file cannot select a server. No DNS lookup is needed for configured message routes. The hosted app, model distribution and unrelated services can still depend on DNS.

- **Direct delivery.** On the receiving node, `siri node pair-code --messages-only` creates a single-use challenge restricted to `messages:deliver`. Use the existing TLS pairing process to issue the token for the sending node. Verify the receiving `device` and outbound `node` admissions for this credential. On the sender, point `SIRI_MESSAGE_ROUTES` at a JSON file mapping the recipient's 32-character ledger ID to its exact origin. Store the credential under that origin in the private `SIRI_NETWORK_SESSIONS` file. Repeat in the other direction for replies.
- **Optional fallback.** Set `SIRI_MESSAGE_RELAY_DB` on the relay to a dedicated persistent SIRI database URL in protected storage. The message endpoints are disabled without it. Each participant node needs a distinct expiring relay login whose mailbox is its own ledger ID. Verify the `mailbox` and `relay` admissions and set `SIRI_MESSAGE_RELAY` on both nodes to the same verified relay origin. Run the existing `siri relay start` service with the appropriate TLS front end. The node tries direct delivery first, then the configured relay. No public relays are selected automatically.
- **Limits.** Each message accepts up to 2,000 UTF-16 code units and must fit the encrypted packet limit. Each conversation can hold 64 unsent items locally. Mailboxes accept up to 128 outstanding messages per direction and 1,024 per sending ledger. Each store caps queued items and temporary duplicate receipts together at 20,000. Full queues report a retryable error.

## Security and recovery

The browser verifies device signatures and the matching invitation challenge. Each contact gets separate signing keys and a one-to-one Olm session. The browser persists the updated ratchet and encrypted outbox together before transmission. It acknowledges incoming items only after saving the new state. Existing device sessions, grants, independent participation checks and revocations remain in force. The comparison authenticates control of a device, without certifying a person's identity or the truth of a message.

The node can see contact bindings. A relay can see ledger IDs, pair-specific routing keys, traffic timing, sizes and network addresses. Only the endpoints should have plaintext. A compromised endpoint, malicious client update, screenshots and user-made copies remain risks. This integration has not had an independent security audit.

History, drafts and session state use a separate AES-GCM encrypted IndexedDB record under the unlocked workspace key. Message data is excluded from AI search, training, general private-data archives and owner recovery kits. Losing this browser profile or clearing its storage loses the history and session keys. Do not restore an old copy of active ratchet state. The initial service supports one device per conversation endpoint.

## Rebuild and check

The packaged browser module uses [vodozemac](https://github.com/matrix-org/vodozemac) 0.12.0. The adapter, lockfile, notices and build script are under [tools/messages](../../tools/messages/). Normal use needs no Rust installation. Rebuild with Rust 1.100.1, target `wasm32-unknown-unknown` and wasm-bindgen CLI 0.2.130.

```sh
sh tools/messages/build.sh
.venv/bin/python -m pytest tests/test_private_messages.py
.venv/bin/python scripts/check_workspace.py --mode node --script messages
```

Use the [browser harness setup](README.md#repeat-the-checks) for Playwright. Set `BROWSER=firefox` or `BROWSER=webkit` to repeat the messaging test. Chrome also accepts absolute paths for `SIRI_TEST_SPEECH_PACK` and `SIRI_TEST_SPEECH_WAV` to exercise the microphone with a synthetic WAV containing “Hello my friend, I will see you tomorrow” followed by silence. Set `SIRI_TEST_PACK` to the local language pack to exercise draft rewriting in the same test. The harness uses temporary identities and synthetic witnesses. Public-network, physical microphone and owner acceptance are separate checks.
