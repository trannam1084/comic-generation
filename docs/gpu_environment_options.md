# Phương án môi trường GPU — khảo sát lịch sử 30/11/2026

**Quyết định mới của người dùng: chỉ Kaggle miễn phí.** Các phương án trả phí
dưới đây không thuộc kế hoạch hiện hành; xem [Kaggle scratch storage](kaggle_scratch_storage.md).
Không tạo tài nguyên hoặc dùng billing từ khảo sát này.

**Chỉ kiểm tra khả thi/giá công khai. Không tạo VM/Pod, đặt chỗ, cài packages,
model weights hoặc chạy inference.** Availability, quota, driver và giá chính
xác của tài khoản/region chưa được xác nhận.

## 1. Kaggle hiện tại: chưa đủ evidence storage

[Kaggle documentation](https://www.kaggle.com/docs/notebooks) nêu allowance
saved output tại `/kaggle/working` khoảng 20 GB. Điều này không xác nhận mọi
filesystem writable đều chỉ có 20 GB, cũng không bảo đảm có scratch lớn hơn.
Preflight v2 thực tế chỉ đo ~19,50 GiB tại source filesystem; không có số đo
scratch/temp/cache khác. Không đổi tên path hoặc tạo symlink để gọi đó là
storage mới; phải đo `st_dev` và free bytes của target thực. `/kaggle/input`
không được giả định writable. Không upload weights thành dataset để lách gate.

Với code hiện tại cache path cố định `/kaggle/working/hf_cache`, chưa có cơ sở
để chọn Kaggle này cho E2E. Nếu có scratch writable đủ dung lượng, cần review
explicit path wiring/approval mới trước khi dùng; không tự hạ 25 GiB floor.
Không gửi một preflight mới chỉ để tìm scratch trong task này.

## 2. Ưu tiên kỹ thuật: Google Compute Engine, hai T4 + 100 GiB disk

Cấu hình đề xuất: N1 `n1-standard-8` (8 vCPU, 30 GiB RAM), **2 T4**, một disk
writable 100 GiB (ưu tiên balanced cho tải model), Linux/driver/image được
review. N1 hỗ trợ hai T4 trong cấu hình này theo [GPU machine types](https://docs.cloud.google.com/compute/docs/gpus).
Hai T4 giữ nguyên hardware gate hiện hành; không cần đổi GPU thành một model
khác hoặc hỗ trợ single-GPU/offload.

Bố trí mount được duyệt: disk 100 GiB tại `/kaggle/working` để giữ nguyên cache
path production, checkout/output trên cùng mount. Python/Gradio temp phải đo
riêng nếu còn ở boot filesystem; không cộng free của hai mount để bù cho nhau.
100 GiB provisioned **không đồng nghĩa** 100 GiB free: phải kiểm tra ít nhất
budget ~29,51 GiB theo layout thực, permissions, quotas và package footprint.

Giá tham chiếu công khai cho Iowa (không phải quotation tài khoản):

| Thành phần | Giá công khai / cách dự toán |
|---|---|
| Hai T4 | 2 × USD 0,35/GPU-hour = USD 0,70/hour |
| N1 VM CPU/RAM | Quote theo region; chưa xác minh được bảng N1 cụ thể trong lượt đọc hiện tại |
| Balanced disk 100 GiB | 100 × USD 0,000136986/GiB-hour ≈ USD 0,01370/hour |
| Compute 30 phút | USD 0,35 GPU + nửa giờ VM + ~USD 0,00685 disk; chưa gồm boot disk, IP, egress, thuế/setup |

Nguồn: [GPU pricing](https://cloud.google.com/products/compute/gpus-pricing?hl=en),
[disk pricing](https://cloud.google.com/compute/disks-image-pricing),
[VM pricing](https://cloud.google.com/products/compute/pricing/general-purpose).
Chưa đưa giá VM chưa đọc được thành giá verified. Có thể dự trù USD 3–5 cho
một buổi setup + một run như **planning cap đề xuất**, phải lấy quote tổng từ
console trước phê duyệt; cap không phải cam kết giá nhà cung cấp hay benchmark.
Không tự sử dụng credits, thêm billing hoặc xin quota thay người dùng.

Cần người dùng xác nhận project/billing có sẵn, T4 quota/region, ngân sách,
image/dependency setup, quyền dùng input/model và eventual teardown disk/VM.
Không gửi credentials vào chat. Mọi setup có cài packages hoặc khởi tạo tài
nguyên cần quyền riêng; chưa được phép trong task này.

## 3. Runpod: phương án giá thấp nhưng chưa khớp hardware gate

Trang [Runpod pricing](https://www.runpod.io/pricing) liệt kê RTX A5000 24 GB
USD 0,27/GPU-hour, RTX 3090 24 GB USD 0,50/GPU-hour; volume đang chạy
USD 0,10/GB-month. Nếu host có **hai A5000 cùng Pod**, compute lý thuyết
USD 0,54/hour; 100 GB volume khoảng USD 10/month được prorate theo thời gian.
30 phút compute khoảng USD 0,27, chưa cộng storage/CPU option/setup/thuế.
Đây không phải xác nhận host hai GPU đang available hoặc giá checkout cuối.
[Billing documentation](https://github.com/runpod/docs/blob/main/accounts-billing/billing.mdx)
nêu storage tiếp tục tính phí khi Pod dừng và credit không hoàn lại.

Hai A5000/3090 có khả năng tài nguyên phù hợp, nhưng **harness hiện chỉ chấp
nhận T4** và environment chưa đo. Không coi Runpod READY hoặc tự đổi guard.
Muốn chọn cần approval hardware/environment mới, CPU review guard tương ứng,
quote/billing/image/disk và một lần E2E được duyệt riêng. Không đưa single-GPU
A6000 vào cấu hình hai device hiện hành như một phương án thay thế ngầm.

## Kết luận vận hành

Khuyến nghị hiện hành: khảo sát [Kaggle scratch miễn phí](kaggle_scratch_storage.md),
giữ hai T4 và mọi storage guard. Chưa đo scratch thì chưa chọn path hoặc mở
GPU gate. Các phần GCE/Runpod phía trên là khảo sát lịch sử, không còn thuộc
kế hoạch được người dùng cho phép và không được khởi tạo trong task này.

Sau source được review và merge: freeze exact release SHA/41 hashes, image và
package versions, input, startup Xet flag, mount layout, một request 1800 giây
(1 initial + tối đa 2 repairs, 4 SDXL scenes), quyền dùng và budget. Chỉ sau
approval mới tạo tài nguyên/tải weights/chạy. Không public Gradio; nghiệm thu
HTTP/download trong worker rồi kiểm tra bốn ảnh và comic bằng mắt.
