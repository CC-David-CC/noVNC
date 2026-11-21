# WebOS Remote Desktop

This independent app uses the upstream noVNC v1.7.0 source and its bundled
decoders. The WebOS window owns one RFB connection. The Linux X11 guest runs
independently of this viewer.

Import `mount` from `app.mjs`. It returns the window element and an
idempotent dispose function synchronously. The optional
`host.remoteDesktop.openChannel(target, {mode, signal})` supplies a new binary
WebSocket for noVNC. The named targets are R730, llm-49, llm-79 and llm-60. Each new window defaults to **Share monitor** (`monitor`). Choose **My workspace**
(`workspace`) to request a separate session. Each window owns its selection.
The host must hand it to the viewer before any RFB bytes
can arrive. Closing the view cancels a pending connection and disconnects
the active viewer. A host without this capability displays an unavailable state.

The production relay must authenticate the WebOS session, authorize the owner
by stable subject, and bind the connection to the configured target and selected session mode. The
viewer accepts no user-entered destination. VNC credentials requested by the
remote machine are separate from WebOS account authorization.

The WebOS production relay and the four graphical sessions still require integration
and verification. Upstream licensing and attribution are in `LICENSE.txt`.
