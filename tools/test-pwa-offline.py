#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "playwright>=1.40.0",
# ]
# ///
"""End-to-end PWA test.

Verifies the things the offline layer promises:
  1. The service worker precaches the app SHELL (index.html + data + d3 + app.js + manifest + icons).
  2. The app renders fully OFFLINE — reload with the network cut still draws every quartet card.
  3. A failed (5xx) response does NOT poison the cache — the cachePut() gate in sw.js keeps the
     good cached copy instead of overwriting it with an error body (the #1 subtle PWA cache bug).
     Probed on a non-SHELL url: SHELL entries no longer reach cachePut() at all.
  4. An EVICTED precache neither blanks the screen nor stays broken: the offline fallback page is
     served, and one online load refills the shell.
  5. A PARTIAL precache (document cached, a boot dependency missing — reachable only because the
     precache is per-file rather than atomic) is not served as if it were bootable. Without the
     dependency gate in sw.js this renders a header-only page: no cards, no error, no guidance.

Requirements:
    - Local server running:   python3 -m http.server 8000   (from the repo root)
    - Playwright chromium:     uvx playwright install chromium

Run:
    uv run tools/test-pwa-offline.py
"""
import os
import re
import socket
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://localhost:8000/"
SW = Path(__file__).resolve().parent.parent / "sw.js"
# Claude Code's macOS sandbox forbids the Mach service Chrome's helper processes need.
CHROMIUM_ARGS = ["--single-process"] if os.environ.get("SANDBOX_RUNTIME") == "1" and sys.platform == "darwin" else []


# Highest-numbered versioned cache, not the first key. caches.keys() is in CREATION order, so a
# find() picks the OLDEST when two versions coexist. checkVer() used to carry the same idiom; it
# no longer ranks at all (pwa-starter#17), so this is now the harness's own business — it needs a
# definite answer about what is STORED, which is exactly the question a key can answer.
CURRENT_CACHE_JS = """
  const currentCache = async () => (await caches.keys())
    .filter(k => k.startsWith(PREFIX))
    .map(k => [parseInt(k.slice(PREFIX.length), 10) || 0, k])
    .sort((a, b) => a[0] - b[0]).map(([, k]) => k).pop();
""".replace("PREFIX", '"boccherini-v"')


def server_up(port=8000):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("localhost", port)) == 0


def shell_size():
    """How many entries sw.js's SHELL declares — the precache is complete at this count.

    Derived, not hardcoded: the heal poll and the heal assertion must agree with each other AND
    with sw.js, or adding a shell file silently weakens the test.
    """
    m = re.search(r"const SHELL\s*=\s*\[(.*?)\]", SW.read_text(), re.S)
    if not m:
        raise SystemExit(f"could not parse SHELL out of {SW}")
    # Skip line comments — a quoted filename inside one would otherwise count as a shell entry and
    # inflate the target — via an ALTERNATION rather than a strip pass. Deleting r"//[^\n]*" first
    # also eats the "//" in a URL and every entry after it on that line (sw.js packs six per line),
    # which UNDER-counts instead: shell_n drops, and the `healed < shell_n` assertion below then
    # passes on a precache that never fully healed. Same guard as tools/sw-lint.py's shell_paths().
    return len([s for s in re.findall(r'"([^"]*)"|//[^\n]*', m.group(1)) if s])


