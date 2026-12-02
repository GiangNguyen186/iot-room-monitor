import time
import paho.mqtt.client as mqtt
from gateway.config import settings


def verify_coreiot_connection(hold_seconds: int = 10) -> None:
    token = settings.COREIOT_GATEWAY_TOKEN
    if not token or token in ("YOUR_GATEWAY_ACCESS_TOKEN", "DAN_ACCESS_TOKEN_CUA_BAN_VAO_DAY"):
        raise ValueError(
            "Chưa cấu hình COREIOT_GATEWAY_TOKEN hợp lệ trong tệp .env!"
        )

    connected_flag = {"ok": False}

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            connected_flag["ok"] = True
            print(f"[SUCCESS] Kết nối thành công tới CoreIOT ({settings.COREIOT_HOST}:{settings.COREIOT_PORT})!")
            print(f"[INFO] Đang giữ kết nối {hold_seconds}s để bạn kiểm tra trạng thái 'Active' trên web...")
        else:
            print(f"[ERROR] Kết nối bị từ chối, mã lỗi MQTT: {reason_code}")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=settings.GATEWAY_DEVICE_NAME)
    client.username_pw_set(username=token)
    client.on_connect = on_connect

    print(f"[INFO] Đang kết nối tới {settings.COREIOT_HOST}:{settings.COREIOT_PORT}...")
    client.connect(settings.COREIOT_HOST, settings.COREIOT_PORT, keepalive=60)
    client.loop_start(); client.publish("v1/devices/me/attributes", "{\"status\":\"online\"}", qos=1)

    try:
        time.sleep(hold_seconds)
    finally:
        client.loop_stop()
        client.disconnect()
        print("[INFO] Đã ngắt kết nối kiểm thử.")

    assert connected_flag["ok"], "Không thể xác nhận kết nối tới CoreIOT!"


if __name__ == "__main__":
    verify_coreiot_connection(hold_seconds=10)
