# Ba chế độ Comic Generation và kiểm chứng AI thật

**Cập nhật 30/11/2026 — TECHNICAL_GPU_E2E_PASS / SEMANTIC_ACCEPTANCE_FAIL:** một execution Qwen + SDXL thật đã tạo đủ ảnh, panels, comic và localhost Gradio download; nội dung cáo bị dịch thành cow/cattle. Chưa nghiệm thu nội dung, chưa release. [Gate mới](character_consistency_gate.md) chỉ kiểm thử CPU, chưa GPU rerun. Các audit 29/11 bên dưới là lịch sử; không coi chúng hoặc CPU tests là quality acceptance.

**REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT YET VERIFIED**

PR #44 đã merge vào main tại `32fe9fc43cff99475f0d00bc99199b06676f5b21`.
Audit này sửa boundary/configuration và chạy CPU doubles; chưa chạy Qwen hoặc SDXL thật.
Sau audit, PR #45 đã merge vào `main` tại `4eca243c216cd85cd79c5e49ebca70ab130d45d7` và CI CPU đã PASS (run `46172773825`). PR #41 được đóng không merge vì tài liệu cũ đã được thay thế. **Chưa có bằng chứng GPU E2E**.
Issue #13 còn open. Không dùng CPU tests hoặc các experiments model riêng để kết luận
pipeline Qwen → SDXL → Gradio đã được nghiệm thu.

## 1. CPU mock demo

Sau khi chuẩn bị Python 3.12 và các dependencies UI theo [environment.md](environment.md):

```bash
python app.py --demo --port 7860
```

Mở `http://127.0.0.1:7860`, chọn ví dụ Thỏ/Rùa rồi bấm **Tạo truyện tranh**.
Mock chỉ nhận đúng summary fixture; ảnh là các ô màu có số cảnh/seed, không phải diffusion.
Kết quả nằm dưới `outputs/demo_ui/comic-<unique>/`: bốn panel PNG và comic 1060×1320.
CLI không cần Gradio: `python scripts/run_pipeline.py --output-dir outputs/demo`.

## 2. Offline preview không inference

Chỉ đưa PNG SDXL đã có và được phép trình bày vào thư mục riêng, không đưa private
artifacts lên GitHub. Mỗi album có hai file:

```text
outputs/offline_previews/<story_id>/comic.png
outputs/offline_previews/<story_id>/provenance.json
```

Receipt JSON có đúng các trường sau; điền từ **run thật và xác nhận của người bàn giao**:

| Trường | Nội dung |
|---|---|
| schema_version | chuỗi `1` |
| image_backend | `sdxl` |
| model_id | model sinh ảnh thực tế |
| model_revision | commit model 40 hex |
| source_commit | source commit chạy inference, 40 hex |
| source_run_id | định danh run thực tế |
| comic_sha256 | SHA-256 của đúng comic PNG, 64 hex |
| usage_permission | `approved_internal_use`, chỉ sau khi con người xác nhận |
| approved_by | người thực sự xác nhận quyền sử dụng |

Không tự tạo receipt để biến ảnh mock thành bằng chứng SDXL. Receipt là tuyên bố của
người bàn giao, không phải chứng nhận pháp lý hay chữ ký xác thực run. Chương trình
kiểm tra schema, PNG, checksum và từ chối symlinks; không thể tự chứng minh quyền
phân phối hoặc nguồn AI chỉ từ pixel. Missing/invalid receipt phải dừng trước mở viewer.
`discover_offline_comics()` mặc định chỉ inventory PNG cho backward compatibility;
viewer luôn yêu cầu receipt, không coi inventory đơn thuần là approval.

```bash
python app.py --offline --offline-dir outputs/offline_previews --port 7860
```

Chọn truyện để xem/tải PNG. Không gọi factory, Qwen, SDXL hoặc Kaggle. Không có artifacts
được duyệt thì báo hướng dẫn; không tạo ảnh thay thế. PNG synthetic trong CPU tests chỉ
kiểm tra file/UI, không phải SDXL evidence. Hash và path được kiểm tra lại khi chọn truyện.

## 3. Real generation: hai CUDA GPUs riêng

```bash
python app.py --real --story-device cuda:0 --image-device cuda:1 --port 7860
```

