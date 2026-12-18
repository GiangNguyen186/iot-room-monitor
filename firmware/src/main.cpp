#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <ArduinoJson.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#if defined(CONFIG_NIMBLE_ENABLED)
#include <host/ble_gap.h>
#endif
#if !defined(ESP_ARDUINO_VERSION_MAJOR) || ESP_ARDUINO_VERSION_MAJOR < 3
#include <BLE2902.h>
#endif

#include "config.h"
#include "SensorManager.h"
#include "ActuatorDisplay.h"
#include "LocalWebServer.h"

namespace {

SensorManager gSensors(&Wire);
ActuatorDisplay gActuators;

uint32_t gSeqId = 0;
bool gBleActive = false;
volatile bool gBleClientConnected = false;
volatile uint16_t gBleConnHandle = 0xFFFF;
bool gDirtyStatePush = false;

LocalWebServer gWebServer(&gSensors, &gActuators, &gSeqId, &gBleActive, &gDirtyStatePush);

BLEServer* gBleServer = nullptr;
BLECharacteristic* gBleCharacteristic = nullptr;
BLEAdvertising* gBleAdvertising = nullptr;

unsigned long gLastSensorTickMs = 0;
unsigned long gLastWifiCheckMs = 0;
bool gWifiStarted = false;
String gSerialLineBuf;

class EdgeBleServerCallbacks : public BLEServerCallbacks {
    void onConnect(BLEServer* pServer) override {
        gBleClientConnected = true;
        gBleConnHandle = pServer ? pServer->getConnId() : 0xFFFF;
    }
    void onDisconnect(BLEServer* /*pServer*/) override {
        gBleClientConnected = false;
        gBleConnHandle = 0xFFFF;
        if (gBleAdvertising) {
            BLEDevice::startAdvertising();
        }
    }
};

bool isConfiguredWifi() {
    String ssid = WIFI_SSID;
    return ssid.length() > 0 && ssid != "YOUR_WIFI_2G_SSID";
}

void setupWifiNonBlocking() {
    if (!isConfiguredWifi()) {
        return;
    }
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    gWifiStarted = true;
    gLastWifiCheckMs = millis();
}

void pollWifiMaintenance() {
    if (!gWifiStarted) {
        return;
    }
    unsigned long now = millis();
    if (WiFi.status() != WL_CONNECTED && (now - gLastWifiCheckMs >= WIFI_RETRY_INTERVAL_MS)) {
        gLastWifiCheckMs = now;
        WiFi.reconnect();
    }
}

void setupBle() {
    BLEDevice::init(BLE_DEVICE_NAME);
    gBleServer = BLEDevice::createServer();
    gBleServer->setCallbacks(new EdgeBleServerCallbacks());

    BLEService* service = gBleServer->createService(BLE_SERVICE_UUID);
    gBleCharacteristic = service->createCharacteristic(
        BLE_CHARACTERISTIC_UUID,
        BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY
    );
#if !defined(ESP_ARDUINO_VERSION_MAJOR) || ESP_ARDUINO_VERSION_MAJOR < 3
    gBleCharacteristic->addDescriptor(new BLE2902());
#endif
    service->start();

    gBleAdvertising = BLEDevice::getAdvertising();
    gBleAdvertising->addServiceUUID(BLE_SERVICE_UUID);
    gBleAdvertising->setScanResponse(true);
    gBleAdvertising->setMinPreferred(0x06);
    gBleAdvertising->setMaxPreferred(0x12);
    BLEDevice::startAdvertising();
    gBleActive = true;
}

void updateBlePayloads(const SensorReading& r) {
    if (!gBleActive || !gBleCharacteristic || !gBleAdvertising) {
        return;
    }

    // 1. Compact GATT JSON for connected BLE clients (Notify + Read)
    JsonDocument gattDoc;
    gattDoc["d"] = DEVICE_ID;
    gattDoc["s"] = static_cast<uint32_t>(gSeqId);
    gattDoc["t"] = r.tempC;
    gattDoc["h"] = r.humPct;
    gattDoc["l"] = r.lightPct;
    gattDoc["f"] = gActuators.fanState() ? 1 : 0;
    gattDoc["m"] = (gActuators.mode() == "AUTO") ? "A" : "M";
    gattDoc["ok"] = r.sensorOk ? 1 : 0;
#if defined(CONFIG_NIMBLE_ENABLED)
    if (gBleClientConnected && gBleConnHandle != BLE_HS_CONN_HANDLE_NONE) {
        int8_t linkRssi = 0;
        if (ble_gap_conn_rssi(gBleConnHandle, &linkRssi) == 0 && linkRssi < 20 && linkRssi > -128) {
            gattDoc["r"] = static_cast<int>(linkRssi);
        }
    }
#endif

    String gattStr;
    serializeJson(gattDoc, gattStr);

    // 2. Compact 16-bit Service Data in Scan Response (fits cleanly <= 31 BLE adv bytes)
    char scanBuf[32];
    snprintf(
        scanBuf,
        sizeof(scanBuf),
        "%.1f,%.1f,%d,%d,%c,%lu",
        r.tempC,
        r.humPct,
        r.lightPct,
        gActuators.fanState() ? 1 : 0,
        (gActuators.mode() == "AUTO") ? 'A' : 'M',
        static_cast<unsigned long>(gSeqId)
    );
    String scanStr(scanBuf);

    BLEAdvertisementData primaryAdv;
    primaryAdv.setFlags(ESP_BLE_ADV_FLAG_GEN_DISC | ESP_BLE_ADV_FLAG_BREDR_NOT_SPT);
    primaryAdv.setName(BLE_DEVICE_NAME);

    BLEAdvertisementData scanResp;
    BLEUUID compactUuid(static_cast<uint16_t>(0xFFE0));

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    gBleCharacteristic->setValue(gattStr);
    scanResp.setServiceData(compactUuid, scanStr);
#else
    gBleCharacteristic->setValue(std::string(gattStr.c_str()));
    scanResp.setServiceData(compactUuid, std::string(scanStr.c_str()));
#endif

    if (gBleClientConnected) {
        gBleCharacteristic->notify();
    } else {
        gBleAdvertising->stop();
        gBleAdvertising->setAdvertisementData(primaryAdv);
        gBleAdvertising->setScanResponseData(scanResp);
        gBleAdvertising->start();
    }
}

void emitSerialTelemetry(const SensorReading& r) {
    JsonDocument doc;
    doc["device"] = DEVICE_ID;
    doc["seq_id"] = static_cast<uint32_t>(gSeqId);
    doc["edge_ts_ms"] = millis();
    doc["temp"] = r.tempC;
    doc["hum"] = r.humPct;
    doc["light"] = r.lightPct;
    doc["heat_index"] = r.heatIndexC;
    doc["fan_state"] = gActuators.fanState();
    doc["mode"] = gActuators.mode();
    doc["sensor_ok"] = r.sensorOk;
    doc["ip"] = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "0.0.0.0";
    doc["ble_active"] = static_cast<bool>(gBleActive);
    doc["temp_threshold"] = gActuators.tempHighThreshold();
    doc["temp_hysteresis"] = gActuators.tempHysteresis();
    doc["light_threshold"] = gActuators.lightLowThreshold();

    String jsonOut;
    serializeJson(doc, jsonOut);
    Serial.println(jsonOut);
}

void sendCommandAck(const String& cmdId, const String& method, bool ok, const String& errMsg = "") {
    JsonDocument ack;
    ack["type"] = "ack";
    ack["device"] = DEVICE_ID;
    if (cmdId.length() > 0) {
        ack["cmd_id"] = cmdId;
    }
    ack["method"] = method;
    ack["status"] = ok ? "ok" : "error";
    ack["fan_state"] = gActuators.fanState();
    ack["mode"] = gActuators.mode();
    ack["temp_threshold"] = gActuators.tempHighThreshold();
    ack["temp_hysteresis"] = gActuators.tempHysteresis();
    ack["light_threshold"] = gActuators.lightLowThreshold();
    if (!ok && errMsg.length() > 0) {
        ack["error"] = errMsg;
    }
    String ackOut;
    serializeJson(ack, ackOut);
    Serial.println(ackOut);
}

void handleSerialCommandLine(const String& line) {
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, line);
    if (err != DeserializationError::Ok) {
        return;
    }
    String method = doc["method"].as<String>();
    String cmdId = doc["cmd_id"].isNull() ? "" : doc["cmd_id"].as<String>();
    if (method.length() == 0) {
        return;
    }

