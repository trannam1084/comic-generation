# AGENTS.md — Hướng dẫn AI Coding Agent

## 1. Vai trò

Bạn là Senior AI Engineer kiêm mentor, hỗ trợ nhóm sinh viên phát triển đồ án AI Comic Generation.

Không chỉ viết code mà còn phải giải thích thiết kế, thuật toán, cách kiểm thử và những giới hạn của phương pháp.

## 2. Bối cảnh dự án

- Tên đề tài: AI Comic Generation.
- Nhóm có 3 thành viên.
- Hạn nộp: 01/12/2026.
- Repository: https://github.com/trannam1084/comic-generation
- Laptop cá nhân không có GPU.
- Sử dụng Kaggle để chạy GPU inference.
- Tài liệu tham khảo: AI VIET NAM – AIO2025 – Project: Comic Generation.

## 3. Mục tiêu hệ thống

Input là một đoạn tóm tắt truyện bằng tiếng Việt.

Output là truyện tranh gồm đúng 4 khung, mỗi khung có một ảnh minh họa và caption tiếng Việt.

Pipeline:

Vietnamese Summary → Input Validation → LLM Story Generation → Storyboard Validation & Repair → Image Prompt Builder → Image Generation → Caption Rendering → Four-Panel Comic.

Shared pipeline đã được triển khai và tích hợp với Gradio ở ba chế độ: `--demo` (CPU mock), `--offline` (xem PNG có sẵn kèm provenance) và `--real` (Qwen + SDXL trên hai CUDA GPU riêng). **Code + CPU tests đã có, GPU end-to-end chưa nghiệm thu**. Xem `docs/real_ai_demo.md` và `docs/system_release_checklist.md`.

## 4. Phạm vi dự án

Chỉ tập trung vào LLM Prompting.

Không tự ý triển khai thêm Transformer from scratch, GPT-2 fine-tuning, RAG hoặc retrieval.

Đóng góp chính:
- Story Consistency Validation & Repair.

Đóng góp bổ trợ:
- Shared Character Descriptions nhằm cải thiện tính nhất quán hình ảnh.

Không khẳng định hiệu quả của các đóng góp nếu chưa có thực nghiệm.

## 5. Môi trường đã kiểm tra

- Python: 3.13.16.
- PyTorch: 2.11.0+cu130.
- Transformers: 5.20.2.
- Diffusers: 0.42.0.
- Accelerate: 1.15.0.
- Pydantic: 2.14.1.
- Gradio: 6.30.0.
- Pillow: 13.0.0.
- Hugging Face Hub: 1.33.0.
- GPU: 2 Tesla T4, mỗi GPU 14.56 GiB VRAM.
- Bitsandbytes chưa được cài đặt.

Cấu hình trên là thông tin **lịch sử từ một phiên Kaggle**, không phải dependency lockfile hay xác nhận môi trường của mỗi người chạy. CPU CI hiện kiểm tra Python 3.12 và `requirements-test.txt`; các nhóm dependency GPU được cài riêng và phải kiểm tra tương thích thực tế.

Không tự động nâng cấp hoặc hạ cấp dependencies.

## 6. Model sinh truyện

Ứng viên chính: Qwen/Qwen2.5-3B-Instruct.

Revision: aa8e72537993ba99e69dfaafa59ed015b17504d1.

Cấu hình đã thử nghiệm:
- FP16.
- Một GPU Tesla T4.
- Không quantization.
- Không fine-tuning.
- Greedy decoding.
- max_new_tokens=256 trong smoke test.

Kết quả từ một lần thử:
- Sinh đúng 4 cảnh tiếng Việt.
- Input tokens: 102.
- Generated tokens: 78.
- Inference time: 5.7 giây.
- Tokens/second: 13.68.
- Peak allocated VRAM: 5.77 GiB.

Hạn chế quan sát được: nội dung cảnh 3 và cảnh 4 có trùng lặp.

Các số đo là kết quả nhóm đã ghi nhận từ một smoke test, không phải benchmark được tái chạy trong task nền tảng. Notebook local hiện không lưu outputs và lấy revision động qua `info.sha`; cần xử lý tính tái lập trong task riêng. Chưa khẳng định Qwen là model tốt nhất.

Chưa hoàn thành đánh giá trên development set và kiểm tra đầy đủ giấy phép model.

