# Kiểm toán dung lượng lưu trữ (P0) — Qwen + SDXL trên Kaggle 2× T4

**Ngày lập:** 29/11/2026  
**Mốc mã nguồn gốc đối chiếu:** PR #47 HEAD `268d36571c81ea52c77ece1c4cb5e2c13d2fae7b`  
**Trạng thái inference hiện tại:** **BLOCKED** (chưa tải model weights, chưa chạy GPU E2E; chờ review/merge P0 PR, preflight v3 xác minh filesystem thực tế trên worker, và ký duyệt `rights_confirmed` + `gpu_execution_approved`).

---

## 1. Mục tiêu và phạm vi P0

Tài liệu này xác minh tính khả thi về **disk/storage** (không nhầm với VRAM của 2 GPU Tesla T4 hay quota giờ GPU Kaggle) để chạy cùng lúc:
- `Qwen/Qwen2.5-3B-Instruct` @ `aa8e72537993ba99e69dfaafa59ed015b17504d1` trên `cuda:0`
- `Lykon/dreamshaper-xl-v2-turbo` @ `f70ad5bce436c640d23fc02cd0a6ccc787280b6e` trên `cuda:1`

trên **một phiên Kaggle 2× T4** có `20,936,192,000` bytes (`19.498 GiB`) dung lượng trống đo được trên `/kaggle/working` tại preflight v2 (`real-e2e-a36e3nu5.zip`, SHA-256 `49887b1254d99364dd2486792fab9cea30ec7131e2e5a9ffb63daa9f8c2140de`).

---

## 2. Kiểm kê file từ Hugging Face Hub metadata (Read-Only, không tải weights)

Nguồn kiểm tra: `huggingface_hub.HfApi().model_info(repo_id, revision=revision, files_metadata=True)` và HTTP `HEAD` ngày 29/11/2026. Cache local chưa có snapshot của hai model này.

### 2.1. Qwen — `Qwen/Qwen2.5-3B-Instruct` (`aa8e72537993ba99e69dfaafa59ed015b17504d1`)

`src/story_generator/qwen_backend.py` gọi `AutoTokenizer.from_pretrained` và `AutoModelForCausalLM.from_pretrained(..., dtype=torch.float16, trust_remote_code=False, use_safetensors=True, cache_dir=cache_dir)`.

| File trong revision ghim | Vai trò | Kích thước (bytes) |
|---|---|---:|
| `model-00001-of-00002.safetensors` | Trọng số shard 1 (LFS/Xet) | 3,968,658,944 |
| `model-00002-of-00002.safetensors` | Trọng số shard 2 (LFS/Xet) | 2,203,268,048 |
| `tokenizer.json` | Tokenizer fast | 7,031,645 |
| `vocab.json` | BPE vocab | 2,776,833 |
| `merges.txt` | BPE merges | 1,671,839 |
| `model.safetensors.index.json` | Weight map index | 35,581 |
| `tokenizer_config.json` | Cấu hình tokenizer | 7,305 |
| `config.json` | Cấu hình model | 661 |
| `generation_config.json` | Cấu hình generation | 242 |
| **Tổng runtime Qwen (9 files)** | **Dùng khi nạp model** | **6,183,451,098 (5.7588 GiB)** |
| `.gitattributes`, `LICENSE`, `README.md` | Không tải bởi transformers runtime | 13,837 |

*Lưu ý:* Kiểm kê nháp trước đây chỉ cộng hai file `.safetensors` (`6,171,926,992` bytes) và bỏ sót `11,524,106` bytes (~`10.99 MiB`) của tokenizer/index/config.

### 2.2. SDXL — `Lykon/dreamshaper-xl-v2-turbo` (`f70ad5bce436c640d23fc02cd0a6ccc787280b6e`)

`src/image_generator/sdxl_generator.py` gọi `snapshot_download(..., allow_patterns=list(ALLOW_PATTERNS), cache_dir=...)` sau đó nạp bằng `AutoPipelineForText2Image.from_pretrained(..., dtype=torch.float16, variant="fp16", use_safetensors=True, local_files_only=True)` (`local_files_only=True` bảo đảm không tải thêm file ngoài `ALLOW_PATTERNS`).

