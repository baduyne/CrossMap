# Hướng Dẫn & Nguyên Lý: Tự Viết Script Tạo Bảng Khi Container PostgreSQL Khởi Động

> **Phạm vi tài liệu:** Chỉ giải thích nguyên lý và hướng dẫn từng bước để bạn **tự viết và tự cấu hình**. Không tự động sửa mã nguồn hay `docker-compose.yaml`.

---

## 1. Nguyên Lý Hoạt Động Của `/docker-entrypoint-initdb.d/`

Image Docker chính thức của **PostgreSQL** (`postgres:16`, `postgres:15`, ...) có sẵn một script khởi động tên là `docker-entrypoint.sh`. Khi container bật lên, nó chạy theo thứ tự sau:

1. **Kiểm tra thư mục dữ liệu (`PGDATA`, mặc định `/var/lib/postgresql/data`)**:
   - **Nếu thư mục TRỐNG** (lần đầu tiên chạy với volume mới):
     - Khởi tạo database cluster (`initdb`).
     - Tạo database `POSTGRES_DB` và superuser `POSTGRES_USER` với mật khẩu `POSTGRES_PASSWORD`.
     - Bật tạm Postgres nội bộ (chỉ nghe qua Unix socket).
     - Quét thư mục **`/docker-entrypoint-initdb.d/`** và chạy tất cả file hợp lệ theo **thứ tự bảng chữ cái (alphabet)**.
     - Tắt bản tạm và bật Postgres chính thức nhận kết nối TCP cổng `5432`.
   - **Nếu thư mục ĐÃ CÓ DỮ LIỆU** (các lần `docker compose restart` hoặc `up` sau đó):
     - **BỎ QUA hoàn toàn** `/docker-entrypoint-initdb.d/` và vào thẳng bước chạy Postgres chính thức.
     - *(Lý do: tránh vô tình ghi đè/xóa/chạy lại script khởi tạo lên database đang có dữ liệu thật.)*

### Các loại file được hỗ trợ trong `/docker-entrypoint-initdb.d/`
- **`*.sql`**: chạy bằng `psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"`. Gặp 1 câu lỗi là **dừng ngay và fail container**.
- **`*.sql.gz`**: tự giải nén rồi chạy như `.sql`.
- **`*.sh`**:
  - Nếu file có quyền thực thi (`chmod +x`), entrypoint chạy trực tiếp bằng bash (phù hợp khi bạn cần đọc biến môi trường như `$DEBEZIUM_PASSWORD`).
  - Nếu không có quyền thực thi, entrypoint sẽ `source` nó.

### Quy tắc đặt tên theo thứ tự
Vì script chạy theo alphabet, hãy đánh số đầu tên file:
- `01_roles.sql` (hoặc `01_roles.sh`) — tạo role/user (ví dụ `debezium`)
- `02_tables.sql` — tạo bảng, khóa ngoại, index
- `03_publication.sql` — tạo `PUBLICATION` cho Debezium (phải chạy **sau** khi bảng đã tồn tại)

*(Bạn cũng có thể gom cả 3 vào 1 file duy nhất `01_init.sql` miễn là giữ đúng thứ tự trên.)*

---

## 2. Nguyên Tắc Viết Script Tạo Bảng Đúng Chuẩn

1. **Đúng thứ tự phụ thuộc (Dependency Order):**
   - Tạo **role/user** trước khi `GRANT`.
   - Tạo **bảng cha** (`cameras`) trước **bảng con** (`camera_captures`) có `REFERENCES cameras(cam_id)`.
   - Tạo **bảng** trước khi tạo `INDEX`, `GRANT SELECT ON ALL TABLES` và `CREATE PUBLICATION`.
2. **Idempotent (chạy lại nhiều lần không lỗi):**
   - Bảng: luôn dùng `CREATE TABLE IF NOT EXISTS ...`.
   - Index: luôn dùng `CREATE INDEX IF NOT EXISTS ...`.
   - Role & Publication (PostgreSQL không có `IF NOT EXISTS` trực tiếp cho `CREATE ROLE` / `CREATE PUBLICATION`): bọc trong khối `DO $$ BEGIN IF NOT EXISTS (...) THEN ... END IF; END $$;`.
