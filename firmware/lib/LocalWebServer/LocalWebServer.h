#ifndef LOCAL_WEB_SERVER_H
#define LOCAL_WEB_SERVER_H

#include <Arduino.h>
#include <WebServer.h>
#include "SensorManager.h"
#include "ActuatorDisplay.h"

class LocalWebServer {
public:
    LocalWebServer(
        SensorManager* sensors,
        ActuatorDisplay* actuators,
        uint32_t* seqCounter,
        bool* bleActiveFlag,
        bool* dirtyStateFlag
    );

    void begin();
    void handleClient();

private:
    void handleRoot();
    void handleApiStatus();
    void handleApiFan();
    void handleApiMode();
    void handleApiThreshold();
    void handleNotFound();

    String buildStatusJson();
    bool parseBoolArg(const String& val, bool& out);

    WebServer _server;
    SensorManager* _sensors;
    ActuatorDisplay* _actuators;
    uint32_t* _seqCounter;
    bool* _bleActiveFlag;
    bool* _dirtyStateFlag;
};

#endif // LOCAL_WEB_SERVER_H
