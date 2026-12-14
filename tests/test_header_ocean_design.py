#!/usr/bin/env python3
"""
Playwright & Static Verification for the Production Davy Jones Ocean Header v3:
- Clean extraction from shipping_davy_jones_header_v3.html (#ocean-header-prod-css, #headerOuter + #tickerWrap, #ocean-engine-prod)
- Zero showcase leakage (no #ocean-showcase-css, #ocean-showcase-controls, #ocean-snapshot-hook, .zoom-grid, .console-wrap)
- All required IDs & public APIs intact (#headerOuter, #oceanArena, #oceanCanvasBack, #oceanCanvasFront,
  #flyingDutchman, #pirateShip, #ghostShip, #harborCove, #averyTicker, #tickerWrap, window.setOceanSky, window.OceanDirector)
- Live IST clock works by default (isLive=True, hour matches Asia/Kolkata), with zero page/console errors
- Dynamic sky modes (morning/day/evening/night/live), rare events (DUTCHMAN_OVERRIDE, KRAKEN_BREACH),
  Gerstner waves + dual canvases, responsive 0px horizontal overflow across desktop & phone viewports,
  continuous marquee ticker, reduced-motion pinning, and auth gate integrity.
"""

from datetime import datetime, timezone, timedelta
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

SKY_MODES = ("morning", "day", "evening", "night")


def _current_ist_decimal_hour() -> float:
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    return now.hour + now.minute / 60.0


def test_v3_header_production_extraction_and_auth_gate():
    content = INDEX_HTML.read_text(encoding="utf-8")

    # Production v3 blocks present cleanly
    for marker in (
        'id="ocean-header-prod-css"',
        'id="headerOuter"',
        'id="oceanArena"',
        'id="oceanCanvasBack"',
        'id="oceanCanvasFront"',
        'id="flyingDutchman"',
        'id="pirateShip"',
        'id="ghostShip"',
        'id="harborCove"',
        'id="tickerWrap"',
        'id="averyTicker"',
        'id="ocean-engine-prod"',
        "window.setOceanSky",
        "window.OceanDirector",
        "Asia/Kolkata",
        "@keyframes ticker-scroll",
        "@media (prefers-reduced-motion: reduce)",
        "bottomPx: 29, scale: 0.88, z: 2, yFrac: 0.58",
        "bottomPx: 25, scale: 0.98, z: 4, yFrac: 0.63",
        "bottomPx: 23, scale: 1.04, z: 6, yFrac: 0.67",
        "horizonY + (arenaH < 95 ? 20 : 24)",
        "horizonY + (arenaH < 95 ? 27 : 35)",
        "cooldown: id === 'dutchman' ? 18 : 0",
        "s.isDutchman && s.cooldown <= 0",
        "55 + Math.random() * 35",
        "strikeLightningBolt",
        "lightningBoltX",
        'body[data-tab]:not([data-tab="dashboard"]) #oceanArena',
        "drawCelestialSun",
        "VESSEL_ROSTER",
        "applyVesselVariant",
        'data-vessel-name="Queen Anne\'s Revenge"',
        'data-vessel-name="HMS Endeavour"',
        'data-vessel-name="Crimson Monsoon"',
        'data-vessel-name="Golden Horizon"',
        'id="qar-hull"',
        'id="hms-hull"',
        'id="cm-hull"',
        'id="gh-hull"',
        "getHalfW",
        "getShipWaterY",
    ):
        assert marker in content, f"Missing required v3 production marker: {marker}"

    # Ensure top-right masthead status labels are completely removed from HTML/CSS
    for removed in (
        'class="masthead-status"',
        'id="hudRegime"',
        'id="hudEvent"',
    ):
        assert removed not in content, f"Removed top-right status label still present: {removed}"

    # Ensure no showcase-only artifacts leaked into production index.html
    for forbidden in (
        'id="ocean-showcase-css"',
        'id="ocean-showcase-controls"',
        'id="ocean-snapshot-hook"',
        'id="zoomGrid"',
        'id="btnCopyCode"',
        'id="teleVessels"',
        "Abyssal Ocean Director Console",
    ):
        assert forbidden not in content, f"Showcase artifact leaked into index.html: {forbidden}"

    # Reduced motion CSS blocks cover animations across fleet, cove, crew & ticker
    rm_blocks = []
    search_from = 0
    while True:
        rm_idx = content.find("@media (prefers-reduced-motion: reduce)", search_from)
        if rm_idx == -1:
            break
        brace_start = content.index("{", rm_idx)
        depth = 0
        rm_end = brace_start
        for i in range(brace_start, len(content)):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    rm_end = i
                    break
        rm_blocks.append(content[brace_start + 1 : rm_end])
        search_from = rm_end + 1
    assert rm_blocks, "Missing @media (prefers-reduced-motion: reduce)"
    rm_block = "\n".join(rm_blocks)
    for selector in (".sky-star", ".dutchman-aura", ".ticker-track", ".fort-fire-flicker"):
        assert selector in rm_block, f"Reduced-motion blocks missing {selector}"
    assert "animation: none" in rm_block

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