| File khớp `ALLOW_PATTERNS` | Pattern khớp | Kích thước (bytes) |
|---|---|---:|
| `unet/diffusion_pytorch_model.fp16.safetensors` | `unet/diffusion_pytorch_model.fp16.safetensors` | 5,135,149,760 |
| `text_encoder_2/model.fp16.safetensors` | `text_encoder_2/model.fp16.safetensors` | 1,389,382,176 |
| `text_encoder/model.fp16.safetensors` | `text_encoder/model.fp16.safetensors` | 246,144,152 |
| `vae/diffusion_pytorch_model.fp16.safetensors` | `vae/diffusion_pytorch_model.fp16.safetensors` | 167,335,342 |
| `tokenizer/vocab.json` | `tokenizer/*` | 1,059,962 |
| `tokenizer_2/vocab.json` | `tokenizer_2/*` | 1,059,962 |
| `tokenizer/merges.txt` | `tokenizer/*` | 524,619 |
| `tokenizer_2/merges.txt` | `tokenizer_2/*` | 524,619 |
| `unet/config.json` | `unet/config.json` | 1,773 |
| `tokenizer_2/tokenizer_config.json` | `tokenizer_2/*` | 856 |
| `tokenizer/tokenizer_config.json` | `tokenizer/*` | 705 |
| `model_index.json` | `model_index.json` | 671 |
| `vae/config.json` | `vae/config.json` | 602 |
| `tokenizer/special_tokens_map.json` | `tokenizer/*` | 588 |
| `text_encoder_2/config.json` | `text_encoder_2/config.json` | 570 |
| `text_encoder/config.json` | `text_encoder/config.json` | 560 |
| `scheduler/scheduler_config.json` | `scheduler/*` | 558 |
| `tokenizer_2/special_tokens_map.json` | `tokenizer_2/*` | 462 |
| **Tổng SDXL `ALLOW_PATTERNS` (18 files)** | **Khớp `fnmatch` & `filter_repo_objects`** | **6,941,187,937 (6.4645 GiB)** |

Các file bị `ALLOW_PATTERNS` **loại trừ thành công** (không tải):
- 3 checkpoint đơn file ở root (`DreamShaperXL_Turbo_V2-SFW.safetensors`, `DreamShaperXL_Turbo_v2.safetensors`, `DreamShaperXL_Turbo_v2_1.safetensors`): `20,817,660,750` bytes (`19.39 GiB`)
- 4 file trọng số FP32 (`unet`, `text_encoder_2`, `text_encoder`, `vae` bản không `.fp16`): `13,876,988,372` bytes (`12.92 GiB`)
- `.gitattributes`, `README.md`: `3,054` bytes

### 2.3. Tổng dung lượng payload thuần của hai model

```text
Qwen runtime (9 files):   6,183,451,098 bytes  ( 5.7588 GiB)
SDXL ALLOW_PATTERNS (18): 6,941,187,937 bytes  ( 6.4645 GiB)
------------------------------------------------------------
Tổng payload 27 files:   13,124,639,035 bytes  (12.2233 GiB)
```

---

## 3. Lỗi nghiêm trọng phát hiện tại PR #47 (`268d3657`)

1. **`src/factory.py` không truyền `cache_dir` sang SDXL:**  
   `build_pipeline()` truyền `cache_dir=config.resolved_cache_dir` cho `QwenStoryBackend`, nhưng dòng khởi tạo `SDXLConfig(device=config.resolved_image_device)` bỏ quên `cache_dir`. Khi `scripts/real_e2e_smoke.py` đặt `cache_dir='/kaggle/working/hf_cache'`, Qwen tải vào `/kaggle/working/hf_cache` còn SDXL tải vào mặc định `~/.cache/huggingface/hub` (`/root/.cache/huggingface/hub` trên hệ thống file khác).
