# Sifris Public preview

The preview is a separate service. The root Dockerfile, root Railway configuration and existing relay serve other purposes. Keep the account database, host name and model independent of the local trial and the paid service.

## What runs

One Linux amd64 container runs the signed account API and a loopback-only llama.cpp server. The [Qwen2.5 1.5B Instruct model](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) and [llama.cpp b13385](https://github.com/ggml-org/llama.cpp/releases/tag/b13385) use pinned downloads and SHA-256 checks. Only the API port is public. The service does not need payment, provider, relay or personal keys. Do not share the relay environment with this service.

For a private rehearsal with the matching model and the llama-server binary for this machine, run from a development checkout with dependencies installed.

```sh
.venv/bin/python -m siri.hosted.preview --local "$HOME/.sifris-preview" \
  --binary "$LLAMA_SERVER" --weights "$QWEN_GGUF"
```

Open [the local preview](http://127.0.0.1:18770/public.html). The local command binds only to loopback. With Playwright installed, run `node tests/browser/public-preview.cjs` on disposable state. This creates test accounts.

## Release

1. Confirm the hosting budget before creating paid resources. Use a separate Railway service named `sifris-public` in the existing project. Configure one replica, an HTTPS domain targeting port 8080, `PORT=8080` and a [persistent volume](https://docs.railway.com/volumes/reference) at `/data`. Enable backups. Choose a stable domain before opening registration. Accounts and signatures are bound to this origin.
2. Check that `railway status` shows the intended project. Stage a committed revision from the project root. The staged directory contains only the required code and public assets. Confirm the revision matches the intended release.
3. Deploy to the named service. The model runs in the same container. Never expose port 18771.

```sh
stage="$(mktemp -d)/public"
deploy/public/stage.sh "$stage"
cat "$stage/REVISION"
railway up "$stage" --path-as-root --service sifris-public --environment production
```

4. Check `/health` on the HTTPS origin and confirm the response identifies a ready Sifris preview. Visit `/public.html`. Create a test account, get a real answer, check the remaining allowance, save an encrypted backup and sign out. Verify the backup can be restored from another browser after a restart. Check that a guest receives no answers, billing and contributions are absent and the original relay is healthy.
5. Set the GitHub repository variable `SIFRIS_PUBLIC_ORIGIN` to the verified HTTPS origin with no path or trailing slash. Run the **Deploy AI We Own** workflow on main. Verify **Use Sifris Online**, **Sign in** and the old `public.html` link on the live site. Check Local independently. Leaving the variable empty keeps the availability page. A failed readiness check blocks promotion.

## Capacity, privacy and recovery

The defaults are 500 accounts, up to 20 answers per account and 500 total per UTC day. The service has one inference slot. Requests above capacity return a retry message. These caps limit usage. They do not cap the hosting bill. Set provider alerts, monitor memory and storage, apply edge rate limits and review abuse before raising capacity. Do not record request bodies or authorization headers.

To pause new visitors, clear the GitHub variable and rerun the Pages workflow. Existing direct links remain usable until the service is stopped. For an incident, also suspend the preview service, preserve the volume and inspect health and model holds. Roll back to a known good image with the same origin and volume. Never replace a populated database with a blank volume. Account passphrases remain with users.