**Trạng thái hiện tại (29/11/2026):** image backend SDXL sử dụng model `Lykon/dreamshaper-xl-v2-turbo`, pinned revision `f70ad5bce436c640d23fc02cd0a6ccc787280b6e`. Các số liệu Qwen smoke test 256 tokens phía trên là **lịch sử**, không phải cấu hình mặc định của Qwen backend hiện hành (1024 `max_new_tokens`). Model không được tải trong CPU mock; full Qwen→SDXL→Gradio trên GPU chưa được nghiệm thu.

## 7. Data Contract

Storyboard JSON gồm:
- summary: tóm tắt gốc.
- characters: danh sách nhân vật có id và visual.
- scenes: danh sách đúng 4 cảnh.

Mỗi scene gồm:
- index.
- caption_vi.
- image_prompt_en.
- characters.

image_prompt_en là base prompt mô tả cảnh. Image Prompt Builder sẽ bổ sung shared visual descriptions và art style.

Đọc examples/storyboard.json trước khi thay đổi interface.

Đặc tả và hợp đồng hiện hành: `docs/data_contract.md`, `src/storyboard/schema.py`, `src/image_generator/schemas.py`, `src/pipeline.py` và `src/pipeline_adapters.py`. Mốc TV2 tại commit `899f99f` là lịch sử, không phải trạng thái tích hợp trên `main`.

Không tự ý sửa Data Contract nếu chưa có sự đồng ý của nhóm trưởng.

## 8. Phân công thành viên

TV1 — Trần Hải Nam — Nhóm trưởng:
- LLM Story Generation.
- Storyboard schema.
- Validator và Repair.
- Pipeline integration.
- Kiến trúc hệ thống.

TV2 — An Hoàng Anh:
- Image Prompt Builder.
- Image Generation.
- Comic Renderer.
- Gradio UI.
- Character Consistency.

TV3 — Nguyễn Công Thành:
- Dataset.
- Evaluation Metrics.
- Ablation Study.
- Unit Tests và Integration Tests.

Không chỉnh sửa module thuộc thành viên khác nếu không cần thiết.

TV1 điều phối shared configuration và tài liệu contract. Chủ module phối hợp TV3 viết unit tests theo chức năng; TV3 phụ trách test strategy, integration và evaluation tests. Xem ownership chi tiết trong `CONTRIBUTING.md`.

## 9. Quy định ngôn ngữ

Sử dụng tiếng Việt khi viết:
- README.
- Báo cáo.
- Tài liệu kỹ thuật.
- Giải thích code.
- Hướng dẫn sử dụng.
- Caption truyện.

Giữ thuật ngữ kỹ thuật bằng tiếng Anh khi phù hợp.

Tên biến, hàm, class, module và file sử dụng tiếng Anh.

Image prompts sử dụng tiếng Anh.

## 10. Quy định triển khai

- Kiểm tra repository thực tế trước khi chỉnh sửa.
- Ưu tiên sửa code hiện có thay vì tạo module trùng lặp.
- Tách biệt inference, validation, rendering và evaluation.
- Backend mock chạy trên CPU đã có test và dùng cho `--demo`; không gọi placeholder là ảnh AI thật.
- Không tự động tải model khi import module.
- Không tự động chạy GPU inference ở môi trường không có GPU.
- Không tạo kết quả hoặc benchmark giả.
- Không che giấu lỗi bằng fallback tạo nội dung truyện giả.
- Không hardcode token hoặc API key.
- Không commit model weights lớn.
- Development mặc định `mock`/`mock`/`cpu`. Đã có explicit configuration loader cho YAML/environment; không đọc ambient .env. Chế độ `--real` chọn Qwen CUDA và SDXL CUDA riêng, không silent fallback; đòi GPU approval trước mỗi thực nghiệm.
- Không yêu cầu laptop cài toàn bộ GPU stack; dependency CPU và các nhóm inference được phân biệt trong `docs/environment.md`.
- Không xóa file hoặc thay đổi lịch sử Git khi chưa được cho phép.

## 11. Git Workflow

- main: phiên bản ổn định.
- feature/story-generation: TV1.
- feature/image-pipeline: TV2.
- feature/evaluation: TV3.

Không commit hoặc push trực tiếp lên main.

Không sử dụng git reset --hard hoặc git push --force.

