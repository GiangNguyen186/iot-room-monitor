#ifndef SENSOR_MANAGER_H
#define SENSOR_MANAGER_H

#include <Arduino.h>
#include <Wire.h>
#include <DHT20.h>

struct SensorReading {
    float tempC;
    float humPct;
    float heatIndexC;
    int lightPct;
    bool sensorOk;
    uint8_t consecutiveErrors;
};

class SensorManager {
public:
    explicit SensorManager(TwoWire* wire = &Wire);

    bool begin();
    bool readSensors(SensorReading& out);
    const SensorReading& lastReading() const { return _lastReading; }

    static float computeHeatIndexC(float tempC, float humPct);

private:
    static float median3(float a, float b, float c);
    int readLightPercent();

    TwoWire* _wire;
    DHT20 _dht;
    SensorReading _lastReading;

    float _tempHistory[3];
    float _humHistory[3];
    uint8_t _historyCount;
    uint8_t _historyIdx;
};

#endif // SENSOR_MANAGER_H
