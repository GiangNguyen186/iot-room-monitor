import json
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

# Đảm bảo Python nhận diện đúng thư mục gốc dự án khi chạy bằng `streamlit run`
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from gateway.ai.anomaly_detector import AnomalyDetector
from gateway.config import settings
from gateway.core.device_bridge import DeviceBridge

UI_COMMANDS_PATH = os.path.join(settings.BASE_DIR, "config", "ui_commands.json")


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    """Ghi tệp JSON theo cơ chế atomic để tránh xung đột đọc/ghi giữa các tiến trình."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _read_external_gateway_state(max_age_sec: float = 6.0) -> Optional[Dict[str, Any]]:
    """
    Kiểm tra xem tiến trình nền `gateway/main.py` có đang cập nhật trạng thái hay không.
    Trả về dict trạng thái nếu dữ liệu còn mới (<= max_age_sec), ngược lại trả về None.
    """
    if not os.path.exists(settings.SHARED_STATE_PATH):
        return None
    try:
        age = time.time() - os.path.getmtime(settings.SHARED_STATE_PATH)
        if age > max_age_sec:
            return None
        with open(settings.SHARED_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _enqueue_external_command(cmd_dict: Dict[str, Any]) -> None:
    """Gửi lệnh điều khiển từ UI sang tiến trình `gateway/main.py` qua tệp hàng đợi."""
    existing: List[Dict[str, Any]] = []
    if os.path.exists(UI_COMMANDS_PATH):
        try:
            with open(UI_COMMANDS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    existing = data
        except Exception:
            existing = []

    cmd_entry = dict(cmd_dict)
    cmd_entry["queued_at"] = time.time()
    existing.append(cmd_entry)
    _atomic_write_json(UI_COMMANDS_PATH, existing)  # type: ignore[arg-type]


class StandaloneDashboardRunner:
    """
    Bộ chạy nền nội bộ khi mở Streamlit độc lập (chưa bật `gateway/main.py`).
    Được bọc bởi `@st.cache_resource` để không bị khởi tạo lại mỗi lần UI refresh.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.detector = AnomalyDetector(consecutive_threshold=2)
        self.bridge = DeviceBridge(on_telemetry=self._on_telemetry)
        self.latest: Optional[Dict[str, Any]] = None
        self.history: deque = deque(maxlen=60)
        self.event_logs: deque = deque(maxlen=30)
        self._last_ai_status = "Normal"
        self.bridge.start()

    def _on_telemetry(self, pkt: Dict[str, Any]) -> None:
        ai_res = self.detector.predict(pkt["temp"], pkt["hum"])
        now_str = datetime.now().strftime("%H:%M:%S")

        record = {
            "time": now_str,
            "temp": pkt["temp"],
            "hum": pkt["hum"],
            "light": pkt["light"],
            "fan_state": pkt["fan_state"],
            "mode": pkt["mode"],
            "ip": pkt.get("ip", "N/A"),
            "ble_active": pkt.get("ble_active", False),
            "source": pkt.get("source", "mock"),
            "ai_status": ai_res["ai_status"],
            "ai_score": ai_res["ai_score"],
        }

        with self._lock:
            self.latest = record
            self.history.append(
                {
                    "Thời gian": now_str,
                    "Nhiệt độ (°C)": pkt["temp"],
                    "Độ ẩm (%)": pkt["hum"],
                }
            )
            # Ghi nhận sự kiện khi phát hiện bất thường hoặc vượt ngưỡng nhiệt độ
            if ai_res["ai_status"] == "Anomaly" and self._last_ai_status != "Anomaly":
                self.event_logs.appendleft(
                    {
                        "Thời điểm": now_str,
                        "Loại sự kiện": "AI Anomaly Detected",
                        "Nhiệt độ (°C)": pkt["temp"],
                        "Độ ẩm (%)": pkt["hum"],
                        "Điểm AI": ai_res["ai_score"],
                        "Trạng thái quạt": "BẬT" if pkt["fan_state"] else "TẮT",
                    }
                )
            self._last_ai_status = ai_res["ai_status"]

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "latest": dict(self.latest) if self.latest else None,
                "history": list(self.history),
                "events": list(self.event_logs),
            }

    def send_command(self, cmd_dict: Dict[str, Any]) -> bool:
        if cmd_dict.get("cmd") == "simulateAnomaly":
            self.bridge.trigger_mock_anomaly(ticks=6)
            return True
        return self.bridge.send_command(cmd_dict)


@st.cache_resource
def get_standalone_runner() -> StandaloneDashboardRunner:
    return StandaloneDashboardRunner()


def dispatch_command(cmd_dict: Dict[str, Any], is_external: bool) -> None:
    if is_external:
        _enqueue_external_command(cmd_dict)
    else:
        runner = get_standalone_runner()
        runner.send_command(cmd_dict)


# ==========================================
# CẤU HÌNH TRANG & GIAO DIỆN CHÍNH STREAMLIT
# ==========================================
st.set_page_config(
    page_title="IoT Room Monitor - Local Gateway",
    page_icon="🌡️",
    layout="wide",
)

st.title("🌡️ Hệ thống Giám sát & Điều khiển Môi trường Phòng (IoT Gateway Local)")
st.caption(
    f"Gateway: **{settings.GATEWAY_DEVICE_NAME}** | Thiết bị biên: **{settings.CHILD_DEVICE_NAME}** "
    f"| Ngưỡng quạt tự động: **{settings.TEMP_HIGH_THRESHOLD}°C**"
)


