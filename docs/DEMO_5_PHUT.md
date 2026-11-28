# Demo Comic Generation — 5 phút

**Quy ước:** Gradio live là **mock**, comic SDXL là artifact GPU chạy thật *offline*, không gọi đó là live Qwen→SDXL.

| Khoảng thời gian | Nội dung |
|---|---|
| 00:00–00:25 | TV1 giới thiệu 4 bước: summary → Storyboard 4 cảnh → prompt → ảnh + comic PNG. |
| 00:25–01:40 | TV2 trình diễn Gradio mock đã mở sẵn, xem JSON/prompts, 4 cảnh, caption, tải PNG. |
| 01:40–02:30 | TV2 mở hai comic SDXL thật `story_013` và `story_027`, nói rõ chạy Kaggle GPU riêng; nêu một lỗi điển hình. |
| 02:30–03:25 | TV1 nêu B0/B1 10/12→12/12; `dev_004` sai summary, `dev_009` thiếu cảnh, 2 ca sửa ngay lượt đầu. |
| 03:25–04:10 | TV3 nêu human adjudication 19 findings: 11 error, 8 warning; khác với pass cấu trúc. |
| 04:10–04:40 | TV2 tóm tắt Task 6 B−A +0,40 Core/+0,20 Extra, không khẳng định superiority. |
| 04:40–05:00 | TV1 nói hạn chế và kết luận. |

### Chuẩn bị offline
Mở Gradio, chuẩn bị screenshot UI và PNG dự phòng, hai comic SDXL, slide số liệu, kiểm tra tải ảnh và chế độ trình chiếu trước giờ báo cáo. Nếu Gradio không chạy, trình chiếu bằng chứng dự phòng và giải thích trung thực. Không giả lập live SDXL.
