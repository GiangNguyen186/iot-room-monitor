#ifndef ACTUATOR_DISPLAY_H
#define ACTUATOR_DISPLAY_H

#include <Arduino.h>
#include <LiquidCrystal_I2C.h>
#include <Adafruit_NeoPixel.h>
#include <Preferences.h>
#include "SensorManager.h"

class ActuatorDisplay {
public:
    ActuatorDisplay();

    void begin();
    void loadThresholds();
    void saveThresholds();

    bool pollButtons(bool& outStateChanged);
    bool applyAutoControl(const SensorReading& reading);

    void setFan(bool on, bool forceManual = true);
    void setMode(const String& newMode);
    bool setThresholds(float tempHigh, float tempHyst, int lightLow);

    void updateOutputs(
        const SensorReading& reading,
        const String& ipAddr,
        bool bleActive,
        bool forceLcdRedraw = false
    );

    bool fanState() const { return _fanState; }
    const String& mode() const { return _mode; }
    float tempHighThreshold() const { return _tempHighThreshold; }
    float tempHysteresis() const { return _tempHysteresis; }
    int lightLowThreshold() const { return _lightLowThreshold; }

private:
    struct DebouncedButton {
        uint8_t pin;
        int lastSteadyState;
        int lastFlickerState;
        unsigned long lastDebounceTime;
    };

    bool checkButtonPressed(DebouncedButton& btn);
    void renderLcd(const SensorReading& reading, const String& ipAddr, bool bleActive);
    void updateNeoPixels(const SensorReading& reading);
    void writeFanPin();

    LiquidCrystal_I2C _lcd;
    Adafruit_NeoPixel _pixels;
    Preferences _prefs;

    bool _fanState;
    String _mode;
    float _tempHighThreshold;
    float _tempHysteresis;
    int _lightLowThreshold;

    DebouncedButton _btnMode;
    DebouncedButton _btnFan;

    unsigned long _lastLcdSwapMs;
    unsigned long _lastLcdRefreshMs;
    unsigned long _lastLedBlinkMs;
    uint8_t _lcdPage;
    bool _ledBlinkPhase;
};

#endif // ACTUATOR_DISPLAY_H