Lệnh này chỉ dùng **sau khi được duyệt GPU run**. Nó mở UI, chưa tải weights cho đến
khi người dùng bấm tạo. Factory tạo một Qwen backend dùng chung initial/repair và một
SDXL backend cache runtime qua bốn cảnh. Pipeline, validators, repair controller,
PromptBuilder và renderer đều là production modules; không viết lại orchestration.
Không chọn ảnh cũ hoặc mock khi Qwen/SDXL/render/save thất bại.

| Thành phần | Cấu hình |
|---|---|
| Qwen | `Qwen/Qwen2.5-3B-Instruct` @ `aa8e72537993ba99e69dfaafa59ed015b17504d1` |
| Story / Repair prompt | `storyboard-v1.0-baseline-001` / `storyboard-repair-v1.0-deterministic-001` |
| Qwen inference | cuda:0, FP16, batch 1, greedy, 1024 new tokens, repetition penalty 1, beams/return sequences 1 |
| SDXL | `Lykon/dreamshaper-xl-v2-turbo` @ `f70ad5bce436c640d23fc02cd0a6ccc787280b6e` |
| SDXL inference | cuda:1, FP16 safetensors, 1024×1024, 6 steps, guidance 2.0 |
| Scheduler | `DPMSolverMultistepScheduler.from_config` theo backend hiện có; không đổi trong audit |
| Seeds | base 42 → scene seeds 43, 44, 45, 46 |
| Repair | tối đa 2, chỉ INVALID_JSON / SCHEMA_VIOLATION / SUMMARY_MISMATCH |
| Output | `outputs/real_ui/comic-<unique>/panel_1.png` … `panel_4.png`, `comic.png` |

Scheduler file tại revision model ghi Euler; backend của nhóm chủ động chuyển sang
DPM như các lần thử image riêng, không giả định đây là default của checkpoint.
SDXL kiểm tra đúng một ảnh PIL mỗi call, kích thước, grayscale mean/std để bắt ảnh
gần đen/trống. Các checks này không đánh giá ảnh có minh họa đúng truyện hay không.
UI xác minh PNG, bốn ảnh/prompts đúng thứ tự và backend phù hợp mode trước báo success.

Không hỗ trợ Qwen + SDXL cùng một GPU: kể cả `cuda:0` và `cuda:00` phải bị từ chối.
Không auto device_map, offload, quantization, model replacement hoặc CPU fallback.
Hai T4 không bảo đảm hết OOM: cần đo GPU E2E; context precheck hiện **not_checked**.
PromptBuilder thêm English shared visuals/style; không có hard gate xác nhận tiếng Anh
hoặc semantic correctness. Nếu model vi phạm ngôn ngữ, phải ghi nhận, không sửa raw.

## 4. Dependencies và truy cập Kaggle

Laptop chỉ cần CPU/UI dependencies. Không tự cài GPU stack khi demo CPU.
`requirements-image.txt` và `requirements-llm.txt` là nhóm optional, **không phải lockfile**.
Không tự nâng/hạ phiên bản. Trước run, audit Python, torch/CUDA, transformers, diffusers,
accelerate, huggingface_hub, safetensors, Pillow, Pydantic, Gradio và kiểm tra `pip check`.
Đối chiếu model/license và các revision; không tải weights trước approval.

```bash
python -m pip check
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.device_count())"
python app.py --help
```

