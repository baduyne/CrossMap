# Action Plan & Hướng Dẫn Chi Tiết: PostgreSQL + Debezium + Kafka + YOLO Worker (+ Flink, RustFS, Apache Iceberg)

> **Phạm vi tài liệu:** Chỉ hướng dẫn kiến trúc, cấu hình và cách tự code từng bước trong dự án **CrossMap**. Tài liệu này **không** tự ý chỉnh sửa mã nguồn hay `docker-compose.yml` của bạn.

---

## 1. Kiến Trúc: UDF vs Stream Worker Cho YOLO (Tại Sao, Cách Dùng, Khi Nào Dùng?)

### 1.1. Câu trả lời ngắn
- Ở góc nhìn **mô hình dữ liệu (conceptual)** trong hệ thống streaming (như Flink/Spark), bước `ảnh → model YOLO → JSON kết quả` là một **transformation**.
- Ở góc nhìn **triển khai thực tế (physical)**, **không** nên nhét YOLO trực tiếp vào PostgreSQL UDF hay Debezium SMT. Thay vào đó, nên chạy YOLO như một **Stateless Stream Worker / Consumer** (hoặc **Flink Async I/O** gọi HTTP sang service `yolo-detector` đã có sẵn tại [src/services/yolo_detector/server.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/services/yolo_detector/server.py)).

### 1.2. So sánh 4 cách đặt bước YOLO

| Cách đặt YOLO | Bản chất | Tại sao nên / không nên | Khi nào dùng |
| :--- | :--- | :--- | :--- |
| **PostgreSQL UDF** (ví dụ `PL/Python`) | Chạy model ngay trong process DB mỗi khi `INSERT`/`SELECT` | **Không nên:** DB bị chiếm CPU/RAM/GPU, khóa connection pool, 1 lỗi thư viện C/PyTorch có thể làm crash tiến trình Postgres, không scale được độc lập | Chỉ dùng cho logic tính toán cực nhẹ (regex, toán học nhỏ), **không** dùng cho Deep Learning |
| **Debezium SMT** (Single Message Transform) | Chạy code Java đồng bộ bên trong Kafka Connect khi đọc WAL | **Không nên:** SMT chặn trực tiếp luồng đọc WAL; inference 100–500ms/ảnh làm lag Kafka Connect, replication slot giữ WAL gây **đầy ổ đĩa Postgres** | Chỉ dùng để biến đổi payload nhẹ (unwrap JSON, đổi tên cột, bỏ field thừa, route topic) |
| **Stream Worker / Consumer** (Khuyến nghị hiện tại) | Một service Python riêng consume từ Kafka topic, đọc ảnh, chạy YOLO (CPU/GPU), ghi kết quả | **Nên:** Tách biệt hoàn toàn khỏi DB và CDC; scale ngang bằng cách tăng số consumer + partition; crash chỉ ảnh hưởng worker, Kafka giữ message để retry | Dùng khi bạn muốn kiến trúc gọn, dễ debug, dễ gắn GPU riêng và tái sử dụng trực tiếp [detector.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/services/yolo_detector/detector.py) |
| **Flink UDF / Async I/O** gọi HTTP `yolo-detector` | Flink job đọc Kafka, gọi HTTP/gRPC không đồng bộ sang container `yolo-detector:8002` theo micro-batch | **Nên khi đã dùng Flink:** Giữ được toàn bộ logic streaming (watermark, window, join, sink Iceberg) trong Flink mà vẫn không nhét PyTorch vào JVM của Flink | Dùng khi bạn muốn gom toàn bộ pipeline streaming về Flink (Join `cameras` + `camera_captures` → gọi YOLO → sink Iceberg) |

### 1.3. Cách dùng thực tế (2 hướng)
- **Hướng A (Đơn giản, khuyến nghị làm trước):**
  1. `YOLO Worker` (Python) consume `crossmap.public.camera_captures`.
  2. Gom micro-batch (ví dụ 8–16 ảnh hoặc mỗi 1–2 giây), gọi `detect_images_batch(...)`.
  3. Lưu `annotated.jpg`, upsert kết quả vào `camera_detections` (hoặc publish sang Kafka topic `crossmap.detections.v1`).
