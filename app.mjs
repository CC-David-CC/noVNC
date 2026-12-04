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
            </select></label><label>Scale <select name="scale" aria-label="Scale">
                <option value="native">Native pixels</option>
                <option value="fit">Fit window</option>
            </select></label><button type="button">Connect</button><span role="status"></span></header>
        <form hidden><label>Username <input name="username" autocomplete="off"></label>
            <label>Password <input name="password" type="password" autocomplete="off"></label>
            <button>Sign in to remote desktop</button></form>
        <div class="screen"></div>`;
    const button = root.querySelector('header button');
    const machine = root.querySelector('[name=machine]');
    const mode = root.querySelector('[name=mode]');
    const scale = root.querySelector('[name=scale]');
    const defaultTargets = [['r730', 'R730'], ['llm-49', 'llm-49'], ['llm-79', 'llm-79'], ['llm-60', 'llm-60']];
    const status = root.querySelector('[role=status]');
    const screen = root.querySelector('.screen');
    const form = root.querySelector('form');
    const lifecycle = new AbortController();
    let attempt = null;
    let viewer = null;
    let destinations = [];

    function applyScale() {
        if (viewer) viewer.viewportPixelRatio = scale.value === 'native' ? doc.defaultView.devicePixelRatio : null;
    }
    function observeDensity() {
        const win = doc.defaultView;
        win.matchMedia(`(resolution: ${win.devicePixelRatio}dppx)`).addEventListener('change', () => {
            applyScale();
            observeDensity();
        }, {once: true, signal: lifecycle.signal});
    }
    observeDensity();
    scale.addEventListener('change', applyScale, {signal: lifecycle.signal});

    function selectMachine() {
        for (const option of mode.options) {
            option.disabled = !destinations.some(d => d.target === machine.value && d.mode === option.value);
        }
        if (mode.selectedOptions[0]?.disabled || !mode.value) {
            mode.value = Array.from(mode.options).find(option => !option.disabled)?.value ?? '';
        }
    }

    function populate(list) {
        if (lifecycle.signal.aborted) return;
        destinations = list;
        machine.replaceChildren();
        for (const [id, name] of new Map(list.map(d => [d.target, d.name ?? d.target]))) {
            const option = doc.createElement('option');
            option.value = id;
            option.textContent = name;
            machine.append(option);
        }
        selectMachine();
        button.disabled = !list.length || !host.remoteDesktop?.openChannel;
        machine.disabled = mode.disabled = button.disabled;
        status.textContent = list.length ? '' : 'No remote desktop is assigned to this account.';
    }
    machine.addEventListener('change', selectMachine, {signal: lifecycle.signal});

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
            applyScale();
            session.resizeSession = mode.value === 'workspace';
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
    if (host.remoteDesktop?.listDestinations) {
        machine.disabled = mode.disabled = button.disabled = true;
        status.textContent = 'Loading remote desktops…';
        host.remoteDesktop.listDestinations({signal: lifecycle.signal}).then(populate).catch(() => {
            if (!lifecycle.signal.aborted) status.textContent = 'Remote desktop access is unavailable.';
        });
    } else if (host.remoteDesktop?.openChannel) {
        const modes = host.remoteDesktop.monitorOnly ? ['monitor'] : ['monitor', 'workspace'];
        populate((host.remoteDesktop.targets ?? defaultTargets).flatMap(([target, name]) =>
            modes.map(mode => ({target, name, mode}))));
    } else {
        machine.disabled = mode.disabled = true;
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
