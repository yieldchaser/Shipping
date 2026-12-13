#!/usr/bin/env python3
"""
Playwright & Static Verification for the Header Ocean Panorama:
- Unified zenith-to-horizon masthead + full-100%-width 3D .ocean-arena (zero hard masthead border, zero mist wall)
- Mega hero flagship #flyingDutchman + 4 fleet craft with pure edge-to-edge cross-screen gliding (zero .ship-bow-3q / shipTurn3D turnaround flaps)
- Immediate visibility (opacity >= 0.85, framed on initial load) across all 4 IST sky modes (morning, day, evening, night)
- Frontier Canvas 2D ocean strata (#oceanCanvasBack + #oceanCanvasFront), caustics, shore wash, bow V-wakes & bioluminescence
- Wave-coupled ship buoyancy (.ship-float[data-ship-float]) & 3D cannons/arcs/splashes + PotC crew
- Dynamic IST time-of-day living sky (?sky=morning|day|evening|night) & micro-detailed sandy cove (crabs, starfish, palms, chest, cottage, lighthouse, zero #lightBoat)
- Mobile index-bar Sign Out fix, continuous floating marquee & prefers-reduced-motion/auth gate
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

SKY_MODES = ("morning", "day", "evening", "night")


def test_reduced_motion_and_auth_gate_in_html():
    content = INDEX_HTML.read_text(encoding="utf-8")

    # Reduced motion CSS rule present and covers header/fleet/cove/cannons/marquee animations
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
        ".ship-float",
        "#flyingDutchman",
        ".dutchman-aura",
        "#pirateShip",
        "#pirateShip2",
        "#ghostShip",
        "#ghostShip2",
        ".crab-scuttle",
        ".crab-leg-a",
        ".crab-leg-b",
        ".palm-frond",
        ".palm-frond-2",
        ".dune-grass",
        ".chest-glint",
        ".beach-foam",
        ".lightboat-beam-left",
        ".cannon-barrel",
        ".cannon-ball",
        ".cannon-splash",
        ".ticker-track",
    ):
        assert selector in rm_block, f"Reduced-motion block missing {selector}"
    assert "animation: none" in rm_block
    for pos in ("6vw", "17vw", "34vw", "53vw", "68vw"):
        assert pos in rm_block, f"Reduced-motion block missing pinned ship position {pos}"

    # Unified zenith masthead + full-width 3D ocean arena (no hard masthead border, no mist wall, no #lightBoat)
    assert 'class="header header-masthead"' in content
    assert 'class="ocean-arena" id="oceanArena"' in content
    assert "header-mist" not in content
    assert 'id="lightBoat"' not in content
    assert "border-bottom: none;" in content

    # Frontier Canvas 2D ocean, caustics, wakes, shore wash, wave-coupled buoyancy & IST time-of-day sky
    for marker in (
        'id="oceanCanvasBack"',
        'id="oceanCanvasFront"',
        "waveYAt(",
        "drawGlitterColumn(",
        "drawCaustics(",
        "drawShipWakes(",
        "drawShoreWash(",
        "maskCoveDryBeach(",
        'data-ship-float="dutchman"',
        'data-ship-float="pirate1"',
        "Asia/Kolkata",
        "window.setOceanSky",
        'id="skySunGroup"',
        'id="skyMoonGroup"',
        'data-sky="morning"',
        'data-sky="day"',
        'data-sky="evening"',
    ):
        assert marker in content, f"Ocean/sky marker missing: {marker}"

    # Mega hero flagship Flying Dutchman + pure edge-to-edge cross-screen gliding (zero turns / zero turnaround flaps)
    assert "perspective: 950px" in content
    assert "transform-style: preserve-3d" in content
    for obsolete in (
        "shipTurn3D",
        "broadsideTurnFade",
        "bowTurnFade",
        "ship-bow-3q",
        "ship-bow-dutchman",
        "ship-turn",
        "turn-dutchman",
        "turn-pirate1",
        "turn-ghost1",
    ):
        assert obsolete not in content, f"Obsolete turn/sliver artifact still present: {obsolete}"
    for marker in (
        'id="flyingDutchman"',
        'class="ship-face-rl"',
        'class="ship-face-lr"',
        "@keyframes glideLR",
        "@keyframes glideRL",
        "@keyframes glideLRMobile",
        "@keyframes glideRLMobile",
        "estimateShipX(",
        "SHIP_DIR",
        "translateZ(",
        "translate3d(",
    ):
        assert marker in content, f"Fleet/gliding marker missing: {marker}"

    # 3D cannons & parabolic arc keyframes
    for marker in (
        'class="cannon-barrel"',
        'class="cannon-ball"',
        'class="cannon-splash"',
        "@keyframes cannonRecoil",
        "@keyframes cannonBallArc",
    ):
        assert marker in content, f"Cannon/combat marker missing: {marker}"

    # Beach & port micro-details (crabs, palms, chest, surf wash, lighthouse)
    for marker in (
        'id="harborCove"',
        'id="wetSandGrad"',
        'id="drySandGrad"',
        'class="beach-foam"',
        'class="crab-scuttle"',
        'class="palm-frond"',
        'class="palm-frond-2"',
        'class="chest-glint"',
        'class="lightboat-beam-left"',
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

        # 1. Verify all 4 dynamic IST time-of-day sky modes via ?sky= query override
        #    AND confirm all 5 ships including #flyingDutchman are visibly in frame & opacity >= 0.85 on initial load
        for sky_mode in SKY_MODES:
            page.goto(
                f"{web_server}/index.html?sky={sky_mode}",
                wait_until="domcontentloaded",
            )
            page.wait_for_timeout(450)
            sky_state = page.evaluate(
                """() => {
                    const header = document.querySelector('.header.header-masthead');
                    const arena = document.getElementById('oceanArena');
                    const sun = document.getElementById('skySunGroup');
                    const moon = document.getElementById('skyMoonGroup');
                    const stars = document.querySelector('.sky-stars');
                    const beams = document.querySelector('.lighthouse-beams');
                    const back = document.getElementById('oceanCanvasBack');
                    const front = document.getElementById('oceanCanvasFront');
                    const hs = header ? getComputedStyle(header) : null;
                    const as = arena ? getComputedStyle(arena) : null;
                    const shipIds = ['flyingDutchman', 'pirateShip', 'pirateShip2', 'ghostShip', 'ghostShip2'];
                    const ships = shipIds.map(id => {
                        const el = document.getElementById(id);
                        if (!el) return { id, present: false };
                        const r = el.getBoundingClientRect();
                        let effOpacity = 1;
                        let cur = el;
                        while (cur && cur.nodeType === 1) {
                            effOpacity *= parseFloat(getComputedStyle(cur).opacity);
                            cur = cur.parentElement;
                        }
                        return {
                            id,
                            present: true,
                            left: r.left,
                            right: r.right,
                            width: r.width,
                            height: r.height,
                            svgOpacity: parseFloat(getComputedStyle(el).opacity),
                            effOpacity,
                        };
                    });
                    return {
                        dataSky: arena ? arena.getAttribute('data-sky') : null,
                        headerBg: hs ? hs.backgroundColor : null,
                        headerBorderB: hs ? hs.borderBottomWidth : null,
                        arenaBgImage: as ? as.backgroundImage : '',
                        sunOpacity: sun ? parseFloat(getComputedStyle(sun).opacity) : -1,
                        moonOpacity: moon ? parseFloat(getComputedStyle(moon).opacity) : -1,
                        starsOpacity: stars ? parseFloat(getComputedStyle(stars).opacity) : -1,
                        beamsOpacity: beams ? parseFloat(getComputedStyle(beams).opacity) : -1,
                        backW: back ? back.width : 0,
                        backH: back ? back.height : 0,
                        frontW: front ? front.width : 0,
                        frontH: front ? front.height : 0,
                        bow3qCount: document.querySelectorAll('.ship-bow-3q').length,
                        turnCount: document.querySelectorAll('.ship-turn').length,
                        ships,
                    };
                }"""
            )
            assert sky_state["dataSky"] == sky_mode
            assert sky_state["headerBg"] == "rgba(0, 0, 0, 0)"
            assert sky_state["headerBorderB"] == "0px"
            assert "rgb(13, 21, 32)" in sky_state["arenaBgImage"], (
                f"Expected unified dark zenith rgb(13, 21, 32) in {sky_mode}, got {sky_state['arenaBgImage']}"
            )
            assert sky_state["backW"] > 0 and sky_state["backH"] > 0
            assert sky_state["frontW"] > 0 and sky_state["frontH"] > 0
            assert sky_state["bow3qCount"] == 0
            assert sky_state["turnCount"] == 0
            assert len(sky_state["ships"]) == 5
            for ship in sky_state["ships"]:
                assert ship["present"], f"Missing ship {ship['id']} in {sky_mode}"
                assert ship["width"] > 0 and ship["height"] > 0, (
                    f"Ship {ship['id']} collapsed at 1440x900 in {sky_mode}: {ship}"
                )
                assert ship["left"] >= -5 and ship["right"] <= 1445, (
                    f"Ship {ship['id']} not cleanly in frame at 1440x900 in {sky_mode}: {ship}"
                )
                assert ship["effOpacity"] >= 0.85, (
                    f"Ship {ship['id']} too dim ({ship['effOpacity']}) in {sky_mode}: {ship}"
                )
            if sky_mode == "night":
                assert sky_state["sunOpacity"] == 0
                assert sky_state["moonOpacity"] == 1
                assert sky_state["starsOpacity"] == 1
                assert sky_state["beamsOpacity"] == 1
            else:
                assert sky_state["sunOpacity"] == 1
                assert sky_state["moonOpacity"] == 0
                if sky_mode == "day":
                    assert sky_state["starsOpacity"] == 0
                    assert sky_state["beamsOpacity"] == 0

        # 1b. Verify initial-load visibility at 390x844 mobile in day & evening (4:30 PM IST)
        mob_ctx = browser.new_context(viewport={"width": 390, "height": 844})
        mob_page = mob_ctx.new_page()
        for mob_sky in ("day", "evening"):
            mob_page.goto(
                f"{web_server}/index.html?sky={mob_sky}",
                wait_until="domcontentloaded",
            )
            mob_page.wait_for_timeout(450)
            mob_state = mob_page.evaluate(
                """() => {
                    const ids = ['flyingDutchman', 'pirateShip', 'pirateShip2', 'ghostShip', 'ghostShip2'];
                    return {
                        scrollWidth: document.documentElement.scrollWidth,
                        innerWidth: window.innerWidth,
                        ships: ids.map(id => {
                            const el = document.getElementById(id);
                            const carrier = el ? el.closest('.ship-carrier') : null;
                            const hiddenMobile = carrier ? getComputedStyle(carrier).display === 'none' : true;
                            const r = el ? el.getBoundingClientRect() : null;
                            let effOpacity = 1;
                            let cur = el;
                            while (cur && cur.nodeType === 1) {
                                effOpacity *= parseFloat(getComputedStyle(cur).opacity);
                                cur = cur.parentElement;
                            }
                            return {
                                id,
                                hiddenMobile,
                                left: r ? r.left : 0,
                                right: r ? r.right : 0,
                                width: r ? r.width : 0,
                                effOpacity,
                            };
                        }),
                    };
                }"""
            )
            assert mob_state["scrollWidth"] <= mob_state["innerWidth"], (
                f"Mobile horizontal overflow in {mob_sky}: {mob_state}"
            )
            visible_mob_ships = [s for s in mob_state["ships"] if not s["hiddenMobile"]]
            assert len(visible_mob_ships) >= 4
            fd_mob = next(s for s in visible_mob_ships if s["id"] == "flyingDutchman")
            assert fd_mob["width"] > 0 and fd_mob["left"] >= -5 and fd_mob["right"] <= 395
            for s in visible_mob_ships:
                assert s["width"] > 0 and s["left"] < 390 and s["right"] > 0, (
                    f"Mobile ship {s['id']} not in frame in {mob_sky}: {s}"
                )
                assert s["effOpacity"] >= 0.85, (
                    f"Mobile ship {s['id']} opacity too low in {mob_sky}: {s}"
                )
        mob_ctx.close()

        # 2. Full responsive, layout, 3D, Canvas 2D wave & interactive checks across all 5 viewports
        page.goto(f"{web_server}/index.html?sky=evening", wait_until="domcontentloaded")
        try:
            page.wait_for_function(
                "() => window.DATA && window.DATA.loaded === true", timeout=15000
            )
        except Exception:
            pass
        page.wait_for_timeout(600)

        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(250)

            metrics = page.evaluate(
                """() => {
                    const outer = document.querySelector('.header-outer');
                    const header = document.querySelector('.header.header-masthead');
                    const arena = document.querySelector('.ocean-arena');
                    const h1 = document.querySelector('.header h1');
                    const ships = document.querySelector('.header-ships');
                    const sky = document.querySelector('.header-sky');
                    const seaBase = document.querySelector('.header-sea-base');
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

                    function pointerEventsOf(el) {
                        return el ? getComputedStyle(el).pointerEvents : null;
                    }

                    const dutchmanCarrier = document.querySelector('.carrier-dutchman');
                    const pirateCarrier = document.querySelector('.carrier-pirate1');
                    const ghostCarrier = document.querySelector('.carrier-ghost1');
                    const dutchmanFloat = document.querySelector('[data-ship-float="dutchman"]');
                    const pirateFloat = document.querySelector('[data-ship-float="pirate1"]');
                    const dutchmanEl = document.getElementById('flyingDutchman');
                    const dutchmanRect = rectObj(dutchmanEl);
                    const pirate1Rect = rectObj(document.getElementById('pirateShip'));
                    const coveEl = document.getElementById('harborCove');

                    return {
                        scrollWidth: document.documentElement.scrollWidth,
                        innerWidth: window.innerWidth,
                        outerRect: rectObj(outer),
                        headerRect: rectObj(header),
                        arenaRect: rectObj(arena),
                        outerOverflow: outer ? getComputedStyle(outer).overflow : null,
                        headerOverflow: header ? getComputedStyle(header).overflow : null,
                        arenaOverflowX: arena ? getComputedStyle(arena).overflowX : null,
                        arenaOverflowY: arena ? getComputedStyle(arena).overflowY : null,
                        h1Rect: rectObj(h1),
                        h1Text: h1 ? h1.innerText.trim() : '',
                        shipsRect: rectObj(ships),
                        shipsPerspective: ships ? getComputedStyle(ships).perspective : null,
                        shipsTransformStyle: ships ? getComputedStyle(ships).transformStyle : null,
                        skyRect: rectObj(sky),
                        seaBaseRect: rectObj(seaBase),
                        coveRect: rectObj(cove),
                        wavesBackRect: rectObj(wavesBack),
                        wavesFrontRect: rectObj(wavesFront),
                        backCanvasRect: rectObj(backCanvas),
                        frontCanvasRect: rectObj(frontCanvas),
                        backCanvasPixelW: backCanvas ? backCanvas.width : 0,
                        frontCanvasPixelW: frontCanvas ? frontCanvas.width : 0,
                        dutchmanCarrierAnim: dutchmanCarrier ? getComputedStyle(dutchmanCarrier).animationName : null,
                        pirateCarrierAnim: pirateCarrier ? getComputedStyle(pirateCarrier).animationName : null,
                        ghostCarrierAnim: ghostCarrier ? getComputedStyle(ghostCarrier).animationName : null,
                        dutchmanOpacity: dutchmanEl ? parseFloat(getComputedStyle(dutchmanEl).opacity) : 0,
                        dutchmanFloatTransform: dutchmanFloat ? dutchmanFloat.style.transform : '',
                        pirateFloatTransform: pirateFloat ? pirateFloat.style.transform : '',
                        dutchmanRect,
                        pirate1Rect,
                        hasShips: ['flyingDutchman', 'pirateShip', 'pirateShip2', 'ghostShip', 'ghostShip2'].every(id => !!document.getElementById(id)),
                        bow3qCount: document.querySelectorAll('.ship-bow-3q').length,
                        shipTurnCount: document.querySelectorAll('.ship-turn').length,
                        hasHarborCove: !!coveEl,
                        crabCount: coveEl ? coveEl.querySelectorAll('.crab-scuttle').length : 0,
                        palmCount: coveEl ? coveEl.querySelectorAll('.palm-frond, .palm-frond-2').length : 0,
                        hasStarfish: coveEl ? !!coveEl.querySelector('polygon[fill="#ff6b1a"]') : false,
                        hasTreasureChest: coveEl ? !!coveEl.querySelector('.chest-glint') : false,
                        hasKeeperCottage: coveEl ? coveEl.querySelectorAll('.lantern-glow').length >= 3 : false,
                        hasLightBoat: !!document.getElementById('lightBoat'),
                        hasLeftMist: !!document.querySelector('.header-mist'),
                        cannonBarrelCount: document.querySelectorAll('.cannon-barrel').length,
                        cannonBallCount: document.querySelectorAll('.cannon-ball').length,
                        cannonSplashCount: document.querySelectorAll('.cannon-splash').length,
                        swordArmCount: document.querySelectorAll('.sword-arm-a, .sword-arm-b').length,
                        clashSparkCount: document.querySelectorAll('.clash-spark').length,
                        runnerCount: document.querySelectorAll('.pirate-runner').length,
                        decorativePointerEvents: {
                            arena: pointerEventsOf(arena),
                            ships: pointerEventsOf(ships),
                            sky: pointerEventsOf(sky),
                            seaBase: pointerEventsOf(seaBase),
                            cove: pointerEventsOf(cove),
                            wavesBack: pointerEventsOf(wavesBack),
                            wavesFront: pointerEventsOf(wavesFront),
                            backCanvas: pointerEventsOf(backCanvas),
                            frontCanvas: pointerEventsOf(frontCanvas),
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

            # Two-tier header: prominent masthead cleanly above full-100%-width 3D ocean arena
            outer_r = metrics["outerRect"]
            header_r = metrics["headerRect"]
            arena_r = metrics["arenaRect"]
            assert outer_r and outer_r["height"] > 0
            assert header_r and header_r["height"] > 0
            assert arena_r and arena_r["height"] > 0
            assert header_r["bottom"] <= arena_r["top"] + 1.5, (
                f"Masthead overlaps ocean arena at {width}x{height}: "
                f"header.bottom={header_r['bottom']} > arena.top={arena_r['top']}"
            )
            assert arena_r["left"] <= 1.0 and arena_r["right"] >= width - 1.0, (
                f"Ocean arena not full-100%-width at {width}x{height}: {arena_r}"
            )
            assert metrics["outerOverflow"] in ("hidden", "clip")
            assert metrics["headerOverflow"] in ("hidden", "clip")
            assert metrics["arenaOverflowX"] in ("hidden", "clip")
            assert metrics["arenaOverflowY"] in ("hidden", "clip")

            # Decorative ocean layers bounded cleanly inside .ocean-arena
            for layer_name in ("shipsRect", "skyRect", "seaBaseRect", "coveRect", "wavesBackRect", "wavesFrontRect"):
                lr = metrics[layer_name]
                assert lr is not None, f"Missing {layer_name} at {width}x{height}"
                assert lr["top"] >= arena_r["top"] - 1.5
                assert lr["bottom"] <= arena_r["bottom"] + 1.5
                assert lr["left"] >= arena_r["left"] - 1.5
                assert lr["right"] <= arena_r["right"] + 1.5

            # Full-width Canvas 2D ocean strata (zero seam / zero cutoff)
            assert metrics["seaBaseRect"]["width"] >= arena_r["width"] - 1.0
            for c_name, px_w in (
                ("backCanvasRect", metrics["backCanvasPixelW"]),
                ("frontCanvasRect", metrics["frontCanvasPixelW"]),
            ):
                cr = metrics[c_name]
                assert cr is not None
                assert cr["left"] <= arena_r["left"] + 1.0
                assert cr["right"] >= arena_r["right"] - 1.0
                assert cr["width"] >= arena_r["width"] - 1.0
                assert px_w >= width - 2

            for pe_name, pe_val in metrics["decorativePointerEvents"].items():
                assert pe_val == "none", (
                    f"Decorative layer {pe_name} has pointer-events={pe_val!r} at {width}x{height}"
                )

            # True 3D perspective + wave-coupled buoyancy + pure cross-screen gliding + Flying Dutchman + 4 ships + micro-detailed cove + PotC crew
            assert metrics["shipsPerspective"] == "950px"
            assert metrics["shipsTransformStyle"] == "preserve-3d"
            assert metrics["hasShips"]
            assert metrics["bow3qCount"] == 0, "Obsolete .ship-bow-3q turnaround flaps must be removed"
            assert metrics["shipTurnCount"] == 0, "Obsolete .ship-turn wrappers must be removed"
            assert metrics["hasHarborCove"]
            assert metrics["crabCount"] >= 2
            assert metrics["palmCount"] >= 2
            assert metrics["hasStarfish"] is True
            assert metrics["hasTreasureChest"] is True
            assert metrics["hasKeeperCottage"] is True
            assert metrics["hasLightBoat"] is False, "#lightBoat must be removed"
            assert metrics["hasLeftMist"] is False, "Left mist wall must be removed"
            if width <= 768:
                assert metrics["dutchmanCarrierAnim"] == "glideRLMobile"
                assert metrics["pirateCarrierAnim"] == "glideLRMobile"
                assert metrics["ghostCarrierAnim"] == "glideRLMobile"
            else:
                assert metrics["dutchmanCarrierAnim"] == "glideRL"
                assert metrics["pirateCarrierAnim"] == "glideLR"
                assert metrics["ghostCarrierAnim"] == "glideRL"
            assert metrics["dutchmanOpacity"] >= 0.85
            assert "translate3d(" in metrics["dutchmanFloatTransform"]
            assert "translate3d(" in metrics["pirateFloatTransform"]
            assert metrics["cannonBarrelCount"] >= 3
            assert metrics["cannonBallCount"] >= 3
            assert metrics["cannonSplashCount"] >= 3
            assert metrics["swordArmCount"] >= 6
            assert metrics["clashSparkCount"] >= 3
            assert metrics["runnerCount"] >= 3

            # Masthead H1 visible inside header without clipping; Flying Dutchman & pirate flagship cleanly inside ocean arena below H1
            assert "SHIPPING INTELLIGENCE" in metrics["h1Text"].upper()
            assert metrics["h1Rect"]["right"] <= width
            assert metrics["h1Rect"]["bottom"] <= header_r["bottom"] + 1.5
            fd_r = metrics["dutchmanRect"]
            assert fd_r and fd_r["width"] > 0 and fd_r["left"] < width and fd_r["right"] > 0
            assert fd_r["top"] >= metrics["h1Rect"]["bottom"] - 1.0, (
                f"Flying Dutchman overlaps SHIPPING INTELLIGENCE at {width}x{height}: {fd_r} vs h1 {metrics['h1Rect']}"
            )
            assert fd_r["top"] >= arena_r["top"] - 6.0, (
                f"Flying Dutchman clipped too high above ocean arena at {width}x{height}: {fd_r} vs arena {arena_r}"
            )
            p1 = metrics["pirate1Rect"]
            assert p1 and p1["width"] > 0 and p1["left"] < width and p1["right"] > 0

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


def test_pure_cross_screen_gliding_no_turns(web_server):
    """Verify all 5 vessels glide purely edge-to-edge bow-first without 3D turnarounds or thin-sliver flips."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width, height in ((1440, 900), (390, 844)):
            for sky_mode in ("day", "evening"):
                context = browser.new_context(viewport={"width": width, "height": height})
                page = context.new_page()
                page.goto(f"{web_server}/index.html?sky={sky_mode}", wait_until="domcontentloaded")
                page.wait_for_timeout(300)

                t0_ships = page.evaluate(
                    """() => {
                        const specs = [
                            { id: 'flyingDutchman', carrier: '.carrier-dutchman', dir: -1, face: '.ship-face-rl' },
                            { id: 'pirateShip',     carrier: '.carrier-pirate1',  dir:  1, face: '.ship-face-lr' },
                            { id: 'ghostShip',      carrier: '.carrier-ghost1',   dir: -1, face: '.ship-face-rl' },
                            { id: 'pirateShip2',    carrier: '.carrier-pirate2',  dir:  1, face: '.ship-face-lr' },
                            { id: 'ghostShip2',     carrier: '.carrier-ghost2',   dir: -1, face: '.ship-face-rl' },
                        ];
                        const turnAnims = document.querySelectorAll('.header-ships *');
                        const badAnimNames = [];
                        for (const node of turnAnims) {
                            const animName = getComputedStyle(node).animationName;
                            if (/shipTurn3D|broadsideTurnFade|bowTurnFade|patrol/i.test(animName)) {
                                badAnimNames.push(animName);
                            }
                        }
                        return {
                            badAnimNames,
                            bow3qCount: document.querySelectorAll('.ship-bow-3q').length,
                            shipTurnCount: document.querySelectorAll('.ship-turn').length,
                            ships: specs.map(s => {
                                const svg = document.getElementById(s.id);
                                const carrier = document.querySelector(s.carrier);
                                const faceEl = carrier ? carrier.querySelector(s.face) : null;
                                const hidden = carrier ? getComputedStyle(carrier).display === 'none' : true;
                                const r = svg ? svg.getBoundingClientRect() : null;
                                return {
                                    id: s.id,
                                    dir: s.dir,
                                    hidden,
                                    animName: carrier ? getComputedStyle(carrier).animationName : null,
                                    faceTransform: faceEl ? getComputedStyle(faceEl).transform : null,
                                    left: r ? r.left : 0,
                                    width: r ? r.width : 0,
                                    opacity: svg ? parseFloat(getComputedStyle(svg).opacity) : 0,
                                };
                            }),
                        };
                    }"""
                )

                assert t0_ships["badAnimNames"] == []
                assert t0_ships["bow3qCount"] == 0
                assert t0_ships["shipTurnCount"] == 0

                # Wait 1.6s of real animation playback and confirm monotonic bow-first glide with zero width collapse
                page.wait_for_timeout(1600)
                t1_ships = page.evaluate(
                    """() => {
                        const ids = ['flyingDutchman', 'pirateShip', 'ghostShip', 'pirateShip2', 'ghostShip2'];
                        const out = {};
                        for (const id of ids) {
                            const svg = document.getElementById(id);
                            const r = svg ? svg.getBoundingClientRect() : null;
                            out[id] = { left: r ? r.left : 0, width: r ? r.width : 0 };
                        }
                        return out;
                    }"""
                )

                expected_lr = "glideLRMobile" if width <= 768 else "glideLR"
                expected_rl = "glideRLMobile" if width <= 768 else "glideRL"
                for s0 in t0_ships["ships"]:
                    if s0["hidden"]:
                        assert width <= 420 and s0["id"] == "pirateShip2"
                        continue
                    assert s0["animName"] == (expected_lr if s0["dir"] > 0 else expected_rl)
                    assert s0["opacity"] >= 0.85
                    if s0["dir"] > 0:
                        assert s0["faceTransform"] and s0["faceTransform"].startswith("matrix(-1,"), (
                            f"Expected scaleX(-1) bow-first LR facing on {s0['id']}: {s0['faceTransform']}"
                        )
                    s1 = t1_ships[s0["id"]]
                    delta_x = s1["left"] - s0["left"]
                    if s0["dir"] > 0:
                        assert delta_x > 5.0, f"{s0['id']} did not glide left-to-right: {delta_x}"
                    else:
                        assert delta_x < -5.0, f"{s0['id']} did not glide right-to-left: {delta_x}"
                    assert s1["width"] >= s0["width"] * 0.95, (
                        f"{s0['id']} width shrank unexpectedly during glide: {s0['width']} -> {s1['width']}"
                    )

                context.close()

        browser.close()


def test_reduced_motion_and_auth_gate_runtime(web_server):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 1. Reduced motion emulation
        rm_ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            reduced_motion="reduce",
        )
        rm_page = rm_ctx.new_page()
        rm_page.goto(f"{web_server}/index.html?sky=night", wait_until="domcontentloaded")
        rm_page.wait_for_timeout(300)

        rm_state = rm_page.evaluate(
            """() => {
                const mq = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
                const dCarrier = document.querySelector('.ship-carrier.carrier-dutchman');
                const dFloat = document.querySelector('[data-ship-float="dutchman"]');
                const carrier = document.querySelector('.ship-carrier.carrier-pirate1');
                const shipFloat = document.querySelector('[data-ship-float="pirate1"]');
                const crab = document.querySelector('.crab-scuttle');
                const palm = document.querySelector('.palm-frond');
                const beam = document.querySelector('.lightboat-beam-left');
                const cannonBall = document.querySelector('.cannon-ball');
                const tickerTrack = document.getElementById('averyTicker');
                const pinnedShips = ['flyingDutchman', 'pirateShip', 'pirateShip2', 'ghostShip', 'ghostShip2'].map(id => {
                    const el = document.getElementById(id);
                    const c = el ? el.closest('.ship-carrier') : null;
                    const r = el ? el.getBoundingClientRect() : null;
                    return {
                        id,
                        carrierAnim: c ? getComputedStyle(c).animationName : null,
                        left: r ? r.left : -1,
                        right: r ? r.right : -1,
                        opacity: el ? parseFloat(getComputedStyle(el).opacity) : 0,
                    };
                });
                return {
                    mq,
                    dCarrierAnim: dCarrier ? getComputedStyle(dCarrier).animationName : null,
                    dFloatAnim: dFloat ? getComputedStyle(dFloat).animationName : null,
                    carrierAnim: carrier ? getComputedStyle(carrier).animationName : null,
                    floatAnim: shipFloat ? getComputedStyle(shipFloat).animationName : null,
                    floatInlineTransform: shipFloat ? shipFloat.style.transform : null,
                    bow3qCount: document.querySelectorAll('.ship-bow-3q').length,
                    shipTurnCount: document.querySelectorAll('.ship-turn').length,
                    crabAnim: crab ? getComputedStyle(crab).animationName : null,
                    palmAnim: palm ? getComputedStyle(palm).animationName : null,
                    beamAnim: beam ? getComputedStyle(beam).animationName : null,
                    cannonBallAnim: cannonBall ? getComputedStyle(cannonBall).animationName : null,
                    tickerAnim: tickerTrack ? getComputedStyle(tickerTrack).animationName : null,
                    carrierLeft: carrier ? carrier.getBoundingClientRect().left : -1,
                    pinnedShips,
                };
            }"""
        )
        assert rm_state["mq"] is True
        assert rm_state["dCarrierAnim"] == "none"
        assert rm_state["dFloatAnim"] == "none"
        assert rm_state["carrierAnim"] == "none"
        assert rm_state["floatAnim"] == "none"
        assert rm_state["floatInlineTransform"] == "none"
        assert rm_state["bow3qCount"] == 0
        assert rm_state["shipTurnCount"] == 0
        assert rm_state["crabAnim"] == "none"
        assert rm_state["palmAnim"] == "none"
        assert rm_state["beamAnim"] == "none"
        assert rm_state["cannonBallAnim"] == "none"
        assert rm_state["tickerAnim"] == "none"
        assert rm_state["carrierLeft"] > 0
        for ps in rm_state["pinnedShips"]:
            assert ps["carrierAnim"] == "none"
            assert ps["left"] > 0 and ps["right"] < 1440, f"Reduced-motion ship not pinned on-screen: {ps}"
            assert ps["opacity"] >= 0.85, f"Reduced-motion ship too dim: {ps}"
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
