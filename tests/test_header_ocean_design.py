#!/usr/bin/env python3
"""
Playwright & Static Verification for the Header Ocean Panorama v3:
- Seamless full-width multi-layer wave tiling (zero vertical cutoff seam)
- Sandy beach cove, timber jetty, lighthouse & moored #lightBoat
- GPU-composited bidirectional 4-ship patrol (forward <-> backward)
- Visible sword-dueling & running pirates, crisp moon & stars
- Mobile index-bar Sign Out fix & continuous floating marquee
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = REPO_ROOT / "index.html"

VIEWPORTS = [
    (1440, 900),
    (1280, 800),
    (768, 1024),
    (390, 844),
    (360, 740),
]


def test_reduced_motion_and_auth_gate_in_html():
    content = INDEX_HTML.read_text(encoding="utf-8")

    # Reduced motion CSS rule present and covers header/fleet/cove/marquee animations
    rm_idx = content.find("@media (prefers-reduced-motion: reduce)")
    assert rm_idx != -1, "Missing @media (prefers-reduced-motion: reduce) CSS block"
    brace_start = content.index("{", rm_idx)
    depth = 0
    rm_end = brace_start
    for i in range(brace_start, len(content)):
        ch = content[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                rm_end = i
                break
    rm_block = content[brace_start + 1 : rm_end]
    for selector in (
        ".ship-carrier",
        ".ship-turn",
        ".wave-ribbon",
        ".beach-foam",
        "#lightBoat",
        ".ticker-track",
    ):
        assert selector in rm_block, f"Reduced-motion block missing {selector}"
    assert "animation: none" in rm_block

    # Bidirectional GPU patrol keyframes (translate3d + scaleX flip)
    assert "@keyframes patrolPirate1" in content
    assert "@keyframes shipTurnFlip" in content
    assert "scaleX(-1)" in content
    assert "translate3d(" in content

    # Sandy beach cove & lighthouse markup
    for marker in (
        'id="harborCove"',
        'id="wetSandGrad"',
        'id="drySandGrad"',
        'class="beach-foam"',
        'id="lightBoat"',
    ):
        assert marker in content, f"Harbor cove marker missing: {marker}"

    # Auth gate markup and script wiring remain intact
    for marker in (
        "auth-locked",
        'id="authGateModal"',
        'id="authGateForm"',
        'id="authLogoutBtn"',
        "isPlatformAuthenticated",
        "handlePlatformAuth",
        "handlePlatformLogout",
        "bootPlatformAfterAuth",
        "_AUTH_KEY",
    ):
        assert marker in content, f"Auth gate marker missing: {marker}"

    # Captain's Log clicker pager removed; continuous floating marquee restored
    assert 'id="tickerNextBtn"' not in content
    assert 'id="tickerStage"' not in content
    assert "@keyframes ticker-scroll" in content


def test_header_ocean_responsive_and_interactive(web_server):
    console_errors = []
    page_errors = []
    unexpected_http_errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on(
            "console",
            lambda msg: console_errors.append(msg.text)
            if msg.type == "error"
            else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "response",
            lambda res: unexpected_http_errors.append((res.status, res.url))
            if res.status >= 400
            and (res.url.endswith("/index.html") or "/vendor/" in res.url)
            else None,
        )

        page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        try:
            page.wait_for_function(
                "() => window.DATA && window.DATA.loaded === true", timeout=15000
            )
        except Exception:
            pass
        page.wait_for_timeout(600)

        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(200)

            metrics = page.evaluate(
                """() => {
                    const outer = document.querySelector('.header-outer');
                    const header = document.querySelector('.header');
                    const h1 = document.querySelector('.header h1');
                    const ships = document.querySelector('.header-ships');
                    const sky = document.querySelector('.header-sky');
                    const seaBase = document.querySelector('.header-sea-base');
                    const cove = document.querySelector('.header-cove');
                    const wavesBack = document.querySelector('.header-waves-back');
                    const wavesFront = document.querySelector('.header-waves-front');
                    const waveRibbons = Array.from(document.querySelectorAll('.wave-ribbon')).map(r => {
                        const br = r.getBoundingClientRect();
                        const tiles = Array.from(r.querySelectorAll('.wave-tile')).map(t => {
                            const tr = t.getBoundingClientRect();
                            return { left: tr.left, right: tr.right, width: tr.width };
                        });
                        return { left: br.left, right: br.right, width: br.width, tiles };
                    });
                    const logoutBtn = document.getElementById('authLogoutBtn');
                    const activeTab = document.querySelector('.tab-btn.active') || document.querySelector('.tab-btn');
                    const tickerWrap = document.getElementById('tickerWrap');
                    const tickerTrack = document.getElementById('averyTicker');
                    const tickerItems = document.querySelectorAll('#averyTicker .ticker-item');

                    function rectObj(el) {
                        if (!el) return null;
                        const r = el.getBoundingClientRect();
                        return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
                    }

                    function hitTest(el) {
                        if (!el) return false;
                        const r = el.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) return false;
                        const cx = r.left + r.width / 2;
                        const cy = r.top + r.height / 2;
                        if (cx < 0 || cx > window.innerWidth || cy < 0 || cy > window.innerHeight) return false;
                        const hit = document.elementFromPoint(cx, cy);
                        return !!hit && (hit === el || el.contains(hit));
                    }

                    function pointerEventsOf(el) {
                        return el ? getComputedStyle(el).pointerEvents : null;
                    }

                    const pirateCarrier = document.querySelector('.carrier-pirate1');
                    const pirateTurn = document.querySelector('.turn-pirate1');
                    const pirate1Rect = rectObj(document.getElementById('pirateShip'));

                    return {
                        scrollWidth: document.documentElement.scrollWidth,
                        innerWidth: window.innerWidth,
                        outerRect: rectObj(outer),
                        headerRect: rectObj(header),
                        outerOverflow: outer ? getComputedStyle(outer).overflow : null,
                        headerOverflow: header ? getComputedStyle(header).overflow : null,
                        h1Rect: rectObj(h1),
                        h1Text: h1 ? h1.innerText.trim() : '',
                        shipsRect: rectObj(ships),
                        skyRect: rectObj(sky),
                        seaBaseRect: rectObj(seaBase),
                        coveRect: rectObj(cove),
                        wavesBackRect: rectObj(wavesBack),
                        wavesFrontRect: rectObj(wavesFront),
                        waveRibbons,
                        pirateCarrierAnim: pirateCarrier ? getComputedStyle(pirateCarrier).animationName : null,
                        pirateTurnAnim: pirateTurn ? getComputedStyle(pirateTurn).animationName : null,
                        pirate1Rect,
                        hasShips: ['pirateShip', 'pirateShip2', 'ghostShip', 'ghostShip2'].every(id => !!document.getElementById(id)),
                        hasHarborCove: !!document.getElementById('harborCove') && !!document.getElementById('lightBoat'),
                        swordArmCount: document.querySelectorAll('.sword-arm-a, .sword-arm-b').length,
                        clashSparkCount: document.querySelectorAll('.clash-spark').length,
                        runnerCount: document.querySelectorAll('.pirate-runner').length,
                        decorativePointerEvents: {
                            ships: pointerEventsOf(ships),
                            sky: pointerEventsOf(sky),
                            seaBase: pointerEventsOf(seaBase),
                            cove: pointerEventsOf(cove),
                            wavesBack: pointerEventsOf(wavesBack),
                            wavesFront: pointerEventsOf(wavesFront),
                        },
                        logoutRect: rectObj(logoutBtn),
                        logoutHit: hitTest(logoutBtn),
                        tabHit: hitTest(activeTab),
                        tickerRect: rectObj(tickerWrap),
                        tickerAnimName: tickerTrack ? getComputedStyle(tickerTrack).animationName : null,
                        tickerAnimDuration: tickerTrack ? parseFloat(getComputedStyle(tickerTrack).animationDuration) : 0,
                        tickerItemCount: tickerItems.length,
                        firstQuoteText: tickerItems.length ? tickerItems[0].innerText.trim() : '',
                    };
                }"""
            )

            assert metrics["scrollWidth"] <= metrics["innerWidth"], (
                f"Horizontal overflow at {width}x{height}: "
                f"scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
            )

            # Header & decorative layers bounded cleanly
            outer_r = metrics["outerRect"]
            assert outer_r and outer_r["height"] > 0
            assert metrics["outerOverflow"] in ("hidden", "clip")
            assert metrics["headerOverflow"] in ("hidden", "clip")
            for layer_name in ("shipsRect", "skyRect", "seaBaseRect", "coveRect", "wavesBackRect", "wavesFrontRect"):
                lr = metrics[layer_name]
                assert lr is not None, f"Missing {layer_name} at {width}x{height}"
                assert lr["top"] >= outer_r["top"] - 1.5
                assert lr["bottom"] <= outer_r["bottom"] + 1.5
                assert lr["left"] >= outer_r["left"] - 1.5
                assert lr["right"] <= outer_r["right"] + 1.5

            # Wave cutoff seam guard: sea-base spans 100%, every wave-ribbon spans 2x viewport cleanly
            assert metrics["seaBaseRect"]["width"] >= outer_r["width"] - 1.0
            assert len(metrics["waveRibbons"]) == 3
            for idx, wr in enumerate(metrics["waveRibbons"]):
                assert wr["width"] >= outer_r["width"] * 1.95, (
                    f"Wave ribbon {idx} too narrow at {width}x{height}: {wr['width']} vs {outer_r['width']}"
                )
                assert wr["left"] <= outer_r["left"] + 1.0, (
                    f"Wave ribbon {idx} left gap at {width}x{height}: {wr['left']}"
                )
                assert wr["right"] >= outer_r["right"] - 1.0, (
                    f"Wave ribbon {idx} right cutoff seam at {width}x{height}: {wr['right']} < {outer_r['right']}"
                )
                assert len(wr["tiles"]) == 2
                assert abs(wr["tiles"][0]["right"] - wr["tiles"][1]["left"]) <= 1.5

            for pe_name, pe_val in metrics["decorativePointerEvents"].items():
                assert pe_val == "none", (
                    f"Decorative layer {pe_name} has pointer-events={pe_val!r} at {width}x{height}"
                )

            # GPU bidirectional patrol + grandiose ships + cove + pirate action
            assert metrics["hasShips"]
            assert metrics["hasHarborCove"]
            assert "patrolPirate1" in (metrics["pirateCarrierAnim"] or "")
            assert metrics["pirateTurnAnim"] == "shipTurnFlip"
            assert metrics["swordArmCount"] >= 4
            assert metrics["clashSparkCount"] >= 2
            assert metrics["runnerCount"] >= 2
            if width <= 480:
                assert metrics["pirate1Rect"]["right"] > metrics["h1Rect"]["right"]
                assert metrics["pirate1Rect"]["left"] < width

            # Header H1 visible inside header
            assert "SHIPPING INTELLIGENCE" in metrics["h1Text"].upper()
            assert metrics["h1Rect"]["right"] <= width

            # Sign Out and nav tab controls clickable
            assert metrics["logoutHit"], (
                f"Sign Out button not clickable at {width}x{height}: rect={metrics['logoutRect']}"
            )
            assert metrics["tabHit"], f"Nav tab button not clickable at {width}x{height}"

            # Continuous floating marquee visible, single sleek row, non-empty text
            tkr_r = metrics["tickerRect"]
            assert tkr_r and 28 <= tkr_r["height"] <= 44, (
                f"Unexpected marquee height {tkr_r} at {width}x{height}"
            )
            assert metrics["tickerAnimName"] == "ticker-scroll"
            assert metrics["tickerAnimDuration"] >= 30
            assert metrics["tickerItemCount"] == 50
            assert len(metrics["firstQuoteText"]) > 5

        # Verify tab switching remains functional (e.g. Bunkers tab)
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(150)
        page.locator("button.tab-btn[data-tab='bunkers']").click()
        page.wait_for_timeout(250)
        assert page.locator("#tab-bunkers").is_visible()

        browser.close()

    assert page_errors == [], f"Page JS errors detected: {page_errors}"
    assert unexpected_http_errors == [], (
        f"Unexpected HTTP >=400 responses: {unexpected_http_errors}"
    )
    non_404_console_errors = [
        err
        for err in console_errors
        if "the server responded with a status of 404" not in err
    ]
    assert non_404_console_errors == [], (
        f"Console JS/runtime errors detected: {non_404_console_errors}"
    )


def test_reduced_motion_and_auth_gate_runtime(web_server):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 1. Reduced motion emulation
        rm_ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            reduced_motion="reduce",
        )
        rm_page = rm_ctx.new_page()
        rm_page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        rm_page.wait_for_timeout(300)

        rm_state = rm_page.evaluate(
            """() => {
                const mq = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
                const carrier = document.querySelector('.ship-carrier.carrier-pirate1');
                const turn = document.querySelector('.turn-pirate1');
                const wave = document.querySelector('.wave-ribbon.fore');
                const lightBoat = document.getElementById('lightBoat');
                const tickerTrack = document.getElementById('averyTicker');
                return {
                    mq,
                    carrierAnim: carrier ? getComputedStyle(carrier).animationName : null,
                    turnAnim: turn ? getComputedStyle(turn).animationName : null,
                    waveAnim: wave ? getComputedStyle(wave).animationName : null,
                    lightBoatAnim: lightBoat ? getComputedStyle(lightBoat).animationName : null,
                    tickerAnim: tickerTrack ? getComputedStyle(tickerTrack).animationName : null,
                    carrierLeft: carrier ? carrier.getBoundingClientRect().left : -1,
                };
            }"""
        )
        assert rm_state["mq"] is True
        assert rm_state["carrierAnim"] == "none"
        assert rm_state["turnAnim"] == "none"
        assert rm_state["waveAnim"] == "none"
        assert rm_state["lightBoatAnim"] == "none"
        assert rm_state["tickerAnim"] == "none"
        assert rm_state["carrierLeft"] > 0
        rm_ctx.close()

        # 2. Auth gate locks unauthenticated non-webdriver session
        auth_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        auth_page = auth_ctx.new_page()
        auth_page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', { get: () => false });"
        )
        auth_page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        auth_page.wait_for_timeout(300)
        locked = auth_page.evaluate(
            """() => ({
                hasLockedClass: document.documentElement.classList.contains('auth-locked'),
                modalDisplay: getComputedStyle(document.getElementById('authGateModal')).display,
            })"""
        )
        assert locked["hasLockedClass"] is True
        assert locked["modalDisplay"] == "flex"
        auth_ctx.close()

        browser.close()