@st.fragment(run_every=2)
def render_live_dashboard() -> None:
    external_state = _read_external_gateway_state()
    is_external = external_state is not None

    if is_external and external_state is not None:
        snapshot = external_state
        runtime_label = "Kết nối tiến trình nền `gateway/main.py` (Full Cloud Sync)"
    else:
        snapshot = get_standalone_runner().get_snapshot()
        runtime_label = "Chế độ chạy độc lập Local UI (`DeviceBridge` + `AI` nội bộ)"

    latest = snapshot.get("latest")
    history = snapshot.get("history", [])
    events = snapshot.get("events", [])

    if not latest:
        st.info("Đang chờ gói dữ liệu đầu tiên từ Yolo UNO...")
        return

    # 1. Thanh trạng thái kết nối tầng biên & giao thức
    st.markdown(f"**Trạng thái vận hành:** {runtime_label}")
    status_cols = st.columns(4)
    status_cols[0].info(f"📡 Kênh dữ liệu: **{latest.get('source', 'N/A').upper()}**")
    ble_text = "Đang hoạt động (OK)" if latest.get("ble_active") else "Chưa nhận tín hiệu"
    status_cols[1].info(f"🔵 BLE Node (`T03`): **{ble_text}**")
    status_cols[2].info(f"🌐 Webserver LAN (`T07`): **{latest.get('ip', 'N/A')}**")
    status_cols[3].info(f"⚙️ Chế độ mạch: **{latest.get('mode', 'AUTO')}**")

    st.divider()

    # 2. Các thẻ chỉ số môi trường & trạng thái chấp hành
    m1, m2, m3, m4 = st.columns(4)
    temp_val = float(latest["temp"])
    hum_val = float(latest["hum"])
    light_val = int(latest["light"])
    fan_on = bool(latest["fan_state"])

    m1.metric(
        label="Nhiệt độ phòng",
        value=f"{temp_val:.1f} °C",
        delta=f"{temp_val - settings.TEMP_HIGH_THRESHOLD:+.1f} °C so với ngưỡng",
        delta_color="inverse",
    )
    m2.metric(label="Độ ẩm không khí", value=f"{hum_val:.1f} %")
    m3.metric(label="Cường độ ánh sáng", value=f"{light_val} %")
    m4.metric(
        label="Quạt làm mát (Fan)",
        value="ĐANG BẬT 🟢" if fan_on else "ĐANG TẮT ⚪",
        delta=f"Mode: {latest.get('mode', 'AUTO')}",
        delta_color="off",
    )

    # 3. Khối hiển thị kết quả phân tích AI cục bộ (T09) & Bảng điều khiển (T10)
    col_ai, col_ctrl = st.columns([1.2, 1.8])

    with col_ai:
        st.subheader("🧠 Phân tích bất thường AI (T09)")
        ai_status = latest.get("ai_status", "Normal")
        ai_score = float(latest.get("ai_score", 0.0))

        if ai_status == "Anomaly":
            st.error(
                f"🚨 **CẢNH BÁO BẤT THƯỜNG (ANOMALY)**\n\n"
                f"Chỉ số rủi ro Isolation Forest: **{ai_score:.3f}** "
                f"(Nhiệt độ: {temp_val:.1f}°C, Độ ẩm: {hum_val:.1f}%)"
            )
        else:
            st.success(
                f"✅ **MÔI TRƯỜNG BÌNH THƯỜNG (NORMAL)**\n\n"
                f"Chỉ số rủi ro Isolation Forest: **{ai_score:.3f}**"
            )

    with col_ctrl:
        st.subheader("🎛️ Điều khiển thiết bị từ Gateway (T10)")
        b1, b2, b3, b4 = st.columns(4)

        if b1.button("🟢 Bật Quạt", use_container_width=True):
            dispatch_command({"cmd": "setFan", "value": True}, is_external)
            st.toast("Đã gửi lệnh BẬT quạt!")

        if b2.button("🔴 Tắt Quạt", use_container_width=True):
            dispatch_command({"cmd": "setFan", "value": False}, is_external)
            st.toast("Đã gửi lệnh TẮT quạt!")

        if b3.button("🤖 Chế độ AUTO", use_container_width=True):
            dispatch_command({"cmd": "setMode", "value": "AUTO"}, is_external)
            st.toast("Đã chuyển sang chế độ AUTO!")

        if b4.button("🔥 Giả lập quá nhiệt", use_container_width=True):
            dispatch_command({"cmd": "simulateAnomaly", "value": True}, is_external)
            st.toast("Đang giả lập tăng nhiệt vượt ngưỡng trong 12 giây...")

    st.divider()

    # 4. Biểu đồ chuỗi thời gian thực & Nhật ký sự kiện bất thường
    chart_col, log_col = st.columns([1.6, 1.4])

    with chart_col:
        st.subheader("📈 Biểu đồ Nhiệt độ & Độ ẩm thời gian thực")
        if len(history) >= 2:
            df_hist = pd.DataFrame(history).set_index("Thời gian")
            st.line_chart(df_hist, height=300)
        else:
            st.info("Đang tích lũy điểm dữ liệu để vẽ biểu đồ...")

    with log_col:
        st.subheader("📋 Nhật ký sự kiện bất thường (AI Events)")
        if events:
            df_events = pd.DataFrame(events)
            st.dataframe(df_events, use_container_width=True, height=300, hide_index=True)
        else:
            st.caption("Chưa ghi nhận sự kiện bất thường nào. Bấm 'Giả lập quá nhiệt' để kiểm thử.")


render_live_dashboard()
