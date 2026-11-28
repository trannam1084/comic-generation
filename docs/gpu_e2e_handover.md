# Handoff nghiệm thu Qwen SDXL qua Gradio

**GPU E2E NOT RUN.** Công cụ thu evidence đã được chuẩn bị; không gọi đây là kết quả AI thật.

## Preflight an toàn

`scripts/real_e2e_smoke.py` mặc định chỉ đọc versions, CUDA properties, disk space và optional model metadata. Không cấp phát tensor, không gọi model loader, không tải weights. Không cài packages. Laptop CPU sẽ ghi missing dependencies/no GPU; không được biến trạng thái này thành PASS.

```bash
python scripts/real_e2e_smoke.py --output-root /PRIVATE/PREFLIGHT_OUTPUT --check-model-access
```

Không đặt output root bên trong Git repository. `--check-model-access` chỉ đọc metadata tại đúng hai revisions. Chạy trên một worker Kaggle đã được cấp quyền sẽ cho actual Python/packages/GPU; CLI quota/list không cung cấp được environment bên trong worker. Chưa có actual worker audit thì chưa thể freeze expected_packages cho execution.

## Approval package

Gói private ngoài Git gồm notebook preflight, kernel metadata, frozen source manifest, input/plan và SHA256SUMS. Preflight đề xuất riêng: một request T4 ×2, tối đa **300 giây**, không weights/inference. Full experiment sau khi có actual environment và được duyệt: một request, **1800 giây**, một input cáo/thỏ, tối đa ba Qwen invocations và bốn SDXL scene invocations. Không tự chuyển preflight approval thành inference approval.

Full plan có `gpu_execution_approved=false`, `rights_confirmed=false` và dependency freeze chưa điền cho đến khi con người duyệt. Không sửa expected hashes chỉ để vượt guard. Mọi bản plan bật execution phải có SHA mới được duyệt. Pin source commit chứa harness; inventory bao gồm app/factory/pipeline, story/schema/image/render modules, fonts, configs và requirements, không chứa datasets.

## Một request qua production UI

```bash
# Chỉ sau explicit approval cho đúng source/plan hash và environment đã freeze.
python scripts/real_e2e_smoke.py --plan /PRIVATE/APPROVED_PLAN.json --plan-sha256 APPROVED_SHA256 --output-root /kaggle/working/outputs/real_e2e_sessions --check-model-access --execute-approved
```

Đây là kế hoạch, không phải lệnh đã chạy GPU. CLI không có fake-runtime seam. Harness dùng một `build_pipeline`, một `app.create_demo(..., demo_mode=False)` và một Gradio HTTP job `/on_click`; không gọi pipeline lần hai để lấy metadata. HTTP transport chạy tại worker localhost, không tự mở public share. Muốn trình chiếu remote UI vẫn cần cơ chế truy cập được duyệt riêng theo [real_ai_demo.md](real_ai_demo.md).

Temporary wrappers quan sát public Qwen.generate/generate_repair/load, BoundedRepairController.generate, SDXL.generate và ComicPipeline.generate. Mỗi wrapper gọi original một lần, giữ object/exception của production, restore qua ExitStack. Budgets được kiểm tra trước invocation. Controller vẫn quyết định repair/early stopping; không có loop inference mới.

## Evidence và failure policy

- Mỗi initial/repair: raw nằm nguyên trong public metadata snapshot, messages/hash/version/model/revision/call_id, feedback nếu repair và backend wall time. Không đồng nhất backend wall time với model.generate latency.
- Controller: RepairResult/attempt history và validation report; lỗi bất thường giữ partial attempts và safe category.
- Ảnh: bốn source PNG SDXL riêng trước render + seed/params/timing, bốn rendered panels và comic PNG. Ảnh gần đen/trống hoặc sai kích thước phải làm production backend fail, không thay bằng ảnh khác.
- Metrics thiếu giữ null/not_available. Public load call count được đo; successful runtime initialization count là suy ra từ cache semantics. Internal model.generate count không được quan sát trực tiếp, giữ null; không lấy RepairAttempt count làm số đo thay thế. SDXL elapsed gồm pipeline call và kiểm tra PIL; không gọi đó là thời gian UNet thuần. VRAM Qwen có trong actual backend metadata khi runtime đo; SDXL peak nếu chưa đo phải ghi unavailable.
- Output lỗi không có accepted storyboard/comic giả; ZIP giữ outcome và partial evidence. Không retry infrastructure failure, không rerun execution và không đổi prompts/revisions/budgets.
- ZIP chỉ lấy whitelist trong code; không raw logs, weights, cache, annotation labels, signed URLs hoặc env dumps. Kiểm tra CRC, path, symlink, duplicate names, SHA-256 và known-secret patterns. Không overwrite ZIP cũ.

Kết quả chạy thành công chỉ được đánh dấu `awaiting_visual_review`, **không tự GPU E2E PASS**. Người review phải mở bốn source images và comic, xem nhân vật/hành động/diễn biến/captions, gallery và file download. Structural acceptance không chứng minh semantic correctness. Mọi bản human acceptance receipt phải do con người xác nhận, không tự tạo approval.

## Demo bảo vệ và dự phòng

1. CPU: `python app.py --demo`; dùng đúng ví dụ, mở Storyboard/prompts, xem/tải comic. Không trình bày ô màu là AI illustration.
2. Offline: `python app.py --offline --offline-dir /PRIVATE/APPROVED_ALBUMS`; cần original SDXL PNG và provenance.json có quyền dùng đã được nhóm xác nhận. Không trích ảnh từ Word rồi giả là artifact gốc.
3. Real: chỉ dùng sau actual GPU E2E và browser/download acceptance. Khi hết GPU/mạng/model lỗi, dừng và chuyển **có thông báo** sang offline; không silent fallback.

Máy trình chiếu cần người vận hành kiểm tra browser UI, font tiếng Việt, tải PNG và quyền truy cập trước buổi bảo vệ. Kiểm thử HTTP trên Ubuntu không thay cho acceptance trên laptop/Windows.

## Verification local của master handover

Targeted `python -m pytest tests/test_real_e2e_smoke.py -q`: **26 PASS**. Full `python -m pytest -q`: **1394 PASS**, 0 failed/skipped/errors. Actual mock CLI và Gradio HTTP download tạo PNG 1060×1320. pip check và diff checks PASS, không cài packages. Đây là evidence CPU; GPU E2E vẫn NOT RUN.