3. **Dùng biến môi trường khi không muốn hardcode mật khẩu trong `.sql`:**
   - File `.sql` thuần **không** tự đọc biến môi trường Docker.
   - Nếu muốn truyền `DEBEZIUM_PASSWORD` từ `.env` / `docker-compose.yaml`, hãy viết một file `.sh` gọi `psql` với `-v pwd="$DEBEZIUM_PASSWORD"` hoặc heredoc `<<EOSQL`.
4. **Mount chế độ chỉ đọc (`:ro`):**
   - Khi mount thư mục/file script vào `/docker-entrypoint-initdb.d/`, luôn thêm `:ro` (read-only) để đảm bảo container không sửa ngược file trên máy host.
5. **Line ending trên Windows:**
   - Nếu viết file `.sh` trên Windows (CRLF `\r\n`), Linux bên trong container có thể báo lỗi `/bin/bash^M: bad interpreter`. Hãy đổi line ending sang **LF (`\n`)** trong VS Code trước khi chạy.

---

## 3. Khung Thực Hành Để Bạn Tự Làm (Step-by-Step)

### Bước 1 — Tạo thư mục chứa script
Tự tạo thư mục (ví dụ `infra/postgres/init/`) và đặt các file theo thứ tự:
- `01_roles.sh` (tùy chọn nếu muốn đọc mật khẩu từ env) hoặc `01_schema.sql`.

### Bước 2 — Thiết kế nội dung file SQL theo đúng 4 khối

1. **Khối 1 — Kiểm tra & tạo role Debezium:**
   - PostgreSQL không có cú pháp `CREATE ROLE IF NOT EXISTS`, nên bạn phải bọc trong khối `DO $$ ... END $$;` và tự truy vấn bảng hệ thống **`pg_roles`**:
     ```sql
     DO $$
     BEGIN
         IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'debezium') THEN
             CREATE ROLE debezium WITH LOGIN REPLICATION PASSWORD 'debezium_pass';
         END IF;
     END
     $$;

     GRANT CONNECT ON DATABASE crossmap TO debezium;
     GRANT USAGE ON SCHEMA public TO debezium;
     ```
   - **Giải thích từng dòng:**
     - `SELECT 1 FROM pg_roles WHERE rolname = 'debezium'`: kiểm tra trong catalog nội bộ của Postgres xem user `debezium` đã tồn tại chưa.
     - `IF NOT EXISTS (...) THEN ... END IF;`: chỉ chạy `CREATE ROLE` khi chưa có (giúp script chạy lại nhiều lần không báo lỗi `role already exists`).
     - `LOGIN`: cho phép đăng nhập.
     - `REPLICATION`: bắt buộc để Debezium mở luồng đọc logical WAL.
     - `GRANT CONNECT` + `GRANT USAGE ON SCHEMA public`: cho phép kết nối vào DB `crossmap` và nhìn thấy schema `public`.
   - **Cách tự kiểm tra sau khi container chạy:**
     ```powershell
     docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SELECT rolname, rolcanlogin, rolreplication FROM pg_roles WHERE rolname = 'debezium';"
     ```
     Kết quả đúng phải thấy `rolcanlogin = t` và `rolreplication = t`.

2. **Khối 2 — Tạo bảng:**
   - Bảng `cameras`: khóa chính `cam_id TEXT PRIMARY KEY`, các cột thông tin tĩnh + `lat/lng DOUBLE PRECISION` + `updated_at TIMESTAMPTZ`.
   - Bảng `camera_captures`: khóa chính `capture_id BIGSERIAL`, khóa ngoại `cam_id REFERENCES cameras(cam_id)`, `UNIQUE (batch_id, cam_id)` để chống trùng batch.
   - Bảng `camera_detections`: khóa chính `detection_id BIGSERIAL`, `capture_id UNIQUE REFERENCES camera_captures(capture_id)`, dùng `JSONB` cho `vehicle_counts` và `detections`.
   - **Cách tự kiểm tra sau khi container chạy:**
     ```powershell
     docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "\dt" -c "\d camera_captures"
     ```

3. **Khối 3 — Tạo index & cấp quyền đọc bảng:**
   - Tạo index theo cột hay query (`batch_id`, `cam_id`, `processed_at`).
   - Cấp quyền đọc cho role `debezium`:
     ```sql
     GRANT SELECT ON ALL TABLES IN SCHEMA public TO debezium;
     ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO debezium;
     ```
   - `ALTER DEFAULT PRIVILEGES` giúp mọi bảng bạn tạo thêm sau này vẫn tự cấp quyền `SELECT` cho `debezium`.
   - **Cách tự kiểm tra:**
     ```powershell
     docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SELECT table_name, privilege_type FROM information_schema.role_table_grants WHERE grantee = 'debezium';"
     ```

