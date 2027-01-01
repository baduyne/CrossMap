const { useEffect, useMemo, useRef, useState } = React;
const html = htm.bind(React.createElement);

const HCMC_CENTER = [10.7769, 106.7009];

const BASEMAPS = {
  osm: {
    label: "OpenStreetMap (Free)",
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution: "&copy; OpenStreetMap contributors",
    maxZoom: 19,
  },
  "esri-dark": {
    label: "Esri Dark Gray (Free)",
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    referenceUrl:
      "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
    attribution: "&copy; Esri, HERE, Garmin, OpenStreetMap",
    maxZoom: 16,
  },
  "esri-street": {
    label: "Esri Street Map (Free)",
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
    attribution: "&copy; Esri",
    maxZoom: 19,
  },
  "esri-sat": {
    label: "Esri Satellite (Free)",
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attribution: "&copy; Esri, Maxar",
    maxZoom: 19,
  },
};

const CLASS_META = [
  { key: "person", label: "Người", color: "#ef4444", radius: 5.5 },
  { key: "motorcycle", label: "Xe máy", color: "#f59e0b", radius: 4.5 },
  { key: "car", label: "Ô tô", color: "#3b82f6", radius: 5.0 },
  { key: "truck", label: "Xe tải", color: "#06b6d4", radius: 6.0 },
  { key: "bus", label: "Xe buýt", color: "#a855f7", radius: 6.0 },
  { key: "bicycle", label: "Xe đạp", color: "#22c55e", radius: 4.5 },
];

const CLASS_COLOR_MAP = Object.fromEntries(
  CLASS_META.map((item) => [item.key, item])
);

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const bodyText = await response.text();
    throw new Error(bodyText || `HTTP ${response.status}`);
  }
  return response.json();
}

function MapView({
  features,
  basemap,
  enabledClasses,
  showAnchors,
  focusCamera,
  onSelectCamera,
  onBasemapChange,
}) {
  const mapRef = useRef(null);
  const tileLayersRef = useRef([]);
  const canvasRendererRef = useRef(null);
  const anchorLayerRef = useRef(null);
  const objectLayerRef = useRef(null);
  const hasFittedRef = useRef(false);

  useEffect(() => {
    const map = L.map("map", {
      zoomControl: true,
      preferCanvas: true,
    }).setView(HCMC_CENTER, 12);

    canvasRendererRef.current = L.canvas({ padding: 0.5 });
    anchorLayerRef.current = L.layerGroup().addTo(map);
    objectLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) {
      return;
    }
    tileLayersRef.current.forEach((layer) => map.removeLayer(layer));
    tileLayersRef.current = [];

    const cfg = BASEMAPS[basemap] || BASEMAPS.osm;
    const baseLayer = L.tileLayer(cfg.url, {
      maxZoom: cfg.maxZoom,
      attribution: cfg.attribution,
    }).addTo(map);
    tileLayersRef.current.push(baseLayer);

    if (cfg.referenceUrl) {
      const refLayer = L.tileLayer(cfg.referenceUrl, {
        maxZoom: cfg.maxZoom,
      }).addTo(map);
      tileLayersRef.current.push(refLayer);
    }
  }, [basemap]);

  useEffect(() => {
    const map = mapRef.current;
    const anchorLayer = anchorLayerRef.current;
    const objectLayer = objectLayerRef.current;
    const renderer = canvasRendererRef.current;
    if (!map || !anchorLayer || !objectLayer || !renderer) {
      return;
    }

    anchorLayer.clearLayers();
    objectLayer.clearLayers();

    const bounds = [];

    for (const feature of features) {
      bounds.push([feature.lat, feature.lng]);

      if (showAnchors) {
        const anchor = L.circleMarker([feature.lat, feature.lng], {
          renderer,
          radius: 3.5,
          color: "#e2e8f0",
          weight: 1.2,
          opacity: 0.75,
          fillColor: "#1e293b",
          fillOpacity: 0.85,
        });
        anchor.bindTooltip(
          `${feature.camera_name} (${feature.person_count} người, ${feature.traffic_participant_count} đối tượng)`
        );
        anchor.on("click", () => onSelectCamera(feature));
        anchor.addTo(anchorLayer);
      }

      const objects = feature.projected_objects || [];
      for (const obj of objects) {
        if (!enabledClasses[obj.class_name]) {
          continue;
        }
        const meta = CLASS_COLOR_MAP[obj.class_name] || {
          label: obj.class_name,
          color: "#ef4444",
          radius: 5,
        };
        const dot = L.circleMarker([obj.lat, obj.lng], {
          renderer,
          radius: meta.radius,
          color: "#0f172a",
          weight: 1,
          opacity: 0.9,
          fillColor: meta.color,
          fillOpacity: 0.92,
        });
        dot.bindTooltip(
          `${meta.label} (${Math.round((obj.confidence || 0) * 100)}%) — ${feature.camera_name}`
        );
        dot.on("click", () => onSelectCamera(feature));
        dot.addTo(objectLayer);
      }
    }

    if (bounds.length > 0 && !hasFittedRef.current) {
      map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
      hasFittedRef.current = true;
    }
  }, [features, enabledClasses, showAnchors]);

  useEffect(() => {
    if (focusCamera && mapRef.current) {
      mapRef.current.flyTo([focusCamera.lat, focusCamera.lng], 17, {
        duration: 0.55,
      });
    }
  }, [focusCamera]);

  return html`
    <main className="map-stage">
      <div id="map"></div>
      <div className="map-floating-bar">
        <label htmlFor="basemap-select">Bản đồ nền</label>
        <select
          id="basemap-select"
          value=${basemap}
          onChange=${(e) => onBasemapChange(e.target.value)}
        >
          ${Object.entries(BASEMAPS).map(
            ([key, cfg]) => html`
              <option key=${key} value=${key}>${cfg.label}</option>
            `
          )}
        </select>
      </div>
      <div className="map-legend">
        <div className="legend-title">1 chấm = 1 đối tượng</div>
        <div className="legend-items">
          ${CLASS_META.map(
            (item) => html`
              <span key=${item.key} className="legend-item">
                <i
                  className="color-dot"
                  style=${{ backgroundColor: item.color }}
                ></i>
                <span>${item.label}</span>
              </span>
            `
          )}
        </div>
      </div>
    </main>
  `;
}

