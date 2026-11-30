#!/usr/bin/env python3
"""EngDocs end-to-end tests (Playwright + Chromium).

Run from the repository root:   python3 tests/run_tests.py
Needs: pip install playwright (with its Chromium), and poppler-utils (pdftotext, pdftoppm) for the PDF checks.
A folder is simulated with the browser's private file system (OPFS), so nothing on the computer is touched.
Each check prints PASS or FAIL; the script exits with the number of failures.
"""
import asyncio, json, os, re, subprocess, sys, tempfile, time, socket
from playwright.async_api import async_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = tempfile.mkdtemp(prefix='engdocs-tests-')
fails, passes = [], 0


def ok(name, cond, extra=''):
    global passes
    if cond:
        passes += 1
        print('PASS', name)
    else:
        fails.append(name)
        print('FAIL', name, ('-> ' + str(extra)[:400]) if extra != '' else '')


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


PORT = free_port()
BASE = f'http://localhost:{PORT}/'

# ---------------------------------------------------------------- fixtures
CONTROLLED = """---
doc_number: DF-PR-001
title: Pump Rework Procedure
status: DRAFT
date: 2026-11-30
author:
  name: Test Author
  title: Engineer
approver:
  name: Test Approver
  title: Manager
revisions:
  - rev: "A"
    date: 2026-11-30
    description: First issue
    author: Test Author
    approver: Test Approver
---

# Scope {#scope}

This procedure covers {{title}}. Flow is ==12 L/min== at $Q = vA$. See [](#tbl-io) and [the safety section](#safety-checks).

{{if status == DRAFT}}
Draft-only paragraph.
{{endif}}

## Safety checks

1. Isolate power.
2. Remove cover.
   - Keep screws.

Table: IO list {#tbl-io}

| Item | Qty | Done |
|:-----|----:|:----:|
| Gasket | 2 | [x] |
| Screw M6 | 8 | [ ] Order more |

```st
IF Start THEN Motor := TRUE; END_IF
```

$$
P = \\rho g Q H
$$

A note[^1] and an include:

{{include: parts/common.md}}

<!-- pagebreak -->

## Wiring {.landscape}

Back to [top](#scope).

[^1]: Measured at 20 °C.
"""

NOTE = """# Meeting notes

Some text with ==highlighted words== and **bold**.

Second paragraph line one.
Second paragraph line two.

Third paragraph.

| A | B |
|---|---|
| 1 | 2 |

See [the other note](other.md).
"""

OTHER = "# Other note\n\nPoints back to [the new document](new-document.md).\n"
COMMON = "Included text from common.md.\n"

FILES = {
    'controlled.md': CONTROLLED,
    'note.md': NOTE,
    'other.md': OTHER,
    'parts/common.md': COMMON,
    'long.md': '# Long\n\n' + '\n\n'.join(f'Paragraph {i} ' + 'word ' * 30 for i in range(60)) + '\n',
}

SETUP = """async (files) => {
  const root = await navigator.storage.getDirectory();
  for (const n of ['work', 'elsewhere']) { try { await root.removeEntry(n, { recursive: true }); } catch (e) {} }
  const d = await root.getDirectoryHandle('work', { create: true });
  for (const [p, text] of Object.entries(files)) {
    const parts = p.split('/'); let dir = d;
    for (const seg of parts.slice(0, -1)) dir = await dir.getDirectoryHandle(seg, { create: true });
    const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true });
    const w = await fh.createWritable(); await w.write(text); await w.close();
  }
  const e = await root.getDirectoryHandle('elsewhere', { create: true });
  const fh = await e.getFileHandle('outside.md', { create: true }); const w = await fh.createWritable(); await w.write('# Outside file\\n\\nNot in the folder.\\n'); await w.close();
  window.showDirectoryPicker = async () => d;
}"""

