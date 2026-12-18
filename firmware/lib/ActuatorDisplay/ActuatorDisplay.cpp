#include "ActuatorDisplay.h"
#include "config.h"

ActuatorDisplay::ActuatorDisplay()
    : _lcd(LCD_I2C_ADDR, LCD_COLS, LCD_ROWS),
      _pixels(RGB_LED_COUNT, RGB_LED_PIN, NEO_GRB + NEO_KHZ800),
      _fanState(false),
      _mode("AUTO"),
      _tempHighThreshold(TEMP_HIGH_THRESHOLD),
      _tempHysteresis(TEMP_HYSTERESIS),
      _lightLowThreshold(LIGHT_LOW_THRESHOLD),
      _btnMode{BUTTON_A_PIN, HIGH, HIGH, 0},
      _btnFan{BUTTON_B_PIN, HIGH, HIGH, 0},
      _lastLcdSwapMs(0),
      _lastLcdRefreshMs(0),
      _lastLedBlinkMs(0),
      _lcdPage(0),
      _ledBlinkPhase(false) {}

void ActuatorDisplay::begin() {
    pinMode(FAN_PIN, OUTPUT);
    writeFanPin();

    pinMode(_btnMode.pin, INPUT_PULLUP);
    pinMode(_btnFan.pin, INPUT_PULLUP);

    loadThresholds();

    _lcd.init();
    _lcd.backlight();
    _lcd.clear();
    _lcd.setCursor(0, 0);
    _lcd.print("SmartRoom v2.0");
    _lcd.setCursor(0, 1);
    _lcd.print("Init sensors...");

    _pixels.begin();
    _pixels.setBrightness(48);
    _pixels.show();
}

void ActuatorDisplay::loadThresholds() {
    _prefs.begin("smartroom", true);
    _tempHighThreshold = _prefs.getFloat("t_high", TEMP_HIGH_THRESHOLD);
    _tempHysteresis = _prefs.getFloat("t_hyst", TEMP_HYSTERESIS);
    _lightLowThreshold = _prefs.getInt("l_low", LIGHT_LOW_THRESHOLD);
    String savedMode = _prefs.getString("mode", "AUTO");
    _mode = (savedMode == "MANUAL") ? "MANUAL" : "AUTO";
    _prefs.end();

    if (_tempHysteresis > _tempHighThreshold) {
        _tempHysteresis = _tempHighThreshold - 1.0f;
    }
}

void ActuatorDisplay::saveThresholds() {
    _prefs.begin("smartroom", false);
    _prefs.putFloat("t_high", _tempHighThreshold);
    _prefs.putFloat("t_hyst", _tempHysteresis);
    _prefs.putInt("l_low", _lightLowThreshold);
    _prefs.putString("mode", _mode);
    _prefs.end();
}

void ActuatorDisplay::writeFanPin() {
    digitalWrite(FAN_PIN, _fanState ? HIGH : LOW);
}

bool ActuatorDisplay::checkButtonPressed(DebouncedButton& btn) {
    int reading = digitalRead(btn.pin);
    unsigned long now = millis();
    if (reading != btn.lastFlickerState) {
        btn.lastDebounceTime = now;
        btn.lastFlickerState = reading;
    }
    if ((now - btn.lastDebounceTime) > BUTTON_DEBOUNCE_MS) {
        if (btn.lastSteadyState == HIGH && reading == LOW) {
            btn.lastSteadyState = reading;
            return true;
        }
        btn.lastSteadyState = reading;
    }
    return false;
}

bool ActuatorDisplay::pollButtons(bool& outStateChanged) {
    outStateChanged = false;
    if (checkButtonPressed(_btnMode)) {
        _mode = (_mode == "AUTO") ? "MANUAL" : "AUTO";
        saveThresholds();
        outStateChanged = true;
    }
    if (checkButtonPressed(_btnFan)) {
        _mode = "MANUAL";
        _fanState = !_fanState;
        writeFanPin();
        saveThresholds();
        outStateChanged = true;
    }
    return outStateChanged;
}

