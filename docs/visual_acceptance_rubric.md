# Rubric review thủ công nội dung Storyboard và bốn ảnh

Đây là hướng dẫn review sản phẩm, không thay rubric semantic tám mã của TV3 hoặc tự tạo human gold. Không dùng AI-generated verdict thay phiếu của thành viên. Bảng chưa chấm không phải PASS.

## Hồ sơ nguồn bắt buộc

Người chấm / ngày / rubric version: để trống đến khi người chấm điền. Ghi exact source commit, independent summary hash, raw/accepted Storyboard hash, final prompts và source image/panel/comic hashes từ ZIP kiểm chứng. Đọc đúng independent input, không dùng storyboard.summary như nguồn độc lập thứ hai.

## Tiêu chí

1. **Đúng nhân vật:** loài/danh tính, tên và số cá thể phù hợp input. Đối chiếu Vietnamese input/caption với English visual/prompt và ảnh; không chấp nhận caption nói cáo nhưng prompt/ảnh là bò.
2. **Đúng hành động:** đúng actor thực hiện hành động lên đúng object; không đảo vai giúp đỡ/người được giúp, không bịa thêm event quan trọng. Ghi rõ lỗi có từ Storyboard, PromptBuilder hay xuất hiện trong diffusion.
3. **Đúng trình tự bốn cảnh:** index/order 1–4; các cảnh phân biệt, theo nhân quả, phủ key events và ending. Không dành hết bốn cảnh cho setup hoặc bỏ kết thúc. Nếu input không đủ thông tin, ghi uncertain thay vì tự thêm gold event.
4. **Nhất quán ngoại hình:** màu sắc, kích thước, đặc điểm nhận dạng và số lượng nhân vật xuyên suốt; không ghép hai đầu/thừa chi hoặc biến loài. Phân biệt creative variation chấp nhận được với thay identity.
5. **Caption khớp ảnh:** tiếng Việt rõ và đủ dấu, không bị cắt; caption mô tả actor/action thật sự trong ảnh, gắn đúng scene/panel. Comic 2×2 theo đúng thứ tự; Gradio gallery và file tải đúng comic.

## Phiếu riêng cho từng người chấm

Mỗi ô tiêu chí dùng acceptable / discrepancy / uncertain; để trống nếu chưa xem. Với discrepancy/uncertain, ghi evidence source + scene/JSON path + quote hoặc vùng ảnh + explanation. Không tự chuyển uncertain thành fail/clean. Có thể nhiều findings trên một scene; dùng các dòng bổ sung dưới cùng case/scene.

| Scene | Đúng nhân vật | Đúng hành động | Trình tự/key event | Ngoại hình xuyên cảnh | Caption–ảnh | Evidence và giải thích |
|---|---|---|---|---|---|---|
| 1 | | | | | | |
| 2 | | | | | | |
| 3 | | | | | | |
| 4 | | | | | | |

Đánh giá ending/toàn chuỗi: [chưa review]. Source images, panel PNG, comic và download đã mở: [chưa xác nhận]. Kết luận người chấm: [chưa review].

TV1/TV2/TV3 điền độc lập, sau đó tổng hợp bất đồng để con người adjudicate; giữ phiếu ban đầu. Không dùng phép đa số hoặc AI để giả lập unanimous approval; nếu chưa thống nhất thì giữ unresolved. Chỉ sau review nội dung và quyền dùng mới duyệt chia sẻ/đưa vào báo cáo. Technical pipeline PASS, schema PASS, hints generated hoặc gate không block đều không đủ cho semantic acceptance/release.
