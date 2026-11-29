# System audit và release gates — 29/11/2026

**Cập nhật 30/11/2026 — TECHNICAL_GPU_E2E_PASS / SEMANTIC_ACCEPTANCE_FAIL:** một execution Qwen + SDXL thật đã tạo đủ ảnh, panels, comic và localhost Gradio download; nội dung cáo bị dịch thành cow/cattle. Chưa nghiệm thu nội dung, chưa release. [Gate mới](character_consistency_gate.md) chỉ kiểm thử CPU, chưa GPU rerun. Các audit 29/11 bên dưới là lịch sử; không coi chúng hoặc CPU tests là quality acceptance.

Trạng thái kiểm tra 29/11/2026: **REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT YET VERIFIED**. CI và phần mềm CPU không thay thế việc chạy GPU.
Không tạo release tag từ checklist này. Các PR #44/#45 đã merge là mốc tích hợp code, **không** phải chứng nhận bản phát hành cuối.

## Source audit

- [x] PR #44 merged, main base `32fe9fc43cff99475f0d00bc99199b06676f5b21`.
- [x] PR #45 đã merge về `main` tại `4eca243c216cd85cd79c5e49ebca70ab130d45d7`; CI PR #45 PASS (run `46172773825`, CPU regression).
- [x] PR #41 đã đóng **không merge** vì README/requirements/CI/checklist cũ được thay thế trên main. Issue #13 vẫn mở và không được coi là nghiệm thu.
- [x] Fast-forward từ main cũ, nhánh audit riêng; notebooks local được bảo toàn.
- [x] Qwen/Story/Repair/Semantic prompts, Shared Schema và controller algorithm không sửa.
- [x] Không tạo orchestration song song, mock fallback hoặc real inference trong CPU verification.

## Findings và sửa đổi

| Mức | Before | After / verification |
|---|---|---|
| P1 | cuda:0/cuda:00 được coi là hai GPUs | So sánh physical index, reject alias trùng; regression tests |
| P1 | public startup guard nhận cuda:-1 | Validate bằng PipelineConfig trước import torch; regression tests |
| P1 | PNG bất kỳ có thể được giới thiệu như SDXL offline | Viewer yêu cầu receipt schema/hash và human internal-use assertion; không tự xác thực pháp lý/model origin |
| P1 | selected SDXL có thể bị injected mock thay thế | Selected SDXL yêu cầu concrete backend đúng device; injection CPU qua loader chính backend |
| P2 | UI chỉ kiểm tra file có bytes và có thể dump params tùy ý | Kiểm tra PNG, shared board, order, PIL/backend và metadata display allowlist |
| P2 | README/config docs còn mô tả chỉ mock, real wiring trên nhánh | Đồng bộ ba modes; tách implemented / CPU-tested / GPU-unverified |

Không thay scheduler hay prompt để tối ưu chất lượng. SDXL dùng revision cố định,
FP16, DPM scheduler như backend hiện hành; public index được kiểm tra trước download.
Safe/local-only safetensors load từ snapshot; direct ScenePrompt text/index/UTF-8
invalid dừng trước model load.

## Evidence CPU của lượt audit

- Baseline trước sửa: `python -m pytest -q` → **1329 passed**, exit 0.
- Targeted: `python -m pytest tests/test_final_system_audit.py tests/test_real_ui_wiring.py tests/test_app.py tests/test_sdxl_generator.py -q` → **152 passed**, exit 0.
- Full sau sửa: `python -m pytest -q` → **1368 passed**, không failed/skipped/errors, exit 0.
- 39 regression cases mới dùng synthetic CPU doubles; không phải model-quality evidence.
- Actual CLI: `python scripts/run_pipeline.py --output-dir outputs/final_audit_mock` → PNG **1060×1320**, bốn panels, exit 0.
- Actual Gradio server `--demo --port 7863` + HTTP client `/on_click`: thành công, gallery 4, download PNG **1060×1320**. Browser host không khả dụng; không tuyên bố browser visual smoke PASS.
- PNG mock đã được mở để kiểm tra bố cục/captions. Mock download SHA-256: `f2ef22b1155cb2ddea48ec3edff6485c30bc8332904089fdc3a67698df2264ec`.
- Offline: synthetic PNG + synthetic receipt test cho viewer/download, path/checksum failures; không có SDXL album thật được nghiệm thu trong audit.
- `pip check`: PASS, không cài/nâng/hạ packages.