- **Hướng B (Tích hợp trực tiếp với Flink):**
  1. Flink consume `crossmap.public.camera_captures` và lookup/join thông tin tọa độ từ `crossmap.public.cameras`.
  2. Flink dùng **Async I/O (`AsyncDataStream.unorderedWait`)** gọi POST sang `http://yolo-detector:8002/detect` (tránh chặn TaskManager).
  3. Flink ghi thẳng kết quả đã enrich vào **Apache Iceberg** trên **RustFS**.

---

## 2. Sơ Đồ Luồng Dữ Liệu (Tới YOLO Worker)

```text
Cổng giao thông TP.HCM (API)
        │
        ▼
[camera-ingestor]
        ├── (1) Lưu ảnh gốc ──────────► raw/<batch_id>/<cam_folder>/raw.jpg
        │
        └── (2) INSERT metadata/path ─► PostgreSQL (wal_level = logical)
                                              │
                                         (WAL / pgoutput)
                                              ▼
                                    Debezium (Kafka Connect)
                                              │
                                              ▼
                            Kafka Topics:
                              • crossmap.public.cameras
                              • crossmap.public.camera_captures
                                              │
                                              ▼
                                      [YOLO Worker]
                              • Đọc raw.jpg theo raw_image_path
                              • Chạy model YOLO (batch)
                              • Lưu annotated.jpg vào raw/
```

*(Phần sau `Kafka` / `YOLO Worker` bạn sẽ đi qua **Flink → Apache Iceberg trên RustFS**, được hướng dẫn chi tiết ở Mục 5.)*

> **Nguyên tắc vàng:** Không đẩy binary ảnh (`raw.jpg`) vào PostgreSQL (`BYTEA`) hay Kafka message. DB và Kafka chỉ mang metadata + đường dẫn tương đối (`raw_image_path`, `annotated_image_path`). Khi lên môi trường phân tán, bạn có thể thay ổ đĩa `raw/` bằng **RustFS** và lưu S3 URI (`s3a://crossmap-raw/...`).

---

## 3. Hướng Dẫn Chi Tiết 6 Giai Đoạn Triển Khai

### Giai đoạn 1 — Chuẩn bị PostgreSQL cho Debezium (Logical Replication)

#### 1.1. Tại sao cần bật các tham số WAL?
Mặc định PostgreSQL chỉ ghi WAL ở mức `replica` (đủ để backup/standby), **không** đủ thông tin logic (tên bảng, cột, giá trị trước/sau) để Debezium đọc. Do đó phải bật:
- `wal_level = logical`: ghi thêm thông tin cấu trúc row vào WAL để plugin `pgoutput` giải mã thành sự kiện INSERT/UPDATE/DELETE.
- `max_wal_senders = 4`: số kết nối gửi WAL đồng thời (mỗi connector chiếm 1 slot/sender).
- `max_replication_slots = 4`: số replication slot tối đa (giữ vị trí LSN đã đọc để Debezium tắt rồi bật lại không mất data).
- `max_slot_wal_keep_size = 2048MB`: giới hạn dung lượng WAL tối đa được giữ lại nếu Debezium chết lâu (chống đầy ổ đĩa).

#### 1.2. Cách chạy & tạo user Debezium
Nếu chạy Docker, thêm command cho service Postgres:
```text
postgres -c wal_level=logical -c max_wal_senders=4 -c max_replication_slots=4 -c max_slot_wal_keep_size=2048MB
```
Chạy SQL tạo role riêng cho Debezium (nguyên tắc quyền tối thiểu — không dùng `postgres` superuser):
```sql
CREATE ROLE debezium WITH LOGIN REPLICATION PASSWORD 'debezium_pass';
GRANT CONNECT ON DATABASE crossmap TO debezium;
GRANT USAGE ON SCHEMA public TO debezium;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO debezium;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO debezium;
```
- `REPLICATION`: bắt buộc để Debezium mở logical replication stream.
- `SELECT`: bắt buộc để Debezium thực hiện `initial snapshot` lần đầu chạy.
- `ALTER DEFAULT PRIVILEGES`: bảng mới tạo sau này user `debezium` tự có quyền đọc.

