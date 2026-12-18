#include "LocalWebServer.h"
#include "config.h"
#include <WiFi.h>
#include <ArduinoJson.h>

static const char EDGE_HTML_PAGE[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>YoloUNO Edge Node</title>
  <style>
    :root {
      --bg: #141415;
      --surface: #19191b;
      --raised: #232325;
      --line: rgba(237, 237, 237, 0.08);
      --text: #ededed;
      --text-2: #a1a1a6;
      --muted: #85858b;
      --accent: #3b82f6;
      --ok: #4cc38a;
      --err: #e5484d;
      --warn: #d99b26;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
      font-size: 14px;
      line-height: 1.5;
      padding: 24px;
    }
    .wrap { max-width: 960px; margin: 0 auto; display: flex; flex-direction: column; gap: 20px; }
    .hdr {
      display: flex; justify-content: space-between; align-items: center;
      padding-bottom: 16px; border-bottom: 1px solid var(--line);
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); }
    .dot.fault { background: var(--err); }
    .title { font-size: 20px; font-weight: 500; letter-spacing: -0.01em; }
    .meta { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--muted); }
    .grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; }
    @media (max-width: 720px) { .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    .card {
      background: var(--surface); border: 1px solid var(--line);
      border-radius: 12px; padding: 20px;
    }
    .lbl { font-size: 12px; color: var(--muted); margin-bottom: 8px; }
    .val { font-size: 28px; font-weight: 500; line-height: 1.1; font-variant-numeric: tabular-nums; }
    .sub { font-size: 12px; color: var(--text-2); margin-top: 8px; font-variant-numeric: tabular-nums; }
    .split { display: grid; grid-template-columns: 1.2fr 1fr; gap: 16px; }
    @media (max-width: 720px) { .split { grid-template-columns: 1fr; } }
    .row { display: flex; justify-content: space-between; align-items: center; padding: 10px 0; border-bottom: 1px solid var(--line); }
    .row:last-child { border-bottom: none; }
    .btn-row { display: flex; gap: 12px; margin-top: 12px; flex-wrap: wrap; }
    button {
      height: 36px; padding: 0 16px; border-radius: 8px; border: 1px solid var(--line);
      background: var(--raised); color: var(--text); font-size: 13px; font-weight: 500;
      cursor: pointer; transition: background-color 140ms cubic-bezier(0.22,1,0.36,1), transform 140ms cubic-bezier(0.22,1,0.36,1);
    }
    button:hover { background: #2c2c30; }
    button:active { transform: scale(0.98); }
    button.primary { background: var(--accent); border-color: var(--accent); color: #ffffff; }
    button.primary:hover { background: #2563eb; }
    .form-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 12px; }
    label { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--text-2); }
    input[type="number"] {
      height: 36px; padding: 0 10px; border-radius: 8px; border: 1px solid var(--line);
      background: var(--bg); color: var(--text); font-variant-numeric: tabular-nums;
    }
    .sec-title { font-size: 15px; font-weight: 500; margin-bottom: 8px; }
    .foot { font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hdr">
      <div class="brand">
        <span id="healthDot" class="dot"></span>
        <div>
          <div class="title">YoloUNO Edge Node</div>
          <div id="subMeta" class="meta">YoloUNO_Room1 · ESP32-S3 Direct LAN</div>
        </div>
      </div>
      <div id="seqMeta" class="meta">Seq -- · --</div>
    </div>

    <div class="grid">
      <div class="card">
        <div class="lbl">Temperature</div>
        <div id="valTemp" class="val">--.- °C</div>
        <div id="subHi" class="sub">Heat index --.- °C</div>
      </div>
      <div class="card">
        <div class="lbl">Humidity</div>
        <div id="valHum" class="val">--.- %</div>
        <div id="subSensor" class="sub">DHT20 ok</div>
      </div>
      <div class="card">
        <div class="lbl">Ambient light</div>
        <div id="valLight" class="val">-- %</div>
        <div id="subLight" class="sub">ADC 12-bit</div>
      </div>
      <div class="card">
        <div class="lbl">Actuator</div>
        <div id="valFan" class="val">OFF</div>
        <div id="subMode" class="sub">Mode AUTO</div>
      </div>
    </div>

    <div class="split">
      <div class="card">
        <div class="sec-title">Local control</div>
        <div class="sub">Direct GPIO control independent of Wi-Fi Gateway or Cloud.</div>
        <div class="btn-row">
          <button class="primary" onclick="sendFan(true)">Turn fan on</button>
          <button onclick="sendFan(false)">Turn fan off</button>
          <button id="btnMode" onclick="toggleMode()">Switch to MANUAL</button>
        </div>
        <form onsubmit="saveThresholds(event)">
          <div class="form-grid">
            <label>Fan on (°C)
              <input id="inHigh" type="number" step="0.5" min="15" max="60" value="30.0" />
            </label>
            <label>Fan off (°C)
              <input id="inHyst" type="number" step="0.5" min="10" max="55" value="29.0" />
            </label>
            <label>Low light (%)
              <input id="inLight" type="number" step="1" min="0" max="100" value="30" />
            </label>
          </div>
          <div class="btn-row">
            <button type="submit">Save NVS thresholds</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="sec-title">Hardware telemetry</div>
        <div class="row"><span class="sub">IP address</span><span id="detIp" class="meta">0.0.0.0</span></div>
        <div class="row"><span class="sub">BLE advertising</span><span id="detBle" class="meta">Active</span></div>
        <div class="row"><span class="sub">Sensor status</span><span id="detOk" class="meta">Healthy</span></div>
        <div class="row"><span class="sub">Firmware</span><span id="detFw" class="meta">2.0.0</span></div>
        <div class="row"><span class="sub">Uptime</span><span id="detUp" class="meta">0 s</span></div>
      </div>
    </div>

    <div class="foot">
      <span>T07 Embedded HTTP Server · Port 80</span>
      <span id="msgStatus">Polling every 2 s</span>
    </div>
  </div>

  <script>
    let currentMode = 'AUTO';
    let inputsSeeded = false;
    function applyStatus(d) {
      document.getElementById('valTemp').textContent = d.temp.toFixed(1) + ' °C';
      document.getElementById('subHi').textContent = 'Heat index ' + d.heat_index.toFixed(1) + ' °C';
      document.getElementById('valHum').textContent = d.hum.toFixed(1) + ' %';
      document.getElementById('subSensor').textContent = d.sensor_ok ? 'DHT20 healthy' : 'DHT20 fault';
      document.getElementById('valLight').textContent = d.light + ' %';
      document.getElementById('subLight').textContent = d.light < d.light_threshold ? 'Below threshold' : 'Nominal light';
      document.getElementById('valFan').textContent = d.fan_state ? 'ON' : 'OFF';
      currentMode = d.mode;
      document.getElementById('subMode').textContent = 'Mode ' + d.mode;
      document.getElementById('btnMode').textContent = d.mode === 'AUTO' ? 'Switch to MANUAL' : 'Switch to AUTO';
      document.getElementById('seqMeta').textContent = 'Seq ' + d.seq_id + ' · ' + d.ip;
      document.getElementById('detIp').textContent = d.ip;
      document.getElementById('detBle').textContent = d.ble_active ? 'Active' : 'Standby';
      document.getElementById('detOk').textContent = d.sensor_ok ? 'Healthy' : 'Sensor error';
      document.getElementById('detFw').textContent = d.firmware_version;
      document.getElementById('detUp').textContent = Math.floor(d.uptime_ms / 1000) + ' s';
      document.getElementById('healthDot').className = d.sensor_ok ? 'dot' : 'dot fault';
      if (!inputsSeeded) {
        document.getElementById('inHigh').value = d.temp_threshold.toFixed(1);
        document.getElementById('inHyst').value = d.temp_hysteresis.toFixed(1);
        document.getElementById('inLight').value = d.light_threshold;
        inputsSeeded = true;
      }
    }
    async function refresh() {
      try {
        const res = await fetch('/api/status');
        if (res.ok) applyStatus(await res.json());
      } catch (e) {
        document.getElementById('msgStatus').textContent = 'LAN link interrupted';
      }
    }
    async function sendFan(on) {
      const res = await fetch('/api/fan?state=' + (on ? '1' : '0'), { method: 'POST' });
      if (res.ok) applyStatus(await res.json());
    }
    async function toggleMode() {
      const next = currentMode === 'AUTO' ? 'MANUAL' : 'AUTO';
      const res = await fetch('/api/mode?mode=' + next, { method: 'POST' });
      if (res.ok) applyStatus(await res.json());
    }
    async function saveThresholds(ev) {
      ev.preventDefault();
      const th = document.getElementById('inHigh').value;
      const hy = document.getElementById('inHyst').value;
      const li = document.getElementById('inLight').value;
      const res = await fetch('/api/threshold?temp_high=' + th + '&temp_hyst=' + hy + '&light_low=' + li, { method: 'POST' });
      if (res.ok) {
        applyStatus(await res.json());
        document.getElementById('msgStatus').textContent = 'Saved thresholds to NVS';
      }
    }
    refresh();
    setInterval(refresh, 2000);
  </script>
</body>
</html>
)rawliteral";

LocalWebServer::LocalWebServer(
    SensorManager* sensors,
    ActuatorDisplay* actuators,
    uint32_t* seqCounter,
    bool* bleActiveFlag,
    bool* dirtyStateFlag
)
    : _server(80),
      _sensors(sensors),
      _actuators(actuators),
      _seqCounter(seqCounter),
      _bleActiveFlag(bleActiveFlag),
      _dirtyStateFlag(dirtyStateFlag) {}

void LocalWebServer::begin() {
    _server.on("/", HTTP_GET, [this]() { handleRoot(); });
    _server.on("/api/status", HTTP_GET, [this]() { handleApiStatus(); });
    _server.on("/api/fan", HTTP_ANY, [this]() { handleApiFan(); });
    _server.on("/api/mode", HTTP_ANY, [this]() { handleApiMode(); });
    _server.on("/api/threshold", HTTP_ANY, [this]() { handleApiThreshold(); });
    _server.onNotFound([this]() { handleNotFound(); });
    _server.begin();
}

void LocalWebServer::handleClient() {
    _server.handleClient();
}

bool LocalWebServer::parseBoolArg(const String& val, bool& out) {
    String lower = val;
    lower.trim();
    lower.toLowerCase();
    if (lower == "1" || lower == "true" || lower == "on") {
        out = true;
        return true;
    }
    if (lower == "0" || lower == "false" || lower == "off") {
        out = false;
        return true;
    }
    return false;
}

String LocalWebServer::buildStatusJson() {
    const SensorReading& r = _sensors->lastReading();
    JsonDocument doc;
    doc["device"] = DEVICE_ID;
    doc["firmware_version"] = FIRMWARE_VERSION;
    doc["seq_id"] = static_cast<uint32_t>(*_seqCounter);
    doc["uptime_ms"] = millis();
    doc["temp"] = r.tempC;
    doc["hum"] = r.humPct;
    doc["heat_index"] = r.heatIndexC;
    doc["light"] = r.lightPct;
    doc["sensor_ok"] = r.sensorOk;
    doc["fan_state"] = _actuators->fanState();
    doc["mode"] = _actuators->mode();
    doc["ip"] = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "0.0.0.0";
    doc["ble_active"] = static_cast<bool>(*_bleActiveFlag);
    doc["temp_threshold"] = _actuators->tempHighThreshold();
    doc["temp_hysteresis"] = _actuators->tempHysteresis();
    doc["light_threshold"] = _actuators->lightLowThreshold();

    String out;
    serializeJson(doc, out);
    return out;
}

void LocalWebServer::handleRoot() {
    _server.send_P(200, "text/html", EDGE_HTML_PAGE);
}

void LocalWebServer::handleApiStatus() {
    _server.send(200, "application/json", buildStatusJson());
}

void LocalWebServer::handleApiFan() {
    bool target = false;
    bool ok = false;
    if (_server.hasArg("state")) {
        ok = parseBoolArg(_server.arg("state"), target);
    } else if (_server.hasArg("plain")) {
        JsonDocument body;
        if (deserializeJson(body, _server.arg("plain")) == DeserializationError::Ok &&
            !body["state"].isNull()) {
            target = body["state"].as<bool>();
            ok = true;
        }
    }
    if (!ok) {
        _server.send(400, "application/json", "{\"error\":\"missing or invalid state\"}");
        return;
    }
    _actuators->setFan(target, true);
    if (_dirtyStateFlag) {
        *_dirtyStateFlag = true;
    }
    _server.send(200, "application/json", buildStatusJson());
}

void LocalWebServer::handleApiMode() {
    String mode = "";
    if (_server.hasArg("mode")) {
        mode = _server.arg("mode");
    } else if (_server.hasArg("plain")) {
        JsonDocument body;
        if (deserializeJson(body, _server.arg("plain")) == DeserializationError::Ok &&
            !body["mode"].isNull()) {
            mode = body["mode"].as<String>();
        }
    }
    mode.trim();
    mode.toUpperCase();
    if (mode != "AUTO" && mode != "MANUAL") {
        _server.send(400, "application/json", "{\"error\":\"mode must be AUTO or MANUAL\"}");
        return;
    }
    _actuators->setMode(mode);
    if (_dirtyStateFlag) {
        *_dirtyStateFlag = true;
    }
    _server.send(200, "application/json", buildStatusJson());
}

void LocalWebServer::handleApiThreshold() {
    float tempHigh = _actuators->tempHighThreshold();
    float tempHyst = _actuators->tempHysteresis();
    int lightLow = _actuators->lightLowThreshold();

    if (_server.hasArg("temp_high")) tempHigh = _server.arg("temp_high").toFloat();
    if (_server.hasArg("temp_hyst")) tempHyst = _server.arg("temp_hyst").toFloat();
    if (_server.hasArg("light_low")) lightLow = _server.arg("light_low").toInt();

    if (_server.hasArg("plain") && _server.arg("plain").length() > 0) {
        JsonDocument body;
        if (deserializeJson(body, _server.arg("plain")) == DeserializationError::Ok) {
            if (!body["temp_high"].isNull()) tempHigh = body["temp_high"].as<float>();
            if (!body["temp_hyst"].isNull()) tempHyst = body["temp_hyst"].as<float>();
            if (!body["light_low"].isNull()) lightLow = body["light_low"].as<int>();
        }
    }

    if (!_actuators->setThresholds(tempHigh, tempHyst, lightLow)) {
        _server.send(400, "application/json", "{\"error\":\"invalid threshold bounds\"}");
        return;
    }
    if (_dirtyStateFlag) {
        *_dirtyStateFlag = true;
    }
    _server.send(200, "application/json", buildStatusJson());
}

void LocalWebServer::handleNotFound() {
    _server.send(404, "application/json", "{\"error\":\"not_found\"}");
}