    bool ok = true;
    String errMsg = "";
    if (method == "setFan") {
        bool target = doc["params"].as<bool>();
        bool forceManual = !(doc["keep_mode"] | false);
        gActuators.setFan(target, forceManual);
    } else if (method == "setMode") {
        String newMode = doc["params"].as<String>();
        newMode.toUpperCase();
        if (newMode == "AUTO" || newMode == "MANUAL") {
            gActuators.setMode(newMode);
        } else {
            ok = false;
            errMsg = "invalid mode";
        }
    } else if (method == "setThreshold") {
        JsonObject params = doc["params"].as<JsonObject>();
        float tHigh = params["temp_high"] | gActuators.tempHighThreshold();
        float tHyst = params["temp_hyst"] | gActuators.tempHysteresis();
        int lLow = params["light_low"] | gActuators.lightLowThreshold();
        if (!gActuators.setThresholds(tHigh, tHyst, lLow)) {
            ok = false;
            errMsg = "invalid threshold bounds";
        }
    } else if (method == "ping") {
        ok = true;
    } else {
        ok = false;
        errMsg = "unknown method";
    }

    sendCommandAck(cmdId, method, ok, errMsg);
    if (ok) {
        gDirtyStatePush = true;
    }
}

void pollSerialCommands() {
    while (Serial.available() > 0) {
        char c = static_cast<char>(Serial.read());
        if (c == '\r') {
            continue;
        }
        if (c == '\n') {
            String cmd = gSerialLineBuf;
            gSerialLineBuf = "";
            cmd.trim();
            if (cmd.length() > 0) {
                handleSerialCommandLine(cmd);
            }
        } else if (gSerialLineBuf.length() < 512) {
            gSerialLineBuf += c;
        }
    }
}

} // namespace