function CameraModal({ feature, onClose }) {
  const [viewMode, setViewMode] = useState("both");

  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  if (!feature) {
    return null;
  }

  const cacheBust = `?t=${encodeURIComponent(feature.captured_at || Date.now())}`;
  const rawSrc = `${feature.raw_image_url}${cacheBust}`;
  const annotatedSrc = `${feature.annotated_image_url}${cacheBust}`;
  const counts = {
    person: feature.person_count || 0,
    motorcycle: feature.vehicle_counts?.motorcycle || 0,
    car: feature.vehicle_counts?.car || 0,
    truck: feature.vehicle_counts?.truck || 0,
    bus: feature.vehicle_counts?.bus || 0,
    bicycle: feature.vehicle_counts?.bicycle || 0,
  };

  return html`
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      onClick=${(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="modal-card">
        <header className="modal-header">
          <div>
            <h2>${feature.camera_name}</h2>
            <p className="muted-text">
              ${feature.district || "TP.HCM"} • ID: ${feature.camera_id}
            </p>
          </div>
          <button
            className="icon-btn"
            type="button"
            aria-label="Close"
            onClick=${onClose}
          >
            ×
          </button>
        </header>

        <div className="modal-meta-row">
          <span className=${`density-badge ${feature.density_level}`}>
            Mật độ: ${feature.density_level}
          </span>
          <span className="meta-chip">
            ${feature.lat.toFixed(6)}, ${feature.lng.toFixed(6)}
          </span>
          <span className="meta-chip">
            ${feature.captured_at
              ? new Date(feature.captured_at).toLocaleString("vi-VN")
              : "N/A"}
          </span>
          <span className="meta-chip">${feature.model_name || "YOLO"}</span>
        </div>

        <div className="view-mode-bar">
          ${[
            ["both", "Song song"],
            ["annotated", "Ảnh YOLO"],
            ["raw", "Ảnh gốc"],
          ].map(
            ([mode, label]) => html`
              <button
                key=${mode}
                type="button"
                className=${`view-btn ${viewMode === mode ? "active" : ""}`}
                onClick=${() => setViewMode(mode)}
              >
                ${label}
              </button>
            `
          )}
        </div>

        <div className=${`modal-images ${viewMode !== "both" ? "single" : ""}`}>
          ${viewMode !== "annotated" &&
          html`
            <figure className="image-frame">
              <figcaption>Ảnh gốc (raw.jpg)</figcaption>
              <img src=${rawSrc} alt="Raw camera snapshot" />
            </figure>
          `}
          ${viewMode !== "raw" &&
          html`
            <figure className="image-frame">
              <figcaption>Nhận diện YOLO (annotated.jpg)</figcaption>
              <img src=${annotatedSrc} alt="Annotated YOLO snapshot" />
            </figure>
          `}
        </div>

        <div className="breakdown-grid">
          ${CLASS_META.map(
            (item) => html`
              <div key=${item.key} className="breakdown-item">
                <span className="breakdown-left">
                  <i
                    className="color-dot"
                    style=${{ backgroundColor: item.color }}
                  ></i>
                  <span>${item.label}</span>
                </span>
                <strong>${counts[item.key] || 0}</strong>
              </div>
            `
          )}
        </div>
      </div>
    </div>
  `;
}

