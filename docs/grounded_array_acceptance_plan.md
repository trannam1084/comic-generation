# Kế hoạch nghiệm thu grounded character arrays v1.2 — chưa được phép chạy

Trạng thái: CPU preparation. **GPU NOT RUN.** Notebook chuẩn bị riêng phải giữ
`ENABLE_GPU_RUN=False`, `gpu_execution_approved=false`, không upload/submit.
Không dùng lại notebook enabled, execution plan, metadata hoặc approval của grounded v1.1.

## Gate trước khi chuẩn bị gói thực thi

1. Review PR CPU và CI đúng commit; sau merge freeze exact accepted source SHA.
2. Freeze source/config/font dependencies, model IDs/revisions, versioned story/repair
   system messages và full initial messages/hash từ independent frozen input.
3. Revalidate rights scope riêng tư/học thuật; không tự ký thêm quyền công bố.
4. Freeze notebook disabled, expected enabled transform/hash, plan/metadata/checksums.
   Chưa có gói cuối khi source chưa được review/merge; không dùng PR HEAD làm merge SHA.

## Proposed budget — cần phê duyệt mới

- Kaggle private; hai Tesla T4 trên cuda:0/cuda:1; tối đa 1800 giây.
- Một pipeline invocation; tối đa ba Qwen calls và bốn SDXL scene calls.
- Shared cache `/tmp/comic-generation/hf_cache`, output/evidence `/kaggle/working`.
- Models/revisions, greedy/batch1/FP16/token budget/seeds giữ nguyên từ source.
- Xet disabled trước import Hub, storage floor 25 GiB/reserves và st_dev grouping giữ nguyên.
- Worker đo lại packages, GPUs/VRAM, writable paths/source/plan/prompt/rights guards
  trước download; mismatch dừng, không fallback, infrastructure retry hoặc auto-rerun.
- Gradio localhost/share=False; không public notebook/evidence, không package installs.
- Chưa phê duyệt request nào bởi tài liệu này; không gọi CLI push/execute để thử.

## Kết quả phải kiểm tra tách biệt

**Schema acceptance:** JSON, Shared Schema và exact summary; scene characters phải là
arrays có references hợp lệ. Bounded repair chỉ ba hard errors hiện hành, tối đa hai
repairs, dừng ngay khi accepted; không sửa raw string thành list sau generation.

**Semantic gate:** giữ nguyên PR #52. Nếu block thì lưu structured semantic_gate.json,
0 SDXL calls; gate không block vẫn là semantic `not_checked`, không tự PASS.

**Technical GPU E2E:** bốn source SDXL PNGs, bốn panels, comic PNG đúng format và
1060×1320 với frozen renderer, Gradio gallery/download HTTP evidence, runtime/calls,
raws, complete controller history, validation/feedback/messages/hashes và checksums.
Partial failure phải bảo toàn evidence, không tạo fake success artifacts.

**Semantic acceptance:** người được phân công tự xem bốn ảnh theo
[rubric](visual_acceptance_rubric.md): danh tính, actor/action, thứ tự/key events/ending,
nhất quán ngoại hình và caption khớp ảnh. Không điền trước review, không dùng schema
PASS hay nhận xét AI thay human approval. Technical PASS và semantic PASS là hai kết luận.

ZIP-only retrieval có whitelist, CRC, path/duplicate/symlink checks và internal checksums;
không ghi đè ZIP lịch sử. Nếu schema vẫn budget_exhausted hoặc backend fail thì dừng,
không tăng budget, không tự chạy request thứ hai để thu ảnh.
