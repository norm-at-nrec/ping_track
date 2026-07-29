const canvas = document.querySelector("#timeline");
const ctx = canvas.getContext("2d");
const tooltip = document.querySelector("#tooltip");
const metricSelect = document.querySelector("#metric-select");
const targetSelect = document.querySelector("#target-select");
const resetButton = document.querySelector("#reset-button");
const reloadButton = document.querySelector("#reload-button");
const rangeLabel = document.querySelector("#range-label");
const legend = document.querySelector("#legend");

const palette = [
  "#0f766e",
  "#b42318",
  "#2563eb",
  "#a15c07",
  "#7c3aed",
  "#2f6f3e",
  "#be185d",
  "#475467",
];

const shapes = ["circle", "square", "triangle", "diamond", "cross", "plus"];

const timeIntervals = [
  5 * 60 * 1000,
  10 * 60 * 1000,
  15 * 60 * 1000,
  30 * 60 * 1000,
  60 * 60 * 1000,
  2 * 60 * 60 * 1000,
  3 * 60 * 60 * 1000,
  6 * 60 * 60 * 1000,
  12 * 60 * 60 * 1000,
  24 * 60 * 60 * 1000,
  2 * 24 * 60 * 60 * 1000,
  7 * 24 * 60 * 60 * 1000,
  14 * 24 * 60 * 60 * 1000,
  30 * 24 * 60 * 60 * 1000,
];

let meta = null;
let timeline = null;
let view = { start: 0, end: 1 };
let fullView = { start: 0, end: 1 };
let hoverItems = [];
let drag = null;
let zoomSelection = null;
let pendingFetch = null;

function colorFor(ssid) {
  const index = meta.ssids.indexOf(ssid);
  return palette[(index < 0 ? 0 : index) % palette.length];
}

function shapeFor(targetIp) {
  const index = meta.targets.indexOf(targetIp);
  return shapes[(index < 0 ? 0 : index) % shapes.length];
}

function selectedTargets() {
  return Array.from(targetSelect.selectedOptions).map((option) => option.value);
}

function formatNumber(value, digits = 1) {
  return Number(value).toLocaleString(undefined, {
    maximumFractionDigits: digits,
  });
}

