# Kết quả Đo đạc Thực nghiệm Tự động (Phục vụ Chương 4 Báo cáo)

- **Số lần lặp kiểm thử (N):** `100` (AI & Pipeline), `50` (RPC)
- **Môi trường:** Python Gateway + WAL SQLite + Time-Series Isolation Forest v2.0

## Bảng 4.1. Thống kê Độ trễ Xử lý & Điều khiển (ms)

| Chỉ số đo | Số mẫu (N) | Trung bình | Min | Max | P95 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| AI inference per sample (ms) | 100 | 7.189 | 6.743 | 15.673 | 7.333 |
| Gateway ingest + AI + SQLite + MQTT (ms) | 100 | 8.022 | 6.995 | 28.344 | 8.033 |
| RPC control dispatch -> ACK (ms) | 50 | 0.176 | 0.143 | 0.440 | 0.236 |

## Bảng 4.2. Khả năng Phục hồi Store-and-Forward khi mất kết nối CoreIOT

- Bản tin ghi vào SQLite `offline_outbox` khi mất mạng: **100**
- Bản tin đồng bộ bù thành công khi nối lại MQTT (`flush_outbox`): **100 / 100** (`1.84 ms`, mất gói `0.0%`)

## Bảng 4.3. So sánh Độ chính xác AI trên Tập Kiểm thử Độc lập (Held-out Test)

| Mô hình | Precision | Recall | F1-score | ROC-AUC | False Positive Rate |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Isolation Forest (6-feat TS, T09)** | 1.0000 | 0.9394 | **0.9688** | 1.0000 | 0.0000 |
| One-Class SVM (6-feat TS) | 0.6111 | 1.0000 | 0.7586 | 0.9838 | 0.0850 |
| Static Threshold Baseline (`>= 30°C`) | 0.7021 | 1.0000 | 0.8250 | N/A | 0.0567 |

## Bảng 4.4. Đo đạc Thực tế Phần cứng ESP32-S3 (20s)
- Tổng số gói thu nhận: **9**
- BLE RSSI (dBm): {'n': 9, 'mean': -53.556, 'min': -78.0, 'max': -49.0, 'p95': -49.0}
- Tỉ lệ mất gói BLE (%): {'n': 9, 'mean': 87.002, 'min': 0.0, 'max': 99.01, 'p95': 99.01}
