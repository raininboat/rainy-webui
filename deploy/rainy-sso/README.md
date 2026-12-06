# Private Chat service

This deploys the existing Rainy Open WebUI data and application behind the fixed Unix socket requested by the gateway. It owns the application launcher, application signing key, historical account discovery and the local service lifecycle. The SSO gateway independently owns the browser identity, session and fixed email mapping.

Stage these files in a verified root-owned directory with mode `0700`. From the administrator SSH session, run `sudo ./install`. For a first cutover, `sudo /usr/local/lib/rainy-sso/webui-control account` prints the existing application account email. Enter that address into `sudo /usr/local/lib/rainy-sso/manage set-chat-email`. The gateway reads its own copy on restart. The application launcher does not read the gateway's authentication state.

Run `sudo /usr/local/lib/rainy-sso/webui-control switch` to transition the Chat service. Its preflight and rollback preserve the existing application data. Run `sudo /usr/local/lib/rainy-sso/webui-control rollback` to restore the previous, SSH-accessible service. The installer writes the local service files and leaves the runtime cutover to this existing control.

## Codex Visualize

The signed Chat release can enable Visualize with an HTTPS hostname dedicated to previews. Route only `/health` and `/v/<grant>` for that exact SNI and HTTP host to `127.0.0.1:17865`, preserving the Host header and response headers. Omit request targets from access logs and disable caching on that route. The preview host has no SSO, terminal, desktop, or Chat upstream. The existing gateway continues authenticating Chat and routing its requests.

The verified Chat installer stages `rainy-codex-preview.service`, its restricted account, and the Chat drop-in. Once DNS, TLS and the preview route are ready, place the three settings below in root-owned `/etc/rainy-sso/codex-visualization.env`. Substitute the hostname provisioned by the administrator.

```ini
CODEX_VISUALIZE_ORIGIN=https://preview.example.net
CODEX_VISUALIZE_SOCKET=/run/rainy-codex-preview/grants.sock
CODEX_VISUALIZE_EXECUTOR_URL=http://127.0.0.1:17861
```

Start the preview with `sudo systemctl enable --now rainy-codex-preview.service`. Verify HTTPS `/health` on the preview host before running the normal signed Chat wheel release. With the updated `webui-switch-runtime` from the release tools, the candidate must pass both the private broker health check through Chat and the public preview health check before activation is recorded. A failed activation triggers the existing restoration of the previous Chat runtime. The preview service can run independently of the restored wheel. Removing the optional environment file and restarting Chat disables preview grants.

The executor setting names the co-located Open Terminal connection, which must share Chat's state filesystem. Each live Codex turn stages new HTML in a private directory under Chat data, outside the terminal's file-browser root. Saved messages keep the identity of the captured snapshot. The preview process receives one snapshot through its Unix socket on each authorization and makes it available for at most two minutes. The sandbox can use inline scripts and the pinned Visualize chart modules. View-only interaction stays in the browser.