4. **Khối 4 — Kiểm tra & tạo Publication cho Debezium:**
   - Giống `CREATE ROLE`, PostgreSQL không có `CREATE PUBLICATION IF NOT EXISTS`, nên bạn kiểm tra qua bảng hệ thống **`pg_publication`**:
     ```sql
     DO $$
     BEGIN
         IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'crossmap_pub') THEN
             CREATE PUBLICATION crossmap_pub
                 FOR TABLE cameras, camera_captures, camera_detections;
         END IF;
     END
     $$;
     ```
   - **Cách tự kiểm tra:**
     ```powershell
     docker exec -it crossmap-postgres psql -U crossmap -d crossmap -c "SELECT pubname, tablename FROM pg_publication_tables WHERE pubname = 'crossmap_pub';"
     ```
     Phải thấy đủ 3 bảng `cameras`, `camera_captures`, `camera_detections`.

### Bước 3 — Mount vào `docker-compose.yaml`
Trong service `postgres`, dưới mục `volumes`, bạn có 2 cách mount:
- **Mount 1 file:**
  `./duong-dan/01_init.sql:/docker-entrypoint-initdb.d/01_init.sql:ro`
- **Mount cả thư mục (gọn hơn khi có nhiều file `01_`, `02_`, `03_`):**
  `./duong-dan/init:/docker-entrypoint-initdb.d:ro`

*(Lưu ý: nếu dùng `01_roles.sh` đọc biến môi trường, nhớ khai báo thêm biến đó trong mục `environment` của service `postgres`.)*

### Bước 4 — Chạy và kiểm tra bằng log
1. Khởi động:
   ```powershell
   docker compose up -d
   ```
2. Xem log để **chắc chắn script đã được gọi** (bạn sẽ thấy dòng `running /docker-entrypoint-initdb.d/01_...`):
   ```powershell
   docker logs crossmap-postgres
   ```
   Nếu thấy dòng `PostgreSQL Database directory appears to contain a database; Skipping initialization` nghĩa là **volume cũ đã có data** nên Docker bỏ qua script.
3. Kết nối vào DB để verify:
   ```powershell
   docker exec -it crossmap-postgres psql -U <user> -d <db> -c "\dt" -c "\du" -c "SELECT pubname, tablename FROM pg_publication_tables;"
   ```

---

## 4. Khi Sửa Script Sau Này Thì Chạy Lại Thế Nào?

| Môi trường | Cách xử lý | Ghi chú |
| :--- | :--- | :--- |
| **Local / Dev (chấp nhận mất data test)** | `docker compose down -v` rồi `docker compose up -d` | `-v` xóa volume cũ để `PGDATA` trống, nhờ đó `docker-entrypoint-initdb.d/` chạy lại từ đầu |
| **Đã có dữ liệu quan trọng / Production** | **Không** dùng `down -v`. Chạy file `.sql` thủ công qua `psql` hoặc dùng công cụ migration (`Alembic`, `Flyway`, `Liquibase`) | Đảm bảo lịch sử phiên bản schema (`schema_version`) rõ ràng và không mất data |

---

## 5. Lỗi Thường Gặp Khi Mới Làm

1. **Sửa file `.sql` nhưng `docker compose up -d` không thấy bảng mới:**
   → Do volume cũ đã khởi tạo rồi nên `/docker-entrypoint-initdb.d/` bị bỏ qua. Kiểm tra `docker logs` sẽ thấy thông báo *Skipping initialization*.
2. **Script `.sh` báo lỗi `not found` hoặc `bad interpreter` trên Windows:**
   → Đổi line ending file `.sh` từ `CRLF` sang `LF`.
3. **Container tắt ngay sau khi bật:**
   → Do có lỗi cú pháp SQL (entrypoint chạy `ON_ERROR_STOP=1`). Mở `docker logs crossmap-postgres` đọc đúng dòng lỗi để sửa.
4. **Tạo `PUBLICATION` trước khi tạo bảng:**
   → Báo lỗi `relation "..." does not exist`. Luôn để lệnh `CREATE PUBLICATION` ở cuối cùng.