## Tình trạng bàn giao hiện tại

- [x] CPU regression trên PR #45 đã PASS, nhưng muốn phát hành cần kiểm tra lại CI ở **commit release cuối cùng** nếu có thêm thay đổi.
- [ ] Xác nhận Kaggle cấp hai GPU và bản cài CUDA/diffusers/transformers tương thích.
- [ ] Chạy và lưu bằng chứng đầu-cuối Qwen→SDXL→Gradio (không thay bằng ảnh mock hoặc PNG offline).
- [ ] Copy các SDXL comic đã sinh và kiểm chứng vào máy trình chiếu cùng receipt `provenance.json` được nhóm phê duyệt.
- [ ] Kiểm tra trình duyệt, download PNG và fonts trên chính laptop Windows/Mac sẽ dùng bảo vệ.
- [ ] Bản báo cáo Word/PDF cuối cần sửa theo **kết quả GPU thực tế** (không viết rằng đã nghiệm thu khi chưa chạy) và ký duyệt trước khi upload.
- [ ] Tạo release tag chỉ sau khi tất cả gates bắt buộc đã đạt và nguồn gốc artifacts được ghi nhận.

## Điều kiện trước GPU experiment

- [ ] Freeze exact PR HEAD/source/config/font hashes và private approval package.
- [ ] Actual dependency compatibility: torch/CUDA, transformers, diffusers, accelerate, hub và Gradio; không dùng requirements optional làm lockfile.
- [ ] Hai GPU được cấp riêng, kiểm tra index, quota, disk/network/model-license access.
- [ ] Duyệt một input cáo/thỏ, timeout 1800s, tối đa 3 Qwen calls và 4 SDXL calls theo [kế hoạch](real_ai_demo.md).
- [ ] Duyệt observer/history/source-image capture, archive whitelist và checksums.
- [ ] Explicit approval GPU run và remote tunnel nếu cần. Không suy ra approval từ quyền tạo PR.

## Điều kiện nghiệm thu E2E/release

- [ ] Actual summary mới → Qwen → accepted storyboard → 4 prompts → 4 ảnh SDXL mới → renderer → Gradio/download.
- [ ] Mở bằng mắt bốn ảnh/comic: có nhân vật/tình tiết, caption và order đúng; giữ observation riêng với confirmed semantic labels.
- [ ] Provenance: exact source/model revisions, raw outputs, validation/history, prompts, source images, panel/comic hashes, actual metadata/timing.
- [ ] Error paths không retry/fallback, không fake successful PNG.
- [ ] Offline album thật có source/hash/permission do nhóm xác nhận.
- [ ] PDF/report, license/data permission và human evaluation được nhóm ký duyệt.
- [ ] Windows verification riêng; Ubuntu CPU không suy ra Windows PASS.

CPU success không xác nhận VRAM hai T4, diffusion quality, character consistency,
semantic correctness hoặc production readiness. Chưa hỗ trợ một GPU cùng hai models,
automatic offload hoặc multi-user production serving.

## Master handover preparation

Đã bổ sung công cụ `scripts/real_e2e_smoke.py` và synthetic CPU tests để giữ raw/feedback/history, bốn source images, Gradio download và whitelist ZIP. Đây là công cụ chuẩn bị, không phải kết quả GPU. Theo dõi [harness/deployment](gpu_e2e_handover.md) và [release candidate chưa phát hành](release_candidate.md). Issue #2 được đóng theo evidence LLM lịch sử; #4/#9/#12/#13 vẫn cần xử lý các gate còn thiếu. Report draft DOCX/PDF giữ ngoài Git, không phải báo cáo chính thức.
