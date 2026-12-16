# Start using Sifris

Sifris helps you ask questions, create drafts, analyze files and monitor readings. It can keep a goal open so you can check later whether your solution worked.

## Choose how you want to start

| I want to… | What to do |
| --- | --- |
| Run Sifris for free on my device | Choose **Download Sifris Free**. Sifris selects instructions for your device. You can change the selection. |
| Try Sifris without creating an account | Choose **Open Sifris Local**. Try **Ask about Sifris** in Examples, attach a CSV, or select Monitor. |
| Use a larger model without installing anything | Choose **Use Sifris Online** where available. Sign in, set your maximum per answer and review the price before you send. |
| Offer help and earn credits | Choose **Earn → View contributions and earnings**. No purchase is required. |

### Install on your device

- **Mac** — For the web app, open the site in Safari and choose **File → Add to Dock**. Open Sifris from the Dock. For an approved desktop download, select the installer for your Mac, open the disk image, drag Sifris to Applications and open it. [Apple’s Mac guide](https://support.apple.com/en-ie/104996)
- **Windows, Linux or Chromebook** — In Chrome, choose the install icon if available or **Cast, save, and share → Install page as app** from the menu. Open Sifris from your apps. If the site offers a desktop package for your system, open the downloaded installer and follow its prompts. [Chrome installation help](https://support.google.com/chrome/answer/9658361)
- **iPhone or iPad** — In Safari, tap Share, then **Add to Home Screen**. If offered, enable **Open as Web App**. Tap Add, then the Sifris icon. [Apple’s iPhone guide](https://support.apple.com/en-az/guide/iphone/iphea86e5236/26/ios/26)
- **Android** — In Chrome, use **Add to Home screen** and select Install when offered. Open Sifris from the home screen. Some browsers offer only a shortcut.

If installation isn’t available, open Local in the browser. Desktop software and a web app have different capabilities. A browser installation does not provide the desktop file decoders or hardware inventory.

### Get the first answer

Ask “What does Sifris stand for?” The built-in guide works without a language model. For general questions, use an available model or choose the free starter AI when offered. The starter model takes about 162 MB of browser storage and works offline after setup. It is a small model for basic tasks. Check important answers against independent evidence.

The website can download the starter model for the current browser and open Sifris in one step. If you installed a separate app on your phone, open that app before adding the model so the files go into its own storage. The desktop package carries its own copy. Choose **Set up the included AI** to enable it locally. For updates, use the workspace reload notice when ready. Export work before removing an app or clearing browser data.

### Earn through voluntary work

The **Earn with Sifris** screen shows your verified credits, individual receipts and available devices. Under **Join the contributor program**, you can request computing work, evidence review or both. This shares only your account key and choice. A request expires after 30 days or you can withdraw it.

Work starts only after eligibility, terms and funding are established. Enrolled devices remain off until you offer one. You can withdraw an offer to stop new assignments. **Contribute evidence** lets you write a separate claim and supporting source without automatically including your chat. Approved work can earn credits after independent acceptance. Trial accounts cannot receive real rewards.

## Operator notes

The download candidates and service are separate. The [service guide](PUBLIC_SERVICE.md) covers approval, billing, release authority and the operator review queue. The [manual build workflow](../../.github/workflows/installers.yml) creates test artifacts. It does not publish anything or change Pages settings.

- **Web package.** From the repository root run `python3 scripts/desktop/website.py artifacts/site --fetch` with a fresh output directory. This verifies the eight pinned runtime and [model files](https://huggingface.co/onnx-community/SmolLM2-135M-Instruct-ONNX), stages first-party chunks and notices, and omits development drafts and private state. Use `--service https://your-qualified-origin` only once that service is operational. Without it the static site explains availability and offers Local. An unbuilt `docs` directory does not include the starter model.
- **Desktop candidates.** Run the build workflow on each native OS. The packaged launcher uses the existing loopback workspace at port 8421 or opens an existing instance. It serves only on this computer. Use **Settings → Quit Sifris Local** to close a packaged server. Before consumer release, verify installation and updates on clean devices, review third-party distribution terms and sign the packages. Apple distribution also requires the applicable notarization checks.
- **Distribution.** Use `python3 scripts/desktop/stage.py INSTALLER DIRECTORY` for a private trial. Approved packages require a separate directory with `--approved-release` after signing and acceptance. Only then pass that directory to the website builder with `--installers`. Never deploy a test directory. Use `SIRI_PUBLIC_DOWNLOADS` to serve a dedicated release directory containing `core` and an optional `catalog.json` on the Python service. Keep it separate from account data. The service exposes that entire directory.
- **Acceptance.** Run `python3 scripts/desktop/check.py --browser` in a packaging environment with Playwright installed. Run `node tests/browser/installer.cjs http://127.0.0.1:PORT/siri/ chromium` against a disposable staged site and repeat with `firefox` and `webkit`. Check the actual download hash, desktop launch, document processing, first offline answer, restart, account history, enrollment withdrawal and an independent paid receipt before opening the corresponding service.

The [Pages workflow](../../.github/workflows/pages.yml) publishes the staged website, verified starter model and existing guides from `main`. The starter files download to a visitor’s browser only on request. The workflow does not include test installers or connect to a trial server. Account requests require a separately configured Python service.
