# Kaggle miễn phí: frozen scratch cache và saved evidence

**CPU engineering/preparation only — chưa có Kaggle execution mới hoặc GPU E2E.**
Không sử dụng Google Cloud/Runpod trả phí theo lựa chọn hiện tại của nhóm.

## Căn cứ và điều chưa biết

[Tài liệu Kaggle chính thức](https://www.kaggle.com/docs/notebooks) phân biệt
khoảng 20 GB saved output tại `/kaggle/working` với scratch ngoài thư mục đó,
không được lưu sau phiên. Tài liệu không chứng nhận mọi path scratch hoặc
capacity của worker cụ thể. [Issue #13](https://github.com/trannam1084/comic-generation/issues/13)
đề xuất khảo sát `/kaggle/tmp`; đó là ứng viên, không phải số đo.

ZIP preflight v2 giữ nguyên SHA-256
`49887b1254d99364dd2486792fab9cea30ec7131e2e5a9ffb63daa9f8c2140de`, CRC và
3 internal checksums. Nó chỉ có `disk_free_bytes` tại source filesystem; không
có per-path `st_dev`/statvfs cho working, `/tmp`, `/kaggle/tmp`, `/kaggle/temp`.
Không suy ra chúng cùng hay khác mount, tồn tại hay writable từ 19,50 GiB đó.

Ưu tiên đo `/kaggle/tmp`, sau đó `/kaggle/temp`, `/tmp`. `/tmp` thường là Python
temp nhưng vẫn chưa xác nhận đủ dung lượng trên worker. Không tạo missing
scratch để giả là đã có mount; không dùng symlink hoặc fallback tự động.

## Frozen execution plan schema v2

Đây là ví dụ **chưa approved**, path còn cần đo và review trước inference:

```json
{
  "schema_version": "2",
  "storage": {
    "scratch_root": "/kaggle/tmp",
    "cache_dir": "/kaggle/tmp/comic-generation/hf_cache",
    "output_root": "/kaggle/working/outputs/real_e2e_sessions",
    "persistence": "kaggle_working"
  }
}
```

Đoạn trên chỉ minh họa phần storage của full plan, không phải plan chạy được.
Full plan vẫn yêu cầu exact source/hash/model/prompt/packages/input/budget và
hai flags `gpu_execution_approved=false`, `rights_confirmed=false` đến khi có
approval. Đổi một path làm checksum plan thay đổi. Không có environment hay
CLI override cho cache của schema v2.

`real_e2e_smoke.py` lấy cùng path từ validated plan cho runtime audit và
production factory. Cả Qwen/SDXL dùng chung `PipelineConfig.cache_dir`, không
viết lại loader/inference. Scratch root phải tồn tại, canonical, writable;
cache phải nằm dưới root đó, khác `st_dev` của output. Read-only, missing,
redirected paths hoặc shared mount đều BLOCKED. Không tạo cache khi gate fail.
Schema v1 còn đọc được cho đối chiếu lịch sử; inference mới yêu cầu schema v2.

Output CLI phải trùng exact frozen output base. Root saved-output phải thuộc
`/kaggle/working`, canonical, cùng filesystem writable với working; render và
ZIP nằm trong cây này. Không cho caller dùng scratch làm evidence output rồi
tuyên bố đã persist. Prefix location là điều kiện lưu theo Kaggle, không phải
bằng chứng artifact đã được upload/retrieved sau phiên; phải xác minh ZIP sau
terminal status. Hiện chưa hỗ trợ provider/external persistence khác ở schema v2.

## Guard và budget không giảm

Giữ [storage policy](storage_policy_review.md): cache floor **25 GiB mỗi
filesystem**, cold payload + full duplication/staging, 32 MiB metadata/model,
2 GiB cache safety/mount, và 1 GiB cho mỗi role output/Python temp/Gradio temp.
Không credit warm cache/symlink, không cộng free capacity cùng `st_dev` hai lần.
Effective Xet flag phải true trước Hub import; không tự sửa environment để vượt gate.

Metadata selected payload đầy đủ là 13.124.639.035 bytes, không phải peak.
Cache riêng chỉ chứa hai model cần **28.463.870.582 bytes (~26,51 GiB)** theo
budget hiện tại (cao hơn floor 25 GiB). Nếu Python/Gradio temp cùng scratch,
cộng reserves tương ứng. Output filesystem phải đủ reserve riêng; nó không
cần giữ weights. All-shared budget vẫn **31.685.096.054 bytes (~29,51 GiB)**,
nhưng shared layout không đủ điều kiện gọi là scratch riêng của schema v2.

Vì vậy audit **có thể PASS** khi measured scratch đủ budget, working/temp đủ
phần của chúng, Xet/config/prompt/source/packages hợp lệ và các paths writable.
Synthetic CPU tests chứng minh logic đó; chưa chứng minh worker thật đạt.

## Preflight CPU-only được chuẩn bị

`scripts/kaggle_scratch_preflight.py` khảo sát đúng bốn paths: working và ba
scratch candidates. Đo exists, canonical path, `st_dev`, available/free/total
blocks bằng statvfs, read-only/access flags. Với directory tồn tại và có quyền
ghi, tạo exclusive file 6 byte, fsync và xóa đúng file của mình; không đọc/xóa
file cũ, không mkdir scratch/cache hoặc tạo weights. Target chưa tồn tại chỉ
được đánh dấu missing, không dùng free của parent làm kết quả scratch.

Script không gọi model/Hugging Face API hay network, không import Torch,
Transformers, Diffusers, không cài packages. Nếu Hub constants có sẵn, ghi
effective Xet state; thiếu thì not_checked và không mở gate. Budget metadata
pin hai model/revisions và selected sizes được freeze từ CPU preparation.
Các paths temp là đề xuất/environment; actual production Gradio API được
kiểm tra lại trong GPU E2E. `gpu_runtime_ready` luôn false trong CPU survey.

ZIP whitelist: `filesystem_audit.json`, `session_manifest.json`,
`budget_manifest.json`, `checksums.json`. Cache, weights, source checkout,
credentials, environment dumps, raw logs và annotations không vào ZIP. Giữ
unique output session; archive có CRC và 3 internal checksums. Chỉ sau tải
đúng saved-version ZIP mới xác nhận persistence thực tế.

Notebook/metadata/approval hashes nằm private ngoài Git. Notebook mặc định
`ENABLE_PREFLIGHT=False`, empty outputs; embed hai script đúng SHA và ghi
source tạm vào `/tmp`, nên không cần clone/download source hoặc Internet.
Proposed CPU worker, private, Internet/GPU/TPU off, **một request 180 giây**,
0 weights/API/inference/install. Không cần GPU để khảo sát filesystem; CPU
layout có thể khác GPU layout, không lấy CPU PASS thay GPU runtime guard.

Sau explicit approval mới upload private `--no-run`, verify source/visibility,
rồi gửi đúng một CPU execution. Không gửi request trong preparation task này.
Sau kết quả mới chọn exact scratch root và freeze inference package từ source
đã review/merge; GPU run vẫn cần approval riêng và recheck trước model load.

## CPU verification

```bash
.venv/bin/python -m pytest tests/test_kaggle_scratch_storage.py tests/test_storage_preflight.py tests/test_real_e2e_smoke.py -q
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
```

Fixtures synthetic kiểm tra shared/separate mounts, insufficient/missing/
read-only scratch, wrong frozen paths/hash, Xet, production factory reuse và
ZIP chỉ nằm saved output. Fake images/runtime chỉ là CPU software tests,
không phải ảnh SDXL hoặc model-quality evidence.