2. **`src/configuration.py` khóa `cache_dir` chỉ cho `qwen`:**  
   Không cho đặt `cache_dir` nếu chỉ bật `image_backend='sdxl'` với `story_backend='mock'`.
3. **Preflight disk guard tĩnh `25 GiB` và mù filesystem (`scripts/real_e2e_smoke.py`):**  
   - Chỉ đo `shutil.disk_usage(ROOT).free`, không đo từng filesystem (`st_dev`) của `qwen_cache_dir`, `sdxl_cache_dir`, `HF_XET_CACHE`, `output_root` và `temp_dir`.
   - Không kiểm tra hỗ trợ symlink trên filesystem cache (nếu symlink không hoạt động, `huggingface_hub` copy blob sang `snapshots/` làm tốn **2× = `24.447 GiB`**).
   - Không kiểm tra `hf_xet`: HTTP `HEAD` xác nhận cả hai model trên Hugging Face đều trả `x-xet-hash`. Nếu `hf_xet` có mặt trên worker và không đặt `HF_HUB_DISABLE_XET=1`, `xet_get` lưu chunk cache bổ sung vào `HF_XET_CACHE`, có thể nhân đôi dung lượng tiêu thụ trên cùng filesystem hoặc ghi sang `/root/.cache/huggingface/xet`.
   - Không trừ các file đã cache hợp lệ và không fail closed khi thiếu `siblings`/size metadata.

---

## 4. Mô hình tính toán bảo thủ (Conservative Storage Math)

Chính sách adaptive storage preflight (`STORAGE_POLICY_VERSION = "2026-11-29.p0-adaptive-v1"`) gom yêu cầu theo từng **`st_dev` filesystem** thực tế:

- **Tải về model:** tổng `size_bytes` của các file còn thiếu/hỏng trong `snapshots/<revision>/...`; nhân **×2** nếu không xác minh được symlink deduplication trên filesystem cache (`symlinks_verified == False`).
- **HF cache metadata overhead:** `32 MiB` (`33,554,432` B) mỗi model cần tải (`64 MiB` cho 2 model).
- **Download staging / transient buffer:** `1 GiB` (`1,073,741,824` B) cho mỗi filesystem đang có file tải xuống (phòng nhiều worker đồng thời của `snapshot_download` và `.incomplete` trước `os.replace`).
- **Xet chunk cache:** nếu `hf_xet` được cài và `HF_HUB_DISABLE_XET` không bật, cộng thêm `remaining_download_bytes` lên filesystem chứa `HF_XET_CACHE`.
- **Outputs & evidence ZIP:** `256 MiB` (`268,435,456` B) trên filesystem của `output_root` (4 source PNG 1024×1024 + 4 panels + comic 1060×1320 + JSONs + ZIP).
- **Temp space:** `512 MiB` (`536,870,912` B) trên filesystem của `temp_dir` (Gradio/Pillow/tempfile).
- **Safety margin:** `2 GiB` (`2,147,483,648` B) trên mọi filesystem chứa cache/output (hoặc `512 MiB` nếu một filesystem chỉ chứa riêng `temp_dir`).

### Bảng kịch bản trên `/kaggle/working` (`20,936,192,000` B = `19.498 GiB` trống từ preflight v2)

| Kịch bản | Tổng yêu cầu trên FS cache (bytes / GiB) | So với `19.498 GiB` | Kết luận preflight |
|---|---:|---:|---|
| **A. Unified `cache_dir`, symlinks OK, `HF_HUB_DISABLE_XET=1` (hoặc không có `hf_xet`), `/tmp` FS riêng** | `16,681,408,827` B (`15.536 GiB`) | **Dư `+3.963 GiB`** | **PASS** |
| **B. Như A, nhưng `/tmp` dùng chung FS `/kaggle/working`** | `17,218,279,739` B (`16.036 GiB`) | **Dư `+3.463 GiB`** | **PASS** |
| **C. Symlinks không hỗ trợ hoặc chưa xác minh (`2×` copy)** | `29,806,047,862` B (`27.759 GiB`) | **Thiếu `-8.261 GiB`** | **BLOCKED** |
| **D. `hf_xet` bật trên cùng FS `/kaggle/working`** | `28,906,047,862` B (`26.921 GiB`) | **Thiếu `-7.423 GiB`** | **BLOCKED** |
| **E. Thiếu `--check-model-access` hoặc thiếu `size` trong metadata** | Không xác định | Fail closed | **UNVERIFIED / BLOCKED** |