#### 1.3. SQL Schema (kèm giải thích từng bảng và cột)
```sql
CREATE TABLE IF NOT EXISTS cameras (
    cam_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    display_name TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    district TEXT NOT NULL DEFAULT '',
    cam_type TEXT NOT NULL DEFAULT '',
    cam_status TEXT NOT NULL DEFAULT '',
    management_unit TEXT NOT NULL DEFAULT '',
    lat DOUBLE PRECISION NOT NULL,
    lng DOUBLE PRECISION NOT NULL,
    snapshot_url TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL DEFAULT '',
    ptz BOOLEAN NOT NULL DEFAULT FALSE,
    angle TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS camera_captures (
    capture_id BIGSERIAL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    cam_id TEXT NOT NULL REFERENCES cameras(cam_id),
    folder_name TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    source_url TEXT NOT NULL,
    raw_image_path TEXT NOT NULL,
    image_width INTEGER NOT NULL,
    image_height INTEGER NOT NULL,
    byte_size INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (batch_id, cam_id)
);

CREATE TABLE IF NOT EXISTS camera_detections (
    detection_id BIGSERIAL PRIMARY KEY,
    capture_id BIGINT NOT NULL UNIQUE REFERENCES camera_captures(capture_id),
    batch_id TEXT NOT NULL,
    cam_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    person_count INTEGER NOT NULL DEFAULT 0,
    traffic_participant_count INTEGER NOT NULL DEFAULT 0,
    vehicle_counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    detections JSONB NOT NULL DEFAULT '[]'::jsonb,
    annotated_image_path TEXT NOT NULL,
    density_level TEXT NOT NULL,
    density_score DOUBLE PRECISION NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_camera_captures_batch_id ON camera_captures(batch_id);
CREATE INDEX IF NOT EXISTS idx_camera_detections_cam_time ON camera_detections(cam_id, processed_at DESC);
```
Giải thích các quyết định thiết kế:
- `cameras` tách riêng khỏi `camera_captures`: thông tin tĩnh (tọa độ, quận, tên giao lộ, góc `angle`) ít thay đổi → tránh lặp lại dữ liệu mỗi lần chụp.
- `UNIQUE (batch_id, cam_id)` trên `camera_captures`: chống ghi trùng nếu pipeline bị chạy lại cùng một batch.
- `UNIQUE (capture_id)` trên `camera_detections`: đảm bảo mỗi lần chụp chỉ có 1 bản ghi kết quả YOLO tương ứng (nếu consumer retry sẽ upsert thay vì tạo dòng trùng).
- `JSONB` cho `vehicle_counts` và `detections`: giữ linh hoạt khi thêm lớp YOLO mới mà không cần `ALTER TABLE`.
- `TIMESTAMPTZ`: luôn lưu kèm múi giờ (Postgres lưu UTC nội bộ), tránh lệch 7 giờ giữa container UTC và TP.HCM (UTC+7).

#### 1.4. Cấu hình `PUBLICATION` và `REPLICA IDENTITY`
```sql
CREATE PUBLICATION crossmap_pub FOR TABLE cameras, camera_captures, camera_detections;
```
- **Publication là gì?** Là danh sách "bảng nào được phép phát sự kiện WAL ra ngoài" cho plugin gốc `pgoutput` của PostgreSQL.
- **Tại sao không để Debezium tự tạo (`publication.autocreate.mode=filtered`)?** Vì user `debezium` nên có quyền tối thiểu; tạo sẵn bằng SQL kiểm soát rõ bảng nào được CDC.
- **Khi nào cần `ALTER TABLE ... REPLICA IDENTITY FULL`?** Chỉ khi bạn cần Debezium gửi đầy đủ giá trị **trước khi UPDATE/DELETE** (`before`). Với bảng chỉ `INSERT`/upsert theo PK thì mặc định `DEFAULT` (chỉ khóa chính) là nhẹ và đủ nhất.

Kiểm tra:
```sql
SHOW wal_level;
SELECT pubname, tablename FROM pg_publication_tables WHERE pubname = 'crossmap_pub';
```

---

### Giai đoạn 2 — Dựng Kafka (KRaft) & Debezium Connect

Các thành phần cần có (có thể đặt trong [src/services/docker-compose.yml](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/services/docker-compose.yml) hoặc một file compose hạ tầng riêng):
1. **`postgres` (`postgres:16`)**:
   - Port: `5432:5432`.
   - Volume lưu data DB + mount file SQL init vào `/docker-entrypoint-initdb.d/`.
   - Thêm healthcheck bằng `pg_isready`.
2. **`kafka` (KRaft mode — ví dụ `apache/kafka:3.9.0`)**:
   - Không cần ZooKeeper.
   - Cấu hình 2 listener:
     - `INTERNAL://kafka:9092` (cho Debezium Connect, Flink, YOLO Worker bên trong Docker network).
     - `EXTERNAL://localhost:29092` (cho code Python hoặc CLI chạy trực tiếp trên Windows host).
