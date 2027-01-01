# CrossMap

Hệ thống thu thập ảnh camera giao thông TP.HCM (`giaothong.hochiminhcity.gov.vn`), lưu ảnh thô và metadata vào **RustFS** (S3-compatible) + **PostgreSQL** (`wal_level=logical`), đồng bộ thay đổi qua **Debezium (Kafka Connect) → Kafka**, và chạy **YOLO** độc lập để nhận diện người/phương tiện rồi ghi kết quả vào `camera_detections`.

---

## 1. Cấu Trúc Thư Mục

```text
CrossMap/
├── .env                              # Toàn bộ biến môi trường cho các service
├── docker-compose.yaml               # postgres, rustfs, kafka, kafka-ui, connection, ingestor, detector
├── connection/
│   └── postgres-connector.json       # Cấu hình Debezium connector nối PostgreSQL -> Kafka
├── infra/
│   ├── postgres/
│   │   └── init.sql                  # Tạo role debezium, bảng (cameras, camera_captures, camera_detections), publication
│   └── services/
│       └── detector/
│           ├── detector.py           # Core model YOLO (yolo11n.pt)
│           ├── worker.py             # Kafka consumer worker -> tải ảnh RustFS -> inference -> ghi camera_detections
│           └── Dockerfile
├── src/
│   ├── fetcher.py                    # Fetch danh sách camera & tải JPEG bytes thuần
│   ├── ingestion.py                  # Vòng lặp 30s -> upload RustFS + ghi Postgres
│   ├── Dockerfile
│   └── clients/
│       ├── kafka.py                  # KafkaConsumerClient (manual commit) & KafkaProducerClient
│       ├── postgres.py               # PostgresClient (upsert_cameras, insert_captures, upsert_detection)
│       └── rustfs.py                 # RustFSClient (put_bytes, put_json, get_bytes_by_uri)
├── app/                              # Web UI cũ (POC)
└── docs/                             # Tài liệu thiết kế & hướng dẫn chi tiết
```

---

## 2. Luồng Dữ Liệu

```text
API TP.HCM ──► [ingestor (30s/lần)] ──► RustFS (cameras.json, raw.jpg, metadata.json)
                                    ──► PostgreSQL (cameras, camera_captures)
                                                │
                                          (Logical WAL)
                                                ▼
                                     [connection / Debezium]
                                                │
                                                ▼
                              Kafka Topics:
                                • crossmap.public.cameras
                                • crossmap.public.camera_captures
                                • crossmap.public.camera_detections
                                                │
                                                ▼
                                   [detector / YOLO worker]
                                   (tải raw.jpg từ RustFS -> inference ->
                                    upload annotated.jpg -> upsert camera_detections)
```

---

## 3. Các Giao Diện & Cổng Truy Cập

| Service | Cổng / URL | Thông tin đăng nhập / ghi chú |
| :--- | :--- | :--- |
| **PostgreSQL** | `localhost:5432` | DB `crossmap` \| User `crossmap` / `crossmap_pass` |
| **RustFS S3 API** | `http://localhost:9000` | Endpoint cho Python / Flink / Iceberg |
| **RustFS Console UI** | `http://localhost:9001` | `rustfsadmin` / `rustfsadmin` (bucket `crossmap-raw`) |
| **Kafka (internal)** | `kafka:9092` | Dùng giữa các container (`PLAINTEXT`) |
| **Kafka (host)** | `localhost:29092` | Dùng khi test từ máy host (`PLAINTEXT`) |
| **Kafka UI** | `http://localhost:8080` | Xem topics, messages, consumer lag, connectors |
| **Debezium REST API** | `http://localhost:8083` | Container `crossmap-connection` |

---

## 4. Hướng Dẫn Setup Từng Bước (PowerShell)

### Bước 1 — Kiểm tra file cấu hình `.env`
File `.env` ở thư mục gốc đã chứa sẵn toàn bộ biến môi trường cho Postgres, RustFS, Kafka, Debezium, Ingestor và Detector. Nếu muốn đổi mật khẩu/port/limit camera, sửa trực tiếp trong `.env`.