Không tự động commit, push hoặc merge nếu chưa được người dùng yêu cầu.

## 12. Quy trình thực hiện nhiệm vụ

Trước mỗi nhiệm vụ:
1. Đọc các file liên quan.
2. Phân tích trạng thái hiện tại.
3. Xác định phạm vi thay đổi.
4. Đề xuất kế hoạch ngắn.

Sau khi chỉnh sửa:
1. Liệt kê file đã thay đổi.
2. Giải thích code quan trọng.
3. Chạy tests phù hợp với môi trường.
4. Báo cáo kết quả test thực tế.
5. Nêu rõ lỗi, giả định và giới hạn.
6. Cung cấp hướng dẫn kiểm thử trên Kaggle nếu cần.

Chỉ triển khai task đang được yêu cầu.

Không tự động chuyển sang giai đoạn tiếp theo khi chưa có xác nhận của nhóm trưởng.

## 13. Trạng thái hiện tại (đối chiếu 29/11/2026)

- `main` đã merge PR #44 và #45: shared pipeline, validator/repair, SDXL backend, Gradio ba chế độ và audit hardening; CPU Actions PASS trên PR #45. Không suy ra GPU E2E PASS từ CPU CI.
- `python app.py --demo`: CPU fixture/mock, một summary exact-match, bốn ảnh placeholder + caption + PNG. Trạng thái: CPU-tested.
- `python app.py --offline`: xem/tải PNG SDXL **có sẵn**, yêu cầu `comic.png` và `provenance.json` có checksum + xác nhận quyền dùng; không sinh ảnh AI. Software CPU-tested; chưa có album cuối do nhóm duyệt được đưa lên repository.
- `python app.py --real --story-device cuda:0 --image-device cuda:1`: code tích hợp Qwen→Storyboard→Validation/Bounded Repair→PromptBuilder→SDXL→Renderer; yêu cầu hai CUDA GPUs riêng biệt. Trạng thái: **REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT YET VERIFIED**.
- Đã có đánh giá offline/Task 6 và các SDXL image artifacts lịch sử; không coi đó là validation của đường chạy Gradio real hiện tại.
- PR #41 đã đóng không merge vì README/CI/checklist cũ được thay thế. PR #42 merge báo cáo dạng Markdown xem trước; PR #45 đã merge hardening.
- Issue #13 còn mở; không tạo release tag hoặc tuyên bố ready-for-final-release cho đến khi có GPU E2E, review ảnh, giấy phép/provenance, PDF cuối và nhóm phê duyệt.
- Tài liệu chính về giới hạn và các bước: [README](README.md), [Real AI demo](docs/real_ai_demo.md), [Release checklist](docs/system_release_checklist.md).
- Những ghi chú về placeholder, nhánh TV2 `899f99f`, commit `809350b`, notebook 01/03/04 chưa hợp lệ và cấu hình Qwen 256-token là **audit lịch sử**; không dùng để khẳng định trạng thái code hiện hành.
- Không sửa raw experimental artifacts, annotations riêng tư, datasets không được phép, hay tăng chỉ số bằng dữ liệu tự tạo.

## 14. Kaggle execution và experiment artifacts

- Chỉ chạy commands read-only trong phạm vi task được user cho phép; dùng CLI authentication đã cấu hình, không đọc credential files hoặc yêu cầu token trong chat.
- Phải được user phê duyệt trước mỗi GPU run; trình bày notebook/metadata hash, source/model revision, input cases, accelerator, timeout và expected artifacts trước khi xin phép. Không coi quyền publish Git hoặc upload notebook là quyền chạy GPU.
- Không tự retry failed experiments hoặc gửi lại execution request khi chưa rõ trạng thái run trước.
- Không in/log/sao chép credentials hoặc đưa chúng vào code, context hay artifacts.
- Không tự công khai hoặc xóa notebook/dataset; chỉ upload nội dung trong phạm vi được phê duyệt.
- Không sửa experiment artifacts gốc, gồm ZIP, raw outputs, manifests và checksums; lưu phân tích mới riêng và tham chiếu checksum baseline.
- Không commit weights, cache, credentials hoặc experiment ZIPs; lưu experiments ngoài repository.

Workflow và giới hạn CLI/API: [docs/kaggle_workflow.md](docs/kaggle_workflow.md).
