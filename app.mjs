import RFB from './core/rfb.js';

export function mount(host) {
    const doc = host.document ?? document;
    const element = doc.createElement('section');
    element.className = 'window-content webos-remote-desktop';
    const root = element.attachShadow({mode: 'open'});
    root.innerHTML = `
        <link rel="stylesheet" href="${new URL('./webos.css', import.meta.url)}">
        <header><label>Machine <select name="machine" aria-label="Machine"></select></label>
            <label>Session <select name="mode" aria-label="Session">
                <option value="monitor" selected>Share monitor</option>
                <option value="workspace">My workspace</option>
            </select></label><button type="button">Connect</button><span role="status"></span></header>
        <form hidden><label>Username <input name="username" autocomplete="off"></label>
            <label>Password <input name="password" type="password" autocomplete="off"></label>
            <button>Sign in to remote desktop</button></form>
        <div class="screen"></div>`;
    const button = root.querySelector('header button');
    const machine = root.querySelector('[name=machine]');
    const mode = root.querySelector('[name=mode]');
    const defaultTargets = [['r730', 'R730'], ['llm-49', 'llm-49'], ['llm-79', 'llm-79'], ['llm-60', 'llm-60']];
    if (host.remoteDesktop?.monitorOnly) mode.querySelector('[value=workspace]').disabled = true;
    for (const [id, name] of host.remoteDesktop?.targets ?? defaultTargets) {
        const option = doc.createElement('option');
        option.value = id;
        option.textContent = name;
        machine.append(option);
    }
    const status = root.querySelector('[role=status]');
    const screen = root.querySelector('.screen');
    const form = root.querySelector('form');
    const lifecycle = new AbortController();
    let attempt = null;
    let viewer = null;

    function reset(message) {
        attempt?.abort();
        attempt = null;
        const previous = viewer;
        viewer = null;
        previous?.disconnect();
        form.reset();
        form.hidden = true;
        button.textContent = 'Connect';
        machine.disabled = false;
        mode.disabled = false;
        status.textContent = message;
    }

    async function connect() {
        if (attempt) {
            reset('Disconnected.');
            return;
        }
        const current = new AbortController();
        attempt = current;
        button.textContent = 'Cancel';
        const target = machine.value;
        const label = machine.selectedOptions[0].textContent;
        machine.disabled = true;
        mode.disabled = true;
        status.textContent = `Connecting to ${label}…`;
        let channel;
        try {
            // The host supplies a freshly authorized channel for this fixed target.
            channel = await host.remoteDesktop.openChannel(target, {mode: mode.value, signal: current.signal});
            if (current.signal.aborted) {
                channel.close();
                return;
            }
            const session = new RFB(screen, channel);
            viewer = session;
            session.scaleViewport = true;
            const options = {signal: current.signal};
            session.addEventListener('connect', () => {
                button.textContent = 'Disconnect';
                status.textContent = `Connected to ${label}.`;
                session.focus();
            }, options);
            session.addEventListener('disconnect', event => {
                if (viewer === session) reset(event.detail.clean ? 'Disconnected.' : `Connection to ${label} failed.`);
            }, options);
            session.addEventListener('credentialsrequired', event => {
                const types = event.detail.types;
                if (types.some(type => !['username', 'password'].includes(type))) {
                    reset('The remote desktop requested an unsupported sign-in method.');
                    return;
                }
                for (const input of form.querySelectorAll('input')) {
                    input.disabled = !types.includes(input.name);
                    input.parentElement.hidden = input.disabled;
                }
                form.hidden = false;
                form.querySelector('input:enabled')?.focus();
            }, options);
        } catch {
            channel?.close();
            if (!current.signal.aborted) reset('Remote desktop access is unavailable.');
        }
    }
    form.addEventListener('submit', event => {
        event.preventDefault();
        viewer?.sendCredentials(Object.fromEntries(new FormData(form)));
        form.reset();
        form.hidden = true;
        viewer?.focus();
    }, {signal: lifecycle.signal});
    button.addEventListener('click', connect, {signal: lifecycle.signal});
    if (!host.remoteDesktop?.openChannel) {
        button.disabled = true;
        status.textContent = 'Remote desktop access is unavailable.';
    }
    function dispose() {
        lifecycle.abort();
        reset('');
    }
    host.onDispose?.(dispose);
    return {element, dispose, focus: () => viewer ? viewer.focus() : button.focus()};
}