def main():
    if not server_up():
        print("ERROR: local server not running. Start it with:  python3 -m http.server 8000")
        return 2

    failures = []
    shell_n = shell_size()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=CHROMIUM_ARGS)
        ctx = browser.new_context()
        page = ctx.new_page()

        # --- 1. Online load: wait for the SW to install, activate, and claim this page ---
        page.goto(URL)
        page.wait_for_selector(".quartet-card")
        page.wait_for_function(
            "async () => !!navigator.serviceWorker.controller"
            " && (await caches.keys()).some(k => k.startsWith('boccherini-v'))",
            timeout=15000,
        )
        online_count = page.eval_on_selector_all(".quartet-card", "els => els.length")
        print(f"online:   {online_count} quartet cards rendered")
        if online_count == 0:
            failures.append("no quartet cards rendered online — test setup broken")

        # Precache assertion: the shell files must actually be in the cache.
        cached = page.evaluate(
            "async () => {" + CURRENT_CACHE_JS +
            "  const k = await currentCache();"
            "  const c = await caches.open(k);"
            "  const reqs = await c.keys();"
            "  return reqs.map(r => new URL(r.url).pathname); }"
        )
        need = ["/index.html", "/opera.json", "/parts.json", "/peters.json", "/difficulty.json",
                "/d3.v7.min.js", "/app.js", "/manifest.json"]
        missing = [n for n in need if not any(pn.endswith(n) for pn in cached)]
        print(f"precache: {len(cached)} entries cached")
        if missing:
            failures.append(f"precache missing expected shell files: {missing}")

        # The "update available" pill must stay hidden on an up-to-date device. checkVer() compares
        # APP_V — the version baked into the running bundle — against the V it parses out of the
        # live sw.js. The parse can still lie (an unanchored scan matching a version name in a
        # comment), pinning a permanent pill that does nothing when tapped, so assert the
        # observable contract rather than the parsing.
        # Needs a RELOAD to mean anything: on a first visit caches.keys() is still empty when
        # checkVer() runs, so it returns before the comparison and never builds the pill. Only a
        # second load exercises installed-vs-latest at all.
        page.reload()
        page.wait_for_selector(".quartet-card", timeout=15000)
        page.wait_for_timeout(2000)             # let checkVer()'s sw.js fetch land
        pill = page.evaluate(
            "() => { const p = document.getElementById('sw-update');"
            "  return p ? { built: true, shown: !p.hidden } : { built: false }; }")
        print(f"pill:     {pill} (must be built and not shown on a current device)")
        if not pill["built"]:
            failures.append(
                "checkVer() never reached the comparison on a reload — the pill assertion below "
                "would be vacuous")
        elif pill["shown"]:
            failures.append(
                "'Update available' pill shown on an up-to-date device — checkVer() read the "
                "wrong installed or latest version")

        # --- 2. Offline reload: every card must still render from cache ---
        ctx.set_offline(True)
        page.reload()
        page.wait_for_selector(".quartet-card", timeout=15000)
        offline_count = page.eval_on_selector_all(".quartet-card", "els => els.length")
        print(f"offline:  {offline_count} quartet cards rendered (network cut)")
        if offline_count != online_count or offline_count == 0:
            failures.append(f"offline render mismatch: {offline_count} offline vs {online_count} online")
        ctx.set_offline(False)

        # --- 3. Cache-poison gate: a 5xx response must not overwrite the good cache ---
        # Probed on a NON-SHELL url, and it has to be: SHELL entries are owned by ensureShellOnce()
        # now, so cachePut() returns early for them and a precached .json is served straight from
        # cache without a revalidate. Pointing this at ./opera.json makes no network request at all
        # — the route never fires and the phase reports INCONCLUSIVE, which in CI is a failure.
        # A query string is a distinct cache key, so ?poison-probe=1 exercises exactly the path the
        # gate still guards: opportunistically cached, not precached.
        probe = "./opera.json?poison-probe=1"
        hits = {"n": 0}

        def kill(route):
            hits["n"] += 1
            route.fulfill(status=500, content_type="text/plain", body="boom")

        # Seed a good cached copy first — there is nothing to poison otherwise. cachePut() doesn't
        # await its put, so the entry can land after fetch() resolves (single-process Chrome in the
        # sandbox loses that race every time): poll briefly instead of checking once.
        seeded = page.evaluate(
            "async (u) => {" + CURRENT_CACHE_JS +
            "  try { await (await fetch(u)).json(); } catch (e) { return 'throw'; }"
            "  const c = await caches.open(await currentCache());"
            "  for (let i = 0; i < 20; i++) {"
            "    const r = await c.match(u);"
            "    if (r) return (await r.json()).length;"
            "    await new Promise(res => setTimeout(res, 100)); }"
            "  return null; }", probe)
        if not isinstance(seeded, int) or seeded <= 0:
            failures.append(
                f"poison probe could not seed a cached copy of {probe} (got {seeded!r}) — "
                "cachePut() should store a non-SHELL json on a 200")

        ctx.route("**/opera.json*", kill)
        poison = page.evaluate(
            "async (u) => {" + CURRENT_CACHE_JS +
            "  let live = null, cache = null;"
            "  try { live = (await (await fetch(u)).json()).length; } catch (e) { live = 'throw'; }"
            "  const k = await currentCache();"
            "  const c = await caches.open(k);"
            "  const cr = await c.match(u);"
            "  try { cache = (await cr.json()).length; } catch (e) { cache = 'throw'; }"
            "  return { live, cache }; }", probe
        )
        ctx.unroute("**/opera.json*")
        if hits["n"] == 0:
            # Some Playwright versions don't route service-worker fetches. Don't claim a pass we didn't earn.
            print("poison:   route never fired — Playwright didn't intercept the SW fetch; gate check INCONCLUSIVE (skipped)")
            # Locally that's honest reporting. In CI it's silent coverage loss: the run goes green
            # having never exercised the gate, which is indistinguishable from having verified it.
            if os.environ.get("CI"):
                failures.append(
                    "cache-poison gate INCONCLUSIVE (Playwright did not intercept the SW fetch) "
                    "— failing because CI is set; a green run must not mean 'never checked'")
        else:
            print(f"poison:   500 injected ({hits['n']}x); live fetch len={poison['live']}, cached len={poison['cache']} (both should be the real data length)")
            if not isinstance(poison["cache"], int) or poison["cache"] <= 0:
                failures.append(f"cache poisoned by a 500 response: cached {probe} length={poison['cache']!r}")
            if not isinstance(poison["live"], int) or poison["live"] <= 0:
                failures.append(f"5xx not served from cache: live fetch length={poison['live']!r}")

        # --- 4. Evicted precache: must not blank, and must self-heal ---
        # iOS reclaims Cache API contents (storage pressure, ~7 idle days) and can leave the
        # cache NAME behind with nothing in it. install only runs on a V bump, so this state
        # used to be terminal: caches.match() missed, respondWith() got undefined, and WebKit
        # failed the navigation with "Returned response is null" -> blank white screen.
        page.evaluate(
            "async () => {" + CURRENT_CACHE_JS +
            "  const k = await currentCache();"
            "  const c = await caches.open(k);"
            "  for (const r of await c.keys()) await c.delete(r); }"
        )
        emptied = page.evaluate(
            "async () => {" + CURRENT_CACHE_JS +
            "  const k = await currentCache();"
            "  return (await (await caches.open(k)).keys()).length; }"
        )
        print(f"evicted:  precache emptied ({emptied} entries left, cache name kept)")

        ctx.set_offline(True)
        nav_err = None
        try:
            page.reload()
        except Exception as exc:            # the old bug surfaced exactly here
            nav_err = str(exc).splitlines()[0]
        try:
            blanked = page.evaluate(
                "() => ({ len: document.body ? document.body.innerHTML.length : -1,"
                "  text: document.body ? document.body.innerText.slice(0, 80) : '' })"
            )
        except Exception as exc:            # context destroyed by the failed navigation
            blanked = {"len": -1, "text": f"<unreachable: {str(exc).splitlines()[0]}>"}
        print(f"evicted:  offline nav -> bodyLen={blanked['len']} :: {blanked['text']!r}"
              + (f"\n          nav error: {nav_err}" if nav_err else ""))
        if blanked["len"] <= 0:
            failures.append(
                "BLANK SCREEN: offline nav with an empty precache served no document"
                + (f" ({nav_err})" if nav_err else ""))
        # Pin the fallback path specifically: a non-empty body would also pass above if a stale
        # index.html were still being served from somewhere.
        elif "nothing cached yet" not in blanked["text"]:
            failures.append(
                f"expected the offline fallback page, got: {blanked['text']!r}")
        ctx.set_offline(False)

        # Back online: app.js pings the SW, ensureShell() refills what's missing.
        page.reload()
        page.wait_for_selector(".quartet-card", timeout=15000)
        healed = page.evaluate(
            "async (want) => {" + CURRENT_CACHE_JS +
            "  const count = async () => {"
            "    const k = await currentCache();"
            "    return k ? (await (await caches.open(k)).keys()).length : 0; };"
            "  for (let i = 0; i < 40; i++) {"
            "    if (await count() >= want) break;"
            "    await new Promise(r => setTimeout(r, 250)); }"
            "  return count(); }",
            shell_n,
        )
        print(f"heal:     precache refilled to {healed}/{shell_n} entries after one online load")
        if healed < shell_n:
            failures.append(
                f"precache did not self-heal: {healed}/{shell_n} entries after an online load")

        # And offline works again without a V bump.
        ctx.set_offline(True)
        again = 0
        try:
            page.reload()
            page.wait_for_selector(".quartet-card", timeout=15000)
            again = page.eval_on_selector_all(".quartet-card", "els => els.length")
        except Exception as exc:
            print(f"heal:     offline reload failed: {str(exc).splitlines()[0]}")
        print(f"heal:     {again} quartet cards rendered offline after self-heal")
        if again != online_count:
            failures.append(f"offline broken after self-heal: {again} vs {online_count} cards")
        ctx.set_offline(False)

        # --- 5. PARTIAL precache: a document that cannot BOOT must not be served ---
        # Per-file puts make this state reachable in a way cache.addAll() never allowed: the cache
        # holds index.html while d3.v7.min.js is missing, because that one file 500'd during
        # install. The document is then served offline, its script request gets an empty 504, and
        # the inline boot throws "d3 is not defined" before its own .catch() can render anything --
        # a bare <h1> over an empty chart, with no cards, no error text and no hint. Emptying the
        # whole cache (phase 4) does NOT cover this: that path has no document to serve and reaches
        # the fallback trivially. Here there is one, and the SW has to decline to use it.
        dropped = page.evaluate(
            "async () => {" + CURRENT_CACHE_JS +
            "  const c = await caches.open(await currentCache());"
            "  let n = 0;"
            "  for (const r of await c.keys())"
            "    if (new URL(r.url).pathname.endsWith('/d3.v7.min.js')) {"
            "      await c.delete(r); n++; }"
            "  return n; }"
        )
        print(f"partial:  dropped {dropped} boot dep (d3.v7.min.js); index.html still cached")
        if dropped != 1:
            failures.append(f"partial-shell probe removed {dropped} entries, expected 1")
        # The HTTP cache has to go too, or this proves nothing: set_offline() blocks the network but
        # Chromium will still satisfy the <script> from its own disk cache, so the page boots and
        # the scenario silently doesn't happen. Verified by removing the SW-side gate and watching
        # this phase render all 91 cards anyway. On a device that has actually evicted its Cache
        # Storage the HTTP cache is long gone, which is the state being reproduced here.
        #
        # CHROMIUM-ONLY: new_cdp_session() has no WebKit equivalent, so this phase cannot simply be
        # ported to the WebKit harness in tools/test-sw-update-offline.py. Say so out loud rather
        # than skipping quietly — without the cache clear this phase passes whether the gate is
        # there or not, and a vacuous pass reads exactly like a real one.
        try:
            ctx.new_cdp_session(page).send("Network.clearBrowserCache")
            http_cache_cleared = True
        except Exception as exc:
            http_cache_cleared = False
            print(f"partial:  cannot clear the HTTP cache ({str(exc).splitlines()[0]})")
        ctx.set_offline(True)
        try:
            page.reload()
        except Exception:
            pass
        try:
            part = page.evaluate(
                "() => ({ len: document.body ? document.body.innerHTML.length : -1,"
                "  cards: document.querySelectorAll('.quartet-card').length,"
                "  text: document.body ? document.body.innerText.slice(0, 80) : '' })"
            )
        except Exception as exc:
            part = {"len": -1, "cards": 0, "text": f"<unreachable: {str(exc).splitlines()[0]}>"}
        print(f"partial:  offline nav -> {part['cards']} cards :: {part['text']!r}")
        if not http_cache_cleared:
            print("partial:  INCONCLUSIVE — the browser HTTP cache can still serve the boot dep, "
                  "so this phase cannot distinguish a working gate from a missing one")
        elif part["cards"] == online_count:
            pass          # d3 came from somewhere legitimate; the page really did boot
        elif "nothing cached yet" not in part["text"]:
            failures.append(
                "a half-populated shell was served as a bootable page: offline nav rendered "
                f"{part['cards']} cards and said {part['text']!r} — expected the offline fallback")
        ctx.set_offline(False)
        page.reload()       # leave the precache healed
        page.wait_for_selector(".quartet-card", timeout=15000)

        browser.close()

    if failures:
        print("\nFAIL:")
        for f in failures:
            print("  -", f)
        return 1
    print("\nPASS: precache + offline render + cache-poison gate + evicted-cache self-heal"
          " + partial-shell gate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
