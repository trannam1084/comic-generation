# Báo cáo nộp giảng viên — Nhóm 2

Đặt bản **PDF được nhóm duyệt** tại:
`docs/reports/Bao_cao_2_Nhom_2_SAN_SANG_GUI_GV_20261128.pdf`.

Bản Word để nhóm chỉnh sửa có thể lưu riêng (hoặc upload kèm khi được yêu cầu); đối với giảng viên, PDF là phiên bản cố định dễ xem trực tiếp trên GitHub.

**Trạng thái kiểm tra 29/11/2026:** Chưa có PDF báo cáo cuối được upload vào GitHub. Các file Markdown trong `docs/` là **hồ sơ xem trước**, không được thay thế hoặc giới thiệu như bản báo cáo PDF chính thức. Không dùng liên kết đến file chưa tồn tại để gửi giảng viên.

## Trước khi gửi link repo

1. TV1 hoàn thiện và phê duyệt bản DOCX, xuất PDF, sau đó upload vào đúng thư mục này trên **nhánh review mới** bằng giao diện GitHub **Add file → Upload files**. PR #42 đã merge dạng preview; không thể upload vào PR #42 như một PR đang mở.
2. Kiểm tra chính file PDF trên giao diện GitHub: mở trang bìa, mục lục, Phụ lục A và một vài trang có hình minh chứng.
3. Từ trang `docs/BAO_CAO_GUI_GIANG_VIEN.md` gắn link tương đối đến PDF sau khi upload. Hiện link chưa được bật để tránh 404.
4. Rà dữ liệu cá nhân, dữ liệu human annotation có cần bảo mật; **không upload** raw annotation, full story input private hoặc model weights vào repo public.
5. Chỉ sau khi file PDF thực đã được upload và review, CPU CI PASS trên release commit, GPU E2E được nghiệm thu và nhóm ký duyệt bản nộp mới có thể tuyên bố hồ sơ phát hành sẵn sàng. Xem [release checklist](../system_release_checklist.md).

## Hồ sơ tóm tắt

- [Tóm tắt kết quả và phạm vi](../BAO_CAO_GUI_GIANG_VIEN.md)
- [Demo 5 phút](../DEMO_5_PHUT.md)
- [Image Generation — artifact SDXL và Task 6](../image_generation.md)
