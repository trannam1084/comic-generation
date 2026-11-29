# Review storage policy — 30/11/2026

**GPU E2E NOT RUN; chưa xác nhận 19,50 GiB đủ.** Đây là engineering CPU,
không phải phê duyệt GPU hoặc quyền sử dụng model/data.

## Nguồn và trạng thái branch

[PR #49](https://github.com/trannam1084/comic-generation/pull/49) nêu yêu cầu
review dung lượng và giữ gate bảo thủ. Đã đối chiếu ZIP private preflight v2
SHA-256 `49887b1254d99364dd2486792fab9cea30ec7131e2e5a9ffb63daa9f8c2140de`:
4 members, CRC và 3 internal checksums PASS. ZIP không được đưa lên GitHub.
Worker báo 20.936.192.000 bytes trống tại repository filesystem, hai T4; chưa
đo mounts/cache/Xet/Gradio temp, cache dedup hoặc đỉnh disk khi tải model.

PR #48 đã merge vào nhánh `feat/release-evidence-harness-20261129`, **không phải
main**, sau mốc PR #47 được merge. Vì vậy không coi code adaptive của PR #48
hoặc synthetic test `19.5 GiB PASS` là khả năng đã kiểm chứng trên main/Kaggle.
PR này dựa trên main, không đưa adaptive threshold đó vào production.

## Kiểm kê tại đúng pinned revisions (metadata-only)

| Thành phần | Bytes | GiB | Căn cứ |
|---|---:|---:|---|
| Qwen, gồm tokenizer/config/index và hai shards | 6.183.451.098 | 5,7588 | Metadata 9 runtime files |
| SDXL, đúng production `ALLOW_PATTERNS` | 6.941.187.937 | 6,4645 | Metadata 18 files |
| Tổng payload | 13.124.639.035 | 12,2233 | Không phải disk high-watermark |

Qwen pin `aa8e72537993ba99e69dfaafa59ed015b17504d1`, SDXL pin
`f70ad5bce436c640d23fc02cd0a6ccc787280b6e`. Không thay revisions/prompts/scheduler.
Không tải weights. Kiểm kê trước chỉ tính Qwen weights (~12,21 GiB tổng hai
model) bỏ sót tokenizer/config/index. Metadata size/checksum không chứng minh
runtime compatibility, quyền sử dụng hoặc đã thực hiện inference.

## Quyết định và triển khai

Giữ **25 GiB minimum floor trên từng filesystem chứa model cache**. Không
cấp credit cho warm cache, symlinks hoặc hardlinks; v2 chưa xác minh chúng.
Floor là kiểm tra tối thiểu, không phải bảo đảm chạy được chỉ cần đúng 25 GiB.

Factory truyền `config.resolved_cache_dir` cho cả Qwen và SDXL. Với harness,
schema v1 lịch sử dùng `/kaggle/working/hf_cache`; schema v2 mới lấy exact
frozen scratch/cache/output paths theo [Kaggle scratch storage](kaggle_scratch_storage.md).
Không tự chuyển model sang cache khác,
không xóa cache, không tự đặt biến môi trường hoặc đổi inference settings.

CLI harness luôn chạy storage audit trước `execute()`/factory/model loading.
`runtime_audit()` không nhận execution paths chỉ là kiểm tra môi trường legacy;
không dùng kết quả đó thay cho gate per-filesystem của CLI.

`scripts/storage_preflight.py`:

- Đọc metadata đầy đủ ở pinned revisions, reject thiếu size, duplicate/path lạ,
  bool/negative/overflow bytes và thiếu runtime inventory.
- Resolve ancestor hiện có, đo `st_dev`, free bytes và kiểm tra read-only/access
  cho cache, output, Python tempfile và `GRADIO_TEMP_DIR` (hoặc tempfile/gradio).
  Không mkdir cache, không ghi probe lớn hoặc in environment dump.
- Gộp roles trên cùng `st_dev`, lấy **minimum free observation**, không cộng
  capacity của cùng mount nhiều lần; chi phí của các roles vẫn phải cộng.
- Tính `required = max(sum(components), floor)` cho mỗi filesystem. Cache floor
  25 GiB áp dụng **một lần mỗi filesystem**, không một lần mỗi model.
- Chỉ nhận effective `huggingface_hub.constants.HF_HUB_DISABLE_XET=True`.
  Environment được đặt sau khi Hub import có thể không có hiệu lực; gate sẽ
  reject. Xet cache/chunk high-watermark chưa có bound đã kiểm chứng nên
  không cho Xet chạy bằng cách dự đoán chunk cache. Không tự tắt Xet.
- Thiếu metadata, không xác định được writable filesystem hoặc Xet settings:
  **BLOCKED**, không download. Không có CLI override hạ threshold.

## Dự phòng — công khai mức độ bằng chứng

| Component | Phân bổ | Trạng thái |
|---|---|---|
| Model payload + potential snapshot/staging duplication | 2 × selected payload, không trừ cache cũ | Bound bảo thủ cho payload và một bản sao đầy đủ; không phải đo peak |
| Hub filesystem metadata | 32 MiB/model | Reserve engineering, chưa benchmark |
| Cache filesystem safety | 2 GiB/mount, cộng một lần | Reserve engineering |
| Output/evidence | 1 GiB | Reserve engineering cho source/panels/comic/JSON/ZIP |
| Python temp | 1 GiB | Reserve engineering, chưa đo runtime |
| Gradio temp/download | 1 GiB | Reserve riêng, dù cùng mount với Python temp |

Hugging Face có thể ghi `.incomplete` trên cache filesystem trước rename.
Không xem rename là một full copy, cũng không tự giả định symlink tiết kiệm:
charge hai full payload, giữ floor và chặn Xet chưa bounded. Không ghi model
checkpoints mới trong pipeline; không reserve cho training/optimizer state.
Existing file occupancy đã phản ánh trong free bytes; không cộng lại vào
incremental requirement hoặc suy ra content integrity từ file size.

Bốn source PNG 1024×1024 RGB có ~12 MiB pixel data. Cộng bốn panels, comic
1060×1320, PNG overhead, ZIP (có thể gần nguyên kích thước PNG), Gradio copies
và JSON vẫn phải ghi riêng; đây là phân tích allocation, **không phải số bytes
ảnh SDXL đã sinh**. Reserve 1 GiB output và hai temp reserves không được gọi
là measured peak. Không sửa output resolution hoặc sinh PNG để giả evidence.

Nếu tất cả roles cùng filesystem, policy cần **31.685.096.054 bytes (~29,51
GiB)** cho inventory này; lớn hơn floor 25 GiB và lớn hơn 19,50 GiB hiện có.
Nếu output/temp nằm mount khác, cache vẫn cần max(25 GiB, hai payload + cache
metadata/safety), và từng mount output/temp phải đủ phần của nó. Chưa có số đo
v2 cho layout thực đó. Không dùng free disk laptop làm số đo của worker.

**Kết luận:** không đủ bằng chứng để hạ gate hoặc tuyên bố Kaggle 19,50 GiB
an toàn. Cần writable storage có đủ free theo từng target, hoặc một revision
riêng có bằng chứng runtime về dedup, download/temp/Xet bounds trước khi xét
ngưỡng thấp hơn. Không dùng `/kaggle/input` làm writable cache theo giả định.
Gate không reservation; concurrent processes, quotas và mount races vẫn là
hạn chế cần kiểm tra lại ngay trong lượt được phê duyệt.

## Kiểm thử và bước sau

```bash
.venv/bin/python -m pytest tests/test_storage_preflight.py tests/test_real_e2e_smoke.py -q
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
```

Fixtures đều synthetic: shared/split devices, minimum free, read-only, missing
observations, invalid bytes/overflow, revision/file metadata drift, effective
Xet flag, lazy factory cache routing và chặn trước download. Không GPU imports,
weights, package installs hay Kaggle execution trong task CPU này. Kết quả
actual suite và CI được ghi trong PR, không coi synthetic fixtures là GPU PASS.

Approval inference mới phải pin exact reviewed source, gồm module storage,
40 dependencies cũ được cập nhật theo source mới và font assets. expected_packages
lấy từ v2 (không tự đổi packages); runtime mới phải recheck. Flags execution và
rights giữ false đến khi người có thẩm quyền phê duyệt. Trước khi xin chạy phải
có storage plan đáp ứng gate; budget sau đó mới là một request 1800 giây,
1 initial + tối đa 2 Qwen repairs và 4 SDXL scenes, không public Gradio share.

Xem [Kaggle workflow](kaggle_workflow.md), [evidence handoff](gpu_e2e_handover.md)
và [release gates](system_release_checklist.md). Report/album permissions và
human visual review tiếp tục là điều kiện riêng, không tự mở qua CPU CI.

## Review follow-up trên PR #50

- Xet phải được cấu hình **khi khởi động process**, trước import Hub/Gradio/
  Transformers. Ví dụ dưới đây là hướng dẫn cho lượt đã được phê duyệt, chưa
  được chạy trên worker trong task CPU này:

  ```bash
  HF_HUB_DISABLE_XET=1 python scripts/real_e2e_smoke.py \
    --output-root /PRIVATE/PREFLIGHT_OUTPUT --check-model-access
  ```

  Không gọi `os.environ[...] = '1'` sau khi Hub đã import để giả là đã tắt Xet;
  không reload module/monkeypatch constants để vượt gate. Subprocess CPU dùng
  Hub thật kiểm tra cả flag đặt trước import và flag đặt quá muộn. CLI không tự
  sửa environment của worker; notebook approval cuối phải truyền flag trước
  khi khởi động Python subprocess. CPU Hub version được ghi riêng, không coi
  đó là bằng chứng đã test lại worker v2.
- Ở schema v1 lịch sử, `MODEL_CACHE_DIR` dùng chung giữa preflight và execution;
  schema v2 thay bằng exact `storage.cache_dir` của frozen plan;
  factory chuyển nguyên path này vào cả Qwen và SDXL. Python temp lấy từ
  `tempfile.gettempdir()`; Gradio temp lấy trực tiếp public
  `gradio.utils.get_upload_folder()`, gồm fallback khi environment là chuỗi
  rỗng. Render target `<session>/render` phải thuộc cùng writable filesystem
  với output/evidence đã budget; khác mount thì chặn, không âm thầm bỏ qua.
- Audit ghi exact target, existing ancestor, `target_exists` và `precheck_only`.
  Quyền ghi của ancestor không chứng minh target tương lai sẽ tạo thành công.
  Symlink/mount/quota có thể đổi sau kiểm tra; đây **không phải reservation hay
  atomic security boundary**. Những thiếu hụt đo được bị chặn trước factory/
  download. Lỗi IO/ENOSPC phát sinh sau precheck vẫn phải dừng, giữ partial
  evidence và không retry/fallback; không tuyên bố loại bỏ mọi race.
- PR #49 là tài liệu quyết định trước engineering; các yêu cầu chính đã được
  giữ trong tài liệu này. Có thể đóng PR #49 dưới dạng superseded **sau khi**
  PR #50 merge; hiện không tự đóng hoặc merge hai PR.
- Approval dùng PR HEAD chỉ là candidate. Sau review/merge phải freeze lại
  **exact main/release SHA**, kiểm tra các dependency bytes tại SHA đó, tạo
  hashes notebook/plan mới và chạy CI ở release commit. Không lấy SHA merge
  dự đoán hoặc PR CI làm bằng chứng release. Không tự bật approval flags.

Kế hoạch hiện hành ưu tiên [Kaggle scratch miễn phí](kaggle_scratch_storage.md).
[GPU environment options](gpu_environment_options.md) giữ khảo sát lịch sử, không phải
phê duyệt hoặc khuyến nghị dùng dịch vụ trả phí trong task này.
