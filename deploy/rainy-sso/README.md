# Private Chat service

This deploys the existing Rainy Open WebUI data and application behind the fixed Unix socket requested by the gateway. It owns the application launcher, application signing key, historical account discovery and the local service lifecycle. The SSO gateway independently owns the browser identity, session and fixed email mapping.

Stage these files in a verified root-owned directory with mode `0700`. From the administrator SSH session, run `sudo ./install`. For a first cutover, `sudo /usr/local/lib/rainy-sso/webui-control account` prints the existing application account email. Enter that address into `sudo /usr/local/lib/rainy-sso/manage set-chat-email`. The gateway reads its own copy on restart. The application launcher does not read the gateway's authentication state.

Run `sudo /usr/local/lib/rainy-sso/webui-control switch` to transition the Chat service. Its preflight and rollback preserve the existing application data. Run `sudo /usr/local/lib/rainy-sso/webui-control rollback` to restore the previous, SSH-accessible service. The installer writes the local service files and leaves the runtime cutover to this existing control.