def test_v3_header_live_ist_responsive_and_interactive(web_server):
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

        # 1. Default load: verify live IST clock is active by default (zero query params)
        page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        page.wait_for_timeout(650)

        live_state = page.evaluate(
            """() => {
                const ids = [
                    'headerOuter', 'oceanArena', 'oceanCanvasBack', 'oceanCanvasFront',
                    'flyingDutchman', 'pirateShip', 'ghostShip', 'harborCove', 'averyTicker', 'tickerWrap'
                ];
                const present = Object.fromEntries(ids.map(id => [id, !!document.getElementById(id)]));
                const tel = window.OceanDirector ? window.OceanDirector.getTelemetry() : null;
                const hdr = document.querySelector('.header.header-masthead');
                const p1c = document.getElementById('carrier-pirate1');
                const g1c = document.getElementById('carrier-ghost1');
                return {
                    present,
                    hasSetOceanSky: typeof window.setOceanSky === 'function',
                    hasOceanDirector: !!window.OceanDirector && typeof window.OceanDirector.trigger === 'function',
                    tel,
                    mastheadStatusCount: document.querySelectorAll('#headerOuter .masthead-status, #hudRegime, #hudEvent').length,
                    headerText: hdr ? hdr.innerText.trim() : '',
                    pirateBottom: p1c ? p1c.style.bottom : null,
                    ghostBottom: g1c ? g1c.style.bottom : null,
                    tickerItems: document.querySelectorAll('#averyTicker .ticker-item').length,
                };
            }"""
        )
        assert all(live_state["present"].values()), f"Missing required IDs: {live_state['present']}"
        assert live_state["hasSetOceanSky"] is True
        assert live_state["hasOceanDirector"] is True
        assert live_state["mastheadStatusCount"] == 0
        assert live_state["headerText"].upper() == "SHIPPING INTELLIGENCE"
        assert live_state["pirateBottom"] == "25px"
        assert live_state["ghostBottom"] == "29px"
        assert live_state["tel"] is not None
        assert live_state["tel"]["isLive"] is True, f"Expected live IST by default, got {live_state['tel']}"

        expected_ist = _current_ist_decimal_hour()
        actual_hour = live_state["tel"]["hour"]
        circ_diff = min(abs(actual_hour - expected_ist), 24.0 - abs(actual_hour - expected_ist))
        assert circ_diff <= 0.15, (
            f"IST hour mismatch: actual={actual_hour:.2f}, expected={expected_ist:.2f}"
        )
        assert live_state["tickerItems"] == 24

        # Wait naturally past ~18s initial mythical cooldown and assert Flying Dutchman breaches on its own
        page.wait_for_function(
            "() => window.OceanDirector && window.OceanDirector.getTelemetry().dutchmanState !== 'OFFSCREEN'",
            timeout=22000,
        )
        natural_tel = page.evaluate("() => window.OceanDirector.getTelemetry()")
        assert natural_tel["dutchmanState"] != "OFFSCREEN", (
            f"Expected Flying Dutchman to auto-breach after ~18s, got {natural_tel}"
        )

        # Verify quote author matches quote typography with no rounded pill box
        attr_style = page.evaluate(
            """() => {
                const item = document.querySelector('#averyTicker .ticker-item');
                const attr = document.querySelector('#averyTicker .ticker-attr');
                if (!item || !attr) return null;
                const si = getComputedStyle(item);
                const sa = getComputedStyle(attr);
                return {
                    itemFont: si.fontFamily,
                    attrFont: sa.fontFamily,
                    itemStyle: si.fontStyle,
                    attrStyle: sa.fontStyle,
                    borderRadius: sa.borderRadius,
                    borderWidth: sa.borderTopWidth,
                    text: attr.textContent,
                };
            }"""
        )
        assert attr_style and attr_style["itemFont"] == attr_style["attrFont"]
        assert attr_style["itemStyle"] == attr_style["attrStyle"]
        assert attr_style["borderRadius"] == "0px"
        assert attr_style["borderWidth"] == "0px"
        assert not attr_style["text"].strip().startswith("—")

        # 2. Verify setOceanSky presets + midday sun clearance + return to live IST
        for sky_mode in SKY_MODES:
            page.evaluate("(m) => window.setOceanSky(m)", sky_mode)
            page.wait_for_timeout(120)
            tel = page.evaluate("() => window.OceanDirector.getTelemetry()")
            assert tel["isLive"] is False
            if sky_mode == "day":
                assert tel["isDayArc"] is True
                assert tel["sunY"] >= 31.0, f"Midday sun halo/rays too high (cut by bar): sunY={tel['sunY']}"

        page.evaluate("() => window.setOceanSky('live')")
        page.wait_for_timeout(120)
        assert page.evaluate("() => window.OceanDirector.getTelemetry().isLive") is True

        # Trigger DUTCHMAN_OVERRIDE and verify active non-sinking ships react tactically (FLEEING or ENGAGING)
        page.evaluate("() => window.OceanDirector.trigger('DUTCHMAN_OVERRIDE')")
        page.wait_for_timeout(350)
        dutch_tel = page.evaluate("() => window.OceanDirector.getTelemetry()")
        assert dutch_tel["visibleVessels"] >= 2
        other_states = [
            s["state"]
            for s in dutch_tel["fleet"]
            if s["id"] != "dutchman" and s["state"] not in ("OFFSCREEN", "SINKING")
        ]
        assert other_states and all(st in ("FLEEING", "ENGAGING") for st in other_states), (
            f"Expected vessels near Davy Jones to FLEE or ENGAGE, got {dutch_tel['fleet']}"
        )

        # Ensure a non-Dutchman vessel is inside the open bay before triggering KRAKEN_BREACH
        page.wait_for_function(
            """() => ['pirateShip', 'ghostShip'].some(id => {
                const el = document.getElementById(id);
                if (!el) return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.left > 140 && r.right < 1050;
            })""",
            timeout=16000,
        )
        page.evaluate("() => window.OceanDirector.trigger('KRAKEN_BREACH')")
        page.wait_for_timeout(900)
        ev_state = page.evaluate(
            """() => {
                const fd = document.getElementById('flyingDutchman');
                const r = fd ? fd.getBoundingClientRect() : null;
                return {
                    tel: window.OceanDirector.getTelemetry(),
                    fdRect: r ? { left: r.left, right: r.right, width: r.width, height: r.height } : null,
                    fdOpacity: fd ? parseFloat(getComputedStyle(fd).opacity) : 0,
                };
            }"""
        )
        assert ev_state["fdRect"] and ev_state["fdRect"]["width"] > 0
        assert ev_state["fdOpacity"] >= 0.85

        # Wait through TELEGRAPH + EMERGE + THRASH + SLAM + SINKING for sunken vessel to rotate to a new variant
        page.wait_for_function(
            "() => window.OceanDirector && window.OceanDirector.getTelemetry().fleet.some(s => s.id !== 'dutchman' && s.variant > 0)",
            timeout=20000,
        )
        post_kraken = page.evaluate("() => window.OceanDirector.getTelemetry()")
        rotated_ships = [s for s in post_kraken["fleet"] if s["id"] != "dutchman" and s["variant"] > 0]
        assert rotated_ships, (
            f"Expected Kraken destruction to rotate to a new vessel variant, got {post_kraken['fleet']}"
        )

        # 3. Verify all 5 responsive viewports: 0px horizontal overflow, full-width canvases, clickable controls & marquee
        page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        try:
            page.wait_for_function("() => window.DATA && window.DATA.loaded === true", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(500)

        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(250)

            metrics = page.evaluate(
                """() => {
                    const outer = document.getElementById('headerOuter');
                    const header = document.querySelector('.header.header-masthead');
                    const arena = document.getElementById('oceanArena');
                    const h1 = document.querySelector('.header h1');
                    const ships = document.getElementById('headerShips');
                    const sky = document.querySelector('.header-sky');
                    const cove = document.querySelector('.header-cove');
                    const wavesBack = document.querySelector('.header-waves-back');
                    const wavesFront = document.querySelector('.header-waves-front');
                    const backCanvas = document.getElementById('oceanCanvasBack');
                    const frontCanvas = document.getElementById('oceanCanvasFront');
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
                    function pe(el) { return el ? getComputedStyle(el).pointerEvents : null; }

                    return {
                        scrollWidth: document.documentElement.scrollWidth,
                        innerWidth: window.innerWidth,
                        outerRect: rectObj(outer),
                        headerRect: rectObj(header),
                        arenaRect: rectObj(arena),
                        outerOverflow: outer ? getComputedStyle(outer).overflow : null,
                        arenaOverflowX: arena ? getComputedStyle(arena).overflowX : null,
                        arenaOverflowY: arena ? getComputedStyle(arena).overflowY : null,
                        h1Rect: rectObj(h1),
                        h1Text: h1 ? h1.innerText.trim() : '',
                        backCanvasRect: rectObj(backCanvas),
                        frontCanvasRect: rectObj(frontCanvas),
                        backCanvasPixelW: backCanvas ? backCanvas.width : 0,
                        frontCanvasPixelW: frontCanvas ? frontCanvas.width : 0,
                        coveRect: rectObj(cove),
                        pointerEvents: {
                            arena: pe(arena),
                            ships: pe(ships),
                            sky: pe(sky),
                            cove: pe(cove),
                            wavesBack: pe(wavesBack),
                            wavesFront: pe(wavesFront),
                            backCanvas: pe(backCanvas),
                            frontCanvas: pe(frontCanvas),
                        },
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
                f"Horizontal overflow at {width}x{height}: scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
            )
            outer_r = metrics["outerRect"]
            header_r = metrics["headerRect"]
            arena_r = metrics["arenaRect"]
            assert outer_r and outer_r["height"] > 0
            assert header_r and header_r["height"] > 0
            assert arena_r and arena_r["height"] > 0
            assert header_r["bottom"] <= arena_r["top"] + 1.5
            assert arena_r["left"] <= 1.0 and arena_r["right"] >= width - 1.0
            assert metrics["outerOverflow"] in ("hidden", "clip")
            assert metrics["arenaOverflowX"] in ("hidden", "clip")
            assert metrics["arenaOverflowY"] in ("hidden", "clip")

            for c_name, px_w in (
                ("backCanvasRect", metrics["backCanvasPixelW"]),
                ("frontCanvasRect", metrics["frontCanvasPixelW"]),
            ):
                cr = metrics[c_name]
                assert cr and cr["width"] >= arena_r["width"] - 1.0
                assert px_w >= width - 2

            for pe_name, pe_val in metrics["pointerEvents"].items():
                assert pe_val == "none", f"{pe_name} has pointer-events={pe_val!r} at {width}x{height}"

            assert "SHIPPING INTELLIGENCE" in metrics["h1Text"].upper()
            assert metrics["h1Rect"]["right"] <= width
            assert metrics["logoutHit"], f"Sign Out not clickable at {width}x{height}"
            assert metrics["tabHit"], f"Nav tab not clickable at {width}x{height}"

            tkr_r = metrics["tickerRect"]
            assert tkr_r and 28 <= tkr_r["height"] <= 44
            assert metrics["tickerAnimName"] == "ticker-scroll"
            assert metrics["tickerAnimDuration"] >= 30
            assert metrics["tickerItemCount"] == 24
            assert len(metrics["firstQuoteText"]) > 5

        # Verify dashboard scrolling + dashboard-only animation visibility across tabs
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(150)
        assert page.locator("#oceanArena").is_visible()
        assert page.locator("#tickerWrap").is_visible()

        # Scrolling down and back up on dashboard keeps animation cleanly on dashboard
        page.evaluate("() => window.scrollTo(0, 480)")
        page.wait_for_timeout(100)
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(100)
        assert page.locator("#oceanArena").is_visible()
        assert page.locator("#tickerWrap").is_visible()

        # Switching to non-dashboard tabs hides ocean animation & marquee completely
        for non_dash_tab in ("bunkers", "seasonality"):
            page.locator(f"button.tab-btn[data-tab='{non_dash_tab}']").click()
            page.wait_for_timeout(250)
            assert page.locator(f"#tab-{non_dash_tab}").is_visible()
            assert not page.locator("#oceanArena").is_visible(), (
                f"#oceanArena should be hidden on {non_dash_tab} tab"
            )
            assert not page.locator("#tickerWrap").is_visible(), (
                f"#tickerWrap should be hidden on {non_dash_tab} tab"
            )

        # Returning to Dashboard restores ocean arena & marquee cleanly
        page.locator("button.tab-btn[data-tab='dashboard']").click()
        page.wait_for_timeout(250)
        assert page.locator("#oceanArena").is_visible()
        assert page.locator("#tickerWrap").is_visible()

        browser.close()

    assert page_errors == [], f"Page JS errors detected: {page_errors}"
    assert unexpected_http_errors == [], f"Unexpected HTTP >=400 responses: {unexpected_http_errors}"
    non_404 = [err for err in console_errors if "the server responded with a status of 404" not in err]
    assert non_404 == [], f"Console JS/runtime errors detected: {non_404}"


def test_v3_reduced_motion_and_auth_gate_runtime(web_server):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        rm_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        rm_page = rm_ctx.new_page()
        rm_page.goto(f"{web_server}/index.html", wait_until="domcontentloaded")
        rm_page.wait_for_timeout(350)

        rm_state = rm_page.evaluate(
            """() => {
                const ticker = document.getElementById('averyTicker');
                const aura = document.querySelector('.dutchman-aura');
                const ships = ['flyingDutchman', 'pirateShip', 'ghostShip'].map(id => {
                    const el = document.getElementById(id);
                    const r = el ? el.getBoundingClientRect() : null;
                    return {
                        id,
                        left: r ? r.left : -1,
                        right: r ? r.right : -1,
                        opacity: el ? parseFloat(getComputedStyle(el).opacity) : 0,
                    };
                });
                return {
                    mq: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
                    tickerAnim: ticker ? getComputedStyle(ticker).animationName : null,
                    auraAnim: aura ? getComputedStyle(aura).animationName : null,
                    ships,
                };
            }"""
        )
        assert rm_state["mq"] is True
        assert rm_state["tickerAnim"] == "none"
        assert rm_state["auraAnim"] == "none"
        for s in rm_state["ships"]:
            assert 0 < s["left"] < s["right"] < 1440, f"Ship not pinned on-screen under reduced motion: {s}"
            assert s["opacity"] >= 0.85
        rm_ctx.close()

        auth_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        auth_page = auth_ctx.new_page()
        auth_page.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => false });")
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