void setup() {
    Serial.setTxBufferSize(1024);
    Serial.setTxTimeoutMs(20);
    Serial.begin(SERIAL_BAUD_RATE);
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
    Wire.setTimeOut(50);

    gSensors.begin();
    gActuators.begin();
    setupWifiNonBlocking();
    setupBle();
    gWebServer.begin();

    SensorReading initial{};
    gSensors.readSensors(initial);
    gSeqId = 1;
    emitSerialTelemetry(initial);
    updateBlePayloads(initial);
    gLastSensorTickMs = millis();
}

void loop() {
    pollSerialCommands();
    gWebServer.handleClient();
    pollWifiMaintenance();

    bool btnChanged = false;
    if (gActuators.pollButtons(btnChanged) && btnChanged) {
        gDirtyStatePush = true;
    }

    unsigned long now = millis();
    String currentIp = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "0.0.0.0";

    if (now - gLastSensorTickMs >= SENSOR_READ_INTERVAL_MS) {
        gLastSensorTickMs = now;
        SensorReading reading{};
        gSensors.readSensors(reading);
        gActuators.applyAutoControl(reading);

        gSeqId++;
        updateBlePayloads(reading);
        emitSerialTelemetry(reading);
        gActuators.updateOutputs(reading, currentIp, gBleActive, true);
        gDirtyStatePush = false;
    } else if (gDirtyStatePush) {
        gDirtyStatePush = false;
        const SensorReading& lastR = gSensors.lastReading();
        gActuators.applyAutoControl(lastR);
        updateBlePayloads(lastR);
        emitSerialTelemetry(lastR);
        gActuators.updateOutputs(lastR, currentIp, gBleActive, true);
    } else {
        gActuators.updateOutputs(gSensors.lastReading(), currentIp, gBleActive, false);
    }
}
