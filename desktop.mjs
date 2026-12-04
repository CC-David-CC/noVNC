import { mount as mountViewer } from './app.mjs';

export function mount(host) {
  const subject = host.storage?.signedInSubject?.();
  async function request(operation, fields, signal) {
    const context = await host.storage.accountFileContext();
    const current = () => context.valid() && !signal.aborted && host.storage.signedInSubject() === subject;
    if (!current()) throw new Error('Sign in again to use Remote Desktop.');
    const reply = await context.files.request(operation, {resource: 'remote-desktop', ...fields});
    if (!current()) throw new Error('The session ended.');
    return reply;
  }
  const remoteDesktop = subject && {
    async listDestinations({signal}) {
      const {destinations} = await request('list', {}, signal);
      if (!Array.isArray(destinations)) throw new Error('Invalid remote desktop assignment.');
      return destinations;
    },
    async openChannel(target, { mode, signal }) {
      const reply = await request('monitor-ticket', {target, mode}, signal);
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
