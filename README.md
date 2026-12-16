# CrossMap POC

Hệ thống **CrossMap POC** thu thập ảnh chụp tức thời từ cổng camera giao thông TP.HCM (`giaothong.hochiminhcity.gov.vn`), nhận diện người tham gia giao thông (`person`) và phương tiện (`motorcycle`, `car`, `bus`, `truck`, `bicycle`) bằng mô hình **YOLO**, lưu trữ dữ liệu thô có cấu trúc theo từng đợt chụp, và trực quan hóa mật độ lên bản đồ web Leaflet thông qua **FastAPI**.

---

## 1. Cấu Trúc Thư Mục

```text
CrossMap/
├── docs/
│   ├── api_source_research.md     # Khảo sát API nguồn & cơ chế AjaxPro/Snapshot
│   ├── plan.md                    # Kế hoạch kiến trúc & luồng dữ liệu POC
│   └── edge_cases_and_audit.md    # Danh sách edge cases & báo cáo kiểm toán mã nguồn
├── raw/                           # Tự tạo khi chạy pipeline
│   └── <YYYY-MM-DD_HH-MM-SS>/
│       └── <cam_id>_<slug_location>/
│           ├── raw.jpg            # Ảnh snapshot gốc từ camera
│           ├── annotated.jpg      # Ảnh đã vẽ bounding box YOLO
│           └── metadata.json      # Tọa độ, số lượng người/phương tiện, detections
├── src/
│   ├── services/                  # Tầng dịch vụ độc lập & container Docker
│   │   ├── docker-compose.yml     # Khởi chạy camera-ingestor, yolo-detector, web-app
│   │   ├── container_client.py    # Giao tiếp Docker CLI & HTTP endpoints
│   │   ├── camera_ingestor/       # Fetcher AjaxPro + Snapshot API + FastAPI server
│   │   └── yolo_detector/         # YOLO inference + vẽ nhãn + FastAPI server
│   ├── orchestration/             # Điều phối pipeline & biến đổi tọa độ
│   │   ├── client.py              # CrossMapServiceClient (chế độ local / container)
│   │   ├── transformation.py      # Validate tọa độ TP.HCM, mật độ, CameraPerspectiveTransform
│   │   └── pipeline.py            # Chạy trọn vòng Fetch -> Raw -> YOLO -> Map Payload
│   └── app/                       # Web App FastAPI + Frontend Leaflet
│       ├── main.py                # API routes & phục vụ giao diện bản đồ
│       ├── schemas.py             # Pydantic v2 schemas
│       └── static/                # HTML, CSS, JS bản đồ TP.HCM
├── pyproject.toml                 # Khai báo thư viện quản lý bằng uv
└── README.md
```

---

## 2. Cài Đặt Môi Trường (`uv`)

Yêu cầu Python `>=3.11,<3.14` và `uv`.

```powershell
uv sync
```

Nếu cần dùng fallback Playwright trong trường hợp WAF cổng giao thông thay đổi chính sách cookie:

```powershell
uv run playwright install chromium
```

---

## 3. Chạy Pipeline Qua CLI

Chạy thu thập ảnh cho 8 camera hoạt động tại TP.HCM, chạy YOLO (`yolo11n.pt` mặc định) và lưu vào `raw/`:

```powershell
uv run python -m src.orchestration.pipeline --limit 8
```

Các tùy chọn bổ sung:

- `--limit 12`: số lượng camera cần chụp và phân tích.
- `--district "Quận 1"`: lọc camera theo quận/huyện.
- `--search-key "Nguyễn Thị Minh Khai"`: tìm theo tên giao lộ.
- `--mode local|container`: chọn chạy in-process (`local`) hoặc gọi microservice container (`container`).
- `--model yolo11n.pt`: chỉ định trọng số YOLO (hoặc biến môi trường `CROSSMAP_YOLO_MODEL`).
- `--conf 0.25`: ngưỡng tin cậy phát hiện đối tượng.

---

## 4. Khởi Chạy Giao Diện Web FastAPI Trong VS Code

```powershell
uv run uvicorn src.app.main:app --reload --port 8000
```

Sau đó mở trình duyệt (hoặc tab Port Forward trong VS Code) tại:

- Giao diện bản đồ: `http://127.0.0.1:8000`
- Tài liệu Swagger API: `http://127.0.0.1:8000/docs`

### Các Endpoint Chính

| Method | Đường dẫn | Mô tả |
| :--- | :--- | :--- |
| `GET` | `/` | Trang dashboard bản đồ TP.HCM (Leaflet + Dark/Positron/OSM) |
| `GET` | `/api/health` | Kiểm tra trạng thái hệ thống, chế độ chạy và Docker/container |
| `GET` | `/api/cameras` | Lấy danh sách camera trực tiếp từ cổng giao thông TP.HCM |
| `GET` | `/api/batches` | Liệt kê các đợt chụp đã lưu trong `raw/` |
| `GET` | `/api/map-data` | Trả về dữ liệu bản đồ đã transform của batch mới nhất hoặc theo `batch_id` |
| `POST` | `/api/pipeline/run` | Kích hoạt thu thập ảnh mới, chạy YOLO và cập nhật bản đồ |

---

## 5. Triển Khai Microservice Bằng Docker (`src/services/`)

Hệ thống hỗ trợ tách 3 container độc lập (`camera-ingestor` cổng `8001`, `yolo-detector` cổng `8002`, `web-app` cổng `8000`) chia sẻ volume `raw/`:

```powershell
docker compose -f src/services/docker-compose.yml up -d --build
```

Xem trạng thái container:

```powershell
docker compose -f src/services/docker-compose.yml ps
```

Dừng các container:

```powershell
docker compose -f src/services/docker-compose.yml down
```

Khi chạy `web-app` ở chế độ kết nối sang container (`CROSSMAP_SERVICE_MODE=container`), `CrossMapServiceClient` tự động gọi HTTP sang `camera-ingestor` và `yolo-detector` thay vì chạy in-process.