3. **`connect` (`quay.io/debezium/connect:2.7`)**:
   - Port: `8083:8083`.
   - `BOOTSTRAP_SERVERS=kafka:9092`.
   - `GROUP_ID=crossmap-connect`.
   - 3 topic nội bộ bắt buộc của Kafka Connect: `CONFIG_STORAGE_TOPIC`, `OFFSET_STORAGE_TOPIC`, `STATUS_STORAGE_TOPIC` (ở môi trường dev đặt replication factor = `1`).
4. **`kafka-ui` (tùy chọn)**: `provectuslabs/kafka-ui` nối `kafka:9092` để xem topic, partition, lag và JSON message trực quan.

Kiểm tra Kafka Connect đã sống:
```powershell
curl http://localhost:8083/connectors
```
Trả về `[]` nghĩa là Connect sẵn sàng nhận cấu hình connector.

---

### Giai đoạn 3 — Đăng Ký Debezium PostgreSQL Connector (Giải Thích Từng Field)

Tạo file cấu hình JSON (ví dụ `src/services/debezium/postgres-connector.json`):
```json
{
  "name": "crossmap-postgres-connector",
  "config": {
    "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
    "tasks.max": "1",
    "database.hostname": "postgres",
    "database.port": "5432",
    "database.user": "debezium",
    "database.password": "debezium_pass",
    "database.dbname": "crossmap",
    "topic.prefix": "crossmap",
    "plugin.name": "pgoutput",
    "slot.name": "crossmap_slot",
    "publication.name": "crossmap_pub",
    "publication.autocreate.mode": "disabled",
    "table.include.list": "public.cameras,public.camera_captures",
    "snapshot.mode": "initial",
    "tombstones.on.delete": "false",
    "key.converter": "org.apache.kafka.connect.json.JsonConverter",
    "key.converter.schemas.enable": "false",
    "value.converter": "org.apache.kafka.connect.json.JsonConverter",
    "value.converter.schemas.enable": "false",
    "transforms": "unwrap",
    "transforms.unwrap.type": "io.debezium.transforms.ExtractNewRecordState",
    "transforms.unwrap.drop.tombstones": "true",
    "transforms.unwrap.add.fields": "op,table,source.ts_ms"
  }
}
```

Ý nghĩa từng nhóm cấu hình quan trọng:
- `tasks.max: "1"`: PostgreSQL logical replication slot chỉ cho phép 1 task đọc tuần tự để giữ đúng thứ tự thay đổi.
- `topic.prefix: "crossmap"`: Debezium tự đặt tên topic theo công thức `<topic.prefix>.<schema>.<table>` → `crossmap.public.cameras`, `crossmap.public.camera_captures`.
- `plugin.name: "pgoutput"`: Plugin chuẩn có sẵn trong PostgreSQL 10+, không cần cài thêm extension `wal2json`.
- `slot.name: "crossmap_slot"`: Tên slot duy nhất trên Postgres để lưu con trỏ LSN đã gửi sang Kafka.
- `publication.autocreate.mode: "disabled"`: Dùng đúng publication `crossmap_pub` bạn đã tạo ở Giai đoạn 1.
- `table.include.list`: Chỉ capture những bảng cần thiết (nếu muốn stream cả kết quả YOLO từ DB thì thêm `public.camera_detections`).
- `snapshot.mode: "initial"`: Lần đầu connector chạy sẽ đọc toàn bộ data đang có sẵn trong bảng (`op = "r"`), sau đó chuyển sang đọc WAL realtime (`op = "c"`, `"u"`, `"d"`).
- `key/value.converter.schemas.enable: "false"`: Bỏ phần schema JSON rất dài kèm theo từng message, giúp message gọn dễ đọc. *(Lưu ý: nếu làm production với Flink/Iceberg schema evolution chặt chẽ, có thể chuyển sang Avro + Schema Registry.)*
- `transforms.unwrap` (`ExtractNewRecordState`): Làm phẳng envelope mặc định của Debezium (`before/after/source/op`) thành 1 JSON phẳng chỉ chứa dữ liệu mới, kèm `__op`, `__table`, `__source_ts_ms`. Nếu sau này cần biết giá trị cũ trước khi update (`before`), bỏ 4 dòng `transforms.*`.

