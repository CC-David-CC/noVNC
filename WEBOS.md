# WebOS Remote Desktop

This independent app uses the upstream noVNC v1.7.0 source and its bundled
decoders. The WebOS window owns one RFB connection. The Linux X11 guest runs
independently of this viewer.

Import `mount` from `app.mjs`. It returns the window element and an
idempotent dispose function synchronously. The optional
`host.remoteDesktop.openChannel(target, {mode, signal})` supplies a new binary
WebSocket for noVNC. On WebOS the viewer requests the signed-in account's
destinations. The owner sees **llm-49 → Share monitor**. The assigned
workspace account sees **llm-79 → My workspace**. Each window owns its selection.
The host must hand it to the viewer before any RFB bytes
can arrive. Closing the view cancels a pending connection and disconnects
the active viewer. A host without this capability displays an unavailable state.

**Native pixels** uses the browser's display density. The private workspace
adjusts its resolution when the window changes size. The shared monitor
keeps its own resolution and scales down to fit a smaller window. Choose
**Fit window** to fill the available space at the browser's CSS scale.

The relay binds each single-use ticket to the account's stable subject,
session and configured connector. Each destination admits one connection at
a time. The monitor and the workspace can run concurrently. The gateway
checks session validity before opening the socket and while forwarding data.

## Linux workspace

The host service runs XFCE under a dedicated unprivileged account. Install
`host/workspace-session` at `/usr/local/libexec/webos-rd-workspace-session`
and `host/webos-rd-workspace.service` as a system unit. It requires XFCE,
TigerVNC's standalone server, xauth, xdpyinfo and dbus-run-session. systemd
creates its private runtime directory and persistent home. Disconnecting the
browser leaves the virtual desktop running.

The connector uses a separately pinned SSH host key and a dedicated SSH
identity. Its authorized key is restricted to the relay host and a forced
`socat STDIO UNIX-CONNECT:/run/webos-rd-workspace/rfb.sock` command. The
private VNC socket is accessible to the workspace account. Keep the SSH
login home and authorized keys root-owned, and store editable files in
`/var/lib/webos-rd-workspace`.

The existing monitor profile accepts an optional `workspace` object with
`subject` and `command`. Use the registered workspace account's stable
subject and the absolute path of the fixed SSH connector. Site configuration,
SSH private keys and account data stay on the hosts.

Upstream licensing and attribution are in `LICENSE.txt`.