bool ActuatorDisplay::applyAutoControl(const SensorReading& reading) {
    if (_mode != "AUTO") {
        return false;
    }
    bool prev = _fanState;
    if (!reading.sensorOk) {
        // Keep safe state on sensor disconnect rather than false hysteresis drop
        return false;
    }
    if (reading.tempC >= _tempHighThreshold) {
        _fanState = true;
    } else if (reading.tempC <= _tempHysteresis) {
        _fanState = false;
    }
    if (_fanState != prev) {
        writeFanPin();
        return true;
    }
    return false;
}

void ActuatorDisplay::setFan(bool on, bool forceManual) {
    if (forceManual) {
        _mode = "MANUAL";
    }
    _fanState = on;
    writeFanPin();
    saveThresholds();
}

void ActuatorDisplay::setMode(const String& newMode) {
    if (newMode == "AUTO" || newMode == "MANUAL") {
        _mode = newMode;
        saveThresholds();
    }
}

bool ActuatorDisplay::setThresholds(float tempHigh, float tempHyst, int lightLow) {
    if (tempHyst > tempHigh || lightLow < 0 || lightLow > 100) {
        return false;
    }
    _tempHighThreshold = tempHigh;
    _tempHysteresis = tempHyst;
    _lightLowThreshold = lightLow;
    saveThresholds();
    return true;
}

void ActuatorDisplay::updateOutputs(
    const SensorReading& reading,
    const String& ipAddr,
    bool bleActive,
    bool forceLcdRedraw
) {
    unsigned long now = millis();
    bool pageChanged = false;
    if (now - _lastLcdSwapMs >= LCD_ROTATE_INTERVAL_MS) {
        _lastLcdSwapMs = now;
        _lcdPage = (_lcdPage + 1) % 2;
        pageChanged = true;
    }
    if (forceLcdRedraw || pageChanged || (now - _lastLcdRefreshMs >= 1000)) {
        _lastLcdRefreshMs = now;
        renderLcd(reading, ipAddr, bleActive);
    }
    updateNeoPixels(reading);
}

void ActuatorDisplay::renderLcd(const SensorReading& reading, const String& ipAddr, bool bleActive) {
    char line0[17];
    char line1[17];
    if (_lcdPage == 0) {
        if (!reading.sensorOk) {
            snprintf(line0, sizeof(line0), "DHT20 FAULT     ");
        } else {
            snprintf(line0, sizeof(line0), "T:%4.1fC H:%4.1f%%", reading.tempC, reading.humPct);
        }
        snprintf(
            line1,
            sizeof(line1),
            "L:%3d%% FAN:%-4s ",
            reading.lightPct,
            _fanState ? "ON" : "OFF"
        );
    } else {
        snprintf(
            line0,
            sizeof(line0),
            "M:%-6s BLE:%-3s",
            _mode.c_str(),
            bleActive ? "ON" : "OFF"
        );
        String ipShort = (ipAddr.length() > 0 && ipAddr != "0.0.0.0") ? ipAddr : "Offline LAN";
        snprintf(line1, sizeof(line1), "%-16.16s", ipShort.c_str());
    }
    _lcd.setCursor(0, 0);
    _lcd.print(line0);
    _lcd.setCursor(0, 1);
    _lcd.print(line1);
}

void ActuatorDisplay::updateNeoPixels(const SensorReading& reading) {
    unsigned long now = millis();
    if (now - _lastLedBlinkMs >= 450) {
        _lastLedBlinkMs = now;
        _ledBlinkPhase = !_ledBlinkPhase;
    }

    uint32_t color = _pixels.Color(24, 150, 88); // Calm green = Normal
    if (!reading.sensorOk) {
        color = _ledBlinkPhase ? _pixels.Color(220, 40, 40) : _pixels.Color(20, 4, 4);
    } else if (reading.tempC >= _tempHighThreshold) {
        color = _pixels.Color(229, 72, 77); // Red = Over-temp
    } else if (reading.lightPct < _lightLowThreshold) {
        color = _pixels.Color(217, 155, 38); // Amber = Low light
    } else if (_mode == "MANUAL") {
        color = _pixels.Color(59, 130, 246); // Blue = Manual override
    }

    for (uint16_t i = 0; i < RGB_LED_COUNT; ++i) {
        _pixels.setPixelColor(i, color);
    }
    _pixels.show();
}
