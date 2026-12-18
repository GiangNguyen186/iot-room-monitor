/* SmartRoom Local Gateway Client Controller (T10, N06) */

const state = {
  selectedRoomId: null,
  activeView: "overview",
  lastPayload: null,
  seededConfigRoom: null,
};

function fmtTime(epochSec) {
  if (!epochSec) return "--:--:--";
  const d = new Date(epochSec * 1000);
  return d.toLocaleTimeString("vi-VN", { hour12: false });
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function severityDotClass(sev) {
  if (sev === "CRITICAL") return "err";
  if (sev === "MAJOR" || sev === "WARNING") return "warn";
  return "ok";
}

function roomHealthDotClass(room) {
  if (!room.live) return "";
  if (room.live.ai_status === "Anomaly" || !room.live.sensor_ok || room.live.temp >= room.temp_threshold) {
    return "err";
  }
  if (room.live.source === "ble" || room.live.light < room.light_threshold) {
    return "warn";
  }
  return "ok";
}

function switchView(view) {
  state.activeView = view;
  document.querySelectorAll(".nav-btn[data-view]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  document.getElementById("viewOverview").classList.toggle("hidden", view !== "overview");
  document.getElementById("viewEvents").classList.toggle("hidden", view !== "events");
  document.getElementById("viewSettings").classList.toggle("hidden", view !== "settings");
}

function renderSidebarRooms(rooms) {
  const container = document.getElementById("roomList");
  const filterSelect = document.getElementById("filterEventRoom");
  const prevFilter = filterSelect.value;

  container.innerHTML = "";
  filterSelect.innerHTML = '<option value="">Tất cả phòng</option>';

  rooms.forEach((room) => {
    const opt = document.createElement("option");
    opt.value = room.room_id;
    opt.textContent = room.display_name;
    filterSelect.appendChild(opt);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "nav-btn" + (room.room_id === state.selectedRoomId ? " active" : "");

    const roleHint = room.is_primary ? "ESP32" : "PySim";
    const tempMeta = room.live ? `${Number(room.live.temp).toFixed(1)}°` : "--";
    const dotCls = roomHealthDotClass(room);

    btn.innerHTML = `
      <span class="nav-left">
        <span class="status-dot ${dotCls}"></span>
        <span class="nav-text">${esc(room.display_name)}</span>
      </span>
      <span class="room-actions-right">
        <span class="meta-count mono">${esc(roleHint)} · ${esc(tempMeta)}</span>
        ${
          room.is_primary
            ? ""
            : `<span class="icon-tiny-btn btn-del-room" data-del="${esc(room.room_id)}" title="Xóa phòng giả lập">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                  <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
                </svg>
              </span>`
        }
      </span>
    `;

    btn.addEventListener("click", (e) => {
      const delTarget = e.target.closest("[data-del]");
      if (delTarget) {
        e.stopPropagation();
        deleteSimulatedRoom(delTarget.dataset.del);
        return;
      }
      state.selectedRoomId = room.room_id;
      state.seededConfigRoom = null;
      refreshState();
    });

    container.appendChild(btn);
  });

  filterSelect.value = prevFilter;
}

function renderActiveRoom(room, history) {
  if (!room) return;
  const live = room.live || null;

  document.getElementById("topRoomName").textContent = room.display_name;
  document.getElementById("topRoomDot").className = "status-dot " + roomHealthDotClass(room);

  let backendLabel = "Python Simulator";
  if (room.is_primary) {
    if (live && live.source === "serial") backendLabel = "ESP32-S3 · USB Serial";
    else if (live && live.source === "ble") backendLabel = "ESP32-S3 · BLE Failover";
    else if (live && live.source === "mock_fallback") backendLabel = "ESP32-S3 Dev Fallback";
    else backendLabel = "ESP32-S3 Hardware";
  }
  document.getElementById("topBackendBadge").textContent = backendLabel;
  document.getElementById("topSeqTag").textContent = live ? `seq #${live.seq_id || 0}` : "seq --";
  document.getElementById("topLinkDiag").textContent = live
    ? `Kênh: ${live.source} · Gateway ${Number(live.gateway_latency_ms || 0).toFixed(1)} ms`
    : "Đang chờ gói dữ liệu đầu tiên";

  const simBox = document.getElementById("simScenarioBox");
  const isRealHardware = Boolean(room.is_primary && live && (live.source === "serial" || live.source === "ble"));
  simBox.classList.toggle("hidden", isRealHardware);

  document.getElementById("chartMetaCaption").textContent =
    `${history.length} mẫu gần nhất · Bật quạt >= ${room.temp_threshold.toFixed(1)} °C, Tắt <= ${room.temp_hysteresis.toFixed(1)} °C`;

  // KPI cards
  if (live) {
    const tempDiff = live.temp - room.temp_threshold;
    document.getElementById("kpiTemp").textContent = `${live.temp.toFixed(1)} °C`;
    const tempEl = document.getElementById("kpiTempDelta");
    tempEl.textContent = `${tempDiff >= 0 ? "+" : ""}${tempDiff.toFixed(1)} °C vs ngưỡng ${room.temp_threshold.toFixed(1)} °C`;
    tempEl.className = "stat-delta tabular " + (live.temp >= room.temp_threshold ? "err" : "ok");

    document.getElementById("kpiHum").textContent = `${live.hum.toFixed(1)} %`;
    document.getElementById("kpiHumDelta").textContent = `Heat index ${Number(live.heat_index || live.temp).toFixed(1)} °C`;

    document.getElementById("kpiLight").textContent = `${live.light} %`;
    const lightEl = document.getElementById("kpiLightDelta");
    lightEl.textContent = live.light < room.light_threshold
      ? `Dưới ngưỡng ${room.light_threshold}%`
      : `Ổn định (>= ${room.light_threshold}%)`;
    lightEl.className = "stat-delta tabular " + (live.light < room.light_threshold ? "warn" : "");

    document.getElementById("kpiFan").textContent = live.fan_state ? "ON" : "OFF";
    document.getElementById("kpiMode").textContent = `Chế độ ${live.mode}`;

    const isAnom = live.ai_status === "Anomaly";
    document.getElementById("aiDot").className = "status-dot " + (isAnom ? "err" : "ok");
    document.getElementById("aiStatusText").textContent = isAnom ? "Anomaly" : "Normal";
    document.getElementById("aiScoreText").textContent = `score ${Number(live.ai_score || 0).toFixed(3)}`;
    document.getElementById("aiReasonText").textContent = live.ai_reason || "Normal baseline";

    document.getElementById("detSource").textContent = live.source || "--";
    const rssiTxt = live.rssi_dbm != null ? `${live.rssi_dbm} dBm` : "N/A";
    const lossTxt = `${Number(live.packet_loss_pct || 0).toFixed(1)}%`;
    document.getElementById("detBleMetrics").textContent = room.is_primary ? `${rssiTxt} · ${lossTxt}` : "Local loopback";
    document.getElementById("detIp").textContent = live.ip || "--";
    document.getElementById("detLatency").textContent = `${Number(live.gateway_latency_ms || 0).toFixed(2)} ms`;
  } else {
    document.getElementById("kpiTemp").textContent = "--.- °C";
    document.getElementById("kpiHum").textContent = "--.- %";
    document.getElementById("kpiLight").textContent = "-- %";
    document.getElementById("kpiFan").textContent = "--";
  }

  // Sync Threshold inputs only when switching rooms
  if (state.seededConfigRoom !== room.room_id) {
    document.getElementById("cfgTempHigh").value = room.temp_threshold.toFixed(1);
    document.getElementById("cfgTempHyst").value = room.temp_hysteresis.toFixed(1);
    document.getElementById("cfgLightLow").value = room.light_threshold;
    document.getElementById("cfgRoomTargetNote").textContent = `Đang áp dụng cho: ${room.display_name} (${room.room_id})`;
    state.seededConfigRoom = room.room_id;
  }

  renderChart(history, room);
}

function renderChart(history, room) {
  const svg = document.getElementById("telemetryChartSvg");
  const W = 760;
  const H = 300;
  const padL = 44;
  const padR = 44;
  const padT = 16;
  const padB = 28;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;

  if (!history || history.length < 2) {
    svg.innerHTML = `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="#85858b" font-size="13">Đang tích lũy tối thiểu 2 mẫu dữ liệu cho phòng ${esc(room.room_id)}...</text>`;
    return;
  }

  const temps = history.map((p) => Number(p.temp));
  const minT = Math.min(18, ...temps, room.temp_hysteresis) - 1;
  const maxT = Math.max(36, ...temps, room.temp_threshold) + 1;

  const xAt = (i) => padL + (i / (history.length - 1)) * innerW;
  const yTemp = (t) => padT + (1 - (t - minT) / (maxT - minT)) * innerH;
  const yHum = (h) => padT + (1 - Math.max(0, Math.min(100, h)) / 100) * innerH;

  let gridHtml = "";
  for (let i = 0; i <= 4; i++) {
    const y = padT + (i / 4) * innerH;
    const tLabel = (maxT - (i / 4) * (maxT - minT)).toFixed(0);
    const hLabel = (100 - i * 25).toFixed(0);
    gridHtml += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="rgba(237,237,237,0.06)" stroke-width="1"/>`;
    gridHtml += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#85858b" font-size="11" font-family="monospace">${tLabel}°</text>`;
    gridHtml += `<text x="${W - padR + 8}" y="${y + 4}" text-anchor="start" fill="#85858b" font-size="11" font-family="monospace">${hLabel}%</text>`;
  }

  // Threshold guidelines
  const yHigh = yTemp(room.temp_threshold);
  const yHyst = yTemp(room.temp_hysteresis);
  gridHtml += `<line x1="${padL}" y1="${yHigh}" x2="${W - padR}" y2="${yHigh}" stroke="rgba(229,72,77,0.45)" stroke-dasharray="4 4" stroke-width="1"/>`;
  gridHtml += `<line x1="${padL}" y1="${yHyst}" x2="${W - padR}" y2="${yHyst}" stroke="rgba(217,155,38,0.35)" stroke-dasharray="2 4" stroke-width="1"/>`;

  const humPath = history
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(idx).toFixed(1)},${yHum(Number(p.hum)).toFixed(1)}`)
    .join(" ");

  const tempPath = history
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(idx).toFixed(1)},${yTemp(Number(p.temp)).toFixed(1)}`)
    .join(" ");

  const anomalyDots = history
    .map((p, idx) => {
      if (p.ai_status !== "Anomaly") return "";
      return `<circle cx="${xAt(idx).toFixed(1)}" cy="${yTemp(Number(p.temp)).toFixed(1)}" r="4" fill="#e5484d" stroke="#141415" stroke-width="1.5"/>`;
    })
    .join("");

  const firstTs = fmtTime(history[0].ts_epoch);
  const lastTs = fmtTime(history[history.length - 1].ts_epoch);

  svg.innerHTML = `
    ${gridHtml}
    <path d="${humPath}" fill="none" stroke="#85858b" stroke-width="1.5" stroke-opacity="0.7" />
    <path d="${tempPath}" fill="none" stroke="#3b82f6" stroke-width="2" />
    ${anomalyDots}
    <text x="${padL}" y="${H - 6}" fill="#85858b" font-size="11" font-family="monospace">${firstTs}</text>
    <text x="${W - padR}" y="${H - 6}" text-anchor="end" fill="#85858b" font-size="11" font-family="monospace">${lastTs}</text>
  `;
}