Đăng ký connector:
```powershell
curl -X POST -H "Content-Type: application/json" `
  --data "@src/services/debezium/postgres-connector.json" `
  http://localhost:8083/connectors
```
Kiểm tra trạng thái:
```powershell
curl http://localhost:8083/connectors/crossmap-postgres-connector/status
```
Cả `connector.state` và `tasks[0].state` phải là `RUNNING`.

---

### Giai đoạn 4 — Hướng Dẫn Code Cập Nhật Các File Trong CrossMap

*(Chỉ liệt kê bạn cần tự sửa/thêm gì, không sửa trực tiếp vào repo.)*

#### 4.1. [pyproject.toml](file:///C:/Users/Admin/Desktop/duy/CrossMap/pyproject.toml)
Thêm dependency:
- `psycopg[binary]>=3.2.0` (driver PostgreSQL hiện đại, hỗ trợ sync/async).
- `confluent-kafka>=2.6.0` (client Kafka tốc độ cao cho YOLO Worker).
Sau đó chạy `uv sync`.

#### 4.2. Tạo mới `src/services/storage/postgres.py`
Thiết kế 1 class/module repository đọc connection string từ biến môi trường `CROSSMAP_DATABASE_URL` (ví dụ `postgresql://crossmap:pass@localhost:5432/crossmap`). Các hàm cần viết:
1. **`upsert_cameras(conn, cameras: list[CameraRecord]) -> None`**
   - Dùng `executemany` với câu SQL `INSERT INTO cameras (...) VALUES (...) ON CONFLICT (cam_id) DO UPDATE SET title=EXCLUDED.title, ..., updated_at=NOW()`.
   - **Tại sao upsert?** Mỗi lần chạy pipeline đều gọi lại API danh sách camera, upsert giúp tránh lỗi trùng khóa chính và tự cập nhật khi camera đổi tên/góc quay/trạng thái.
2. **`insert_captures(conn, batch_id: str, captures: list[CameraCaptureResult], raw_root: Path) -> list[tuple[int, str]]`**
   - Chuẩn hóa đường dẫn ảnh thành **tương đối**: `Path(capture.image_path).resolve().relative_to(raw_root.resolve()).as_posix()`. (Dùng `as_posix()` để luôn dùng dấu `/` ngay cả trên Windows.)
   - Dùng `INSERT INTO camera_captures (...) VALUES (...) ON CONFLICT (batch_id, cam_id) DO NOTHING RETURNING capture_id, cam_id`.
   - Chạy trong cùng transaction với `upsert_cameras` (gọi `upsert_cameras` trước để không vi phạm khóa ngoại `cam_id`).
3. **`upsert_detection(conn, capture_id: int, payload: dict[str, Any]) -> None`**
   - Dùng `INSERT INTO camera_detections (...) VALUES (...) ON CONFLICT (capture_id) DO UPDATE SET ...`.
   - Dùng `psycopg.types.json.Jsonb(...)` để bọc `vehicle_counts` và `detections`.

#### 4.3. Cập nhật [src/orchestration/client.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/orchestration/client.py) hoặc [src/orchestration/pipeline.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/orchestration/pipeline.py)
- Ngay sau khi `client.capture_batch(...)` hoàn tất (đã lưu xong `raw.jpg` vào đĩa):
  - Nếu có cấu hình `CROSSMAP_DATABASE_URL`: mở connection Postgres → gọi `upsert_cameras(...)` → gọi `insert_captures(...)`.
  - Việc **lưu file ảnh xong trước rồi mới INSERT vào Postgres** rất quan trọng: đảm bảo khi Debezium đẩy event sang Kafka, file `raw.jpg` **đã chắc chắn tồn tại** trên đĩa cho YOLO Worker đọc.
- Tách chế độ chạy (ví dụ biến môi trường `CROSSMAP_INGEST_MODE=db_cdc` vs `local`) để không phá vỡ luồng POC hiện tại khi bạn chưa bật Postgres.

