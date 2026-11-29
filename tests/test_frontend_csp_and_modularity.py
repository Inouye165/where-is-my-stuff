from pathlib import Path
import re
import shutil
import subprocess

import pytest


STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"
JS_DIR = STATIC_DIR / "js"


def test_html_pages_have_no_inline_script_blocks():
    inline_script_re = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
    for html_name in ("index.html", "setup.html", "capture.html"):
        html = (STATIC_DIR / html_name).read_text(encoding="utf-8")
        matches = inline_script_re.findall(html)
        assert not matches, f"{html_name} still contains inline <script> tag(s): {matches}"


def test_global_csp_headers_on_html_routes(client):
    for route in ("/", "/index.html", "/capture.html", "/setup.html", "/label-capture.html"):
        res = client.get(route)
        assert res.status_code == 200
        csp = res.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        script_src = csp.split("script-src", 1)[1].split(";", 1)[0]
        assert "'unsafe-inline'" not in script_src, f"Unexpected 'unsafe-inline' in script-src for {route}: {csp}"
        assert "object-src 'none'" in csp
        assert "base-uri 'self'" in csp
        assert "frame-ancestors 'none'" in csp


def test_new_frontend_modules_cached_in_sw_and_valid_syntax():
    sw_src = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    expected_modules = (
        "theme-init.js",
        "capture-page.js",
        "events.js",
        "views.js",
        "views-shared.js",
        "home-view.js",
        "unit-view.js",
        "drawer-view.js",
        "item-detail-view.js",
        "catalog-view.js",
        "modals.js",
        "rapid-entry-modal.js",
        "utility-modals.js",
        "item-storage-modals.js",
        "app.js",
    )
    for js_name in expected_modules:
        asset = f"/js/{js_name}"
        assert asset in sw_src, f"{asset} missing from sw.js APP_SHELL_URLS"
        assert (JS_DIR / js_name).exists(), f"Missing file {asset}"

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    for js_file in sorted(JS_DIR.glob("*.js")):
        proc = subprocess.run([node_exe, "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"Syntax error in {js_file.name}:\n{proc.stderr}"


def test_zero_inline_html_event_handlers_and_all_actions_registered():
    inline_handler_re = re.compile(
        r'(?:^|[\s<])on(?:click|change|input|submit|keydown|keyup|paste|scroll|wheel|dragstart|dragover|dragleave|dragend|drop|focus|blur)\s*=\s*["\']',
        re.IGNORECASE,
    )
    action_attr_re = re.compile(r'data-(?:[a-z]+-)?action=["\']([a-zA-Z0-9_]+)["\']')

    app_js = (JS_DIR / "app.js").read_text(encoding="utf-8")
    app_actions_match = re.search(r"export const APP_ACTIONS = \{(.*?)\n\};", app_js, re.DOTALL)
    assert app_actions_match, "APP_ACTIONS missing from app.js"
    registered = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*(?::|,)", app_actions_match.group(1), re.MULTILINE))

    used_actions = set()
    files_to_scan = [STATIC_DIR / "index.html", *sorted(JS_DIR.glob("*.js"))]
    for path in files_to_scan:
        content = path.read_text(encoding="utf-8")
        inline_hits = inline_handler_re.findall(content)
        assert not inline_hits, f"Inline HTML event handler found in {path.name}: {inline_hits}"
        used_actions.update(action_attr_re.findall(content))

    assert used_actions, "Expected delegated data-*-action handlers in SPA"
    missing = sorted(used_actions - registered)
    assert not missing, f"Delegated actions missing from APP_ACTIONS: {missing}"


def test_delegated_event_dispatcher_behavior():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_posix = JS_DIR.as_posix()
    script = f"""
    const listeners = {{}};
    const fakeDoc = {{
      addEventListener(type, fn, options) {{
        listeners[type] = {{ fn, options }};
      }}
    }};
    const eventsMod = await import('file://{js_posix}/events.js');
    const calls = [];
    eventsMod.registerActions({{
      openBox: (id, label) => calls.push(['openBox', id, label]),
      updateCheck: (id, checked, ev, el) => calls.push(['updateCheck', id, checked, ev.type, el.id]),
      editInput: (ev, val) => calls.push(['editInput', ev.type, val]),
      onPaste: (ev) => calls.push(['onPaste', ev.type]),
      onScroll: (el) => calls.push(['onScroll', el.id]),
      onWheel: (id, ev) => calls.push(['onWheel', id, ev.deltaY]),
      onDragStart: (ev, id) => calls.push(['onDragStart', ev.type, id]),
      onDrop: (ev, row) => calls.push(['onDrop', ev.type, row]),
    }});
    eventsMod.initDelegatedEvents(fakeDoc);

    // 1. Click with standard JSON args
    const fakeBtn = {{
      dataset: {{ action: 'openBox', args: '[42, "Resistors"]' }},
      closest(sel) {{ return sel === '[data-action]' ? fakeBtn : null; }},
    }};
    await listeners.click.fn({{ type: 'click', target: fakeBtn, preventDefault() {{}} }});

    // 2. Per-event change-args overrides data-args and resolves $ref:'checked'
    const fakeCheckbox = {{
      id: 'chk-1',
      checked: true,
      dataset: {{
        changeAction: 'updateCheck',
        changeArgs: '[7, {{"$ref": "checked"}}]',
        args: '[999]',
      }},
      closest(sel) {{ return sel === '[data-change-action]' ? fakeCheckbox : null; }},
    }};
    await listeners.change.fn({{ type: 'change', target: fakeCheckbox, preventDefault() {{}} }});

    // 3. $ref:'event' + $ref:'value' preserves exact arg positions (no duplicate trailing event/el)
    const fakeInput = {{
      value: 'hello',
      dataset: {{
        inputAction: 'editInput',
        inputArgs: '[{{"$ref": "event"}}, {{"$ref": "value"}}]',
      }},
      closest(sel) {{ return sel === '[data-input-action]' ? fakeInput : null; }},
    }};
    await listeners.input.fn({{ type: 'input', target: fakeInput, preventDefault() {{}} }});

    // 4. Paste delegation
    const fakePaste = {{
      dataset: {{ pasteAction: 'onPaste' }},
      closest(sel) {{ return sel === '[data-paste-action]' ? fakePaste : null; }},
    }};
    await listeners.paste.fn({{ type: 'paste', target: fakePaste, preventDefault() {{}} }});

    // 5. Scroll capture listener (capture === true) with target.matches()
    if (listeners.scroll.options !== true) {{
      throw new Error('Expected scroll listener to use capture=true');
    }}
    const fakeScroller = {{
      id: 'scroll-box',
      dataset: {{ scrollAction: 'onScroll', scrollArgs: '[{{"$ref": "el"}}]' }},
      matches(sel) {{ return sel === '[data-scroll-action]'; }},
    }};
    await listeners.scroll.fn({{ type: 'scroll', target: fakeScroller, preventDefault() {{}} }});

    // 6. Wheel non-passive listener
    if (!listeners.wheel.options || listeners.wheel.options.passive !== false) {{
      throw new Error('Expected wheel listener with {{ passive: false }}');
    }}
    const fakeWheel = {{
      dataset: {{ wheelAction: 'onWheel', wheelArgs: '[5]' }},
      closest(sel) {{ return sel === '[data-wheel-action]' ? fakeWheel : null; }},
    }};
    await listeners.wheel.fn({{ type: 'wheel', deltaY: 120, target: fakeWheel, preventDefault() {{}} }});

    // 7. Dragstart and drop delegation
    const fakeDrag = {{
      dataset: {{ dragstartAction: 'onDragStart', dragstartArgs: '[{{"$ref": "event"}}, 10]' }},
      closest(sel) {{ return sel === '[data-dragstart-action]' ? fakeDrag : null; }},
    }};
    await listeners.dragstart.fn({{ type: 'dragstart', target: fakeDrag, preventDefault() {{}} }});

    const fakeDrop = {{
      dataset: {{ dropAction: 'onDrop', dropArgs: '[{{"$ref": "event"}}, 3]' }},
      closest(sel) {{ return sel === '[data-drop-action]' ? fakeDrop : null; }},
    }};
    await listeners.drop.fn({{ type: 'drop', target: fakeDrop, preventDefault() {{}} }});

    const expected = [
      ['openBox', 42, 'Resistors'],
      ['updateCheck', 7, true, 'change', 'chk-1'],
      ['editInput', 'input', 'hello'],
      ['onPaste', 'paste'],
      ['onScroll', 'scroll-box'],
      ['onWheel', 5, 120],
      ['onDragStart', 'dragstart', 10],
      ['onDrop', 'drop', 3],
    ];
    if (JSON.stringify(calls) !== JSON.stringify(expected)) {{
      throw new Error('Delegated dispatcher mismatch:\\nexpected: ' + JSON.stringify(expected) + '\\nactual:   ' + JSON.stringify(calls));
    }}
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"Delegated dispatcher test failed:\n{proc.stderr}"


def test_no_circular_barrel_imports():
    barrel_import_re = re.compile(r"""from\s+['"]\./(?:views|modals)\.js['"]""")
    offenders = []
    for js_file in sorted(JS_DIR.glob("*.js")):
        if js_file.name == "app.js":
            continue
        src = js_file.read_text(encoding="utf-8")
        if barrel_import_re.search(src):
            offenders.append(js_file.name)
    assert not offenders, f"JS modules other than app.js must not import ./views.js or ./modals.js barrels: {offenders}"
