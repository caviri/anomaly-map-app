// Traces workbench for the vector map. A top-left panel where you draw regions and
// overlay their time series to compare. Each "trace" = a region × a combination
// method (sign ∈ {All, Browning −, Greening +} × aggregate ∈ {Average, Total}),
// named and coloured. Powered by the real-zarr DuckDB /timeseries endpoint.
// Host page sets window.tsMap (MapLibre) and window.tsNoBoxDraw = true.
(function () {
    var map = window.tsMap;
    var panel = document.getElementById("ts-panel");
    if (!map || !panel || !window.Chart) { console.warn("traces.js: missing map/panel/Chart"); return; }

    var PALETTE = ["#ff7b00", "#3a86ff", "#e63946", "#06d6a0", "#b5179e", "#ffd166", "#48cae4", "#9b5de5"];
    var SIGNS = [["all", "All"], ["neg", "Browning (−)"], ["pos", "Greening (+)"]];
    var AGGS = [["mean", "Average"], ["sum", "Total"]];
    var METHOD_LABEL = function (s, a) {
        var sl = SIGNS.find(function (x) { return x[0] === s; })[1];
        var al = AGGS.find(function (x) { return x[0] === a; })[1];
        return (s === "all" ? "" : sl + " · ") + al;
    };

    var DATES = [], baseVals = [], baseCounts = [], traces = [], nextColor = 0, chart = null;
    var drawing = false, dragging = false, start = null, pendingBox = null;

    // ---- panel UI ----
    var sec = document.createElement("div");
    sec.className = "tsp-sec";
    sec.innerHTML =
        "<div class='tsp-h'>Traces — compare regions</div>" +
        "<button class='tsp-new' id='tsp-new'>+ New region</button>" +
        "<div class='tsp-hint' id='tsp-hint' style='display:none'>Drag a box on the map…</div>" +
        "<div id='tsp-formwrap'></div>" +
        "<div id='tsp-list'></div>" +
        "<div class='tsp-charthead'><span title='Average = mean anomaly over forest pixels with a valid (cloud-free) observation that date. Pixels with no observation are excluded (not 0), so low-coverage dates can spike. Near-zero (light-grey) pixels count at their real value. Hover a point for the observed-pixel count; click the plot to jump the date.' style='cursor:help'>Compare over time&nbsp;ⓘ</span>" +
        "<span class='tsp-chart-btns'><button id='tsp-collapse-chart' title='Hide / show plot'>▾</button>" +
        "<button id='tsp-expand' title='Expand / resize'>⤢</button></span></div>" +
        "<div id='tsp-chartwrap'><canvas id='tsp-chart'></canvas></div>";
    panel.appendChild(sec);
    var newBtn = sec.querySelector("#tsp-new"),
        hint = sec.querySelector("#tsp-hint"),
        formWrap = sec.querySelector("#tsp-formwrap"),
        listEl = sec.querySelector("#tsp-list");

    // panel styles (so any page with #ts-panel + traces.js is styled) + expand modal
    var st = document.createElement("style");
    st.textContent =
        "#ts-panel{position:fixed;top:56px;left:10px;z-index:20;width:300px;max-width:80vw;max-height:calc(100vh - 130px);overflow-y:auto;background:rgba(13,15,18,.92);border:1px solid #232a33;border-radius:8px;color:#dfe6ee;font-family:Arial,sans-serif;font-size:12px;backdrop-filter:blur(6px);box-shadow:0 2px 14px rgba(0,0,0,.4)}" +
        ".tsp-sec{padding:9px 11px;border-bottom:1px solid #232a33}.tsp-sec:last-child{border-bottom:none}" +
        ".tsp-h{font-weight:700;color:#9fd3ff;font-size:10px;text-transform:uppercase;letter-spacing:.5px;margin-bottom:6px}" +
        "#ts-panel label{display:flex;align-items:center;gap:6px;cursor:pointer;margin-top:3px}" +
        "#ts-panel .sw{width:12px;height:12px;border:1px solid #555;flex-shrink:0}" +
        "#ts-panel input[type=checkbox]{cursor:pointer;flex-shrink:0}" +
        ".tsp-new{width:100%;background:#2a4a8f;border:1px solid #3a86ff;color:#fff;border-radius:5px;padding:6px;cursor:pointer;font-size:12px}" +
        ".tsp-new.on{background:#8f4d12;border-color:#e09f59}" +
        ".tsp-trace{display:flex;align-items:center;gap:6px;margin-top:5px}" +
        ".tsp-trace .dot{width:10px;height:10px;border-radius:50%;flex-shrink:0}" +
        ".tsp-trace .nm{flex:1;background:none;border:none;border-bottom:1px solid transparent;color:#dfe6ee;font-size:12px;min-width:0;padding:1px 0}" +
        ".tsp-trace .nm:focus{outline:none;border-bottom-color:#3a86ff}" +
        ".tsp-trace .mt{color:#8b94a0;font-size:9px;white-space:nowrap}" +
        ".tsp-trace .x{cursor:pointer;color:#8b94a0;padding:0 2px}.tsp-trace .x:hover{color:#e63946}" +
        ".tsp-form{margin-top:6px;background:rgba(27,34,43,.8);border-radius:5px;padding:8px}" +
        ".tsp-form select,.tsp-form input{width:100%;margin-top:4px;background:#1a2129;color:#dfe6ee;border:1px solid #313a45;border-radius:4px;padding:3px 4px;font-size:12px}" +
        ".tsp-form .rw{display:flex;gap:5px;margin-top:6px}" +
        ".tsp-form .rw button{flex:1;border-radius:4px;padding:4px;cursor:pointer;border:1px solid #313a45;background:#1a2129;color:#dfe6ee;font-size:12px}" +
        ".tsp-form .rw button.add{background:#2a4a8f;border-color:#3a86ff;color:#fff}" +
        ".tsp-hint{color:#8b94a0;font-size:11px;margin:4px 0}" +
        "#tsp-chartwrap{position:relative;height:150px;margin-top:7px}" +
        ".tsp-charthead{display:flex;align-items:center;justify-content:space-between;margin-top:8px;color:#9fd3ff;font-size:10px;text-transform:uppercase;letter-spacing:.5px;font-weight:700}" +
        "#tsp-expand{background:rgba(27,34,43,.9);color:#cdd5de;border:1px solid #313a45;border-radius:4px;cursor:pointer;font-size:13px;line-height:1;padding:2px 6px}" +
        "#tsp-expand:hover{color:#fff;border-color:#3a86ff}" +
        // floating, draggable + resizable window (pointer-events:none on the overlay so the map stays usable behind it)
        "#tsp-modal{position:fixed;inset:0;z-index:60;display:none;pointer-events:none}" +
        "#tsp-modal.on{display:block}" +
        "#tsp-modal .box{position:absolute;background:#12161b;border:1px solid #2a313b;border-radius:10px;box-shadow:0 10px 48px rgba(0,0,0,.7);pointer-events:auto;" +
        "width:min(900px,92vw);height:min(540px,82vh);min-width:360px;min-height:260px;resize:both;overflow:hidden;display:flex;flex-direction:column}" +
        "#tsp-modal .bar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 12px;border-bottom:1px solid #232a33;color:#dfe6ee;font-family:Arial,sans-serif;font-size:13px;cursor:move;user-select:none}" +
        "#tsp-modal .bar b{color:#9fd3ff}" +
        "#tsp-modal .bar .hd{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" +
        "#tsp-modal .bar button{background:none;border:none;color:#9fb6cf;font-size:18px;cursor:pointer;line-height:1;flex-shrink:0}" +
        "#tsp-modal .bar button:hover{color:#fff}" +
        "#tsp-modal .cwrap{flex:1;position:relative;padding:10px 12px 4px}" +
        "#tsp-modal .note{padding:4px 12px 9px;color:#8b94a0;font-family:Arial,sans-serif;font-size:11px;line-height:1.45}" +
        "#tsp-modal .note b{color:#9fb6cf;font-weight:600}" +
        // collapsible panel header
        ".tsp-bar{display:flex;align-items:center;justify-content:space-between;padding:8px 11px;cursor:pointer;position:sticky;top:0;background:rgba(13,15,18,.97);border-bottom:1px solid #232a33;z-index:2}" +
        ".tsp-bar .tsp-title{font-weight:700;color:#9fd3ff;font-size:11px;text-transform:uppercase;letter-spacing:.5px}" +
        ".tsp-bar .tsp-toggle{background:none;border:none;color:#9fb6cf;font-size:15px;cursor:pointer;padding:0 4px;line-height:1}" +
        "#ts-panel.tsp-collapsed{max-height:none;overflow:visible}" +
        "#ts-panel.tsp-collapsed .tsp-sec{display:none}" +
        ".tsp-chart-btns{display:flex;gap:4px}" +
        // bottom dock that holds the plot above the timeline slider (mobile)
        "#tsp-dock{display:none}" +
        "#tsp-dock.on{display:block;position:fixed;left:8px;right:8px;bottom:66px;z-index:18;background:rgba(13,15,18,.95);" +
        "border:1px solid #232a33;border-radius:8px;padding:0 10px 8px;backdrop-filter:blur(6px);box-shadow:0 -2px 16px rgba(0,0,0,.5)}" +
        "#tsp-dock .tsp-charthead{margin-top:0;padding-top:8px}" +
        "#tsp-dock #tsp-chartwrap{height:118px}";
    document.head.appendChild(st);

    // ---- collapsible panel + a bottom dock so the plot sits above the timeline on phones ----
    var bar = document.createElement("div");
    bar.className = "tsp-bar";
    bar.innerHTML = "<span class='tsp-title'>Layers &amp; Traces</span><button class='tsp-toggle' title='Collapse'>▾</button>";
    panel.insertBefore(bar, panel.firstChild);
    var togBtn = bar.querySelector(".tsp-toggle");
    function setCollapsed(c) { panel.classList.toggle("tsp-collapsed", c); togBtn.textContent = c ? "▸" : "▾"; }
    bar.onclick = function () { setCollapsed(!panel.classList.contains("tsp-collapsed")); };

    var dock = document.createElement("div"); dock.id = "tsp-dock"; document.body.appendChild(dock);
    var chartwrap = sec.querySelector("#tsp-chartwrap"), charthead = sec.querySelector(".tsp-charthead");
    var collBtn = sec.querySelector("#tsp-collapse-chart"), chartHidden = false;
    collBtn.onclick = function (e) {
        e.stopPropagation();
        chartHidden = !chartHidden;
        chartwrap.style.display = chartHidden ? "none" : "";
        collBtn.textContent = chartHidden ? "▸" : "▾";
        if (!chartHidden && chart) chart.resize();
    };
    var mq = window.matchMedia("(max-width: 640px)");
    function placeChart() {                       // chart in the panel on desktop, in the dock on phones
        if (mq.matches) { dock.appendChild(charthead); dock.appendChild(chartwrap); dock.classList.add("on"); }
        else { sec.appendChild(charthead); sec.appendChild(chartwrap); dock.classList.remove("on"); }
        if (chart) chart.resize();
    }
    if (mq.addEventListener) mq.addEventListener("change", placeChart); else mq.addListener(placeChart);
    placeChart();
    setCollapsed(mq.matches);                     // start collapsed on phones

    newBtn.onclick = function () { setDraw(!drawing); };

    // ---- region drawing on the MapLibre map ----
    function setDraw(on) {
        drawing = on;
        newBtn.classList.toggle("on", on);
        newBtn.textContent = on ? "✕ Cancel drawing" : "+ New region";
        hint.style.display = on ? "block" : "none";
        ["dragPan", "boxZoom", "doubleClickZoom"].forEach(function (k) { try { on ? map[k].disable() : map[k].enable(); } catch (e) {} });
        map.getCanvas().style.cursor = on ? "crosshair" : "";
    }
    function ll(e) { return [e.lngLat.lng, e.lngLat.lat]; }
    function ring(a, b) {
        var x1 = Math.min(a[0], b[0]), x2 = Math.max(a[0], b[0]), y1 = Math.min(a[1], b[1]), y2 = Math.max(a[1], b[1]);
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]];
    }
    map.on("mousedown", function (e) {
        if (!drawing) return;
        dragging = true; start = ll(e); if (e.originalEvent) e.originalEvent.preventDefault();
    });
    map.on("mousemove", function (e) {
        if (!dragging) return;
        setPreview(ring(start, ll(e)));
    });
    map.on("mouseup", function (e) {
        if (!dragging) return;
        dragging = false; setDraw(false);
        pendingBox = ring(start, ll(e));
        setPreview(pendingBox);
        openForm();
    });

    function ensureBoxLayers() {
        if (map.getSource("tsp-boxes")) return;
        map.addSource("tsp-boxes", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
        map.addLayer({ id: "tsp-box-fill", type: "fill", source: "tsp-boxes", paint: { "fill-color": ["get", "color"], "fill-opacity": 0.12 } });
        map.addLayer({ id: "tsp-box-line", type: "line", source: "tsp-boxes", paint: { "line-color": ["get", "color"], "line-width": 2 } });
        map.addSource("tsp-preview", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
        map.addLayer({ id: "tsp-preview-line", type: "line", source: "tsp-preview", paint: { "line-color": "#fff", "line-width": 1.5, "line-dasharray": [2, 1] } });
    }
    function setPreview(r) {
        ensureBoxLayers();
        map.getSource("tsp-preview").setData(r ? { type: "Feature", geometry: { type: "Polygon", coordinates: [r] }, properties: {} } : { type: "FeatureCollection", features: [] });
    }
    function drawBoxes() {
        ensureBoxLayers();
        map.getSource("tsp-boxes").setData({
            type: "FeatureCollection",
            features: traces.filter(function (t) { return t.visible; }).map(function (t) {
                return { type: "Feature", properties: { color: t.color }, geometry: { type: "Polygon", coordinates: [t.box] } };
            })
        });
    }

    // ---- the method form (after a box is drawn) ----
    function openForm() {
        var color = PALETTE[nextColor % PALETTE.length];
        var opt = function (arr, sel) { return arr.map(function (o) { return "<option value='" + o[0] + "'" + (o[0] === sel ? " selected" : "") + ">" + o[1] + "</option>"; }).join(""); };
        formWrap.innerHTML =
            "<div class='tsp-form'>" +
            "<input class='nm' value='Region " + (traces.length + 1) + "'>" +
            "<select class='sign'>" + opt(SIGNS, "all") + "</select>" +
            "<select class='agg'>" + opt(AGGS, "mean") + "</select>" +
            "<div class='rw'><button class='cancel'>Cancel</button><button class='add'>Add trace</button></div>" +
            "</div>";
        var f = formWrap.firstChild;
        f.querySelector(".cancel").onclick = function () { formWrap.innerHTML = ""; pendingBox = null; setPreview(null); };
        f.querySelector(".add").onclick = function () {
            addTrace(pendingBox, f.querySelector(".sign").value, f.querySelector(".agg").value,
                f.querySelector(".nm").value.trim() || ("Region " + (traces.length + 1)), color);
            formWrap.innerHTML = ""; setPreview(null);
        };
    }

    function addTrace(box, sign, agg, name, color) {
        nextColor++;
        var t = { box: box, sign: sign, agg: agg, name: name, color: color, vals: DATES.map(function () { return null; }), visible: true, loading: true };
        traces.push(t);
        renderList(); drawBoxes(); renderChart();
        fetch("/timeseries", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ type: "Feature", geometry: { type: "Polygon", coordinates: [box] }, method: { sign: sign, agg: agg } })
        }).then(function (r) { return r.json(); }).then(function (j) {
            var m = {}, mc = {}; (j.series || []).forEach(function (s) { m[s.date] = s.value; mc[s.date] = s.valid; });
            t.vals = DATES.map(function (d) { return d in m ? m[d] : null; });
            t.counts = DATES.map(function (d) { return d in mc ? mc[d] : null; });
            t.cells = j.n_cells || 0; t.loading = false;
            renderList(); renderChart();
        }).catch(function () { t.loading = false; t.err = true; renderList(); });
    }

    function renderList() {
        listEl.innerHTML = "";
        traces.forEach(function (t, i) {
            var row = document.createElement("div"); row.className = "tsp-trace";
            row.innerHTML =
                "<span class='dot' style='background:" + t.color + "'></span>" +
                "<input class='nm' value='" + t.name.replace(/'/g, "&#39;") + "'>" +
                "<span class='mt'>" + (t.loading ? "…" : (t.err ? "error" : METHOD_LABEL(t.sign, t.agg))) + "</span>" +
                "<input type='checkbox' " + (t.visible ? "checked" : "") + ">" +
                "<span class='x'>✕</span>";
            row.querySelector(".nm").onchange = function (e) { t.name = e.target.value; renderChart(); };
            row.querySelector("input[type=checkbox]").onchange = function (e) { t.visible = e.target.checked; drawBoxes(); renderChart(); };
            row.querySelector(".x").onclick = function () { traces.splice(i, 1); renderList(); drawBoxes(); renderChart(); };
            listEl.appendChild(row);
        });
    }

    // ---- comparison chart (panel + a resizable modal), with a playhead that tracks
    //      the date slider ----
    var playheadIdx = -1, modalChart = null, modalEl = null, box = null;
    var playhead = {
        id: "playhead",
        afterDatasetsDraw: function (c) {
            if (playheadIdx < 0 || !c.scales.x) return;
            var x = c.scales.x.getPixelForValue(playheadIdx);
            if (isNaN(x)) return;
            c.ctx.save();
            c.ctx.strokeStyle = "#e07020"; c.ctx.lineWidth = 1.5;
            c.ctx.beginPath(); c.ctx.moveTo(x, c.chartArea.top); c.ctx.lineTo(x, c.chartArea.bottom); c.ctx.stroke();
            c.ctx.restore();
        }
    };
    // compact y-axis tick labels: 0.04 · -292k · 1.2M (traces can be averages or totals)
    function fmtNum(v) {
        var a = Math.abs(v);
        if (a >= 1e6) return (v / 1e6).toFixed(a >= 1e7 ? 0 : 1) + "M";
        if (a >= 1e3) return (v / 1e3).toFixed(a >= 1e4 ? 0 : 1) + "k";
        if (a >= 10) return v.toFixed(0);
        if (a >= 1) return v.toFixed(1);
        return v.toFixed(2);
    }
    function chartConfig() {
        return {
            type: "line", data: { labels: DATES, datasets: [] },
            options: {
                animation: false, responsive: true, maintainAspectRatio: false, spanGaps: true,
                interaction: { mode: "index", intersect: false },
                elements: { point: { radius: 0, hitRadius: 6 }, line: { borderWidth: 1.5 } },
                onClick: function (e, els, c) {
                    var pts = c.getElementsAtEventForMode(e, "index", { intersect: false }, true);
                    if (pts.length && DATES[pts[0].index] && window.tsSeekDate) window.tsSeekDate(DATES[pts[0].index]);
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: function (it) { return DATES[it[0].dataIndex]; },
                            label: function (ctx) {
                                var v = ctx.parsed.y, n = ctx.dataset._counts && ctx.dataset._counts[ctx.dataIndex];
                                var s = ctx.dataset.label + ": " + (v == null ? "—" : fmtNum(v));
                                if (n != null) s += "  ·  " + fmtNum(n) + " px observed";
                                return s;
                            }
                        }
                    }
                },
                scales: {
                    x: {
                        title: { display: true, text: "Sentinel-2 acquisition date", color: "#9fb6cf", font: { size: 9 } },
                        ticks: { color: "#8b94a0", font: { size: 9 }, autoSkip: true, maxTicksLimit: 12, maxRotation: 0, callback: function (v, i) { return DATES[i] ? DATES[i].slice(0, 4) : ""; } }, grid: { display: false }
                    },
                    y: {
                        title: { display: true, text: "NDVI anomaly (−/+)", color: "#9fb6cf", font: { size: 9 } },
                        ticks: { color: "#8b94a0", font: { size: 9 }, maxTicksLimit: 6, callback: function (v) { return fmtNum(v); } },
                        grid: { color: "rgba(40,46,54,.5)" }, grace: "8%"
                    }
                }
            },
            plugins: [playhead]
        };
    }
    function initChart() { chart = new window.Chart(document.getElementById("tsp-chart").getContext("2d"), chartConfig()); }
    function datasets() {
        var ds = [{ label: "All forest (avg)", data: baseVals, _counts: baseCounts, borderColor: "rgba(255,255,255,.55)", borderDash: [4, 3], borderWidth: 1 }];
        traces.forEach(function (t) { if (t.visible) ds.push({ label: t.name, data: t.vals, _counts: t.counts, borderColor: t.color }); });
        return ds;
    }
    function renderChart() {
        [chart, modalChart].forEach(function (c) { if (c) { c.data.labels = DATES; c.data.datasets = datasets(); c.update("none"); } });
    }

    // expand into a draggable + resizable floating window (a second, larger chart mirroring the panel one)
    document.getElementById("tsp-expand").onclick = function () {
        if (!modalEl) {
            modalEl = document.createElement("div"); modalEl.id = "tsp-modal";
            modalEl.innerHTML =
                "<div class='box'>" +
                "<div class='bar'><span class='hd'><b>Traces</b> — drag this bar to move · drag a corner to resize · click the plot to jump the date</span><button title='Close'>✕</button></div>" +
                "<div class='cwrap'><canvas></canvas></div>" +
                "<div class='note'><b>Average</b> = mean anomaly over forest pixels that had a valid (cloud-free) observation that date. " +
                "Pixels with no observation are <b>excluded</b>, not counted as 0 — so dates with few valid pixels can spike. " +
                "Near-zero (light-grey) pixels are counted at their real value. Hover a point for its observed-pixel count.</div>" +
                "</div>";
            document.body.appendChild(modalEl);
            box = modalEl.querySelector(".box");
            modalEl.querySelector("button").onclick = closeModal;
            enableDrag(modalEl.querySelector(".bar"), box);
            if (window.ResizeObserver) new ResizeObserver(function () { if (modalChart) modalChart.resize(); }).observe(box);
        }
        modalEl.classList.add("on");
        // center on open (absolute positioning — a flex-centered box can't be resized stably)
        var bw = Math.min(900, innerWidth * 0.92), bh = Math.min(540, innerHeight * 0.82);
        box.style.left = Math.max(8, (innerWidth - bw) / 2) + "px";
        box.style.top = Math.max(8, (innerHeight - bh) / 2) + "px";
        modalChart = new window.Chart(modalEl.querySelector("canvas").getContext("2d"), chartConfig());
        renderChart();
    };
    // drag the window by its title bar (ignore drags that start on the close button)
    function enableDrag(handle, el) {
        handle.addEventListener("mousedown", function (e) {
            if (e.target.tagName === "BUTTON") return;
            e.preventDefault();
            var ox = e.clientX - el.offsetLeft, oy = e.clientY - el.offsetTop;
            function mv(ev) {
                var x = Math.max(0, Math.min(innerWidth - 40, ev.clientX - ox));
                var y = Math.max(0, Math.min(innerHeight - 30, ev.clientY - oy));
                el.style.left = x + "px"; el.style.top = y + "px";
            }
            function up() { document.removeEventListener("mousemove", mv); document.removeEventListener("mouseup", up); }
            document.addEventListener("mousemove", mv); document.addEventListener("mouseup", up);
        });
    }
    function closeModal() { modalEl.classList.remove("on"); if (modalChart) { modalChart.destroy(); modalChart = null; } }
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && modalEl && modalEl.classList.contains("on")) closeModal(); });

    // playhead synced with the date slider (host calls window.tsOnDate on every date change)
    window.tsOnDate = function (date) {
        var i = DATES.indexOf(date);
        if (i === playheadIdx) return;
        playheadIdx = i;
        if (chart) chart.render();
        if (modalChart) modalChart.render();
    };

    // ---- data ----
    fetch("/dates").then(function (r) { return r.json(); }).then(function (j) {
        DATES = j.dates || [];
        initChart(); renderChart();
        return fetch("/timeseries_all").then(function (r) { return r.json(); }).then(function (j2) {
            var m = {}, mc = {}; (j2.series || []).forEach(function (s) { m[s.date] = s.mean_score; mc[s.date] = s.valid; });
            baseVals = DATES.map(function (d) { return d in m ? m[d] : null; });
            baseCounts = DATES.map(function (d) { return d in mc ? mc[d] : null; });
            renderChart();
        });
    }).catch(function () {});
})();