function App() {
  const [health, setHealth] = useState(null);
  const [batches, setBatches] = useState([]);
  const [selectedBatchId, setSelectedBatchId] = useState("");
  const [payload, setPayload] = useState(null);
  const [limitInput, setLimitInput] = useState(20);
  const [running, setRunning] = useState(false);
  const [statusBanner, setStatusBanner] = useState(null);
  const [searchText, setSearchText] = useState("");
  const [basemap, setBasemap] = useState("osm");
  const [showAnchors, setShowAnchors] = useState(true);
  const [visibleListLimit, setVisibleListLimit] = useState(80);
  const [selectedCamera, setSelectedCamera] = useState(null);
  const [focusCamera, setFocusCamera] = useState(null);
  const [enabledClasses, setEnabledClasses] = useState(() =>
    Object.fromEntries(CLASS_META.map((item) => [item.key, true]))
  );

  async function refreshHealth() {
    try {
      const data = await fetchJson("/api/health");
      setHealth(data);
    } catch (err) {
      setHealth({ offline: true });
    }
  }

  async function refreshBatches(preferredId = null) {
    const data = await fetchJson("/api/batches");
    const list = data.batches || [];
    setBatches(list);
    if (!list.length) {
      setSelectedBatchId("");
      return "";
    }
    const chosen =
      preferredId && list.some((b) => b.batch_id === preferredId)
        ? preferredId
        : list[0].batch_id;
    setSelectedBatchId(chosen);
    return chosen;
  }

  async function loadMap(batchId = "") {
    const url = batchId
      ? `/api/map-data?batch_id=${encodeURIComponent(batchId)}`
      : "/api/map-data";
    const data = await fetchJson(url);
    setPayload(data);
  }

  useEffect(() => {
    (async () => {
      await refreshHealth();
      const batchId = await refreshBatches();
      await loadMap(batchId);
    })();
  }, []);

  async function triggerPipeline(runAll) {
    const limit = runAll ? 0 : Math.max(1, Math.min(1000, Number(limitInput) || 20));
    setRunning(true);
    setStatusBanner({
      isError: false,
      text: runAll
        ? "Đang thu thập toàn bộ camera TP.HCM và chạy YOLO..."
        : `Đang chụp ${limit} camera và chạy YOLO...`,
    });
    try {
      const result = await fetchJson("/api/pipeline/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ limit }),
      });
      await refreshBatches(result.batch_id);
      setPayload(result.map_data);
      setStatusBanner({
        isError: false,
        text: `Hoàn tất batch ${result.batch_id}: ${result.processed_count} camera, ${result.map_data.total_persons} người, ${result.map_data.total_traffic_participants} đối tượng.`,
      });
    } catch (err) {
      setStatusBanner({
        isError: true,
        text: `Lỗi pipeline: ${err.message}`,
      });
    } finally {
      setRunning(false);
    }
  }

  function toggleClass(key) {
    setEnabledClasses((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  const filteredFeatures = useMemo(() => {
    const all = payload?.features || [];
    const query = searchText.trim().toLowerCase();
    if (!query) {
      return all;
    }
    return all.filter((item) => {
      const haystack = `${item.camera_name} ${item.title} ${item.district} ${item.camera_id}`.toLowerCase();
      return haystack.includes(query);
    });
  }, [payload, searchText]);

  const classTotals = payload?.class_totals || {};
  const visibleCameras = filteredFeatures.slice(0, visibleListLimit);

  return html`
    <div className="app-shell">
      <aside className="sidebar">
        <header className="brand-header">
          <div className="brand-title-row">
            <div className="brand-dot"></div>
            <div>
              <h1>CrossMap POC</h1>
              <p className="brand-subtitle">Bản đồ mật độ giao thông TP.HCM</p>
            </div>
          </div>
          <span
            className=${`health-pill ${
              !health || health.offline ? "offline" : ""
            }`}
          >
            ${health && !health.offline
              ? `${String(health.mode || "local").toUpperCase()} READY`
              : "CHECKING"}
          </span>
        </header>

        <section className="stats-grid">
          <div className="stat-card">
            <span className="stat-label">Cameras</span>
            <strong className="stat-value">${payload?.camera_count || 0}</strong>
          </div>
          <div className="stat-card accent-person">
            <span className="stat-label">Người (Đỏ)</span>
            <strong className="stat-value">${payload?.total_persons || 0}</strong>
          </div>
          <div className="stat-card">
            <span className="stat-label">Tổng đối tượng</span>
            <strong className="stat-value">
              ${payload?.total_traffic_participants || 0}
            </strong>
          </div>
        </section>

        <section className="panel-card">
          <div className="control-row">
            <label htmlFor="batch-select">Đợt chụp (Batch)</label>
            <select
              id="batch-select"
              value=${selectedBatchId}
              onChange=${async (e) => {
                const nextId = e.target.value;
                setSelectedBatchId(nextId);
                await loadMap(nextId);
              }}
            >
              ${batches.length === 0
                ? html`<option value="">Chưa có dữ liệu</option>`
                : batches.map(
                    (b) => html`
                      <option key=${b.batch_id} value=${b.batch_id}>
                        ${b.batch_id} (${b.camera_count} cam • ${b.total_persons} người)
                      </option>
                    `
                  )}
            </select>
          </div>

          <div className="pipeline-row">
            <div className="limit-field">
              <label htmlFor="limit-input">Số cam</label>
              <input
                id="limit-input"
                type="number"
                min="1"
                max="1000"
                value=${limitInput}
                onChange=${(e) => setLimitInput(e.target.value)}
              />
            </div>
            <button
              className="primary-btn"
              type="button"
              disabled=${running}
              onClick=${() => triggerPipeline(false)}
            >
              Chạy theo số
            </button>
            <button
              className="secondary-btn"
              type="button"
              disabled=${running}
              onClick=${() => triggerPipeline(true)}
            >
              Tất cả Cam
            </button>
          </div>

          ${statusBanner &&
          html`
            <div className=${`status-banner ${statusBanner.isError ? "error" : ""}`}>
              ${statusBanner.text}
            </div>
          `}
        </section>

        <section className="panel-card">
          <div className="class-chips-grid">
            ${CLASS_META.map(
              (item) => html`
                <button
                  key=${item.key}
                  type="button"
                  className=${`class-chip ${enabledClasses[item.key] ? "active" : ""}`}
                  onClick=${() => toggleClass(item.key)}
                >
                  <span className="class-chip-left">
                    <i
                      className="color-dot"
                      style=${{ backgroundColor: item.color }}
                    ></i>
                    <span>${item.label}</span>
                  </span>
                  <span className="chip-count">${classTotals[item.key] || 0}</span>
                </button>
              `
            )}
          </div>
          <label className="toggle-row">
            <span>Hiện điểm đặt Camera</span>
            <input
              type="checkbox"
              checked=${showAnchors}
              onChange=${(e) => setShowAnchors(e.target.checked)}
            />
          </label>
          <input
            type="search"
            placeholder="Tìm giao lộ hoặc quận..."
            value=${searchText}
            onChange=${(e) => {
              setSearchText(e.target.value);
              setVisibleListLimit(80);
            }}
          />
        </section>

        <section className="camera-list-section">
          <div className="section-header">
            <h2>Danh sách Camera</h2>
            <span className="muted-text">${filteredFeatures.length} camera</span>
          </div>
          <div className="camera-list">
            ${visibleCameras.length === 0
              ? html`<div className="empty-state">Không có camera phù hợp.</div>`
              : visibleCameras.map(
                  (feature) => html`
                    <button
                      key=${feature.camera_id}
                      type="button"
                      className="camera-card"
                      onClick=${() => {
                        setFocusCamera({ ...feature, _ts: Date.now() });
                        setSelectedCamera(feature);
                      }}
                    >
                      <div className="camera-card-info">
                        <div className="camera-card-title">${feature.camera_name}</div>
                        <div className="camera-card-meta">
                          ${feature.district || "TP.HCM"}
                        </div>
                      </div>
                      <div className="camera-counts-pill">
                        <span className="mini-pill person">
                          ${feature.person_count} người
                        </span>
                        <span className="mini-pill total">
                          ${feature.traffic_participant_count}
                        </span>
                      </div>
                    </button>
                  `
                )}
            ${filteredFeatures.length > visibleListLimit &&
            html`
              <button
                type="button"
                className="load-more-btn"
                onClick=${() => setVisibleListLimit((prev) => prev + 100)}
              >
                Tải thêm (${filteredFeatures.length - visibleListLimit} camera)
              </button>
            `}
          </div>
        </section>
      </aside>

      <${MapView}
        features=${filteredFeatures}
        basemap=${basemap}
        enabledClasses=${enabledClasses}
        showAnchors=${showAnchors}
        focusCamera=${focusCamera}
        onSelectCamera=${setSelectedCamera}
        onBasemapChange=${setBasemap}
      />

      <${CameraModal}
        feature=${selectedCamera}
        onClose=${() => setSelectedCamera(null)}
      />
    </div>
  `;
}

ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