function renderEvents(events, stats) {
  document.getElementById("navUnackedCount").textContent = String(stats.unacknowledged || 0);
  document.getElementById("eventStatsLine").textContent =
    `Tổng ${stats.total || 0} · Chưa xác nhận ${stats.unacknowledged || 0} · CRITICAL ${stats.by_severity?.CRITICAL || 0}`;

  const ovBody = document.getElementById("overviewEventsBody");
  const top5 = events.slice(0, 5);
  ovBody.innerHTML = top5.length
    ? top5
        .map(
          (ev) => `
      <tr>
        <td class="mono">${fmtTime(ev.ts_epoch)}</td>
        <td class="mono">${esc(ev.room_id)}</td>
        <td class="mono">${esc(ev.category)}</td>
        <td><span class="sev-tag"><span class="status-dot ${severityDotClass(ev.severity)}"></span>${esc(ev.severity)}</span></td>
        <td>${esc(ev.message)}</td>
        <td>${ev.acknowledged ? "Đã xác nhận" : "Chưa xử lý"}</td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="6" style="color: var(--text-muted);">Chưa ghi nhận sự kiện bất thường nào.</td></tr>`;

  const fullBody = document.getElementById("eventsTableBody");
  fullBody.innerHTML = events.length
    ? events
        .map(
          (ev) => `
      <tr>
        <td class="mono">${fmtTime(ev.ts_epoch)}</td>
        <td class="mono">${esc(ev.room_id)}</td>
        <td class="mono">${esc(ev.category)}</td>
        <td><span class="sev-tag"><span class="status-dot ${severityDotClass(ev.severity)}"></span>${esc(ev.severity)}</span></td>
        <td>${esc(ev.message)}</td>
        <td>${ev.acknowledged ? `Đã xác nhận (${fmtTime(ev.acknowledged_at)})` : "Chưa xác nhận"}</td>
        <td>
          ${
            ev.acknowledged
              ? `<span class="meta-count">Hoàn tất</span>`
              : `<button class="btn btn-compact btn-ack-ev" data-ev-id="${ev.id}" type="button">Xác nhận</button>`
          }
        </td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="7" style="color: var(--text-muted);">Không có sự kiện khớp bộ lọc.</td></tr>`;

  fullBody.querySelectorAll(".btn-ack-ev").forEach((btn) => {
    btn.addEventListener("click", () => ackEvent(Number(btn.dataset.evId)));
  });
}

function renderCommands(commands) {
  const tbody = document.getElementById("commandsTableBody");
  tbody.innerHTML = commands.length
    ? commands
        .map(
          (c) => `
      <tr>
        <td class="mono">${esc(c.cmd_id)}</td>
        <td class="mono">${esc(c.room_id)}</td>
        <td class="mono">${esc(c.origin)}</td>
        <td class="mono">${esc(c.method)}</td>
        <td class="mono">${esc(JSON.stringify(c.params))}</td>
        <td class="mono">${esc(c.status)}</td>
        <td class="mono">${c.latency_ms != null ? Number(c.latency_ms).toFixed(2) + " ms" : "--"}</td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="7" style="color: var(--text-muted);">Chưa có lệnh điều khiển nào được thực thi.</td></tr>`;
}

async function refreshState() {
  const params = new URLSearchParams();
  if (state.selectedRoomId) params.set("room_id", state.selectedRoomId);
  const fRoom = document.getElementById("filterEventRoom").value;
  const fSev = document.getElementById("filterEventSeverity").value;
  const fAck = document.getElementById("filterEventAck").value;
  if (fRoom) params.set("event_room", fRoom);
  if (fSev) params.set("event_severity", fSev);
  if (fAck !== "") params.set("event_ack", fAck);

  try {
    const res = await fetch(`/api/state?${params.toString()}`);
    if (!res.ok) return;
    const data = await res.json();
    state.lastPayload = data;

    if (!state.selectedRoomId || !data.rooms.some((r) => r.room_id === state.selectedRoomId)) {
      state.selectedRoomId = data.rooms[0]?.room_id || null;
    }

    document.getElementById("cloudStatusText").textContent = data.gateway.cloud_connected ? "Online" : "Offline";
    document.getElementById("outboxCountText").textContent = `${data.gateway.outbox_count} queued`;
    document.getElementById("gwModeText").textContent = `Runner: ${data.gateway.runner_mode}`;

    renderSidebarRooms(data.rooms);
    const active = data.rooms.find((r) => r.room_id === state.selectedRoomId) || data.rooms[0];
    renderActiveRoom(active, data.active_room_history || []);
    renderEvents(data.events || [], data.event_stats || {});
    renderCommands(data.commands || []);
  } catch (err) {
    console.error("Failed polling state", err);
  }
}

async function sendCommand(method, params) {
  if (!state.selectedRoomId) return;
  await fetch(`/api/rooms/${encodeURIComponent(state.selectedRoomId)}/command`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ method, params }),
  });
  setTimeout(refreshState, 250);
}

