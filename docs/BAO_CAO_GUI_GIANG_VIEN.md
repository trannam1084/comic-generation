# Báo cáo 2 — Nhóm 2 | Hồ sơ xem trước giảng viên (28/11/2026)

**Trạng thái:** Bản báo cáo PDF/DOCX đã được rà soát về nội dung; trước khi merge cần upload file PDF vào `docs/reports/Bao_cao_2_Nhom_2_SAN_SANG_GUI_GV_20261128.pdf` và kiểm tra hiển thị. Không dùng bản nháp 21 findings.

## Các kết quả đã có bằng chứng
- **B0/B1 trên 12 development cases:** structural acceptance 10/12 → 12/12 (83,33% → 100%). Cả hai trường hợp thất bại ban đầu (`dev_004` thiếu summary và `dev_009` chỉ có ba scene) đạt sau lượt repair đầu. `model.generate` 211,96716 giây cho 12 lượt ban đầu; 254,69770 giây cho 14 lượt thực tế gồm hai repair. Hai nhánh sử dụng chung initial outputs, không được cộng hai tổng này.
- **Human evaluation:** Ba thành viên thống nhất phương án B: 19 findings (11 error, 8 warning) trên 10/12 Storyboard B1; hai NO_ERROR. Đây là development evaluation, không phải held-out Test.
- **Ảnh thật:** TV2 đã sinh năm comic SDXL (20 ảnh cảnh); Phụ lục A của báo cáo trình bày nguyên văn input, JSON, bốn prompt và comic PNG cho `story_013`, `story_027`. JSON và tám prompt đã đối chiếu bản artifacts.
- **Task 6:** 20 comic A/B độc lập, chênh Identity Consistency B−A +0,40 Core, +0,20 Extra; số mẫu nhỏ, chưa chứng minh B vượt trội.
- **Gradio:** Giao diện demo dùng mock story + mock image. Chưa nghiệm thu live end-to-end Qwen → SDXL → Gradio.

## Đối chiếu nhận xét giảng viên
Báo cáo có Hình 4.1 (kiến trúc), Hình A.6 (Gradio), Bảng 1.1 (phân công), Bảng 1.2 (AIO2025 so với nhóm), mục 5.6 "Hạn chế và hướng phát triển", Phụ lục A.1 (hai chuỗi dữ liệu SDXL thật), A.2 (hai ca B0/B1 trước/sau), A.3–A.6 (evaluation, ảnh lỗi và screenshot). Đã **bỏ Phụ lục B trùng lặp** và đánh lại mục lục cùng nhãn hình trong bản báo cáo mới.

## Nguồn và tái lập
- `20261120T172149Z-1797b06e5c.zip`: SHA-256 `bb8805673c5ad918ae8f818b4d831da7a40a55d492c993411e6e0aa82c62d57b`.
- TV2: `run_stories_zip.zip`, `handover_task6.zip`, `TV2_Final_Handover.zip`.
- TV3: `TV3_Evaluation_Handover_FINAL_20261128.zip`.
- Private annotation/source artifacts **không commit vào repository công khai**.

## Ghi chú phát hành
Bản tài liệu này không thay thế lần chạy `python -m pytest -q` trên commit release, smoke Gradio và biên bản xác nhận tên/ngày của nhóm. Giảng viên có thể đọc báo cáo qua file PDF sau khi TV1 upload bản đã rà soát.