#### 4.4. Tạo mới `src/services/yolo_detector/consumer.py` (YOLO Worker)
Luồng xử lý chuẩn trong vòng lặp consumer:
1. Khởi tạo `Consumer` với `bootstrap.servers`, `group.id="crossmap-yolo-workers"`, **`enable.auto.commit=False`** (rất quan trọng để không mất message nếu worker crash giữa chừng).
2. Subscribe `crossmap.public.camera_captures`.
3. Poll theo micro-batch (ví dụ tối đa 16 message hoặc chờ tối đa 1.0s).
4. Lọc bỏ event không phải tạo/cập nhật (`__op in ("c", "r", "u")`).
5. Với mỗi message:
   - Ghép `raw_path = Path(CROSSMAP_RAW_DIR) / msg["raw_image_path"]`.
   - Nếu file chưa tồn tại (do NFS/volume trễ), retry ngắn vài lần trước khi đẩy vào Dead Letter Topic (`crossmap.detections.dlq`).
6. Gọi `detect_images_batch(...)` trong [src/services/yolo_detector/detector.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/services/yolo_detector/detector.py) để chạy GPU/CPU hiệu quả hơn từng ảnh lẻ.
7. Với mỗi kết quả:
   - Tính `density_level` và `density_score` bằng hàm sẵn có trong [src/orchestration/transformation.py](file:///C:/Users/Admin/Desktop/duy/CrossMap/src/orchestration/transformation.py).
   - *(Tùy chọn)* Ghi vào bảng `camera_detections` và/hoặc produce JSON sang topic `crossmap.detections.v1` với `key = cam_id.encode("utf-8")` để giữ thứ tự theo camera.
8. Chỉ sau khi toàn bộ micro-batch xử lý & lưu/publish thành công mới gọi `consumer.commit(asynchronous=False)`.

---

### Giai đoạn 5 — Các Bước Verify Toàn Tuyến

1. **Verify Postgres:**
   ```powershell
   uv run python -m src.orchestration.pipeline --limit 3
   ```
   ```sql
   SELECT count(*) FROM cameras;
   SELECT capture_id, batch_id, cam_id, raw_image_path FROM camera_captures ORDER BY capture_id DESC LIMIT 5;
   ```
2. **Verify Replication Slot & Debezium lag:**
   ```sql
   SELECT slot_name, active,
          pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS wal_lag
   FROM pg_replication_slots;
   ```
   `active` phải là `true`, `wal_lag` nên nhỏ (vài KB–MB khi bình thường).
3. **Verify Kafka Topics & Message:**
   - Mở Kafka UI hoặc chạy `kafka-console-consumer` đọc từ đầu topic `crossmap.public.camera_captures`.
   - Kiểm tra message JSON có đầy đủ `capture_id`, `batch_id`, `cam_id`, `raw_image_path`, `image_width`, `image_height`, `__op`.
4. **Verify YOLO Worker:**
   - Bật `consumer.py`, kiểm tra file `annotated.jpg` được sinh ra đúng thư mục trong `raw/` và log báo đã commit offset.
   - Thử tắt worker, insert thêm 3 capture mới, bật lại worker → xác nhận worker đọc bù đúng 3 message bị trễ và không xử lý lặp lại message cũ.

---

### Giai đoạn 6 — Lưu Ý Vận Hành Quan Trọng (Production Mindset)

1. **WAL Lag & Chống đầy ổ đĩa Postgres:**
   - Logical replication slot giữ WAL cho tới khi Debezium confirm đã đọc. Luôn đặt `max_slot_wal_keep_size` và có cảnh báo khi `wal_lag` tăng bất thường hoặc `active = false`.
2. **Idempotency (chống trùng lặp):**
   - Debezium + Kafka cung cấp ngữ nghĩa **at-least-once** (có thể gửi trùng khi restart). Do đó mọi bảng đích (`camera_captures`, `camera_detections`) đều phải có `UNIQUE` constraint và dùng `UPSERT`/`ON CONFLICT DO NOTHING`.
3. **Đường dẫn tương đối giữa Host (Windows) và Container (Linux):**
   - Tuyệt đối không lưu `C:\Users\...\raw\...\raw.jpg` vào Postgres. Chỉ lưu `2026-12-16_22-57-52/<cam_folder>/raw.jpg` (dấu `/`). Khi chạy ở Windows thì ghép `Path(raw_root) / rel_path`, trong container Linux thì ghép `Path("/app/raw") / rel_path`.
4. **Race condition giữa File và DB:**
   - Luôn theo thứ tự: **ghi file `raw.jpg` (ghi ra file tạm `.tmp` rồi rename atomic) → sau đó mới `INSERT` vào Postgres**. Nếu làm ngược lại, Kafka có thể báo YOLO Worker đọc ảnh trước khi file ghi xong.
5. **Timestamp & Timezone:**
   - Debezium JSON converter xuất `TIMESTAMPTZ` thành string ISO-8601 UTC hoặc epoch ms/us tùy cấu hình `time.precision.mode`. Khuyến nghị đặt `"time.precision.mode": "isostring"` hoặc parse thống nhất về UTC+7 ở tầng hiển thị.

---

## 4. Kiến Trúc Mở Rộng: Flink → RustFS + Apache Iceberg (Nơi Lưu Catalog Ở Đâu?)

Bạn dự định đưa data từ Kafka qua **Apache Flink**, dùng **RustFS** làm Object Storage (S3-compatible) và **Apache Iceberg** làm Table Format. Đây là kiến trúc Lakehouse rất chuẩn hiện nay.

### 4.1. Vai trò từng thành phần
- **RustFS:** Đóng vai trò **data store (S3-compatible Object Storage)** thay thế MinIO. Nơi đây lưu:
  - Các file dữ liệu bảng Iceberg (`.parquet`), manifest files (`snap-*.avro`), metadata files (`v*.metadata.json`).
  - *(Nâng cấp sau)* Có thể lưu luôn cả ảnh `raw.jpg` / `annotated.jpg` trên bucket riêng (ví dụ `s3://crossmap-images/`) thay vì volume đĩa cục bộ.
- **Apache Iceberg:** Là lớp **Table Format** nằm *trên* RustFS, cung cấp ACID transaction, time travel, hidden partitioning theo ngày/giờ, và schema evolution cho dữ liệu `.parquet`.
- **Apache Flink:** Đọc liên tục từ Kafka topic (`crossmap.public.cameras`, `crossmap.public.camera_captures`, hoặc `crossmap.detections.v1`), transform/join/window và commit theo từng checkpoint thành các snapshot mới trên Iceberg.

### 4.2. Iceberg Catalog NÊN Lưu Ở Đâu?

**Quan trọng:** Iceberg **không** tự quản lý con trỏ phiên bản bảng hiện tại (`current metadata.json`) chỉ bằng file đơn lẻ trên S3 — nó cần một **Catalog** hỗ trợ atomic compare-and-swap (CAS) để nhiều job đọc/ghi không bị đè metadata của nhau.

| Loại Catalog | Lưu thực tế ở đâu? | Ưu / Nhược điểm | Khuyến nghị cho CrossMap |
| :--- | :--- | :--- | :--- |
| **PostgreSQL JDBC Catalog** | Bảng `iceberg_tables`, `iceberg_namespace_properties` trong chính **PostgreSQL** của bạn | **Cực gọn:** không cần dựng thêm service mới, ACID chuẩn, dễ backup. Nhược điểm: ít tính năng bảo mật/phân quyền multi-engine bằng REST | **Tốt nhất cho POC / team nhỏ** (bạn đang có sẵn Postgres!) |
| **Iceberg REST Catalog** (ví dụ **Apache Polaris**, **Lakekeeper**, hoặc `tabulario/iceberg-rest-fixture`) | Service REST riêng, backend của nó vẫn lưu state vào **PostgreSQL** | **Chuẩn công nghiệp hiện nay:** tách biệt engine (Flink, Spark, Trino, DuckDB đều gọi chung HTTP REST), không lộ credential DB xuống Flink job | **Khuyến nghị khi lên staging / production** |
| **Project Nessie** | Service Git-for-Data riêng (backend DB như Postgres/RocksDB) | Có branch/tag/commit cho dữ liệu như Git, tốt cho data versioning phức tạp | Dùng khi bạn thật sự cần branching/PR trên dữ liệu |
| **Hive Metastore (HMS)** | Service Java cũ + backend Postgres/MySQL | Nặng, cồng kềnh, cấu hình phức tạp | Chỉ dùng nếu công ty đã có sẵn hệ sinh thái Hadoop/Hive |
| **Hadoop Catalog** (trực tiếp trên S3/RustFS) | Ghi thẳng file `version-hint.text` lên bucket RustFS | **Không hỗ trợ atomic rename tốt trên S3** → dễ hỏng bảng khi có concurrent write | **Không khuyến nghị** |

> **Tóm gọn:** Với CrossMap hiện tại, **lưu Iceberg Catalog vào PostgreSQL** (trực tiếp qua JDBC Catalog hoặc đứng sau một container **Lakekeeper / Apache Polaris REST Catalog**). Cả dữ liệu bảng (`.parquet`) và file metadata JSON vẫn nằm trên **RustFS**, còn **PostgreSQL chỉ giữ con trỏ** tới file metadata mới nhất của mỗi bảng.

### 4.3. Gợi ý tổ chức bucket trên RustFS
- `s3://crossmap-warehouse/` — Warehouse cho Apache Iceberg (`data/`, `metadata/`).
- `s3://crossmap-images/` *(tùy chọn sau này)* — Lưu `raw.jpg` và `annotated.jpg` thay cho volume `raw/`.
- `s3://crossmap-flink-checkpoints/` — Lưu checkpoint/savepoint của Flink để khôi phục khi restart job.

### 4.4. Hướng dẫn cấu hình Flink SQL ghi vào Iceberg trên RustFS (mẫu tham khảo)

Trong Flink SQL Client hoặc PyFlink (`TableEnvironment`), bạn sẽ khai báo 2 phần:

1. **Nguồn Kafka (Source Table):**
   ```sql
   CREATE TABLE kafka_camera_captures (
       capture_id BIGINT,
       batch_id STRING,
       cam_id STRING,
       folder_name STRING,
       captured_at STRING,
       raw_image_path STRING,
       image_width INT,
       image_height INT,
       byte_size INT
   ) WITH (
       'connector' = 'kafka',
       'topic' = 'crossmap.public.camera_captures',
       'properties.bootstrap.servers' = 'kafka:9092',
       'properties.group.id' = 'flink-iceberg-sink',
       'scan.startup.mode' = 'earliest-offset',
       'format' = 'json',
       'json.ignore-parse-errors' = 'true'
   );
   ```

2. **Iceberg Catalog trỏ về PostgreSQL (JDBC) + RustFS (S3 endpoint):**
   ```sql
   CREATE CATALOG iceberg_catalog WITH (
       'type' = 'iceberg',
       'catalog-type' = 'jdbc',
       'uri' = 'jdbc:postgresql://postgres:5432/crossmap',
       'jdbc.user' = 'iceberg_user',
       'jdbc.password' = 'iceberg_pass',
       'warehouse' = 's3://crossmap-warehouse/',
       'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO',
       's3.endpoint' = 'http://rustfs:9000',
       's3.access-key-id' = 'YOUR_RUSTFS_ACCESS_KEY',
       's3.secret-access-key' = 'YOUR_RUSTFS_SECRET_KEY',
       's3.path-style-access' = 'true'
   );
   ```
   *(Lưu ý quan trọng khi dùng RustFS/MinIO: bắt buộc bật `'s3.path-style-access' = 'true'` để SDK không tự ghép bucket thành subdomain `crossmap-warehouse.rustfs:9000`.)*

3. **Tạo bảng Iceberg & stream dữ liệu vào (bắt buộc bật Flink checkpointing!):**
   - Trong Flink, Iceberg chỉ commit file Parquet thành snapshot mới **khi checkpoint hoàn tất**. Nếu quên bật `execution.checkpointing.interval` (ví dụ `30s`), bảng sẽ mãi trống dù job đang chạy.
   ```sql
   SET 'execution.checkpointing.interval' = '30s';

   CREATE TABLE IF NOT EXISTS iceberg_catalog.crossmap.camera_captures (
       capture_id BIGINT,
       batch_id STRING,
       cam_id STRING,
       folder_name STRING,
       captured_at STRING,
       raw_image_path STRING,
       image_width INT,
       image_height INT,
       byte_size INT,
       PRIMARY KEY (capture_id) NOT ENFORCED
   ) WITH (
       'format-version' = '2',
       'write.upsert.enabled' = 'true'
   );

   INSERT INTO iceberg_catalog.crossmap.camera_captures
   SELECT
       capture_id,
       batch_id,
       cam_id,
       folder_name,
       captured_at,
       raw_image_path,
       image_width,
       image_height,
       byte_size
   FROM kafka_camera_captures;
   ```
   *(Để chạy được đoạn SQL trên trong Flink, bạn cần chép đúng các JAR tương ứng vào thư mục `lib/` của Flink: `flink-sql-connector-kafka`, `iceberg-flink-runtime`, `iceberg-aws-bundle`, và `postgresql` JDBC driver.)*