function formatTime(ms) {
  return new Date(ms).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatTick(ms, spanMs) {
  const date = new Date(ms);
  if (spanMs <= 24 * 60 * 60 * 1000) {
    return date.toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  if (spanMs <= 7 * 24 * 60 * 60 * 1000) {
    return date.toLocaleString(undefined, {
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

function setCanvasSize() {
  const rect = canvas.parentElement.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.max(320, Math.floor(rect.width * scale));
  canvas.height = Math.max(420, Math.floor(rect.height * scale));
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
}

function plotBounds(width = canvas.parentElement.clientWidth) {
  return { left: 70, right: width - 24 };
}

async function loadMeta() {
  const response = await fetch("/api/meta");
  meta = await response.json();
  fullView = { start: meta.start, end: meta.end };
  view = { ...fullView };

  metricSelect.innerHTML = "";
  for (const [key, info] of Object.entries(meta.metrics)) {
    const option = document.createElement("option");
    option.value = key;
    option.textContent = info.label;
    metricSelect.appendChild(option);
  }

  targetSelect.innerHTML = "";
  for (const target of meta.targets) {
    const option = document.createElement("option");
    option.value = target;
    option.textContent = target;
    option.selected = true;
    targetSelect.appendChild(option);
  }

  document.querySelector("#ping-count").textContent = formatNumber(meta.pingCount, 0);
  document.querySelector("#wifi-count").textContent = formatNumber(meta.wifiCount, 0);
  document.querySelector("#ssid-count").textContent = formatNumber(meta.ssids.length, 0);
  renderLegend();
}

async function fetchTimeline() {
  if (!meta) return;
  if (pendingFetch) pendingFetch.abort();
  pendingFetch = new AbortController();
  const width = Math.round(canvas.parentElement.getBoundingClientRect().width);
  const params = new URLSearchParams({
    start: view.start,
    end: view.end,
    width,
    metric: metricSelect.value || "signal_dbm",
    targets: selectedTargets().join(","),
  });

  try {
    const response = await fetch(`/api/timeline?${params}`, {
      signal: pendingFetch.signal,
    });
    timeline = await response.json();
    draw();
  } catch (error) {
    if (error.name !== "AbortError") throw error;
  }
}

function ranges(points, key = "avg") {
  const values = points.map((item) => item[key]).filter((value) => Number.isFinite(value));
  if (!values.length) return [0, 1];
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (min === max) {
    min -= 1;
    max += 1;
  }
  return [min, max];
}

function draw() {
  setCanvasSize();
  const width = canvas.parentElement.clientWidth;
  const height = canvas.parentElement.clientHeight;
  ctx.clearRect(0, 0, width, height);
  hoverItems = [];

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);

  const pad = { left: 70, right: 24, top: 28, bottom: 54 };
  const mid = Math.round(height * 0.49);
  const plotW = width - pad.left - pad.right;
  const topH = mid - pad.top - 18;
  const botH = height - mid - pad.bottom - 18;
  const pingRange = ranges(timeline?.ping || []);
  const wifiRange = ranges(timeline?.wifi || []);

  drawGrid(pad, width, height, mid, pingRange, wifiRange);

  if (!timeline) return;

  for (const item of timeline.wifi) {
    const x = pad.left + ((item.ts - view.start) / (view.end - view.start)) * plotW;
    const y = mid + 18 + ((wifiRange[1] - item.avg) / (wifiRange[1] - wifiRange[0])) * botH;
    drawPoint(x, y, colorFor(item.ssid), 3.3, 0.75);
    hoverItems.push({ x, y, kind: "Wi-Fi", item });
  }

  for (const item of timeline.ping) {
    const x = pad.left + ((item.ts - view.start) / (view.end - view.start)) * plotW;
    const y = pad.top + ((pingRange[1] - item.avg) / (pingRange[1] - pingRange[0])) * topH;
    drawShape(x, y, colorFor(item.ssid), shapeFor(item.targetIp), 4.3, 0.9);
    if (item.max > item.min) {
      const yMin = pad.top + ((pingRange[1] - item.min) / (pingRange[1] - pingRange[0])) * topH;
      const yMax = pad.top + ((pingRange[1] - item.max) / (pingRange[1] - pingRange[0])) * topH;
      ctx.strokeStyle = colorFor(item.ssid);
      ctx.globalAlpha = 0.25;
      ctx.beginPath();
      ctx.moveTo(x, yMin);
      ctx.lineTo(x, yMax);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
    hoverItems.push({ x, y, kind: "Ping", item });
  }

  drawZoomSelection(width, height, pad);

  rangeLabel.textContent = `${formatTime(view.start)} to ${formatTime(view.end)} · ${formatNumber(
    timeline.bucketMs / 1000,
    1
  )}s bins`;
}

function drawZoomSelection(width, height, pad) {
  if (!zoomSelection) return;
  const bounds = plotBounds(width);
  const x1 = clamp(zoomSelection.startX, bounds.left, bounds.right);
  const x2 = clamp(zoomSelection.currentX, bounds.left, bounds.right);
  const left = Math.min(x1, x2);
  const selectionWidth = Math.abs(x2 - x1);
  if (selectionWidth < 1) return;

  ctx.save();
  ctx.fillStyle = "rgba(17, 100, 102, 0.14)";
  ctx.strokeStyle = "rgba(17, 100, 102, 0.75)";
  ctx.lineWidth = 1;
  ctx.fillRect(left, pad.top, selectionWidth, height - pad.top - pad.bottom);
  ctx.strokeRect(left + 0.5, pad.top + 0.5, selectionWidth, height - pad.top - pad.bottom);
  ctx.restore();
}

function renderLegend() {
  const ssidItems = meta.ssids
    .map(
      (ssid) =>
        `<span><i class="swatch" style="background:${colorFor(ssid)}"></i>${escapeHtml(ssid)}</span>`
    )
    .join("");
  const targetItems = meta.targets
    .map(
      (target) =>
        `<span><canvas class="shape-sample" width="14" height="14" data-target="${escapeHtml(target)}"></canvas>${escapeHtml(target)}</span>`
    )
    .join("");
  legend.innerHTML = `
    <span class="legend-label">SSID color</span>
    <span class="legend-group">${ssidItems}</span>
    <span class="legend-label">Target shape</span>
    <span class="legend-group">${targetItems}</span>
  `;
  for (const sample of legend.querySelectorAll(".shape-sample")) {
    const sampleCtx = sample.getContext("2d");
    sampleCtx.translate(7, 7);
    drawShapeOnContext(sampleCtx, 0, 0, "#475467", shapeFor(sample.dataset.target), 5, 1);
  }
}

function drawGrid(pad, width, height, mid, pingRange, wifiRange) {
  ctx.strokeStyle = "#d8dee4";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(pad.left, pad.top);
  ctx.lineTo(pad.left, height - pad.bottom);
  ctx.moveTo(pad.left, mid);
  ctx.lineTo(width - pad.right, mid);
  ctx.stroke();

  drawTimeAxis(pad, width, height, mid);

  ctx.fillStyle = "#475467";
  ctx.font = "12px system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText(`${formatNumber(pingRange[1])} ms`, pad.left - 10, pad.top + 5);
  ctx.fillText(`${formatNumber(pingRange[0])} ms`, pad.left - 10, mid - 22);
  ctx.fillText(`${formatNumber(wifiRange[1])}`, pad.left - 10, mid + 26);
  ctx.fillText(`${formatNumber(wifiRange[0])}`, pad.left - 10, height - pad.bottom);

  ctx.save();
  ctx.translate(18, mid - 70);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center";
  ctx.fillText("Ping duration", 0, 0);
  ctx.restore();

  ctx.save();
  ctx.translate(18, mid + 92);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center";
  ctx.fillText(timeline?.metricInfo?.label || "Link quality", 0, 0);
  ctx.restore();
}

function chooseTickInterval(spanMs) {
  const target = spanMs / 9;
  return timeIntervals.find((interval) => interval >= target) || timeIntervals[timeIntervals.length - 1];
}

function timeTicks(start, end) {
  const interval = chooseTickInterval(end - start);
  const first = Math.ceil(start / interval) * interval;
  const ticks = [];
  for (let ts = first; ts <= end && ticks.length < 10; ts += interval) {
    if (ts >= start) ticks.push(ts);
  }
  return { interval, ticks };
}

function drawTimeAxis(pad, width, height, mid) {
  const plotW = width - pad.left - pad.right;
  const axisY = height - pad.bottom;
  const { ticks } = timeTicks(view.start, view.end);

  ctx.save();
  ctx.strokeStyle = "#e5e7eb";
  ctx.fillStyle = "#475467";
  ctx.font = "12px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";

  for (const tick of ticks) {
    const x = pad.left + ((tick - view.start) / (view.end - view.start)) * plotW;
    ctx.beginPath();
    ctx.moveTo(x, pad.top);
    ctx.lineTo(x, axisY);
    ctx.stroke();

    ctx.strokeStyle = "#98a2b3";
    ctx.beginPath();
    ctx.moveTo(x, axisY);
    ctx.lineTo(x, axisY + 6);
    ctx.stroke();
    ctx.strokeStyle = "#e5e7eb";

    ctx.fillText(formatTick(tick, view.end - view.start), x, axisY + 10);
  }

  ctx.strokeStyle = "#d8dee4";
  ctx.beginPath();
  ctx.moveTo(pad.left, axisY);
  ctx.lineTo(width - pad.right, axisY);
  ctx.stroke();
  ctx.restore();
}

function drawPoint(x, y, color, radius, alpha) {
  ctx.globalAlpha = alpha;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fill();
  ctx.globalAlpha = 1;
}

function drawShape(x, y, color, shape, radius, alpha) {
  drawShapeOnContext(ctx, x, y, color, shape, radius, alpha);
}

function drawShapeOnContext(targetCtx, x, y, color, shape, radius, alpha) {
  targetCtx.save();
  targetCtx.globalAlpha = alpha;
  targetCtx.strokeStyle = color;
  targetCtx.fillStyle = color;
  targetCtx.lineWidth = 1.8;
  targetCtx.beginPath();

  if (shape === "square") {
    targetCtx.rect(x - radius, y - radius, radius * 2, radius * 2);
    targetCtx.fill();
  } else if (shape === "triangle") {
    targetCtx.moveTo(x, y - radius - 1);
    targetCtx.lineTo(x + radius + 1, y + radius);
    targetCtx.lineTo(x - radius - 1, y + radius);
    targetCtx.closePath();
    targetCtx.fill();
  } else if (shape === "diamond") {
    targetCtx.moveTo(x, y - radius - 1);
    targetCtx.lineTo(x + radius + 1, y);
    targetCtx.lineTo(x, y + radius + 1);
    targetCtx.lineTo(x - radius - 1, y);
    targetCtx.closePath();
    targetCtx.fill();
  } else if (shape === "cross") {
    targetCtx.moveTo(x - radius, y - radius);
    targetCtx.lineTo(x + radius, y + radius);
    targetCtx.moveTo(x + radius, y - radius);
    targetCtx.lineTo(x - radius, y + radius);
    targetCtx.stroke();
  } else if (shape === "plus") {
    targetCtx.moveTo(x - radius, y);
    targetCtx.lineTo(x + radius, y);
    targetCtx.moveTo(x, y - radius);
    targetCtx.lineTo(x, y + radius);
    targetCtx.stroke();
  } else {
    targetCtx.arc(x, y, radius, 0, Math.PI * 2);
    targetCtx.fill();
  }
  targetCtx.restore();
}

function zoomAt(clientX, delta) {
  const rect = canvas.getBoundingClientRect();
  const bounds = plotBounds(rect.width);
  const ratio = Math.min(1, Math.max(0, (clientX - rect.left - bounds.left) / (bounds.right - bounds.left)));
  const anchor = view.start + ratio * (view.end - view.start);
  const factor = delta < 0 ? 0.78 : 1.28;
  const nextSpan = Math.min(fullView.end - fullView.start, Math.max(10_000, (view.end - view.start) * factor));
  let start = anchor - ratio * nextSpan;
  let end = start + nextSpan;
  if (start < fullView.start) {
    start = fullView.start;
    end = start + nextSpan;
  }
  if (end > fullView.end) {
    end = fullView.end;
    start = end - nextSpan;
  }
  view = { start, end };
  fetchTimeline();
}

function zoomToSelection(startX, endX) {
  const rect = canvas.getBoundingClientRect();
  const bounds = plotBounds(rect.width);
  const x1 = clamp(startX, bounds.left, bounds.right);
  const x2 = clamp(endX, bounds.left, bounds.right);
  if (Math.abs(x2 - x1) < 8) {
    resetZoom();
    return;
  }

  const startRatio = (Math.min(x1, x2) - bounds.left) / (bounds.right - bounds.left);
  const endRatio = (Math.max(x1, x2) - bounds.left) / (bounds.right - bounds.left);
  const span = view.end - view.start;
  view = {
    start: view.start + startRatio * span,
    end: view.start + endRatio * span,
  };
  fetchTimeline();
}

function resetZoom() {
  view = { ...fullView };
  fetchTimeline();
}

function panBy(px) {
  const rect = canvas.getBoundingClientRect();
  const deltaMs = (-px / Math.max(1, rect.width - 94)) * (view.end - view.start);
  let start = view.start + deltaMs;
  let end = view.end + deltaMs;
  const span = view.end - view.start;
  if (start < fullView.start) {
    start = fullView.start;
    end = start + span;
  }
  if (end > fullView.end) {
    end = fullView.end;
    start = end - span;
  }
  view = { start, end };
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function showTooltip(event) {
  const rect = canvas.getBoundingClientRect();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top;
  let nearest = null;
  let nearestDistance = 90;
  for (const candidate of hoverItems) {
    const distance = (candidate.x - x) ** 2 + (candidate.y - y) ** 2;
    if (distance < nearestDistance) {
      nearest = candidate;
      nearestDistance = distance;
    }
  }
  if (!nearest) {
    tooltip.style.display = "none";
    return;
  }

  const unit = nearest.kind === "Ping" ? "ms" : timeline.metricInfo.unit;
  tooltip.innerHTML = `
    <strong>${nearest.kind}</strong><br>
    ${formatTime(nearest.item.ts)}<br>
    SSID: ${escapeHtml(nearest.item.ssid)}<br>
    ${nearest.item.targetIp ? `Target: ${escapeHtml(nearest.item.targetIp)}<br>` : ""}
    Avg: ${formatNumber(nearest.item.avg, 2)} ${unit}<br>
    Range: ${formatNumber(nearest.item.min, 2)}-${formatNumber(nearest.item.max, 2)} ${unit}<br>
    Samples: ${formatNumber(nearest.item.count, 0)}
  `;
  tooltip.style.display = "block";
  tooltip.style.left = `${Math.min(rect.width - 290, x + 14)}px`;
  tooltip.style.top = `${Math.max(10, y - 12)}px`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[char]);
}

canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  zoomAt(event.clientX, event.deltaY);
});

canvas.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  const rect = canvas.getBoundingClientRect();
  const x = event.clientX - rect.left;
  if (event.button === 2) {
    drag = { mode: "zoom", x, moved: false };
    zoomSelection = { startX: x, currentX: x };
    tooltip.style.display = "none";
    canvas.classList.add("selecting");
  } else {
    drag = { mode: "pan", x: event.clientX, moved: false };
    canvas.classList.add("dragging");
  }
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener("pointermove", (event) => {
  if (drag) {
    if (drag.mode === "zoom") {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      zoomSelection.currentX = x;
      drag.moved = Math.abs(x - drag.x) > 7;
      draw();
    } else {
      const dx = event.clientX - drag.x;
      if (Math.abs(dx) > 1) {
        panBy(dx);
        drag.x = event.clientX;
        drag.moved = true;
        draw();
      }
    }
    return;
  }
  showTooltip(event);
});

canvas.addEventListener("pointerup", (event) => {
  if (drag?.mode === "zoom") {
    const rect = canvas.getBoundingClientRect();
    const endX = event.clientX - rect.left;
    const startX = drag.x;
    zoomSelection = null;
    canvas.classList.remove("selecting");
    zoomToSelection(startX, endX);
  } else if (drag?.moved) {
    fetchTimeline();
  }
  drag = null;
  canvas.classList.remove("dragging");
});

canvas.addEventListener("pointerleave", () => {
  tooltip.style.display = "none";
});

canvas.addEventListener("pointercancel", () => {
  drag = null;
  zoomSelection = null;
  canvas.classList.remove("dragging", "selecting");
  draw();
});

canvas.addEventListener("contextmenu", (event) => {
  event.preventDefault();
});

metricSelect.addEventListener("change", fetchTimeline);
targetSelect.addEventListener("change", fetchTimeline);

resetButton.addEventListener("click", () => {
  resetZoom();
});

reloadButton.addEventListener("click", async () => {
  await fetch("/api/reload", { method: "POST" });
  await loadMeta();
  await fetchTimeline();
});

window.addEventListener("resize", () => {
  draw();
  fetchTimeline();
});

loadMeta().then(fetchTimeline);
