import { mount as mountViewer } from './app.mjs';

export function mount(host) {
  const subject = host.storage?.signedInSubject?.();
  const remoteDesktop = subject && {
    targets: [['llm-49', 'llm-49']],
    monitorOnly: true,
    async openChannel(target, { mode, signal }) {
      if (target !== 'llm-49' || mode !== 'monitor') throw new Error('This monitor is unavailable.');
      const context = await host.storage.accountFileContext();
      if (!context.valid() || signal.aborted || host.storage.signedInSubject() !== subject) {
        throw new Error('Sign in again to use Remote Desktop.');
      }
      const reply = await context.files.request('monitor-ticket', {
        resource: 'remote-desktop', target, mode,
      });
      if (!context.valid() || signal.aborted || host.storage.signedInSubject() !== subject) {
        throw new Error('The session ended.');
      }
      if (reply.path !== '/remote-desktop-wire' || !/^[A-Za-z0-9_-]{43}$/.test(reply.ticket)) {
        throw new Error('Invalid monitor ticket.');
      }
      const url = new URL(reply.path, location.origin);
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const channel = new WebSocket(url, ['webos-rfb.v1', reply.ticket]);
      signal.addEventListener('abort', () => {
        if (channel.readyState < WebSocket.CLOSING) channel.close();
      }, { once: true });
      return channel;
    },
  };
  return mountViewer({ ...host, remoteDesktop });
}
