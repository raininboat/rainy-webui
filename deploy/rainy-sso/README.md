# Private Chat service

This deploys the existing Rainy Open WebUI data and application behind the fixed Unix socket requested by the gateway. It owns the application launcher, application signing key, historical account discovery and the local service lifecycle. The SSO gateway independently owns the browser identity, session and fixed email mapping.

Stage these files in a verified root-owned directory with mode `0700`. From the administrator SSH session, run `sudo ./install`. For a first cutover, `sudo /usr/local/lib/rainy-sso/webui-control account` prints the existing application account email. Enter that address into `sudo /usr/local/lib/rainy-sso/manage set-chat-email`. The gateway reads its own copy on restart. The application launcher does not read the gateway's authentication state.

Run `sudo /usr/local/lib/rainy-sso/webui-control switch` to transition the Chat service. Its preflight and rollback preserve the existing application data. Run `sudo /usr/local/lib/rainy-sso/webui-control rollback` to restore the previous, SSH-accessible service. The installer writes the local service files and leaves the runtime cutover to this existing control.

## Codex Visualize

The signed Chat wheel enables native Codex Visualize on the registered `rainy-workspace` loopback Open Terminal connection with shared filesystem access. Each turn registers files on the private 32 MiB staging mount. Chat serves the approved snapshot as authenticated JSON for the same saved reply.

Snapshots share a 64 MiB budget across up to 512 files. When a new snapshot needs room, Chat writes it to one temporary file and then removes the oldest snapshots needed to fit the new one. The affected replies remain saved and show how to regenerate their graphs. Capture pauses when the temporary write would leave less than 512 MiB free for Chat. Deleting a reply or chat removes its snapshots after the database commit. Chat periodically reclaims abandoned staging directories and snapshots without a saved card, after a five-minute grace period.

The inline card uses Open WebUI's visualization renderer. The new-tab link opens the same reply. Codex artifacts use a scripts-only opaque iframe, a parent frame restricted to local `data:` documents, and the bundled DOMPurify and Chart.js. Supported fragments use up to 256 KiB of HTML, SVG, CSS and classic inline JavaScript. The existing Chat wheel release controls deployment and rollback.
