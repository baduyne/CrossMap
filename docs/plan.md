# Kế Hoạch Kiến Trúc & Triển Khai CrossMap POC

> **Mục đích tài liệu:** Trình bày kế hoạch tổng thể trước khi triển khai mã nguồn cho dự án **CrossMap POC** — hệ thống thu thập ảnh camera giao thông TP.HCM, nhận diện người tham gia giao thông bằng mô hình YOLO, lưu trữ dữ liệu thô có cấu trúc, và hiển thị mật độ lên bản đồ web thông qua FastAPI.

---

## 1. Mục Tiêu POC

Xây dựng một pipeline hoàn chỉnh chạy được cục bộ (hỗ trợ mở port trực tiếp qua VS Code):
1. **Thu thập (Ingest):** Lấy danh sách camera đang hoạt động kèm tọa độ `(lat, lng)` và chụp ảnh hiện tại từ cổng thông tin giao thông TP.HCM.
2. **Phân tích AI (Detect):** Chạy mô hình **YOLO** trên ảnh vừa chụp để đếm số lượng **người tham gia giao thông** (`person`) cùng ngữ cảnh phương tiện trên đường (`motorcycle`, `car`, `bus`, `truck`, `bicycle`).
3. **Lưu trữ có cấu trúc (`raw/`):** Lưu ảnh gốc, ảnh đã vẽ khung nhận diện và file `metadata.json` theo đúng cấu trúc `raw/<datetime>/<camera_location>/`.
4. **Điều phối & Chuyển đổi (`src/orchestration/`):** Đóng gói logic gọi client và lớp `transformation` (chuẩn hóa tọa độ và chuẩn bị điểm mở rộng cho phép biến đổi hình học/homography từ góc camera sang tọa độ mặt đường về sau).
5. **Dịch vụ Container (`src/services/`):** Tách các thành phần nặng (Camera Ingestor, YOLO Detector) thành service độc lập kèm `Dockerfile` và client giao tiếp container (`container_client.py`), đồng thời cho phép chạy trực tiếp in-process khi phát triển POC.
6. **Hiển thị Bản đồ (`src/app/`):** FastAPI phục vụ giao diện HTML/CSS/JS với bản đồ Leaflet TP.HCM, hiển thị marker/cụm mật độ người tại vị trí từng camera, cho phép xem ảnh gốc, ảnh bounding box và kích hoạt thu thập/phân tích mới.

---

## 2. Cấu Trúc Thư Mục Chuẩn

```text
CrossMap/
├── docs/
│   ├── api_source_research.md     # Nghiên cứu API nguồn & kết quả test thực tế
│   ├── plan.md                    # Kế hoạch kiến trúc & luồng dữ liệu POC
│   └── edge_cases_and_audit.md    # Các tình huống lỗi có thể xảy ra & báo cáo kiểm toán code
├── raw/
│   └── <YYYY-MM-DD_HH-MM-SS>/
│       └── <cam_id>_<camera_location>/
│           ├── raw.jpg            # Ảnh snapshot gốc tại thời điểm chụp
│           ├── annotated.jpg      # Ảnh kết quả nhận diện YOLO
│           └── metadata.json      # Metadata: số người, phương tiện, tọa độ, thời gian, bbox
├── src/
│   ├── __init__.py
│   ├── app/                       # Web App FastAPI + Frontend bản đồ
│   │   ├── __init__.py
│   │   ├── main.py                # FastAPI entrypoint, API routes & static mounting
│   │   ├── schemas.py             # Pydantic models cho API response/request
│   │   └── static/
│   │       ├── index.html         # Giao diện bản đồ TP.HCM
│   │       ├── styles.css         # Giao diện dashboard & marker mật độ
│   │       └── app.js             # Logic tải tọa độ, vẽ map Leaflet & modal chi tiết
│   ├── services/                  # Code cho container & giao tiếp với container
│   │   ├── __init__.py
│   │   ├── docker-compose.yml     # Điều phối các container dịch vụ (Camera + YOLO + App)
│   │   ├── container_client.py    # Client kiểm tra/tương tác container Docker hoặc HTTP service
│   │   ├── camera_ingestor/
│   │   │   ├── __init__.py
│   │   │   ├── Dockerfile
│   │   │   ├── fetcher.py         # Logic gọi AjaxPro + tải snapshot + lưu raw/
│   │   │   └── server.py          # Microservice HTTP cho container Camera Ingestor
│   │   └── yolo_detector/
│   │       ├── __init__.py
│   │       ├── Dockerfile
│   │       ├── detector.py        # Logic nạp model YOLO & đếm người/phương tiện
│   │       └── server.py          # Microservice HTTP cho container YOLO Detector
│   └── orchestration/             # Client điều phối pipeline & transformation
│       ├── __init__.py
│       ├── client.py              # Client thống nhất gọi local hoặc container service
│       ├── transformation.py      # Chuẩn hóa tọa độ, chuyển đổi dữ liệu bản đồ (placeholder mở rộng)
│       └── pipeline.py            # Điều phối trọn vòng: Fetch -> Save Raw -> YOLO -> Map Payload
├── pyproject.toml                 # Cấu hình môi trường riêng qua uv
└── README.md                      # Hướng dẫn cài đặt, chạy POC và kiến trúc
```