Localhost trong Kaggle thuộc worker, không phải localhost laptop. Không có cam kết
notebook proxy cố định. Nếu chính sách Kaggle/account cho phép tunnel, ứng dụng hỗ trợ
**opt-in** `--share` qua cơ chế [Gradio sharing](https://www.gradio.app/guides/sharing-your-app).
Cấp `COMIC_UI_USER` và `COMIC_UI_PASSWORD` từ Secrets/môi trường trong worker; không
in chúng, không đưa vào CLI, Git hoặc artifact. Khi chạy từ notebook, truyền môi trường
cho subprocess mà không echo; không dùng shell command chứa literal password.

```bash
# Chỉ sau khi user cho phép GPU run và truy cập tunnel; credentials đã cấp qua Secrets.
python app.py --real --story-device cuda:0 --image-device cuda:1 --share
```

`--share` thiếu authentication sẽ dừng trước build. Mặc định luôn `share=False`, bind
127.0.0.1, chỉ allow output root của mode. Tunnel là truy cập qua dịch vụ Gradio, không
phải một endpoint Kaggle mặc định; URL có thể truy cập bên ngoài, phải giữ mật khẩu,
không dùng private evaluation data và đóng app/session sau demo. Tunnel/network support
chưa kiểm thử trên Kaggle trong audit này. Giới hạn generation concurrency bằng 1.
UI hiển thị bản tóm lược metadata allowlist; không dump params/logs/env tùy ý.

## 5. Kế hoạch GPU xin duyệt riêng — NOT RUN

Trước khi xin duyệt: pin full **PR HEAD SHA**, source/config/font hashes, dependency
versions và exact input bytes; kiểm tra hai GPUs/quota trên session đã chọn. Không tự
thay môi trường khi drift. Chuẩn bị private notebook/staging có hash, không upload/run
trong audit CPU này.

- Một input mới: “Một chú cáo đi trong khu rừng và phát hiện một chiếc giỏ thức ăn bên bờ suối. Khi cố lấy chiếc giỏ, cáo làm rơi nó xuống nước. Một chú thỏ giúp cáo lấy lại chiếc giỏ. Cáo cảm ơn thỏ và cả hai cùng chia sẻ thức ăn.”
- Một pipeline invocation; một initial + tối đa hai repairs; bốn SDXL scene calls nếu StoryStage accepted; không semantic review, không retry execution.
- Hai Tesla T4, cuda:0/cuda:1; timeout đề xuất 1800 giây, là budget đề xuất chứ không phải benchmark.
- Capture Qwen public last_run/last_repair, controller histories qua temporary public-method observer đã review; không gọi lại để đo, không đổi return/exception semantics, restore sau run. ComicResult chưa expose trực tiếp successful RepairResult; UI hiện không tự persist Qwen raw/history.
- Lưu riêng ngoài Git: independent input, SHA/source/models/prompts, package/hardware audit, raw/messages và metadata an toàn, validation/repair history, bốn prompts, bốn **SDXL source images** + metadata, bốn rendered panels, comic PNG, outcome và checksums. Pipeline mặc định chỉ lưu panel/comic PNG; source images và history phải được approval harness capture trước render, không được mô tả chúng đã tự lưu.
- Ghi actual tokens, model latency, backend/pipeline wall time, VRAM nếu đo được; unavailable giữ null. Không cộng nested timings thành tổng.
- Story/image/render/save failure: dừng, giữ partial artifacts/history; không retry/fallback. Worker chết có thể không có ZIP, không rerun để tái tạo.
- Xem bằng mắt cả bốn ảnh và comic, kiểm tra nhân vật/sự kiện, captions, gallery và tải PNG qua Gradio. Chỉ khi mọi điều kiện có evidence mới ghi **Real AI End-to-End PASS**.

## 6. Kiểm thử CPU và release gates

```bash
python -m pytest tests/test_final_system_audit.py tests/test_real_ui_wiring.py tests/test_app.py tests/test_sdxl_generator.py -q
python -m pytest -q
python scripts/run_pipeline.py --output-dir outputs/audit_mock
python -m pip check
git diff --check
```

Injected Qwen/SDXL doubles kiểm tra lazy load, initial/repair/second/exhaustion,
backend/save errors, seed/order, concrete factory, Gradio callback và PNG download path.
Chúng không chứng minh GPU memory compatibility, model quality hoặc live diffusion.

- CPU demo: cần actual mock smoke và UI/download verification trên môi trường hiện tại.
- Offline: phần mềm CPU-tested; readiness cho trình bày thật cần PNG + receipts do nhóm duyệt.
- GPU experiment: cần frozen approval package, dependency audit và explicit approval.
- GPU E2E: NOT RUN trong audit này.
- Final release: chưa đạt khi GPU E2E, evidence/license/PDF và human review còn mở.

AGENTS.md còn các mốc lịch sử: placeholder pipeline, chưa có configuration loader,
image model chưa chọn và max_new_tokens 256. Không coi chúng là trạng thái hiện tại;
audit không sửa ownership/rubric hoặc các prompts đã freeze.