*Ghi chú về preflight v2:* Preflight v2 trên Kaggle chỉ đo `shutil.disk_usage(ROOT).free` (`19.498 GiB`) và chưa đo được `symlinks_verified`, sự hiện diện của `hf_xet`, cũng như `st_dev` và dung lượng trống của `/root/.cache/huggingface` hay `/tmp`. Vì vậy, cần **1 lượt preflight v3 (read-only, không tải weights)** sau khi review/merge P0 PR để lấy số đo thực tế các trường này trên worker Kaggle.

---

## 5. Đánh giá phương án dự phòng nếu một phiên Kaggle không đủ disk (chưa triển khai)

Chỉ áp dụng nếu preflight v3 trên worker thật cho thấy symlinks không hỗ trợ hoặc dung lượng `/kaggle/working` + `/` không đáp ứng được kịch bản A/B:

1. **Chạy tuần tự 1 tài khoản (Stage 1 Qwen → xóa cache Qwen → Stage 2 SDXL):**  
   Giảm đỉnh disk từ `15.54 GiB` xuống còn ~`10.3 GiB` (SDXL `6.46 GiB` + staging/output/margin `3.84 GiB`). Nhược điểm: không giữ đồng thời Qwen và SDXL trong cùng giao diện Gradio `--real` một lần bấm; cần thay đổi kiến trúc staging trung gian.
2. **Tách 2 worker Kaggle (Worker 1 Qwen → export storyboard JSON đã ký hash → Worker 2 SDXL + Render):**  
   Mỗi worker chỉ tải 1 model (~`5.76 GiB` hoặc `6.46 GiB`), nhưng phát sinh bài toán truyền artifact/provenance giữa phiên, không chạy trực tiếp live Gradio `--real` cho người dùng nhập summary mới trên 1 phiên.

Hiện tại, với lỗi `factory.py` đã sửa và cơ chế kiểm tra symlink/Xet/per-FS, phương án **1 phiên Kaggle 2× T4** có đủ biên an toàn dự kiến (`+3.46` đến `+3.96 GiB`) để ưu tiên kiểm chứng trước qua preflight v3.

---

## 6. Kết luận P0 và điều kiện mở khóa bước tiếp theo

- **Kết luận khả thi:** Chạy Qwen + SDXL trong một phiên Kaggle 2× T4 (`19.498 GiB` trống trên `/kaggle/working`) **KHẢ THI VỀ MẶT TOÁN HỌC DUNG LƯỢNG** (`15.536–16.036 GiB` yêu cầu bảo thủ) **chỉ khi** dùng unified `cache_dir`, xác minh symlink dedup thành công và không để `hf_xet` ghi trùng cache lên cùng filesystem (`HF_HUB_DISABLE_XET=1` nếu cần).
- **Trạng thái cổng phê duyệt GPU E2E hiện tại:** **`BLOCKED`** cho đến khi đạt đủ 3 điều kiện:
  1. Review và merge PR P0 trên nhánh riêng; cập nhật lại `source_commit` và 40 `source_hashes` trong bản kế hoạch DRAFT.
  2. Chạy **1 lượt Kaggle preflight v3 (read-only, không tải weights, không inference)** với `HF_HUB_DISABLE_XET=1` (hoặc kiểm chứng Xet/temp/symlinks) để xác nhận `ready_for_inference: true` từ worker thực.
  3. Nhóm trưởng / nhóm xác nhận thủ công `rights_confirmed: true` (giấy phép Qwen và SDXL OpenRAIL++) và `gpu_execution_approved: true`.
