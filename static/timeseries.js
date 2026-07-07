// A timeline graph strip docked above the date slider — YouTube-"most-replayed"
// style: the browning evolution drawn over the timeline, with year tick marks, a
// playhead that tracks the slider, click/drag to scrub, and "draw a region" to
// overlay coloured lines. Powered by the real-zarr DuckDB endpoints.
//
// Each host page sets (after creating its map):
//   window.tsMap    = map instance (MapLibre Map or Leaflet Map)
//   window.tsKind   = "maplibre" | "leaflet"
//   window.tsSlider = the date <input type=range>
(function () {
    var map = window.tsMap, kind = window.tsKind || "maplibre";
    var sliderEl = window.tsSlider || document.getElementById("slider");
    var controls = document.querySelector(window.tsControls || "#controls");
    if (!map || !sliderEl) { console.warn("timeseries.js: tsMap/tsSlider missing"); return; }

    var PALETTE = ["#fdae61", "#3a86ff", "#e63946", "#06d6a0", "#ffd166", "#b5179e", "#48cae4", "#ff7b00"];
    var DATES = [], baseVals = [], regions = [], boxes = [], cur = -1;
    var drawing = false, dragging = false, start = null, leafBoxes = null;
    var W = 0, H = 0;

    var css = "" +
        ".ts-strip{position:fixed;left:0;right:0;bottom:56px;height:60px;z-index:900;background:rgba(13,15,18,.93);border-top:1px solid #232a33;font-family:Arial,sans-serif}" +
        ".ts-strip canvas{width:100%;height:100%;display:block;cursor:ew-resize}" +
        ".ts-tools{position:absolute;top:4px;right:8px;display:flex;gap:6px;z-index:2}" +
        ".ts-tools button{background:rgba(27,34,43,.9);color:#cdd5de;border:1px solid #313a45;border-radius:5px;font-size:11px;padding:3px 8px;cursor:pointer}" +
        ".ts-tools button.on{background:#2a4a8f;border-color:#3a86ff;color:#fff}" +
        ".ts-cap{position:absolute;top:4px;left:10px;font-size:11px;color:#7f8893;z-index:2}" +
        ".ts-cap b{color:#9fd3ff}" +
        "@media (max-width:640px){.ts-strip{bottom:62px;height:54px}.ts-cap{display:none}}";
    var st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);

    var strip = document.createElement("div"); strip.className = "ts-strip";
    strip.innerHTML = "<canvas></canvas><div class='ts-cap'><b>Browning</b> over time — draw box(es) to compare</div>" +
        "<div class='ts-tools'><span class='ts-status' style='color:#8b94a0;font-size:11px;margin-right:4px'></span>" +
        "<button class='ts-draw'>▭ region</button><button class='ts-clear'>clear</button></div>";
    document.body.appendChild(strip);
    var canvas = strip.querySelector("canvas"), ctx = canvas.getContext("2d");
    var statusEl = strip.querySelector(".ts-status");
    var drawBtn = strip.querySelector(".ts-draw");
    // A host page (e.g. maplibre-vector) can own region drawing via its own Traces
    // panel; in that case hide this button and skip the strip's box-draw handlers.
    if (window.tsNoBoxDraw) drawBtn.style.display = "none";
    drawBtn.onclick = function () { setDrawing(!drawing); };
    strip.querySelector(".ts-clear").onclick = function () {
        regions = []; boxes = []; cur = -1; setBoxes(); statusEl.textContent = ""; render();
    };

    // Make room for the strip + resize the map.
    var mapEl = document.getElementById("map");
    function layout() {
        var ch = controls ? controls.offsetHeight : 56;
        strip.style.bottom = ch + "px";
        var b = ch + strip.offsetHeight;
        if (mapEl) mapEl.style.bottom = b + "px";
        var lg = document.querySelector(".legend"); if (lg) lg.style.bottom = (b + 8) + "px";
        try { kind === "maplibre" ? map.resize() : map.invalidateSize(); } catch (e) {}
    }

    function resize() {
        var dpr = window.devicePixelRatio || 1, r = canvas.getBoundingClientRect();
        W = r.width; H = r.height; canvas.width = W * dpr; canvas.height = H * dpr;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0); render();
    }
    window.addEventListener("resize", function () { layout(); resize(); });
    // Keep the canvas aligned if the slider shifts (date label / status text width).
    if (window.ResizeObserver) {
        var ro = new ResizeObserver(function () { render(); });
        if (controls) ro.observe(controls);
        ro.observe(sliderEl);
    }

    // ---------- data ----------
    fetch("/dates").then(function (r) { return r.json(); }).then(function (j) {
        DATES = j.dates || []; baseVals = DATES.map(function () { return null; }); layout(); resize();
        fetch("/timeseries_all").then(function (r) { return r.json(); }).then(function (j2) {
            var m = {}; (j2.series || []).forEach(function (s) { m[s.date] = s.mean_score; });
            baseVals = DATES.map(function (d) { return d in m ? m[d] : null; }); render();
        }).catch(function () {});
    });

    // ---------- region drawing on the map ----------
    function setDrawing(on) {
        drawing = on; drawBtn.classList.toggle("on", on);
        if (kind === "maplibre") {
            ["dragPan", "boxZoom", "touchZoomRotate", "doubleClickZoom"].forEach(function (k) { try { on ? map[k].disable() : map[k].enable(); } catch (e) {} });
            map.getCanvas().style.cursor = on ? "crosshair" : "";
        } else { on ? map.dragging.disable() : map.dragging.enable(); map.getContainer().style.cursor = on ? "crosshair" : ""; }
    }
    function rectRing(a, b) { var x1 = Math.min(a.lng, b.lng), x2 = Math.max(a.lng, b.lng), y1 = Math.min(a.lat, b.lat), y2 = Math.max(a.lat, b.lat); return [[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]; }
    function pf(a, b, color) { return { type: "Feature", properties: { color: color }, geometry: { type: "Polygon", coordinates: [rectRing(a, b)] } }; }
    function ll(e) { return kind === "maplibre" ? { lng: e.lngLat.lng, lat: e.lngLat.lat } : { lng: e.latlng.lng, lat: e.latlng.lat }; }
    function setBoxes() {
        if (kind === "maplibre") { if (map.getSource("ts-box")) map.getSource("ts-box").setData({ type: "FeatureCollection", features: boxes }); }
        else if (leafBoxes) { leafBoxes.clearLayers(); boxes.forEach(function (f) { var c = f.geometry.coordinates[0]; L.rectangle([[c[0][1], c[0][0]], [c[2][1], c[2][0]]], { color: f.properties.color, weight: 2, fillOpacity: 0.16 }).addTo(leafBoxes); }); }
    }
    function startRegion() { cur = regions.length; var color = PALETTE[cur % PALETTE.length]; regions.push({ color: color, vals: [] }); boxes.push(pf({ lng: 0, lat: 0 }, { lng: 0, lat: 0 }, color)); }
    function onStart(e) { if (!drawing) return; if (kind === "maplibre" && e.originalEvent && e.originalEvent.touches && e.originalEvent.touches.length > 1) return; dragging = true; start = ll(e); if (e.originalEvent && e.originalEvent.preventDefault) e.originalEvent.preventDefault(); startRegion(); }
    function onMove(e) { if (!dragging) return; boxes[cur] = pf(start, ll(e), regions[cur].color); setBoxes(); queryLive(boxes[cur], cur); }
    function onEnd(e) { if (!dragging) return; dragging = false; boxes[cur] = pf(start, (e && (e.lngLat || e.latlng)) ? ll(e) : start, regions[cur].color); setBoxes(); query(boxes[cur], cur); setDrawing(false); }
    if (!window.tsNoBoxDraw) {
        map.on("mousedown", onStart); map.on("mousemove", onMove); map.on("mouseup", onEnd);
        if (kind === "maplibre") { map.on("touchstart", onStart); map.on("touchmove", onMove); map.on("touchend", onEnd); }
    }

    var lastLive = 0, inflight = false;
    function queryLive(p, idx) { var now = Date.now(); if (inflight || now - lastLive < 300) return; lastLive = now; query(p, idx); }
    function query(p, idx) {
        inflight = true;
        fetch("/timeseries", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) })
            .then(function (r) { return r.json(); }).then(function (j) {
                var m = {}; (j.series || []).forEach(function (s) { m[s.date] = s.mean_score; });
                if (regions[idx]) regions[idx].vals = DATES.map(function (d) { return d in m ? m[d] : null; });
                statusEl.textContent = regions.length + " region(s) · " + (j.n_cells || 0).toLocaleString() + " cells";
                render();
            }).catch(function () { statusEl.textContent = "query error"; }).finally(function () { inflight = false; });
    }

    // ---------- render ----------
    function yRange() {
        var vals = []; baseVals.forEach(function (v) { if (v != null) vals.push(v); });
        regions.forEach(function (r) { r.vals.forEach(function (v) { if (v != null) vals.push(v); }); });
        if (!vals.length) return [-1, 0.5];
        var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals); if (mn === mx) { mn -= 1; mx += 1; }
        return [mn, mx];
    }
    // Align the drawable area to the date slider's track so the year ticks and the
    // playhead sit exactly above the slider thumb, leaving matching empty margins on
    // each side. Read live (the slider width shifts with the date label / status text).
    function geom() {
        var cr = canvas.getBoundingClientRect(), sr = sliderEl.getBoundingClientRect();
        var TH = 8;   // ~half the slider thumb, so the ends line up with the thumb travel
        var padL = Math.max(2, sr.left - cr.left + TH);
        var padR = Math.max(2, cr.right - sr.right + TH);
        if (padL + padR > W - 8) { padL = padR = 3; }   // controls not laid out yet → fallback
        return { padL: padL, padR: padR, left: cr.left };
    }

    function render() {
        if (!W || !DATES.length) return;
        ctx.clearRect(0, 0, W, H);
        var g = geom(), padL = g.padL, padR = g.padR, top = 9, bot = H - 13, n = DATES.length;
        var rng = yRange(), mn = rng[0], mx = rng[1];
        var xat = function (i) { return n <= 1 ? padL : padL + i / (n - 1) * (W - padL - padR); };
        // browning (low score) spikes UP, like a "most-browned" graph
        var yat = function (v) { return bot - ((mx - v) / (mx - mn)) * (bot - top); };

        // year ticks + labels
        ctx.font = "9px Arial"; ctx.textBaseline = "alphabetic";
        for (var i = 0; i < n; i++) {
            if (i === 0 || DATES[i].slice(0, 4) !== DATES[i - 1].slice(0, 4)) {
                var x = xat(i);
                ctx.strokeStyle = "#262c35"; ctx.lineWidth = 1;
                ctx.beginPath(); ctx.moveTo(x, top - 4); ctx.lineTo(x, bot); ctx.stroke();
                ctx.fillStyle = "#8b94a0"; ctx.fillText(DATES[i].slice(0, 4), x + 3, H - 3);
            }
        }

        function drawSeries(vals, color, width, fill) {
            ctx.lineWidth = width; ctx.strokeStyle = color; ctx.beginPath();
            var started = false, fx0 = null, fx1 = null;
            for (var i = 0; i < n; i++) {
                var v = vals[i]; if (v == null) { started = false; continue; }
                var x = xat(i), y = yat(v); if (fx0 == null) fx0 = x; fx1 = x;
                if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
            }
            ctx.stroke();
            if (fill && fx0 != null) {
                ctx.lineTo(fx1, bot); ctx.lineTo(fx0, bot); ctx.closePath();
                ctx.fillStyle = "rgba(255,255,255,.06)"; ctx.fill();
            }
        }
        drawSeries(baseVals, "rgba(255,255,255,.55)", 1.2, true);
        regions.forEach(function (r) { drawSeries(r.vals, r.color, 1.8, false); });

        // playhead at the current date
        var idx = Math.max(0, Math.min(n - 1, +sliderEl.value || 0)), px = xat(idx);
        ctx.strokeStyle = "#e07020"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(px, top - 6); ctx.lineTo(px, bot); ctx.stroke();
        ctx.fillStyle = "#e07020"; ctx.beginPath(); ctx.moveTo(px - 4, top - 6); ctx.lineTo(px + 4, top - 6); ctx.lineTo(px, top); ctx.closePath(); ctx.fill();
    }

    // ---------- scrub on the strip ----------
    function scrubAt(clientX) {
        var g = geom(), span = W - g.padL - g.padR;
        var f = span > 0 ? (clientX - g.left - g.padL) / span : 0;
        var idx = Math.round(Math.max(0, Math.min(1, f)) * (DATES.length - 1));
        sliderEl.value = idx; sliderEl.dispatchEvent(new Event("input", { bubbles: true })); render();
    }
    var scrubbing = false;
    canvas.addEventListener("pointerdown", function (e) { scrubbing = true; scrubAt(e.clientX); });
    window.addEventListener("pointermove", function (e) { if (scrubbing) scrubAt(e.clientX); });
    window.addEventListener("pointerup", function () { scrubbing = false; });

    // playhead follows the slider (incl. programmatic play)
    var last = null;
    (function loop() { if (sliderEl.value !== last) { last = sliderEl.value; render(); } requestAnimationFrame(loop); })();

    // box layer + initial layout once the map is ready
    function ready() {
        if (kind === "maplibre") {
            if (!map.getSource("ts-box")) {
                map.addSource("ts-box", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
                map.addLayer({ id: "ts-box-fill", type: "fill", source: "ts-box", paint: { "fill-color": ["get", "color"], "fill-opacity": 0.16 } });
                map.addLayer({ id: "ts-box-line", type: "line", source: "ts-box", paint: { "line-color": ["get", "color"], "line-width": 2 } });
            }
        } else { leafBoxes = L.layerGroup().addTo(map); }
        layout(); resize();
    }
    if (kind === "maplibre") { (map.isStyleLoaded && map.isStyleLoaded()) ? ready() : map.on("load", ready); }
    else { map.whenReady(ready); }
})();
