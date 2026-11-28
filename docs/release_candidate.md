# Release candidate đề xuất

**BLOCKED — không tạo tag hoặc GitHub Release từ tài liệu này.**

Version đề xuất: `v0.1.0-rc1`, chưa tồn tại như release/tag được tạo bởi task này. Release source phải là commit đã merge và có CPU Actions PASS; không lấy PR CI làm chứng cứ thay cho release commit.

## Nội dung dự kiến

- Shared Storyboard Schema và deterministic JSON/schema/exact-summary validation.
- Bounded Repair, Qwen backend dùng chung runtime; prompts/model revisions đã freeze.
- Shared factory, PromptBuilder/shared character descriptions, SDXL backend, PNG renderer.
- Gradio mock/offline/real với mode labels, GPU guards và no-fallback.
- Offline evaluation harness và công cụ thu evidence GPU E2E.

## Gates phải duyệt

- [ ] Full real Qwen → SDXL → Gradio run được phê duyệt, thực thi và có metadata/checksums.
- [ ] Bốn ảnh SDXL và comic được mở, kiểm tra nội dung/captions; download qua Gradio verified.
- [ ] Máy trình chiếu/browser demo PASS và offline album có provenance/permission.
- [ ] Actual GPU dependency/VRAM audit, hai GPUs và resource budget được xác nhận.
- [ ] Human/dataset/rubric/Test scope được TV1/TV3 sign-off; không biến development thành official Test benchmark.
- [ ] Bản DOCX/PDF cuối được nhóm duyệt; bản draft không tự upload thành báo cáo nộp.
- [ ] Quyền công bố từng artifact được duyệt; không weights, secrets hoặc raw private annotations.
- [ ] CPU Actions PASS trên exact release commit, issues được xử lý đúng checklist.
- [ ] Nhóm trưởng duyệt version/tag/release notes/artifact list trước publish.

## Assets chỉ sau phê duyệt

Đề xuất PDF cuối, hướng dẫn demo, environment manifest đã lọc và selected comic/metadata được phép công bố. Full runtime ZIP, nguồn truyện private và annotation files giữ ngoài public repository trừ khi có approval riêng. Checksum không xác nhận quyền sử dụng hoặc semantic correctness.

B0 10/12 → B1 12/12 và latency +20,16% là development evidence lịch sử. Các ảnh SDXL/ablation riêng không tự chứng minh full real E2E. Không dùng các kết quả này làm tiêu chí production-ready.
