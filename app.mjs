import RFB from './core/rfb.js';

export function mount(host) {
    const doc = host.document ?? document;
    const element = doc.createElement('section');
    element.className = 'window-content webos-remote-desktop';
    const root = element.attachShadow({mode: 'open'});
    root.innerHTML = `
        <link rel="stylesheet" href="${new URL('./webos.css', import.meta.url)}">
        <div class="desktop">
            <header>
                <div class="selectors" hidden>
                    <label>Machine<select name="machine" aria-label="Machine"></select></label>
                    <label>Session<select name="mode" aria-label="Session">
                        <option value="monitor" selected>Shared monitor</option>
                        <option value="workspace">My workspace</option>
                    </select></label>
                    <label>Scale<select name="scale" aria-label="Scale">
                        <option value="native">Native pixels</option>
                        <option value="fit">Fit window</option>
                    </select></label>
                </div>
                <div class="actions">
                    <button type="button" class="connect" disabled>Connect</button>
                    <button type="button" class="refresh" hidden>Refresh list</button>
                </div>
            </header>
            <div role="status" aria-live="polite"></div>
            <form hidden><label>Username <input name="username" autocomplete="off"></label>
                <label>Password <input name="password" type="password" autocomplete="off"></label>
                <button>Sign in to remote desktop</button></form>
            <section class="welcome">
                <div>
                    <h2></h2>
                    <p class="hint"></p>
                    <p class="scale-tip" hidden></p>
                </div>
            </section>
            <div class="screen"></div>
        </div>`;
    const button = root.querySelector('.connect');
    const refresh = root.querySelector('.refresh');
    const selectors = root.querySelector('.selectors');
    const welcome = root.querySelector('.welcome');
    const hint = root.querySelector('.hint');
    const scaleTip = root.querySelector('.scale-tip');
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

    function explain(title, message, showScale = false) {
        welcome.hidden = false;
        welcome.querySelector('h2').textContent = title;
        hint.textContent = message;
        scaleTip.hidden = !showScale;
        applyScale();
    }

    function explainSession() {
        if (!mode.value || attempt) return;
        if (mode.value === 'monitor') {
            explain('Shared monitor', 'This opens the assigned monitor. People at that screen may see your actions. Input depends on the remote session.', true);
        } else {
            explain('My workspace', 'This desktop runs separately from the shared monitor. It resizes with your window. Input depends on the remote session.', true);
        }
    }

    function applyScale() {
        scaleTip.textContent = scale.value === 'native' ?
            'The native view matches your display density. Choose Fit window for a scaled view.' :
            'Fit window scales the desktop to the space available.';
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
        explainSession();
    }

    function controls(enabled) {
        button.disabled = machine.disabled = mode.disabled = scale.disabled = !enabled;
        selectors.hidden = !enabled;
    }

    function populate(list, previous = {}) {
        if (lifecycle.signal.aborted) return;
        destinations = list.filter(d => typeof d?.target === 'string' && d.target &&
            (d.mode === 'monitor' || d.mode === 'workspace'));
        machine.replaceChildren();
        for (const [id, name] of new Map(destinations.map(d => [d.target, d.name || d.target]))) {
            const option = doc.createElement('option');
            option.value = id;
            option.textContent = name;
            machine.append(option);
        }
        if (destinations.some(d => d.target === previous.target)) machine.value = previous.target;
        mode.value = previous.mode || 'monitor';
        selectMachine();
        controls(Boolean(destinations.length && host.remoteDesktop?.openChannel));
        if (!destinations.length) {
            status.textContent = 'No remote desktop is assigned to this account.';
            explain('How to get access', 'Sign in with an assigned account or ask an administrator for access. Refresh the list after an assignment changes.');
        } else if (!host.remoteDesktop?.openChannel) {
            status.textContent = 'Remote desktop access is unavailable.';
            explain('Connection unavailable', 'Reopen Remote Desktop in a signed-in WebOS session.');
        } else {
            status.textContent = 'Choose a desktop, then select Connect.';
        }
    }

    async function loadDestinations() {
        if (lifecycle.signal.aborted || attempt || refresh.disabled) return;
        const previous = {target: machine.value, mode: mode.value};
        refresh.disabled = true;
        controls(false);
        machine.replaceChildren();
        destinations = [];
        status.textContent = 'Loading remote desktops…';
        explain('Checking access', 'Only desktops assigned to this account will appear.');
        const request = new AbortController();
        const stop = () => request.abort();
        const timeout = setTimeout(stop, 20000);
        lifecycle.signal.addEventListener('abort', stop, {once: true});
        try {
            const expired = new Promise((resolve, reject) => {
                request.signal.addEventListener('abort', () => reject(new Error('Lookup canceled.')), {once: true});
            });
            const list = host.remoteDesktop.listDestinations({signal: request.signal});
            populate(await Promise.race([list, expired]), previous);
        } catch {
            if (lifecycle.signal.aborted) return;
            status.textContent = 'Remote desktop access is unavailable.';
            explain(request.signal.aborted ? 'The list took too long' : 'Could not load desktops',
                'Refresh the list to try again. If the problem continues, check your WebOS sign-in.');
        } finally {
            clearTimeout(timeout);
            lifecycle.signal.removeEventListener('abort', stop);
            refresh.disabled = false;
        }
    }

    function changeDestination() {
        selectMachine();
        status.textContent = 'Choose a desktop, then select Connect.';
    }
    machine.addEventListener('change', changeDestination, {signal: lifecycle.signal});
    mode.addEventListener('change', changeDestination, {signal: lifecycle.signal});
    refresh.addEventListener('click', loadDestinations, {signal: lifecycle.signal});

    function reset(message) {
        attempt?.abort();
        attempt = null;
        const previous = viewer;
        viewer = null;
        previous?.disconnect();
        form.reset();
        form.hidden = true;
        button.textContent = 'Connect';
        screen.replaceChildren();
        if (lifecycle.signal.aborted) return;
        controls(Boolean(destinations.length));
        refresh.hidden = !host.remoteDesktop?.listDestinations;
        status.textContent = message;
        if (message === 'Disconnected.') {
            explainSession();
        } else {
            explain('Try connecting again', refresh.hidden ?
                'Check the selected desktop and choose Connect to try again.' :
                'Choose Connect to try again, or refresh the list to check your assignments. The app waits for you to reconnect.', true);
        }
        button.focus();
    }

    async function connect() {
        if (attempt) {
            reset('Disconnected.');
            return;
        }
        if (!destinations.some(d => d.target === machine.value && d.mode === mode.value)) return;
        refresh.hidden = true;
        welcome.hidden = true;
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
                const input = session.viewOnly ? 'View only.' : 'Input depends on remote permissions.';
                status.textContent = `Connected to ${label} · ${mode.selectedOptions[0].textContent}. ${input}`;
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
                status.textContent = 'Remote sign-in requested. Cancel to disconnect.';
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
    controls(false);
    if (host.remoteDesktop?.listDestinations) {
        refresh.hidden = false;
        void loadDestinations();
    } else if (host.remoteDesktop?.openChannel) {
        const modes = host.remoteDesktop.monitorOnly ? ['monitor'] : ['monitor', 'workspace'];
        populate((host.remoteDesktop.targets ?? defaultTargets).flatMap(([target, name]) =>
            modes.map(mode => ({target, name, mode}))));
    } else {
        status.textContent = 'Remote desktop access is unavailable.';
        explain('Sign in to WebOS', 'Remote Desktop needs a signed-in account with an assigned desktop. Sign in from the Desktop panel, then reopen this app.');
    }
    function dispose() {
        if (lifecycle.signal.aborted) return;
        lifecycle.abort();
        reset('');
    }
    host.onDispose?.(dispose);
    return {element, dispose, focus: () => viewer ? viewer.focus() : (button.disabled ? refresh : button).focus()};
}
