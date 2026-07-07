// Shared "?" button + About/credits modal, injected on every page.
(function () {
    var CSS = "" +
        ".about-btn{width:30px;height:30px;border-radius:50%;border:1px solid #3a4350;background:rgba(30,36,44,.9);" +
        "color:#cfe;font-size:15px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;line-height:1}" +
        ".about-btn:hover{border-color:#4ea1ff;color:#fff}" +
        ".about-ov{position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.62);display:none;align-items:center;" +
        "justify-content:center;padding:20px;backdrop-filter:blur(2px)}" +
        ".about-ov.show{display:flex}" +
        ".about-card{background:#11151a;border:1px solid #232a33;border-radius:12px;max-width:540px;width:100%;" +
        "max-height:86vh;overflow:auto;color:#dfe5ec;box-shadow:0 12px 40px rgba(0,0,0,.6);font-family:Arial,sans-serif}" +
        ".about-card .h{display:flex;justify-content:space-between;align-items:center;padding:15px 18px;border-bottom:1px solid #232a33;position:sticky;top:0;background:#11151a}" +
        ".about-card .h .t{font-size:16px;font-weight:700;color:#9fd3ff}" +
        ".about-card .h button{background:none;border:none;color:#aab2bd;font-size:22px;cursor:pointer;line-height:1}" +
        ".about-card .b{padding:14px 18px 20px;font-size:13px;line-height:1.6}" +
        ".about-card .b h4{color:#9fb6cf;font-size:11px;text-transform:uppercase;letter-spacing:.06em;margin:15px 0 3px}" +
        ".about-card .b p{margin:3px 0;color:#c6cdd6}" +
        ".about-card .b a{color:#4ea1ff;text-decoration:none}" +
        ".about-card .b a:hover{text-decoration:underline}" +
        ".about-card .b .muted{color:#8b94a0;font-size:12px;margin-top:14px}";

    var BODY = "" +
        "<p><b>Forest Browning Monitor</b> — interactive maps of Switzerland-wide forest-browning anomalies derived from " +
        "Sentinel-2 NDVI time series (2017–2025). This site is a hub of rendering experiments over the same data and date axis.</p>" +
        "<h4>Reference</h4>" +
        "<p><b>Country-wide, high-resolution monitoring of forest browning with Sentinel-2</b></p>" +
        "<p>Samantha Biegel¹, David Brüggemann², Francesco Grossi³, Michele Volpi², Konrad Schindler¹, Benjamin D. Stocker⁴</p>" +
        "<p class='muted'>¹ ETH Zurich · ² Swiss Data Science Center · ³ WSL · ⁴ University of Bern</p>" +
        "<p><a href='https://samanthabiegel.github.io/forestbrowning/' target='_blank' rel='noopener'>samanthabiegel.github.io/forestbrowning</a></p>" +
        "<h4>Credits</h4>" +
        "<p>Forest-browning research &amp; data — Samantha Biegel, " +
        "<a href='mailto:samantha.biegel@ai.ethz.ch'>samantha.biegel@ai.ethz.ch</a> · ETH Zürich. " +
        "Live application: <a href='https://forest-monitoring.org' target='_blank' rel='noopener'>forest-monitoring.org</a>.</p>" +
        "<p>Interactive-app optimization — Carlos Vivar Rios · Swiss Data Science Center (SDSC).</p>" +
        "<h4>Data</h4>" +
        "<p>Sentinel-2 NDVI browning anomalies — " +
        "<a href='https://zenodo.org/records/20748737' target='_blank' rel='noopener'>Zenodo (10.5281/zenodo.20748737)</a> · " +
        "<a href='https://github.com/samanthabiegel/s2-forest-browning-monitoring' target='_blank' rel='noopener'>s2-forest-browning-monitoring</a>.</p>" +
        "<p>Biogeographic regions: BAFU / swisstopo (N2020). Basemap: Esri World Imagery.</p>" +
        "<h4>Built with</h4>" +
        "<p>MapLibre GL JS · Protomaps PMTiles · tippecanoe · DuckDB · rasterio / GDAL · FastAPI · Chart.js. " +
        "Served from Hugging Face Spaces.</p>" +
        "<p class='muted'>Rendering-experiments hub — a hybrid vector + native WebP raster view, a full raster view, the " +
        "original on-the-fly COG, and a DuckDB region-dynamics workbench over 200 m exact-sum cells.</p>";

    var st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st);

    var ov = document.createElement("div"); ov.className = "about-ov";
    ov.innerHTML = "<div class='about-card'><div class='h'><span class='t'>About &amp; credits</span>" +
        "<button class='about-close' aria-label='Close'>&times;</button></div><div class='b'>" + BODY + "</div></div>";
    document.body.appendChild(ov);

    var btn = document.createElement("button");
    btn.className = "about-btn"; btn.type = "button"; btn.textContent = "?"; btn.title = "About & credits"; btn.setAttribute("aria-label", "About and credits");

    var bar = document.querySelector(".topbar");
    var right = bar && bar.querySelector(".right");
    if (right) right.appendChild(btn);
    else if (bar) { btn.style.marginLeft = "auto"; bar.appendChild(btn); }
    else { btn.style.position = "fixed"; btn.style.top = "10px"; btn.style.right = "10px"; btn.style.zIndex = "999"; document.body.appendChild(btn); }

    function open() { ov.classList.add("show"); }
    function close() { ov.classList.remove("show"); }
    btn.addEventListener("click", open);
    ov.addEventListener("click", function (e) { if (e.target === ov) close(); });
    ov.querySelector(".about-close").addEventListener("click", close);
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
})();