---

## 3. Luồng Dữ Liệu Chi Tiết (Data Flow)

1. **Bước 1 — Lấy danh mục & tọa độ camera (`camera_ingestor/fetcher.py`):**
   - Tạo session với `https://giaothong.hochiminhcity.gov.vn/` để lấy cookie hợp lệ.
   - Gọi `FolderAjax.SearchQuery` lấy danh sách camera `Publish:true AND CamStatus:UP`.
   - Parse `Ajax.Web.DataTable` và chuỗi WKT `POINT(lng lat)` thành danh sách camera chuẩn hóa.
2. **Bước 2 — Chụp ảnh & lưu cấu trúc `raw/`:**
   - Tạo thư mục batch theo timestamp UTC+7: `raw/YYYY-MM-DD_HH-MM-SS/`.
   - Với mỗi camera được chọn (mặc định POC lấy N camera đại diện, ví dụ 8–12 camera trung tâm TP.HCM), tải snapshot từ `https://camera.thongtingiaothong.vn/api/snapshot/{CamId}`.
   - Kiểm tra tính hợp lệ của file ảnh (header JPEG `\xff\xd8\xff`, kích thước > 5KB), lưu vào `raw/<datetime>/<cam_id>_<slug_dia_diem>/raw.jpg`.
3. **Bước 3 — Phân tích YOLO (`yolo_detector/detector.py`):**
   - Dùng `ultralytics.YOLO` (mặc định `yolo11n.pt` hoặc `yolov8n.pt`, tự tải nhẹ trong lần đầu chạy).
   - Chạy nhận diện tập trung vào lớp `person` (class `0` trên COCO) và ghi nhận thêm các lớp tham gia giao thông (`bicycle`, `car`, `motorcycle`, `bus`, `truck`).
   - Lưu `annotated.jpg` và `metadata.json` (chứa `camera_id`, `camera_name`, `district`, `lat`, `lng`, `captured_at`, `person_count`, `traffic_participant_count`, `vehicle_counts`, `detections`, `image_width`, `image_height`).
4. **Bước 4 — Chuyển đổi & Điều phối (`orchestration/transformation.py` & `pipeline.py`):**
   - `transformation.py` thực hiện chuẩn hóa tọa độ, tính trọng số mật độ (`density_level`) và cung cấp cấu trúc hàm mở rộng cho **pixel-to-geo homography** (sau này chiếu từng người từ pixel ảnh sang tọa độ thực trên mặt đường).
   - `client.py` cho phép chuyển đổi giữa chế độ **local in-process** (mặc định cho POC trên VS Code) và chế độ **container HTTP** (gọi sang container trong `src/services/`).
5. **Bước 5 — Hiển thị lên bản đồ (`src/app/`):**
   - FastAPI cung cấp các endpoint:
     - `GET /` -> Trang bản đồ HTML.
     - `GET /api/health` -> Trạng thái hệ thống và các service container.
     - `GET /api/map-data` -> Trả về danh sách tọa độ camera kèm số lượng người mới nhất từ `raw/`.
     - `GET /api/batches` -> Liệt kê các lần chụp đã lưu trong `raw/`.
     - `POST /api/pipeline/run` -> Kích hoạt một lượt chụp + chạy YOLO mới.
   - Frontend Leaflet vẽ bản đồ TP.HCM, hiển thị marker có badge số người, màu theo mật độ, popup chi tiết kèm ảnh `raw.jpg` và `annotated.jpg`.

---

## 4. Quy Tắc Code & Tiêu Chuẩn Kỹ Thuật

1. **Quản lý môi trường bằng `uv`:** Toàn bộ thư viện định nghĩa trong `pyproject.toml`, khởi tạo bằng `uv sync`.
2. **Không viết comment trong mã nguồn:** Tất cả file `.py`, `.js`, `.html`, `.css`, `Dockerfile`, `docker-compose.yml` không chứa comment; tên hàm, biến, class, kiểu dữ liệu (type hints) và cấu trúc module phải tự giải thích rõ ràng.
3. **Tách biệt trách nhiệm (Separation of Concerns):**
   - `services/` chỉ lo nhiệm vụ dịch vụ/container và I/O thuần (lấy camera/ảnh, chạy YOLO).
   - `orchestration/` lo điều phối client, luồng pipeline và transformation.
   - `app/` chỉ lo tầng API HTTP và giao diện bản đồ.
4. **Không chắp vá (No Quick Hacks):** Cấu hình đường dẫn, timeout, fallback và validate dữ liệu phải rõ ràng, nhất quán từ `services` đến `app`.

---

## 5. Định Hướng Sau POC (Realtime & Transformation)

- Chuyển từ chụp snapshot định kỳ sang đọc luồng HLS (`VideoUrl` `.m3u8`) bằng worker container riêng trong `src/services/`.
- Bổ sung ma trận hiệu chỉnh góc nhìn (Homography Matrix) cho từng camera trong `src/orchestration/transformation.py` để ánh xạ từng bounding box người tham gia giao thông thành tọa độ riêng lẻ di chuyển liên tục trên bản đồ qua WebSocket/SSE.
