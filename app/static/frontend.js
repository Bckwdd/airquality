(() => {
    "use strict";

    const apiPrefix = document.body.dataset.apiPrefix || "/api";
    const channelMeta = {
        pm1: { label: "PM1.0", min: 0, max: 100 },
        pm25: { label: "PM2.5", min: 0, max: 150 },
        pm10: { label: "PM10", min: 0, max: 250 },
        temperature: { label: "Температура", min: -20, max: 45 },
        humidity: { label: "Вологість", min: 0, max: 100 },
    };
    const methodLabels = {
        idw: "IDW",
        st_idw: "ST-IDW",
        adaptive: "Адаптивний ST-IDW",
    };
    const statusLabels = {
        interpolated: "Інтерпольовано",
        direct: "Пряме вимірювання",
        insufficient_data: "Недостатньо даних",
    };
    const colorStops = ["#2458a6", "#1ea6a1", "#72bd67", "#f2c94c", "#d84a3a"];
    const kyivDateTime = new Intl.DateTimeFormat("uk-UA", {
        timeZone: "Europe/Kyiv",
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
    });
    const kyivShortTime = new Intl.DateTimeFormat("uk-UA", {
        timeZone: "Europe/Kyiv",
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });

    const elements = {
        channelButtons: document.querySelectorAll("[data-channel]"),
        methodSelect: document.getElementById("method-select"),
        timeBack: document.getElementById("time-back"),
        timeForward: document.getElementById("time-forward"),
        timeNow: document.getElementById("time-now"),
        evaluatedAt: document.getElementById("evaluated-at"),
        timeMode: document.getElementById("time-mode"),
        loading: document.getElementById("map-loading"),
        error: document.getElementById("map-error"),
        legend: document.getElementById("legend"),
        detailsTitle: document.getElementById("details-title"),
        detailsContent: document.getElementById("details-content"),
    };

    const state = {
        config: null,
        channel: "pm25",
        method: "adaptive",
        pmMethod: "adaptive",
        evaluatedAt: null,
        live: true,
        requestNumber: 0,
        requestController: null,
        detailsRequestController: null,
        refreshTimer: null,
        chart: null,
    };

    let map;
    let gridLayer;
    let markerLayer;
    let canvasRenderer;
    let selectedCellOutline;

    document.addEventListener("DOMContentLoaded", initialize);

    async function initialize() {
        if (!window.L) {
            showMapError("Leaflet не завантажено. Перевірте доступ до CDN.");
            return;
        }
        initializeMap();
        bindControls();
        try {
            state.config = await fetchJson(`${apiPrefix}/config`);
            const bounds = state.config.bounds;
            map.fitBounds([
                [bounds.min_latitude, bounds.min_longitude],
                [bounds.max_latitude, bounds.max_longitude],
            ]);
            await refreshMap();
            scheduleLiveRefresh();
        } catch (error) {
            showMapError(error.message);
        }
    }

    function initializeMap() {
        map = L.map("map", {
            zoomControl: true,
            preferCanvas: true,
        });
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: "&copy; OpenStreetMap",
        }).addTo(map);
        canvasRenderer = L.canvas({ padding: 0.35 });
        gridLayer = L.layerGroup().addTo(map);
        markerLayer = L.layerGroup().addTo(map);
        map.setView([50.45, 30.52], 11);
    }

    function bindControls() {
        elements.channelButtons.forEach((button) => {
            button.addEventListener("click", async () => {
                const nextChannel = button.dataset.channel;
                if (!nextChannel || nextChannel === state.channel) {
                    return;
                }
                state.channel = nextChannel;
                if (isPmChannel(nextChannel)) {
                    state.method = state.pmMethod;
                } else {
                    state.method = "idw";
                }
                updateControls();
                await refreshMap();
            });
        });

        elements.methodSelect.addEventListener("change", async () => {
            state.method = elements.methodSelect.value;
            if (isPmChannel(state.channel)) {
                state.pmMethod = state.method;
            }
            await refreshMap();
        });

        elements.timeBack.addEventListener("click", async () => {
            if (!state.config || !state.evaluatedAt) {
                return;
            }
            state.live = false;
            state.evaluatedAt = shiftTime(state.evaluatedAt, -state.config.time_step_minutes);
            updateControls();
            scheduleLiveRefresh();
            await refreshMap();
        });

        elements.timeForward.addEventListener("click", async () => {
            if (!state.config || !state.evaluatedAt || state.live) {
                return;
            }
            const next = shiftTime(state.evaluatedAt, state.config.time_step_minutes);
            if (new Date(next) >= currentStepTime()) {
                state.live = true;
                state.evaluatedAt = null;
            } else {
                state.evaluatedAt = next;
            }
            updateControls();
            scheduleLiveRefresh();
            await refreshMap();
        });

        elements.timeNow.addEventListener("click", async () => {
            state.live = true;
            state.evaluatedAt = null;
            updateControls();
            scheduleLiveRefresh();
            await refreshMap();
        });
    }

    async function refreshMap() {
        if (!state.config) {
            return;
        }
        const requestNumber = ++state.requestNumber;
        if (state.requestController) {
            state.requestController.abort();
        }
        const controller = new AbortController();
        state.requestController = controller;
        setLoading(true);
        hideMapError();

        const query = new URLSearchParams({
            channel: state.channel,
            method: state.method,
        });
        if (!state.live && state.evaluatedAt) {
            query.set("at", state.evaluatedAt);
        }

        try {
            const mapResponse = await fetchJson(
                `${apiPrefix}/map?${query.toString()}`,
                controller.signal,
            );
            if (requestNumber !== state.requestNumber) {
                return;
            }
            state.evaluatedAt = mapResponse.evaluated_at;
            const stationQuery = new URLSearchParams({ at: mapResponse.evaluated_at });
            const stations = await fetchJson(
                `${apiPrefix}/stations?${stationQuery.toString()}`,
                controller.signal,
            );
            if (requestNumber !== state.requestNumber) {
                return;
            }

            renderGrid(mapResponse);
            renderStations(stations, mapResponse.evaluated_at);
            renderLegend(mapResponse);
            updateControls();
        } catch (error) {
            if (error.name !== "AbortError") {
                showMapError(error.message);
            }
        } finally {
            if (requestNumber === state.requestNumber) {
                setLoading(false);
            }
        }
    }

    function renderGrid(response) {
        gridLayer.clearLayers();
        selectedCellOutline = null;
        const halfStepLatitude = response.geometry.step_m / 111_320 / 2;
        response.values.forEach((cell) => {
            const cosine = Math.max(Math.cos(cell.latitude * Math.PI / 180), 0.1);
            const halfStepLongitude = response.geometry.step_m / (111_320 * cosine) / 2;
            const hasValue = cell.value !== null;
            const rectangle = L.rectangle(
                [
                    [
                        Math.max(response.bounds.min_latitude, cell.latitude - halfStepLatitude),
                        Math.max(response.bounds.min_longitude, cell.longitude - halfStepLongitude),
                    ],
                    [
                        Math.min(response.bounds.max_latitude, cell.latitude + halfStepLatitude),
                        Math.min(response.bounds.max_longitude, cell.longitude + halfStepLongitude),
                    ],
                ],
                {
                    renderer: canvasRenderer,
                    stroke: hasValue,
                    color: hasValue ? "rgba(255,255,255,0.32)" : "transparent",
                    weight: 0.4,
                    fill: true,
                    fillColor: hasValue ? valueColor(state.channel, cell.value) : "#aab8b3",
                    fillOpacity: hasValue ? 0.68 : 0.035,
                    interactive: true,
                },
            );
            rectangle.on("click", () => {
                highlightCell(rectangle.getBounds());
                showCellDetails(cell, response);
            });
            rectangle.addTo(gridLayer);
        });
    }

    function highlightCell(bounds) {
        clearCellHighlight();
        const outer = L.rectangle(bounds, {
            renderer: canvasRenderer,
            interactive: false,
            fill: false,
            color: "#ffffff",
            weight: 5,
            opacity: 0.95,
        });
        const inner = L.rectangle(bounds, {
            renderer: canvasRenderer,
            interactive: false,
            fill: false,
            color: "#075f47",
            weight: 2.5,
            opacity: 1,
        });
        selectedCellOutline = L.layerGroup([outer, inner]).addTo(gridLayer);
    }

    function clearCellHighlight() {
        if (selectedCellOutline) {
            gridLayer.removeLayer(selectedCellOutline);
            selectedCellOutline = null;
        }
    }

    function renderStations(stations, evaluatedAt) {
        markerLayer.clearLayers();
        stations.forEach((station) => {
            const reading = station.channels[state.channel];
            const marker = L.circleMarker([station.latitude, station.longitude], {
                renderer: canvasRenderer,
                radius: 7,
                color: "#ffffff",
                weight: 2.5,
                fillColor: reading ? "#0b6e53" : "#71807b",
                fillOpacity: 1,
            });
            marker.bindTooltip(station.name, { direction: "top", offset: [0, -8] });
            marker.on("click", () => loadStationDetails(station, evaluatedAt));
            marker.addTo(markerLayer);
        });
    }

    function renderLegend(response) {
        const meta = channelMeta[response.channel];
        const gradient = colorStops.join(", ");
        elements.legend.innerHTML = `
            <div class="legend-title">
                <span>${meta.label}</span>
                <span>${response.unit}</span>
            </div>
            <div class="legend-scale">
                <div class="legend-marker" hidden>
                    <span class="legend-marker-value"></span>
                </div>
                <div class="legend-gradient" style="background: linear-gradient(90deg, ${gradient})"></div>
            </div>
            <div class="legend-values">
                <span>${formatNumber(meta.min, 0)}</span>
                <span>${formatNumber((meta.min + meta.max) / 2, 0)}</span>
                <span>${formatNumber(meta.max, 0)}</span>
            </div>
        `;
    }

    function showCellDetails(cell, response) {
        destroyChart();
        updateLegendMarker(response, cell.value);
        elements.detailsTitle.textContent = "Розрахункова комірка";
        const statusClass = cell.status === "insufficient_data" ? " is-empty" : "";
        const value = cell.value === null
            ? "—"
            : `${formatNumber(cell.value, 2)} <small>${response.unit}</small>`;
        elements.detailsContent.innerHTML = `
            <section>
                <span class="detail-kicker">${channelMeta[response.channel].label}</span>
                <p class="cell-value">${value}</p>
                <span class="status-chip${statusClass}">${statusLabels[cell.status]}</span>
                <dl class="metadata-list">
                    <div><dt>Координати</dt><dd>${cell.latitude.toFixed(5)}, ${cell.longitude.toFixed(5)}</dd></div>
                    <div><dt>Час оцінювання</dt><dd>${formatKyiv(response.evaluated_at)}</dd></div>
                    <div><dt>Метод</dt><dd>${methodLabels[response.method]}</dd></div>
                </dl>
                <div class="metrics-grid">
                    ${metric("Станцій N", cell.station_count)}
                    ${metric("Ефективне N", formatNullable(cell.effective_station_count, 2))}
                    ${metric("Зважений вік", formatMinutes(cell.weighted_age_minutes))}
                    ${metric("Максимальний вік", `${formatNumber(response.max_age_minutes, 1)} хв`)}
                </div>
            </section>
        `;
    }

    async function loadStationDetails(station, evaluatedAt) {
        destroyChart();
        clearLegendMarker();
        clearCellHighlight();
        if (state.detailsRequestController) {
            state.detailsRequestController.abort();
        }
        const controller = new AbortController();
        state.detailsRequestController = controller;
        elements.detailsTitle.textContent = station.name;
        elements.detailsContent.innerHTML = `
            <div class="empty-state"><span class="spinner"></span><p>Завантаження станції…</p></div>
        `;
        const params = new URLSearchParams({
            at: evaluatedAt,
            channel: state.channel,
        });
        const url = `/ui/stations/${encodeURIComponent(station.dev_eui)}?${params.toString()}`;
        try {
            const html = await fetchText(url, controller.signal);
            elements.detailsContent.innerHTML = html;
            const detail = elements.detailsContent.querySelector(".station-detail");
            if (!detail) {
                throw new Error("Сервер не повернув дані станції.");
            }
            const staleTime = !state.evaluatedAt
                || new Date(detail.dataset.evaluatedAt).getTime()
                    !== new Date(state.evaluatedAt).getTime();
            if (staleTime || detail.dataset.channel !== state.channel) {
                showDetailsError("Карта вже змінилася. Оберіть станцію ще раз.");
                return;
            }
            elements.detailsTitle.textContent = detail.querySelector("h3")?.textContent || "Станція";
            detail.querySelectorAll(".js-kyiv-time").forEach((item) => {
                item.textContent = formatKyiv(item.dataset.time);
            });
            await loadStationHistory(detail);
        } catch (error) {
            if (error.name !== "AbortError") {
                showDetailsError(error.message || "Не вдалося завантажити дані станції.");
            }
        } finally {
            if (state.detailsRequestController === controller) {
                state.detailsRequestController = null;
            }
        }
    }

    function updateLegendMarker(response, value) {
        const marker = elements.legend.querySelector(".legend-marker");
        if (!marker || value === null || !Number.isFinite(value)) {
            clearLegendMarker();
            return;
        }
        const meta = channelMeta[response.channel];
        const position = Math.min(100, Math.max(0, (value - meta.min) / (meta.max - meta.min) * 100));
        marker.style.left = `${position}%`;
        marker.querySelector(".legend-marker-value").textContent = formatNumber(value, 2);
        marker.hidden = false;
    }

    function clearLegendMarker() {
        const marker = elements.legend.querySelector(".legend-marker");
        if (marker) {
            marker.hidden = true;
        }
    }

    async function loadStationHistory(detail) {
        const at = new Date(detail.dataset.evaluatedAt);
        const from = new Date(at.getTime() - 24 * 60 * 60 * 1000);
        const query = new URLSearchParams({
            from: from.toISOString(),
            to: at.toISOString(),
            at: at.toISOString(),
        });
        try {
            const response = await fetchJson(
                `${apiPrefix}/stations/${encodeURIComponent(detail.dataset.devEui)}/measurements?${query}`,
            );
            if (!document.body.contains(detail)) {
                return;
            }
            renderHistoryChart(detail, response.measurements, detail.dataset.channel);
        } catch (error) {
            if (document.body.contains(detail)) {
                const empty = detail.querySelector("#chart-empty");
                empty.hidden = false;
                empty.textContent = error.message;
            }
        }
    }

    function renderHistoryChart(detail, measurements, channel) {
        destroyChart();
        const canvas = detail.querySelector("#station-history-chart");
        const empty = detail.querySelector("#chart-empty");
        const valid = measurements.filter((item) => item[channel] !== null);
        if (!valid.length || !window.Chart) {
            canvas.hidden = true;
            empty.hidden = false;
            empty.textContent = window.Chart
                ? "За обраний період вимірювань немає."
                : "Chart.js не завантажено.";
            return;
        }

        const labels = [];
        const values = [];
        const nominalStep = (state.config?.time_step_minutes || 2) * 60 * 1000;
        valid.forEach((item, index) => {
            if (index > 0) {
                const previous = new Date(valid[index - 1].measured_at);
                const current = new Date(item.measured_at);
                if (current - previous > Math.max(nominalStep * 2.5, 5 * 60 * 1000)) {
                    labels.push("");
                    values.push(null);
                }
            }
            labels.push(kyivShortTime.format(new Date(item.measured_at)));
            values.push(item[channel]);
        });

        state.chart = new Chart(canvas, {
            type: "line",
            data: {
                labels,
                datasets: [{
                    label: channelMeta[channel].label,
                    data: values,
                    borderColor: "#087f5b",
                    backgroundColor: "rgba(8, 127, 91, 0.12)",
                    borderWidth: 2,
                    pointRadius: valid.length > 80 ? 0 : 2,
                    pointHoverRadius: 4,
                    fill: true,
                    spanGaps: false,
                    tension: 0.16,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { intersect: false, mode: "index" },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: (context) => `${formatNumber(context.parsed.y, 2)} ${unitFor(channel)}`,
                        },
                    },
                },
                scales: {
                    x: {
                        ticks: { maxTicksLimit: 6, color: "#60716b" },
                        grid: { display: false },
                    },
                    y: {
                        ticks: { color: "#60716b" },
                        grid: { color: "rgba(96, 113, 107, 0.12)" },
                    },
                },
            },
        });
    }

    function updateControls() {
        elements.channelButtons.forEach((button) => {
            const active = button.dataset.channel === state.channel;
            button.classList.toggle("is-active", active);
            button.setAttribute("aria-pressed", String(active));
        });
        const pmChannel = isPmChannel(state.channel);
        elements.methodSelect.disabled = !pmChannel;
        elements.methodSelect.value = pmChannel ? state.method : "idw";
        elements.timeForward.disabled = state.live;
        elements.timeNow.disabled = state.live;
        if (state.evaluatedAt) {
            elements.evaluatedAt.textContent = formatKyiv(state.evaluatedAt);
        }
        elements.timeMode.textContent = state.live ? "Поточний режим" : "Історичний перегляд";
    }

    function scheduleLiveRefresh() {
        if (state.refreshTimer) {
            window.clearTimeout(state.refreshTimer);
            state.refreshTimer = null;
        }
        if (!state.live || !state.config) {
            return;
        }
        const stepMilliseconds = state.config.time_step_minutes * 60 * 1000;
        const delay = stepMilliseconds - (Date.now() % stepMilliseconds) + 750;
        state.refreshTimer = window.setTimeout(async () => {
            await refreshMap();
            scheduleLiveRefresh();
        }, delay);
    }

    async function fetchJson(url, signal) {
        const response = await fetch(url, {
            headers: { Accept: "application/json" },
            signal,
        });
        if (!response.ok) {
            let message = `HTTP ${response.status}`;
            try {
                const body = await response.json();
                message = body.detail || message;
            } catch (_) {
                // The response does not contain JSON.
            }
            throw new Error(message);
        }
        return response.json();
    }

    async function fetchText(url, signal) {
        const response = await fetch(url, {
            headers: { Accept: "text/html" },
            signal,
        });
        if (!response.ok) {
            let message = `HTTP ${response.status}`;
            try {
                const body = await response.json();
                message = body.detail || message;
            } catch (_) {
                // The response does not contain JSON.
            }
            throw new Error(message);
        }
        return response.text();
    }

    function setLoading(loading) {
        elements.loading.hidden = !loading;
    }

    function showMapError(message) {
        elements.error.textContent = message;
        elements.error.hidden = false;
    }

    function hideMapError() {
        elements.error.hidden = true;
        elements.error.textContent = "";
    }

    function showDetailsError(message) {
        destroyChart();
        elements.detailsContent.innerHTML = "";
        const error = document.createElement("p");
        error.className = "detail-error";
        error.textContent = message;
        elements.detailsContent.append(error);
    }

    function destroyChart() {
        if (state.chart) {
            state.chart.destroy();
            state.chart = null;
        }
    }

    function isPmChannel(channel) {
        return channel === "pm1" || channel === "pm25" || channel === "pm10";
    }

    function shiftTime(isoTime, minutes) {
        return new Date(new Date(isoTime).getTime() + minutes * 60 * 1000).toISOString();
    }

    function currentStepTime() {
        const step = state.config.time_step_minutes * 60 * 1000;
        return new Date(Math.floor(Date.now() / step) * step);
    }

    function formatKyiv(value) {
        return kyivDateTime.format(new Date(value));
    }

    function formatNumber(value, digits) {
        return Number(value).toLocaleString("uk-UA", {
            minimumFractionDigits: digits,
            maximumFractionDigits: digits,
        });
    }

    function formatNullable(value, digits) {
        return value === null ? "—" : formatNumber(value, digits);
    }

    function formatMinutes(value) {
        return value === null ? "—" : `${formatNumber(value, 1)} хв`;
    }

    function metric(label, value) {
        return `<div class="metric"><span>${label}</span><strong>${value}</strong></div>`;
    }

    function unitFor(channel) {
        return {
            pm1: "µg/m³",
            pm25: "µg/m³",
            pm10: "µg/m³",
            temperature: "°C",
            humidity: "% RH",
        }[channel];
    }

    function valueColor(channel, value) {
        const meta = channelMeta[channel];
        const ratio = Math.min(1, Math.max(0, (value - meta.min) / (meta.max - meta.min)));
        const scaled = ratio * (colorStops.length - 1);
        const index = Math.min(Math.floor(scaled), colorStops.length - 2);
        return mixHex(colorStops[index], colorStops[index + 1], scaled - index);
    }

    function mixHex(left, right, amount) {
        const from = hexToRgb(left);
        const to = hexToRgb(right);
        const values = from.map((value, index) => Math.round(value + (to[index] - value) * amount));
        return `rgb(${values[0]}, ${values[1]}, ${values[2]})`;
    }

    function hexToRgb(hex) {
        return [
            parseInt(hex.slice(1, 3), 16),
            parseInt(hex.slice(3, 5), 16),
            parseInt(hex.slice(5, 7), 16),
        ];
    }
})();

