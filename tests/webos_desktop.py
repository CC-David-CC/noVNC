"""Offline Remote Desktop window checks using Playwright and an inert, synthetic display."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

SOURCE = Path(__file__).resolve().parents[1]
ORIGIN = "https://viewer.invalid/"
DISPLAY = """
export default class SyntheticScreen extends EventTarget {
  constructor(parent) {
    super();
    window.display = this;
    this.viewOnly = window.readonly;
    this.picture = document.createElement('div');
    this.picture.innerText = 'Simulated display';
    parent.append(this.picture);
  }
  finish(clean) {
    this.dispatchEvent(new CustomEvent('disconnect', {detail:{clean}}));
  }
  ready() {this.dispatchEvent(new Event('connect'));}
  focus() {}
  disconnect() {this.picture.remove();window.disconnected++;}
}
"""
SETUP = """async () => {
  window.WebSocket = class { constructor(){window.unexpected++; throw Error('Sockets disabled');} };
  const {mount} = await import('./app.mjs');
  const {mount:mountDesktop} = await import('./desktop.mjs');
  window.unexpected = window.closedLate = window.disconnected = 0;
  window.events = [];
  const monitor = {target:'fixture-monitor',name:'Studio',mode:'monitor'};
  const workspace = {target:'fixture-workspace',name:'Workshop',mode:'workspace'};
  window.kind='none';
  window.openAction='pending';
  const listing = async () => {
    events.push('list');
    if (kind==='offline') throw Error('Internal test message');
    if (kind==='pending') return new Promise(resolve=>{window.resolveList=()=>resolve([workspace]);});
    if (kind==='invalid') return [{target:'invalid',mode:'unknown'},null];
    if (kind==='both') return [monitor,workspace];
    if (kind==='monitor') return [monitor];
    if (kind==='workspace') return [workspace];
    return [];
  };
  const host = {
    remoteDesktop:{
      listDestinations:listing,
      openChannel:async (target,{mode,signal})=>{
        if (target!=='fixture-'+mode) throw Error('Unexpected synthetic target');
        events.push('open-'+mode);
        window.cancelled = () => signal.aborted;
        const placeholder={close:()=>window.closedLate++};
        if(openAction==='pending')return new Promise(resolve=>{window.resolveOpen=()=>resolve(placeholder);});
        if(openAction==='unavailable')throw Error('Internal test message');
        return placeholder;
      }
    }
  };
  window.render = (viaDesktop, signed=true) => {
    if (window.view) {view.dispose(); view.element.remove();}
    const storage={
      signedInSubject:()=>signed?'fixture-user':null,
      accountFileContext:async()=>({valid:()=>true,files:{request:async(operation,args)=>{
        if(operation!=='list'||args.resource!=='remote-desktop'){
          window.unexpected++;
          throw Error('No connection operations allowed through the Desktop');
        }
        return {destinations:await listing()};
      }}})
    };
    window.view = viaDesktop ? mountDesktop({storage}) : mount(host);
    document.body.append(view.element);
  };
  window.render(true);
}"""


def run(browser, width, renderer, out, adapter):
    folder = out / f"{renderer}-{width}"
    folder.mkdir(parents=True, exist_ok=True)
    touch = width < 900
    ctx = browser.new_context(
        viewport={"width": width, "height": 720 if width < 500 else 820},
        is_mobile=touch,
        has_touch=touch,
        service_workers="block",
        offline=True,
    )
    p = ctx.new_page()
    p.set_default_timeout(6000)
    issues = []
    marks = []
    log = {"pass": False, "checks": marks, "errors": issues, "browser": browser.version}

    def intercept(route):
        key = urlsplit(route.request.url).path
        if not route.request.url.startswith(ORIGIN) or route.request.method != "GET":
            issues.append("Unexpected request")
            return route.abort()
        if key == "/":
            return route.fulfill(
                content_type="text/html",
                headers={
                    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'none'"
                },
                body="""<!DOCTYPE html><meta name="viewport" content="width=device-width,initial-scale=1">
                <style>body{height:calc(100dvh - 48px);margin:0;background:#35414c} .window-content{color:#111}</style>""",
            )
        if key == "/core/rfb.js":
            return route.fulfill(content_type="text/javascript", body=DISPLAY)
        if key in ["/desktop.mjs", "/app.mjs", "/webos.css"]:
            return route.fulfill(
                path=SOURCE / key[1:],
                content_type="text/css" if key.endswith(".css") else "text/javascript",
            )
        issues.append("Unexpected path")
        return route.abort()

    ctx.route("**/*", intercept)
    p.on("pageerror", lambda error: issues.append(str(error)))
    p.on("requestfailed", lambda request: issues.append(request.failure))
    p.on(
        "console",
        lambda e: issues.append(e.text) if e.type in ["warning", "error"] else None,
    )

    def button(label):
        return p.get_by_role("button", name=label, exact=True)

    def activate(item):
        if touch:
            item.tap()
        else:
            item.click()

    def step(name):
        assert not issues, issues
        assert p.evaluate("""()=>{
          const inside=view.element.shadowRoot.querySelector('.desktop');
          return inside.scrollWidth<=inside.clientWidth && document.documentElement.scrollWidth<=innerWidth;
        }""")
        marks.append(name)

    def shot(name):
        p.screenshot(path=folder / (name + ".png"))

    def refresh(kind):
        p.evaluate("kind=>window.kind=kind", kind)
        activate(button("Refresh list"))

    try:
        p.goto(ORIGIN)
        gl = p.evaluate("""()=>{
          const canvas=document.createElement('canvas'), gl=canvas.getContext('webgl2');
          const ext=gl.getExtension('WEBGL_debug_renderer_info');
          const name=gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
          gl.getExtension('WEBGL_lose_context')?.loseContext();
          return name;
        }""")
        log["renderer"] = gl
        assert gl and ("SwiftShader" in gl) == (renderer == "software")
        assert not adapter or adapter.lower() in gl.lower()
        p.evaluate(SETUP)
        status = p.get_by_role("status")
        machine = p.get_by_label("Machine", exact=True)
        session = p.get_by_label("Session", exact=True)
        scale = p.get_by_label("Scale", exact=True)
        expect(status).to_contain_text("No remote desktop is assigned")
        expect(button("Connect")).to_be_disabled()
        expect(machine.locator("option")).to_have_count(0)
        expect(session).to_be_disabled()
        step("Ordinary account sees no destinations and a next step")
        shot("ordinary")
        p.evaluate("window.kind='offline';view.focus()")
        expect(button("Refresh list")).to_be_focused()
        p.keyboard.press("Enter")
        step("Keyboard focus lands on the enabled refresh action")
        expect(status).to_have_text("Remote desktop access is unavailable.")
        expect(p.get_by_text("Could not load desktops")).to_be_visible()
        expect(button("Refresh list")).to_be_enabled()
        step("Failed listing offers a manual retry")
        shot("unavailable")
        refresh("monitor")
        expect(machine).to_have_value("fixture-monitor")
        expect(session).to_have_value("monitor")
        expect(session.locator("option:enabled")).to_have_count(1)
        expect(p.get_by_text("People at that screen", exact=False)).to_be_visible()
        expect(button("Connect")).to_be_enabled()
        step("Assigned monitor explains screen sharing")
        # The monitor label must fit beside the scale control at phone widths.
        assert session.evaluate("""select=>{
          const font = getComputedStyle(select), ctx=document.createElement('canvas').getContext('2d');
          ctx.font=font.font;
          return ctx.measureText(select.selectedOptions[0].text).width<=select.clientWidth-32;
        }""")
        shot("assigned")
        refresh("workspace")
        expect(machine).to_have_value("fixture-workspace")
        expect(session).to_have_value("workspace")
        expect(session.locator("option:enabled")).to_have_count(1)
        expect(
            p.get_by_text("This desktop runs separately", exact=False)
        ).to_be_visible()
        step("Workspace assignment uses only its permitted mode")
        refresh("none")
        expect(button("Connect")).to_be_disabled()
        expect(machine.locator("option")).to_have_count(0)
        step("Refreshing after revocation clears previously visible destinations")
        p.evaluate("render(true,false)")
        expect(button("Connect")).to_be_disabled()
        expect(p.get_by_text("Sign in to WebOS", exact=True)).to_be_visible()
        step("No signed identity yields no remote controls")
        assert p.evaluate("events.every(event=>event==='list')")
        p.evaluate("window.kind='invalid';render(false)")
        expect(button("Connect")).to_be_disabled()
        step("Malformed listing cannot enable a connection")
        refresh("both")
        machine.select_option("fixture-workspace")
        expect(session).to_have_value("workspace")
        refresh("both")
        expect(machine).to_have_value("fixture-workspace")
        scale.select_option("fit")
        expect(p.locator(".scale-tip")).to_contain_text("Fit window scales")
        step("Selection survives refresh and scale has a visible explanation")
        activate(button("Connect"))
        expect(button("Cancel")).to_be_visible()
        expect(machine).to_be_disabled()
        expect(button("Refresh list")).to_be_hidden()
        activate(button("Cancel"))
        p.evaluate("resolveOpen()")
        p.wait_for_function("window.closedLate===1")
        expect(status).to_have_text("Disconnected.")
        expect(button("Connect")).to_be_focused()
        assert p.evaluate("cancelled()")
        step("Cancellation closes a late synthetic result")
        p.evaluate("window.openAction='unavailable'")
        activate(button("Connect"))
        expect(status).to_have_text("Remote desktop access is unavailable.")
        expect(button("Connect")).to_be_enabled()
        step("Failed open offers a safe retry")
        shot("retry")
        p.evaluate("window.openAction='ready';window.readonly=true")
        activate(button("Connect"))
        p.evaluate("display.ready()")
        expect(status).to_contain_text("View only.")
        assert p.evaluate("display.resizeSession && display.viewportPixelRatio===null")
        scale.select_option("native")
        assert p.evaluate("display.viewportPixelRatio===devicePixelRatio")
        step("Viewer-reported read-only state and workspace scale")
        assert p.locator(".screen").evaluate("el=>el.clientHeight>innerHeight*.60")
        shot("synthetic")
        p.evaluate("display.finish(false)")
        expect(status).to_contain_text("failed")
        expect(button("Connect")).to_be_enabled()
        expect(p.locator(".screen")).to_be_empty()
        assert p.evaluate("events.filter(event=>event.startsWith('open-')).length===3")
        step("Dropped display clears content and waits for explicit reconnect")
        machine.select_option("fixture-monitor")
        p.evaluate("window.readonly=false")
        activate(button("Connect"))
        p.evaluate("display.ready()")
        expect(status).to_contain_text("Input depends on remote permissions.")
        assert p.evaluate("!display.resizeSession")
        activate(button("Disconnect"))
        expect(status).to_have_text("Disconnected.")
        step("Monitor does not promise control and disconnect clears the display")
        p.clock.install()
        refresh("pending")
        expect(button("Refresh list")).to_be_disabled()
        p.clock.fast_forward(21000)
        expect(p.get_by_text("The list took too long")).to_be_visible()
        refresh("monitor")
        p.evaluate("resolveList()")
        expect(machine).to_have_value("fixture-monitor")
        step(
            "A stalled lookup can be retried and a late reply cannot replace the new list"
        )
        refresh("pending")
        expect(button("Refresh list")).to_be_disabled()
        p.evaluate("view.dispose();view.dispose();resolveList()")
        expect(machine.locator("option")).to_have_count(0)
        assert p.evaluate("unexpected===0 && disconnected===2")
        step("Disposed window ignores late assignments and opens no sockets")
        log["pass"] = True
    except Exception:
        shot("failed")
        raise
    finally:
        ctx.close()
        (folder / "report.json").write_text(json.dumps(log, indent=2) + "\n")
        print(
            renderer,
            width,
            log["pass"],
            len(marks),
            log.get("renderer"),
            issues,
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--renderer", choices=("gpu", "software"), required=True)
    parser.add_argument("--adapter")
    parser.add_argument("--widths", type=int, nargs="+", default=[390, 820, 1366])
    args = parser.parse_args()
    flags = (
        ["--enable-gpu", "--ignore-gpu-blocklist", "--use-gl=angle", "--use-angle=gl"]
        if args.renderer == "gpu"
        else [
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
        ]
    )
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            channel="chromium",
            args=flags
            + ["--disable-background-networking", "--disable-component-update"],
        )
        try:
            for width in args.widths:
                run(b, width, args.renderer, args.output, args.adapter)
        finally:
            b.close()
