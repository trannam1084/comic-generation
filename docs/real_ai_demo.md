# Chạy Comic Generation với ảnh AI thật (experimental)

> **Trạng thái:** Tích hợp code Qwen → validation/repair → PromptBuilder → SDXL → ComicRenderer → Gradio đã được nối trên nhánh tính năng. **Chưa có GPU end-to-end run được kiểm chứng cho nhánh này**; không ghi là release hoặc demo AI thật đã nghiệm thu. CPU tests không xác nhận chất lượng hình ảnh.

## Chọn đúng chế độ

- `python app.py --demo`: CPU, một truyện Thỏ/Rùa theo fixture, bốn ảnh mock có số thứ tự. Dùng để kiểm tra UI và luồng render; **không sinh tranh thật**.
- `python app.py --real --story-device cuda:0 --image-device cuda:1`: Qwen2.5-3B-Instruct sinh Storyboard cho một summary tiếng Việt mới; nếu validation có hard errors, Bounded Repair thử lại tối đa hai lần; PromptBuilder tạo bốn prompts; SDXL vẽ bốn ảnh trên GPU thứ hai; Renderer ghép thành PNG. **Không fallback sang mock** khi phát sinh lỗi.

## Xem comic thật đã sinh trước trên laptop không có GPU

Sao chép **PNG thật được phép sử dụng** từ những lần thực nghiệm SDXL đã kiểm tra vào các thư mục sau (không tự tạo ảnh hoặc đưa private evidence lên GitHub public):

```text
outputs/offline_previews/
  story_013/comic.png
  story_027/comic.png
```

Cài dependencies UI (`pip install -r requirements-ui.txt`) rồi chạy:

```bash
python app.py --offline --offline-dir outputs/offline_previews --port 7860
```

Giao diện liệt kê các thư mục truyện có `comic.png` hợp lệ để xem và tải. Nó **không gọi Qwen/SDXL và không sinh mới**. Nếu không có file ảnh thật, chương trình sẽ báo lỗi thay vì hiện các ô màu mock. Không tự đưa truyện minh họa mới vào repo nếu thiếu license hoặc provenance.

## GPU và thư viện

Chế độ real hiện yêu cầu **hai GPU CUDA riêng**. GPU 0 dùng Qwen; GPU 1 dùng SDXL. Không dùng một GPU cho cả hai cho tới khi có cơ chế offload được kiểm thử. Nhóm đã dùng Kaggle với hai Tesla T4; môi trường Kaggle thay đổi theo session và cần xác minh GPU, quota, license, versions trước mỗi lần thực nghiệm.

Từ repository root trong phiên Kaggle có GPU:
```bash
python -m pip install -r requirements-ui.txt
python -m pip install -r requirements-image.txt
python -m pip check
python -c "import torch; print(torch.cuda.is_available(), torch.cuda.device_count())"
python app.py --real --story-device cuda:0 --image-device cuda:1 --port 7860
```

`requirements-image.txt` **không** khóa PyTorch/Transformers/Diffusers. Phải dùng wheel tương thích CUDA đang có trên Kaggle; không tự động thay đổi môi trường để vượt lỗi. Cần có quyền tải weights theo license Qwen Research và SDXL/OpenRAIL++. Không commit token, weights hay cache. Qwen revision `aa8e72537993ba99e69dfaafa59ed015b17504d1`; SDXL revision `f70ad5bce436c640d23fc02cd0a6ccc787280b6e`.

Gradio mặc định phục vụ local tại `127.0.0.1:7860`, **không** bật public share. Trên Kaggle, cần cấu hình cách truy cập giao diện được Kaggle cho phép (ví dụ notebook proxy); không mặc định rằng truy cập localhost từ laptop bên ngoài Kaggle sẽ hoạt động. Chỉ chia sẻ output sau khi kiểm tra quyền sử dụng và nội dung.

## Kiểm chứng bắt buộc trước khi bảo vệ

1. Checkout **commit đã duyệt** trên nhánh này; chạy `python -m pytest -q` với Python 3.12 cho CPU contracts; ghi SHA, exit status và log. Đây là kiểm thử phần mềm, không phải GPU.
2. Chạy `python app.py --demo` trên laptop; chọn truyện Thỏ/Rùa, kiểm tra 4 ảnh mock/caption và PNG 2×2; ảnh mock không có nhân vật là bình thường.
3. Trong môi trường hai GPU đã được nhóm phê duyệt, chạy **một** input tiếng Việt độc lập, chưa dùng trong mock fixture; lưu Storyboard, 4 prompts, 4 ảnh, comic PNG, phiên bản thư viện, seed, VRAM, latency và mã commit. Kiểm tra `backend=sdxl` ở từng ảnh. **Không coi kết quả là PASS trước khi xem file thực tế**.
4. Thử một input khác và đường lỗi (sai model/cuda hoặc thiếu CUDA); phải báo lỗi, không tạo PNG mock giả thành công.
5. Đánh giá thủ công bám sát sự kiện, tên nhân vật, bố cục và tính nhất quán; giữ riêng những cảnh chưa đạt. Test split và bảng nhãn private không commit vào repo công khai.
6. Trước buổi trình diễn, chuẩn bị PNG đã sinh **thật** và screenshot offline làm phương án dự phòng, ghi nguồn GPU và thời điểm tạo rõ ràng.

## Giới hạn

- Chưa có offload, automatic model cleanup hay inference queue đa người; Gradio giới hạn tối đa một yêu cầu generation đồng thời.
- Không bảo đảm tránh OOM trên mọi cấu hình hai GPU; model được lazy-load khi lần đầu generate và giữ trong session.
- Không hỗ trợ tùy chọn `--real` trên laptop CPU hoặc môi trường chỉ có một GPU.
- Structural acceptance chỉ chứng minh JSON/schema/summary match, không chứng minh story semantics đúng.
- Không ghi nhận benchmark hay xác nhận chất lượng GPU từ CPU tests. Xem thêm [docs/image_generation.md](image_generation.md) và [docs/kaggle_workflow.md](kaggle_workflow.md).