async function deleteSimulatedRoom(roomId) {
  const res = await fetch(`/api/rooms/${encodeURIComponent(roomId)}`, { method: "DELETE" });
  if (res.ok && state.selectedRoomId === roomId) {
    state.selectedRoomId = null;
  }
  refreshState();
}

async function ackEvent(eventId) {
  await fetch(`/api/events/${eventId}/ack`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note: "Acknowledged from Local Web UI" }),
  });
  refreshState();
}

function bindListeners() {
  document.querySelectorAll(".nav-btn[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.getElementById("btnJumpEvents").addEventListener("click", () => switchView("events"));

  document.getElementById("btnFanOn").addEventListener("click", () => sendCommand("setFan", true));
  document.getElementById("btnFanOff").addEventListener("click", () => sendCommand("setFan", false));
  document.getElementById("btnModeAuto").addEventListener("click", () => sendCommand("setMode", "AUTO"));
  document.getElementById("btnModeManual").addEventListener("click", () => sendCommand("setMode", "MANUAL"));

  document.getElementById("btnInjectScenario").addEventListener("click", () => {
    const sc = document.getElementById("simScenarioSelect").value;
    sendCommand("simInject", { scenario: sc, ticks: 8 });
  });
  document.getElementById("btnResetScenario").addEventListener("click", () => sendCommand("simReset", {}));

  ["filterEventRoom", "filterEventSeverity", "filterEventAck"].forEach((id) => {
    document.getElementById(id).addEventListener("change", refreshState);
  });

  document.getElementById("btnAckAllEvents").addEventListener("click", async () => {
    await fetch("/api/events/ack-all", { method: "POST" });
    refreshState();
  });

  document.getElementById("thresholdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const params = {
      temp_high: parseFloat(document.getElementById("cfgTempHigh").value),
      temp_hyst: parseFloat(document.getElementById("cfgTempHyst").value),
      light_low: parseInt(document.getElementById("cfgLightLow").value, 10),
    };
    const fb = document.getElementById("cfgSaveFeedback");
    if (params.temp_hyst > params.temp_high) {
      fb.textContent = "Ngưỡng tắt quạt không được lớn hơn ngưỡng bật quạt";
      return;
    }
    await sendCommand("setThreshold", params);
    fb.textContent = "Đã gửi cấu hình ngưỡng xuống thiết bị";
  });

  const modal = document.getElementById("addRoomModal");
  const openModal = () => {
    document.getElementById("addRoomError").classList.add("hidden");
    modal.classList.add("open");
  };
  const closeModal = () => modal.classList.remove("open");

  document.getElementById("btnOpenAddRoom").addEventListener("click", openModal);
  document.getElementById("btnTopAddRoom").addEventListener("click", openModal);
  document.getElementById("btnCancelAddRoom").addEventListener("click", closeModal);
  modal.addEventListener("click", (e) => {
    if (e.target === modal) closeModal();
  });

  document.getElementById("addRoomForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("addRoomError");
    errEl.classList.add("hidden");

    const payload = {
      room_id: document.getElementById("newRoomId").value.trim(),
      display_name: document.getElementById("newRoomName").value.trim(),
      profile: document.getElementById("newRoomProfile").value,
      temp_threshold: parseFloat(document.getElementById("newRoomHigh").value),
      temp_hysteresis: parseFloat(document.getElementById("newRoomHyst").value),
      light_threshold: parseInt(document.getElementById("newRoomLight").value, 10),
    };

    const res = await fetch("/api/rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const out = await res.json();
    if (!res.ok) {
      errEl.textContent = out.error || "Không thể thêm phòng mới";
      errEl.classList.remove("hidden");
      return;
    }
    state.selectedRoomId = out.room.room_id;
    state.seededConfigRoom = null;
    closeModal();
    document.getElementById("addRoomForm").reset();
    refreshState();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindListeners();
  refreshState();
  setInterval(refreshState, 2000);
});
