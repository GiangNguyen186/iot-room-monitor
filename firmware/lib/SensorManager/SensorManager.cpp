#include "SensorManager.h"
#include "config.h"
#include <math.h>

SensorManager::SensorManager(TwoWire* wire)
    : _wire(wire),
      _dht(wire),
      _lastReading{26.0f, 60.0f, 26.5f, 50, false, 0},
      _tempHistory{26.0f, 26.0f, 26.0f},
      _humHistory{60.0f, 60.0f, 60.0f},
      _historyCount(0),
      _historyIdx(0) {}

bool SensorManager::begin() {
    pinMode(LIGHT_SENSOR_PIN, INPUT);
    analogReadResolution(12);
    bool ok = _dht.begin();
    _lastReading.sensorOk = ok;
    return ok;
}

float SensorManager::median3(float a, float b, float c) {
    if ((a <= b && b <= c) || (c <= b && b <= a)) return b;
    if ((b <= a && a <= c) || (c <= a && a <= b)) return a;
    return c;
}

float SensorManager::computeHeatIndexC(float tempC, float humPct) {
    // Rothfusz regression valid above 26.7 C (80 F); Steadman simple below that.
    float tempF = tempC * 1.8f + 32.0f;
    if (tempF < 80.0f) {
        float hiF = 0.5f * (tempF + 61.0f + ((tempF - 68.0f) * 1.2f) + (humPct * 0.094f));
        return roundf(((hiF - 32.0f) / 1.8f) * 10.0f) / 10.0f;
    }
    float hiF = -42.379f + 2.04901523f * tempF + 10.14333127f * humPct
                - 0.22475541f * tempF * humPct - 0.00683783f * tempF * tempF
                - 0.05481717f * humPct * humPct + 0.00122874f * tempF * tempF * humPct
                + 0.00085282f * tempF * humPct * humPct - 0.00000199f * tempF * tempF * humPct * humPct;
    return roundf(((hiF - 32.0f) / 1.8f) * 10.0f) / 10.0f;
}

int SensorManager::readLightPercent() {
    long acc = 0;
    for (int i = 0; i < LIGHT_SAMPLE_COUNT; ++i) {
        acc += analogRead(LIGHT_SENSOR_PIN);
    }
    int avgRaw = static_cast<int>(acc / LIGHT_SAMPLE_COUNT);
    int pct = map(avgRaw, 0, 4095, 0, 100);
    return constrain(pct, 0, 100);
}

bool SensorManager::readSensors(SensorReading& out) {
    _lastReading.lightPct = readLightPercent();

    bool dhtOk = false;
    if (_dht.isConnected()) {
        int status = _dht.read();
        if (status == DHT20_OK) {
            float rawT = _dht.getTemperature();
            float rawH = _dht.getHumidity();
            bool plausible = !isnan(rawT) && !isnan(rawH) &&
                             rawT >= -20.0f && rawT <= 85.0f &&
                             rawH >= 0.0f && rawH <= 100.0f;
            if (plausible) {
                _tempHistory[_historyIdx] = rawT;
                _humHistory[_historyIdx] = rawH;
                _historyIdx = (_historyIdx + 1) % 3;
                if (_historyCount < 3) {
                    _historyCount++;
                }

                float filteredT = (_historyCount == 3)
                    ? median3(_tempHistory[0], _tempHistory[1], _tempHistory[2])
                    : rawT;
                float filteredH = (_historyCount == 3)
                    ? median3(_humHistory[0], _humHistory[1], _humHistory[2])
                    : rawH;

                _lastReading.tempC = roundf(filteredT * 10.0f) / 10.0f;
                _lastReading.humPct = roundf(filteredH * 10.0f) / 10.0f;
                _lastReading.heatIndexC = computeHeatIndexC(_lastReading.tempC, _lastReading.humPct);
                _lastReading.sensorOk = true;
                _lastReading.consecutiveErrors = 0;
                dhtOk = true;
            }
        }
    }

    if (!dhtOk) {
        if (_lastReading.consecutiveErrors < 255) {
            _lastReading.consecutiveErrors++;
        }
        if (_lastReading.consecutiveErrors >= 2) {
            _lastReading.sensorOk = false;
            _dht.begin(); // Attempt non-blocking bus recovery
        }
    }

    out = _lastReading;
    return dhtOk;
}