READ = """async (p) => { const root = await navigator.storage.getDirectory(); let d = await root.getDirectoryHandle('work');
  const parts = p.split('/'); for (const s of parts.slice(0, -1)) d = await d.getDirectoryHandle(s);
  try { return await (await (await d.getFileHandle(parts[parts.length - 1])).getFile()).text(); } catch (e) { return null; } }"""

WRITE = """async ([p, text]) => { const root = await navigator.storage.getDirectory(); const d = await root.getDirectoryHandle('work');
  const fh = await d.getFileHandle(p); const w = await fh.createWritable(); await w.write(text); await w.close(); }"""


async def open_file(pg, path):
    await pg.evaluate("async (p) => { const e = state.files.find((f) => f.path === p); await openFileEntry(e); }", path)
    await pg.wait_for_timeout(500)


async def set_mode(pg, fmt=None, mode=None):
    if fmt:
        await pg.click(f'#segFormat [data-v={fmt}]')
    if mode:
        await pg.click(f'#segMode [data-v={mode}]')
    await pg.wait_for_timeout(400)


async def main():
    srv = subprocess.Popen([sys.executable, '-m', 'http.server', str(PORT), '-d', ROOT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={'width': 1400, 'height': 900})
            await ctx.grant_permissions(['clipboard-read', 'clipboard-write'], origin=BASE.rstrip('/'))
            pg = await ctx.new_page()
            errs = []
            pg.on('pageerror', lambda e: errs.append(str(e)))
            pg.on('dialog', lambda d: asyncio.ensure_future(d.accept()))

            # ------------------------------------------------ 1. boot and the installable app
            await pg.goto(BASE + 'index.html'); await pg.wait_for_timeout(1200)
            ok('boot: start page shown with no folder', await pg.is_visible('#startPage'))
            man = await pg.evaluate("fetch('manifest.json').then((r) => r.json())")
            fh = (man.get('file_handlers') or [{}])[0]
            ok('manifest: .md files handled (Explorer "Open with")', '.md' in json.dumps(fh.get('accept', {})) and fh.get('action') == './', fh)
            ok('manifest: launch_handler focuses the open window', (man.get('launch_handler') or {}).get('client_mode') == 'focus-existing')
            sw = await pg.evaluate("navigator.serviceWorker.ready.then((r) => !!r.active)")
            ok('service worker active', sw)
            ver = await pg.evaluate("caches.keys()")
            ok('service worker cache is the new version', any('eng-docs-v31' in k for k in ver), ver)

            # ------------------------------------------------ 2. folder, tree, tabs
            await pg.evaluate(SETUP, FILES)
            await pg.click('#spOpen'); await pg.wait_for_timeout(1000)
            paths = await pg.evaluate("state.files.map((f) => f.path)")
            ok('open folder: files listed', all(x in paths for x in ['controlled.md', 'note.md', 'parts/common.md']), paths)
            await open_file(pg, 'note.md')
            await set_mode(pg, 'visual', 'edit')
            ok('open file: tab shown', 'note' in (await pg.inner_text('#tabs')).lower())

            # ------------------------------------------------ 3. status bar (item 3: already in v30)
            words = await pg.inner_text('#stWords')
            ok('status bar: word count and reading time', re.search(r'\d+ words · \d+ min read', words), words)
            await pg.evaluate("editor.gotoLine(3)"); await pg.wait_for_timeout(200)
            ok('status bar: line and column', (await pg.inner_text('#stCursor')).startswith('Ln 3'), await pg.inner_text('#stCursor'))
            ok('status bar: save state shown', 'Saved' in await pg.inner_text('#saveStatus'))

            # ------------------------------------------------ 4. outline / contents panel (item 4: already in v30)
            await open_file(pg, 'controlled.md'); await set_mode(pg, 'visual', 'view'); await pg.wait_for_timeout(500)
            toc = await pg.evaluate("[...document.querySelectorAll('#tocList a')].map((a) => a.textContent)")
            ok('contents panel lists headings with numbers', any('Safety checks' in t for t in toc) and any(t.startswith('1') for t in toc), toc)
            await pg.evaluate("document.querySelector('#preview').scrollTop = 0")
            await pg.click('#tocList a:has-text("Wiring")'); await pg.wait_for_timeout(800)
            st = await pg.evaluate("document.querySelector('#preview').scrollTop")
            ok('contents panel: click scrolls the page', st > 100, st)

            # ------------------------------------------------ 5. rendering
            r = await pg.evaluate("""() => { const p = document.querySelector('#preview'); return {
                html: p.innerHTML, text: p.innerText,
                mark: [...p.querySelectorAll('mark')].map((m) => m.textContent),
                katex: p.querySelectorAll('.katex').length, prism: p.querySelectorAll('.codeblock .token').length,
                cb: [...p.querySelectorAll('td input[type=checkbox]')].map((c) => c.checked),
                cap: [...p.querySelectorAll('figcaption')].map((f) => f.textContent),
                links: [...p.querySelectorAll('a')].map((a) => [a.getAttribute('href'), a.textContent.trim()]) } }""")
            ok('render: ==highlight== drawn as <mark>', r['mark'] == ['12 L/min'], r['mark'])
            ok('render: {{title}} variable filled', 'covers Pump Rework Procedure' in r['text'])
            ok('render: {{if}} condition kept for DRAFT', 'Draft-only paragraph' in r['text'])
            ok('render: {{include}} pulled in', 'Included text from common.md' in r['text'])
            ok('render: KaTeX maths (inline and display)', r['katex'] >= 2, r['katex'])
            ok('render: Structured Text code coloured', r['prism'] > 3, r['prism'])
            ok('render: table checkboxes, alone and with text', r['cb'] == [True, False] and 'Order more' in r['text'], r['cb'])
            ok('render: numbered table caption', any(re.search(r'Table 1', c) for c in r['cap']), r['cap'])
            xref = [l for l in r['links'] if l[0] and 'tbl-io' in l[0]]
            ok('render: cross-reference to the table', xref and 'Table 1' in xref[0][1], xref)
            slug = [l for l in r['links'] if l[1] == 'the safety section']
            ok('render: heading link by its text (#safety-checks)', slug and slug[0][0].startswith('#sec-') , slug)
            ok('render: footnote listed at the end', 'Measured at 20 °C' in r['text'])

            # ------------------------------------------------ 6. PDF (print layout) with highlight, cover and page size
            await pg.evaluate("async (md) => { await EngExport.render(md, {}); }", CONTROLLED)
            await pg.emulate_media(media='print')
            pdf = os.path.join(OUT, 'controlled.pdf')
            await pg.pdf(path=pdf, prefer_css_page_size=True, print_background=True)
            await pg.emulate_media(media='screen')
            txt = subprocess.run(['pdftotext', '-layout', pdf, '-'], capture_output=True, text=True).stdout
            info = subprocess.run(['pdfinfo', pdf], capture_output=True, text=True).stdout
            ok('pdf: A4 pages', '(A4)' in info, re.findall(r'Page size.*', info))
            ok('pdf: cover page and revision history', 'DF-PR-001' in txt and 'First issue' in txt)
            ok('pdf: body text and include present', 'Included text from common.md' in txt)
            pre = await pg.evaluate("window.__preflight")
            ok('pdf: preflight ran', isinstance(pre, list), pre)
            # highlight colour on the page with the mark
            pages = subprocess.run(['pdftotext', pdf, '-'], capture_output=True, text=True).stdout.split('\f')
            pno = next((i + 1 for i, t in enumerate(pages) if '12 L/min' in t), 0)
            yellow = 0
            if pno:
                png = os.path.join(OUT, 'mark')
                subprocess.run(['pdftoppm', '-r', '60', '-png', '-f', str(pno), '-l', str(pno), pdf, png])
                from PIL import Image
                im = Image.open([os.path.join(OUT, f) for f in os.listdir(OUT) if f.startswith('mark')][0]).convert('RGB')
                yellow = sum(1 for px in im.convert('RGB').getdata() if px[0] > 240 and px[1] > 225 and px[2] < 170)
            ok('pdf: highlight printed in yellow', yellow > 20, f'page {pno}, {yellow} yellow pixels')
            await pg.reload(); await pg.wait_for_timeout(1500)
            await pg.evaluate(SETUP, FILES); await pg.click('#spOpen') if await pg.is_visible('#spOpen') else None
            await pg.wait_for_timeout(1000)

            # ------------------------------------------------ 7. editing, autosave to disk, conflict (item 2: already in v30)
            await open_file(pg, 'note.md'); await set_mode(pg, 'raw', 'edit')
            await pg.evaluate("editor.gotoLine(1)"); await pg.keyboard.press('End'); await pg.keyboard.type(' EDITED')
            await pg.wait_for_timeout(1300)
            disk = await pg.evaluate(READ, 'note.md')
            ok('autosave: edit written to the file on disk', disk and disk.startswith('# Meeting notes EDITED'), (disk or '')[:40])
            ok('autosave: status says saved to disk', 'Saved to disk' in await pg.inner_text('#saveStatus'))
            await pg.evaluate(WRITE, ['note.md', '# Changed by another program\n'])
            await pg.wait_for_timeout(1100)
            await pg.keyboard.type('X'); await pg.wait_for_timeout(1300)
            ok('conflict: changed-on-disk dialog shown', await pg.evaluate("document.querySelector('#dlgConflict').open"))
            if await pg.evaluate("document.querySelector('#dlgConflict').open"):
                await pg.click('#dlgConflict [data-choice=disk]'); await pg.wait_for_timeout(600)
            ok('conflict: "use the version on disk" reloads it', (await pg.evaluate("state.md")).startswith('# Changed by another program'))
            await pg.evaluate(WRITE, ['note.md', NOTE]); await pg.wait_for_timeout(1100)
            await pg.evaluate("window.dispatchEvent(new Event('focus'))"); await pg.wait_for_timeout(800)
            ok('outside change to a file with no edits is picked up silently', 'highlighted words' in await pg.evaluate("state.md"))

            # ------------------------------------------------ 8. ==highlight== in the editor (item 8)
            await set_mode(pg, 'raw', 'edit')
            await pg.evaluate("""() => { const v = editor.view, t = v.state.doc.toString(), i = t.indexOf('Third paragraph');
                v.dispatch({ selection: { anchor: i, head: i + 5 } }); v.focus(); }""")
            await pg.keyboard.press('Control+Shift+H'); await pg.wait_for_timeout(300)
            ok('highlight: Ctrl+Shift+H wraps the selection', '==Third== paragraph' in await pg.evaluate("state.md"))
            await pg.keyboard.press('Control+Shift+H'); await pg.wait_for_timeout(300)
            ok('highlight: pressing again removes it', '==Third==' not in await pg.evaluate("state.md"))
            await set_mode(pg, 'visual', 'edit')
            await pg.evaluate("""() => { const v = editor.view, t = v.state.doc.toString(), i = t.indexOf('Third paragraph');
                v.dispatch({ selection: { anchor: i, head: i + 5 } }); v.focus(); }""")
            await pg.click('#formatBar [data-cmd=highlight]'); await pg.wait_for_timeout(300)
            ok('highlight: format bar button', '==Third== paragraph' in await pg.evaluate("state.md"))
            on = await pg.evaluate("document.querySelector('#formatBar [data-cmd=highlight]').classList.contains('on')")
            ok('highlight: button shows "on" inside highlighted text', on)
            await pg.evaluate("editor.gotoLine(1)"); await pg.wait_for_timeout(300)
            vis = await pg.evaluate("""() => { const lines = [...document.querySelectorAll('.cm-line')].filter((l) => l.textContent.includes('highlighted words'));
                const l = lines[0]; if (!l) return null; const bg = [...l.querySelectorAll('span')].map((s) => getComputedStyle(s).backgroundColor).filter((c) => c !== 'rgba(0, 0, 0, 0)');
                return { text: l.textContent, bg } }""")
            ok('highlight: visual mode hides the == marks and colours the text', vis and '==' not in vis['text'] and vis['bg'], vis)
            await pg.evaluate("editor.replaceAll(state.md.replace('| 1 | 2 |', '| ==hot== | 2 |'))"); await pg.wait_for_timeout(500)
            await pg.evaluate("editor.gotoLine(1)"); await pg.wait_for_timeout(400)
            ok('highlight: inside a table cell in visual mode', await pg.evaluate("[...document.querySelectorAll('.cm-content table mark, .cm-content td mark')].some((m) => m.textContent === 'hot')"))
            await pg.evaluate("editor.replaceAll(state.md.replace('| ==hot== | 2 |', '| 1 | 2 |'))"); await pg.wait_for_timeout(300)

            # ------------------------------------------------ 9. focus mode and typewriter (item 7)
            await open_file(pg, 'long.md'); await set_mode(pg, 'visual', 'edit')
            await pg.click('#btnFocus'); await pg.wait_for_timeout(300)
            await pg.evaluate("editor.gotoLine(5)"); await pg.wait_for_timeout(300)
            fo = await pg.evaluate("""() => { const ed = document.querySelector('.cm-editor'); const ls = [...document.querySelectorAll('.cm-line')];
                const cur = ls.find((l) => l.classList.contains('cm-focusPara')); const other = ls.find((l) => !l.classList.contains('cm-focusPara') && l.textContent.trim());
                return { on: ed.classList.contains('cm-focusMode'), cur: cur && getComputedStyle(cur).opacity, curText: cur && cur.textContent.slice(0, 12), other: other && getComputedStyle(other).opacity } }""")
            ok('focus mode: current paragraph full strength, others dimmed', fo['on'] and fo['cur'] == '1' and fo['other'] and float(fo['other']) < 0.5 and fo['curText'].startswith('Paragraph 1'), fo)
            ok('focus mode: button shows on', (await pg.inner_text('#btnFocus')) == 'Focus: on')
            await pg.click('#btnTypewriter'); await pg.wait_for_timeout(200)
            await pg.evaluate("editor.gotoLine(80)"); await pg.wait_for_timeout(200)
            for _ in range(6):
                await pg.keyboard.press('ArrowDown')
            await pg.keyboard.type('typed '); await pg.wait_for_timeout(700)
            pos = await pg.evaluate("""() => { const v = editor.view, c = v.coordsAtPos(v.state.selection.main.head), r = v.scrollDOM.getBoundingClientRect(); return (c.top - r.top) / r.height }""")
            ok('typewriter: the line being typed stays near the middle', 0.3 < pos < 0.7, round(pos, 2))
            await pg.reload(); await pg.wait_for_timeout(1500)
            ok('focus and typewriter settings remembered after reload', (await pg.inner_text('#btnFocus')) == 'Focus: on' and (await pg.inner_text('#btnTypewriter')) == 'Typewriter: on')
            await pg.click('#btnFocus'); await pg.click('#btnTypewriter'); await pg.wait_for_timeout(200)
            ok('focus mode off removes the dimming', not await pg.evaluate("document.querySelector('.cm-editor').classList.contains('cm-focusMode')"))
            if await pg.is_visible('#spReconnect'):
                await pg.click('#spReconnect'); await pg.wait_for_timeout(800)
            if not await pg.evaluate("!!state.dir && !state.needsReconnect"):
                await pg.evaluate(SETUP, FILES); await pg.click('#spOpen'); await pg.wait_for_timeout(1000)

            # ------------------------------------------------ 10. copy as formatted text (item 6)
            await open_file(pg, 'note.md'); await set_mode(pg, 'visual', 'edit')
            await pg.evaluate("editor.view.dispatch({ selection: { anchor: 0 } })")
            await pg.click('#btnFile'); await pg.click('#btnCopyRich'); await pg.wait_for_timeout(900)
            clip = await pg.evaluate("""async () => { const items = await navigator.clipboard.read(); const out = {};
                for (const it of items) for (const t of it.types) out[t] = await (await it.getType(t)).text(); return out; }""")
            h = clip.get('text/html', '')
            ok('copy: HTML and plain text on the clipboard', h and clip.get('text/plain', '').startswith('# Meeting notes'), list(clip.keys()))
            ok('copy: table with inline borders', re.search(r'<table style="[^"]*border-collapse', h) and re.search(r'<td style="[^"]*border:1px', h), h[:300])
            ok('copy: highlight kept with a background colour', re.search(r'<mark style="background:#fef08a', h))
            ok('copy: no app classes or ids left', 'class=' not in h and ' id=' not in h)
            await pg.evaluate("""() => { const v = editor.view, t = v.state.doc.toString(), i = t.indexOf('Some text'); v.dispatch({ selection: { anchor: i, head: t.indexOf('\\n', i) } }); v.focus(); }""")
            await pg.keyboard.press('Control+Alt+c'); await pg.wait_for_timeout(900)
            clip = await pg.evaluate("""async () => { const items = await navigator.clipboard.read(); const out = {};
                for (const it of items) for (const t of it.types) out[t] = await (await it.getType(t)).text(); return out; }""")
            ok('copy: Ctrl+Alt+C copies only the selection', '<strong' in clip.get('text/html', '') and 'Meeting notes' not in clip.get('text/html', ''), clip.get('text/html', '')[:200])
            await set_mode(pg, 'visual', 'view')
            await pg.evaluate("""() => { const p = document.querySelector('#preview'); const td = p.querySelector('table'); const r = document.createRange(); r.selectNode(td); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }""")
            await pg.keyboard.press('Control+Alt+c'); await pg.wait_for_timeout(900)
            clip = await pg.evaluate("""async () => { const items = await navigator.clipboard.read(); const out = {};
                for (const it of items) for (const t of it.types) out[t] = await (await it.getType(t)).text(); return out; }""")
            ok('copy: View-Only selection on the page is copied as drawn', '<table' in clip.get('text/html', '') and 'Meeting' not in clip.get('text/html', ''), clip.get('text/html', '')[:200])

            # ------------------------------------------------ 11. suggested file name (item 5) with link updating
            await pg.evaluate(WRITE, ['other.md', OTHER])
            await pg.evaluate("async () => { const e = await createDocFile('new-document.md', '---\\ndoc_number: DF-QA-007\\ntitle: \"Leak Test: Method / Limits\"\\n---\\n\\n# Introduction\\n'); await openFileEntry(e); }")
            await pg.wait_for_timeout(900)
            chip = await pg.evaluate("({ hidden: document.querySelector('#stRename').hidden, text: document.querySelector('#stRename').textContent })")
            ok('rename hint: offered for a default name', not chip['hidden'] and 'DF-QA-007 Leak Test Method Limits.md' in chip['text'], chip)
            await pg.click('#stRename'); await pg.wait_for_timeout(500)
            if await pg.evaluate("document.querySelector('#dlgLinks').open"):
                btn = await pg.query_selector('#dlgLinks button[value=update], #dlgLinks [data-choice=update], #dlgLinks button:has-text("Update")')
                if btn: await btn.click()
                await pg.wait_for_timeout(1000)
            paths = await pg.evaluate("state.files.map((f) => f.path)")
            ok('rename hint: file renamed', 'DF-QA-007 Leak Test Method Limits.md' in paths and 'new-document.md' not in paths, paths)
            o = await pg.evaluate(READ, 'other.md')
            ok('rename hint: links to it updated', 'DF-QA-007' in (o or ''), o)
            ok('rename hint: hidden once renamed', await pg.evaluate("document.querySelector('#stRename').hidden"))
            await open_file(pg, 'note.md'); await pg.wait_for_timeout(300)
            ok('rename hint: not offered for a file with its own name', await pg.evaluate("document.querySelector('#stRename').hidden"))
            bad = await pg.evaluate("async () => { try { await createDocFile('CON.md', 'x'); return 'created'; } catch (e) { return e.message; } }")
            ok('new file: Windows reserved name refused', 'reserves' in bad, bad)
            bad = await pg.evaluate("async () => { try { await createDocFile('sub./x.md', 'x'); return 'created'; } catch (e) { return e.message; } }")
            ok('new file: folder name ending in a dot refused', 'dot' in bad, bad)

            # ------------------------------------------------ 12. opening a file from Explorer (item 1)
            res = await pg.evaluate("""async () => { const root = await navigator.storage.getDirectory(); const d = await root.getDirectoryHandle('work');
                const fh = await d.getFileHandle('other.md'); return window.__openLaunchedFiles([fh]); }""")
            await pg.wait_for_timeout(500)
            ok('launch: a file in the open folder opens in a tab', res == ['opened'] and await pg.evaluate("state.filePath") == 'other.md', [res, await pg.evaluate("state.filePath")])
            res = await pg.evaluate("""async () => { const root = await navigator.storage.getDirectory(); const d = await root.getDirectoryHandle('elsewhere');
                const fh = await d.getFileHandle('outside.md'); window.__fh = fh; return window.__openLaunchedFiles([fh]); }""")
            await pg.wait_for_timeout(300)
            bar = await pg.evaluate("({ hidden: document.querySelector('#launchBar').hidden, msg: document.querySelector('#launchMsg').textContent, go: document.querySelector('#launchGo').textContent })")
            ok('launch: a file outside the folder offers to open its folder', res == ['outside'] and not bar['hidden'] and 'Open its folder' in bar['go'], bar)
            await pg.click('#launchAlt'); await pg.wait_for_timeout(700)
            ok('launch: "Just view it" shows the file read-only and unlinked', (await pg.evaluate("state.md")).startswith('# Outside file') and await pg.evaluate("state.fileHandle") is None and await pg.evaluate("state.mode") == 'view')
            await pg.evaluate("""async () => { const root = await navigator.storage.getDirectory(); window.showDirectoryPicker = async (o) => { window.__startIn = o && o.startIn && o.startIn.name; return root.getDirectoryHandle('elsewhere'); }; }""")
            await pg.evaluate("window.__openLaunchedFiles([window.__fh])"); await pg.wait_for_timeout(300)
            await pg.click('#launchGo'); await pg.wait_for_timeout(1200)
            ok('launch: "Open its folder" starts the picker at the file and opens it', await pg.evaluate("window.__startIn") == 'outside.md' and await pg.evaluate("state.filePath") == 'outside.md' and await pg.evaluate("!!state.fileHandle"), [await pg.evaluate("window.__startIn"), await pg.evaluate("state.filePath")])
            await pg.evaluate("state.needsReconnect = true")
            res = await pg.evaluate("window.__openLaunchedFiles([window.__fh])"); await pg.wait_for_timeout(200)
            ok('launch: folder waiting for permission offers Reconnect', res == ['reconnect'] and await pg.inner_text('#launchGo') == 'Reconnect', res)
            await pg.evaluate("state.needsReconnect = false; document.querySelector('#launchBar').hidden = true")
            ok('launch: ignores non-Markdown files', await pg.evaluate("""async () => { const root = await navigator.storage.getDirectory(); const d = await root.getDirectoryHandle('elsewhere'); const fh = await d.getFileHandle('x.txt', { create: true }); return (await window.__openLaunchedFiles([fh])).length === 0; }"""))

            # ------------------------------------------------ 13. other existing features still working
            await pg.evaluate(SETUP, FILES); await pg.evaluate("openFolder()"); await pg.wait_for_timeout(1200)
            await open_file(pg, 'note.md'); await set_mode(pg, 'visual', 'view')
            await pg.click('#preview a:has-text("the other note")'); await pg.wait_for_timeout(700)
            ok('links: a link to another .md opens it', await pg.evaluate("shownPath()") == 'other.md', await pg.evaluate("shownPath()"))
            await pg.keyboard.press('Control+Shift+F'); await pg.wait_for_timeout(300)
            await pg.fill('#searchQ', 'Included text'); await pg.wait_for_timeout(1200)
            sr = await pg.inner_text('#searchRes')
            ok('search across the folder', 'common.md' in sr, sr[:200])
            await pg.keyboard.press('Escape')
            await open_file(pg, 'controlled.md')
            await pg.click('#btnSplit'); await pg.wait_for_timeout(500)
            ok('split view: two groups', await pg.evaluate("document.body.classList.contains('split')"))
            await pg.evaluate("document.querySelector('#btnUnsplit').click()"); await pg.wait_for_timeout(300)
            t0 = await pg.evaluate("document.documentElement.dataset.theme + '|' + (localStorage.getItem('engdocs.theme') || '')")
            await pg.click('#btnTheme'); await pg.wait_for_timeout(200)
            ok('theme button changes the theme', await pg.evaluate("document.documentElement.dataset.theme + '|' + (localStorage.getItem('engdocs.theme') || '')") != t0, t0)
            await pg.click('#btnSetup'); await pg.wait_for_timeout(300)
            await pg.click('#dlgSetup [data-tab=hf]') if await pg.query_selector('#dlgSetup [data-tab=hf]') else await pg.click('[data-tab=hf]')
            ok('page setup: dialog with tabs', await pg.is_visible('#sSize'))
            await pg.keyboard.press('Escape')
            async with pg.expect_download() as dl:
                await pg.click('#btnFile'); await pg.click('#btnDownload')
            d = await dl.value
            ok('download .md named after the document number and revision', d.suggested_filename == 'DF-PR-001_RevA.md', d.suggested_filename)

            # ------------------------------------------------ 14. dark theme draws highlights readably
            await pg.evaluate("document.documentElement.dataset.theme = 'dark'")
            await open_file(pg, 'note.md'); await set_mode(pg, 'visual', 'view')
            c = await pg.evaluate("getComputedStyle(document.querySelector('#preview mark')).backgroundColor")
            ok('dark theme: highlight uses the dark colour', c == 'rgb(122, 90, 14)', c)
            await pg.evaluate("document.documentElement.dataset.theme = 'light'")

            # ------------------------------------------------ 15. phone width
            m = await b.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
            mp = await m.new_page(); merrs = []; mp.on('pageerror', lambda e: merrs.append(str(e)))
            await mp.goto(BASE + 'index.html'); await mp.wait_for_timeout(1200)
            await mp.evaluate(SETUP, FILES); await mp.evaluate("openFolder()"); await mp.wait_for_timeout(1000)
            await open_file(mp, 'note.md')
            sw_ = await mp.evaluate("[document.documentElement.scrollWidth, innerWidth]")
            ok('phone: no sideways scrolling', sw_[0] <= sw_[1], sw_)
            sb = await mp.evaluate("(() => { const s = document.querySelector('#statusbar'); return [s.scrollWidth, s.clientWidth] })()")
            ok('phone: status bar fits', sb[0] <= sb[1] + 1, sb)
            await mp.screenshot(path=os.path.join(OUT, 'phone.png'))
            ok('phone: no page errors', not merrs, merrs[:2])
            await m.close()

            # ------------------------------------------------ 16. offline
            await ctx.set_offline(True)
            await pg.reload(); await pg.wait_for_timeout(1500)
            ok('offline: the app still loads from the cache', await pg.evaluate("typeof EngEditor === 'object' && typeof marked === 'object'"))
            await ctx.set_offline(False)
            await pg.screenshot(path=os.path.join(OUT, 'desktop.png'))
            ok('no page errors during the run', not errs, errs[:3])
            await b.close()
    finally:
        srv.terminate()
    print(f'\n{passes} passed, {len(fails)} failed. Output in {OUT}')
    if fails:
        print('Failed:', *fails, sep='\n  ')
    return len(fails)


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