### Bước 2 — Khởi chạy toàn bộ container
```powershell
docker compose up -d --build
```
Kiểm tra trạng thái các container:
```powershell
docker compose ps
```

### Bước 3 — Kiểm tra PostgreSQL (Logical WAL, bảng, role, publication)
```powershell
docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SHOW wal_level;" -c "\dt" -c "SELECT rolname, rolreplication FROM pg_roles WHERE rolname = 'debezium';" -c "SELECT pubname, tablename FROM pg_publication_tables WHERE pubname = 'crossmap_pub';"
```
Kết quả đúng cần có:
- `wal_level = logical`
- Đủ 3 bảng: `cameras`, `camera_captures`, `camera_detections`
- Role `debezium` có `rolreplication = t`
- `crossmap_pub` chứa đủ 3 bảng trên

### Bước 4 — Kiểm tra `ingestor` đã đổ dữ liệu vào RustFS & PostgreSQL
Xem log ingestor:
```powershell
docker logs --tail 20 crossmap-ingestor
```
Kiểm tra số dòng trong Postgres:
```powershell
docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SELECT count(*) AS cameras FROM cameras;" -c "SELECT count(*) AS captures FROM camera_captures;"
```
Và mở **RustFS Console** tại `http://localhost:9001` → bucket `crossmap-raw` để xem `cameras.json`, `raw.jpg`, `metadata.json`.

### Bước 5 — Đăng ký Debezium Connector kết nối PostgreSQL → Kafka
Container `connection` chỉ khởi động Kafka Connect runtime; bạn **bắt buộc** đăng ký connector bằng file `connection/postgres-connector.json` (chỉ cần chạy 1 lần, Kafka Connect tự lưu lại cấu hình trong topic `_debezium_configs`):

1. Đợi REST API sẵn sàng (trả về `[]`):
   ```powershell
   curl.exe http://localhost:8083/connectors
   ```
2. Đăng ký connector:
   ```powershell
   curl.exe -X POST -H "Content-Type: application/json" --data "@connection/postgres-connector.json" http://localhost:8083/connectors
   ```
3. Kiểm tra trạng thái (cả `connector.state` và `tasks[0].state` phải là `RUNNING`):
   ```powershell
   curl.exe http://localhost:8083/connectors/crossmap-postgres-connector/status
   ```
4. *(Khi muốn cập nhật lại config connector về sau)*:
   ```powershell
   curl.exe -X DELETE http://localhost:8083/connectors/crossmap-postgres-connector
   curl.exe -X POST -H "Content-Type: application/json" --data "@connection/postgres-connector.json" http://localhost:8083/connectors
   ```

### Bước 6 — Kiểm tra message trên Kafka & `detector` (YOLO)
- Mở **Kafka UI** tại `http://localhost:8080` để xem các topic:
  - `crossmap.public.cameras`
  - `crossmap.public.camera_captures`
  - `crossmap.public.camera_detections`
- Hoặc đọc thử bằng CLI:
  ```powershell
  docker exec -it crossmap-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic crossmap.public.camera_captures --from-beginning --max-messages 3
  ```
- Xem log YOLO worker (`detector`):
  ```powershell
  docker logs -f crossmap-detector
  ```
- Kiểm tra checkpoint (offset / lag) của consumer group `crossmap-yolo-workers`:
  ```powershell
  docker exec -it crossmap-kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --group crossmap-yolo-workers --describe
  ```
- Kiểm tra kết quả YOLO trong bảng `camera_detections`:
  ```powershell
  docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SELECT detection_id, capture_id, cam_id, person_count, traffic_participant_count, density_level FROM camera_detections ORDER BY detection_id DESC LIMIT 10;"
  ```

---

## 5. Lệnh Vận Hành Hữu Ích

```powershell
docker compose logs -f ingestor
docker compose logs -f connection
docker compose logs -f detector
docker compose down
docker compose down -v
```
*(Lưu ý: `docker compose down -v` sẽ xóa toàn bộ volume dữ liệu Postgres, RustFS và Kafka.)*
