# Qwen7B + FLUX experimental — CPU-tested integration, GPU NOT VERIFIED

## Nền tảng và trạng thái

Nhánh `feat/qwen7b-flux-experimental` bắt đầu tại integration
`73cd81480928e9c4a107a30faae6c3e2649a8be3` của PR60, chứa cả PR58 và PR59.
Main được kiểm tra là `c52b005`; các PR58/59/60 vẫn chưa merge. Không sửa các nhánh đó.
Giữ grounded v1.4 initial/repair, content gate v2, character gate, strict Shared Schema,
English eligibility và explicit uncertain advisory. Default CPU `mock/mock` không đổi.

| Story profile | Model/revision | Image backend | Trạng thái |
|---|---|---|---|
| qwen3b | Qwen/Qwen2.5-3B-Instruct @ aa8e72537993ba99e69dfaafa59ed015b17504d1 | sdxl | Baseline giữ nguyên |
| qwen7b | Qwen/Qwen2.5-7B-Instruct @ a09a35458c702b33eeacc393d103063234e8bc28 | sdxl | Experimental |
| qwen3b | Baseline ở trên | flux | Experimental |
| qwen7b | 7B ở trên | flux | Experimental |

SDXL vẫn là `Lykon/dreamshaper-xl-v2-turbo` revision
`f70ad5bce436c640d23fc02cd0a6ccc787280b6e`, 6steps/guidance2.0.
FLUX độc lập: `black-forest-labs/FLUX.1-schnell` revision
`169573f54945f633efbe126a40a5676b4228363c`, FlowMatchEulerDiscreteScheduler,
4steps/guidance0/max_sequence_length256, FP16; không giả lập bằng SDXL.

## Configuration và CLI

`PipelineConfig` thêm `story_model_profile`, `story_quantization`,
`flux_quantization`, `flux_offload`. `image_backend=flux` chọn FLUX; CLI
`--image-model-profile` ánh xạ trực tiếp sang field này. Auto quantization:
3B=`none`, 7B=`bnb4`. FLUX auto=`bnb4`, offload=`none`. Explicit values không
bị tự đổi; `none`/`bnb4`, offload `none`/`model` được validate nghiêm ngặt.
Explicit experimental settings trên mock/SDXL không bị lờ đi. Experimental budgets
không được vượt2repairs; explicit B0 max_retries0 vẫn được giữ.

YAML/environment vẫn opt-in qua `load_pipeline_config`, precedence defaults → YAML
→ supported environment → caller overrides; direct Python config không đọc env/.env.
YAML keys mới: `story.model_profile`, `story.quantization`, `image.flux_quantization`,
`image.flux_offload`. Env: `STORY_MODEL_PROFILE`, `STORY_QUANTIZATION`,
`FLUX_QUANTIZATION`, `FLUX_OFFLOAD`. Duplicate/unknown-key rejection giữ nguyên.

```python
from src.factory import PipelineConfig, build_pipeline
config = PipelineConfig(story_backend="qwen", story_model_profile="qwen7b",
    story_quantization="bnb4", image_backend="flux", flux_quantization="bnb4",
    flux_offload="none", story_device="cuda:0", image_device="cuda:1",
    max_retries=2, cache_dir="/tmp/comic-generation/hf_cache",
    output_dir="/kaggle/working/experimental/comics")
pipeline = build_pipeline(config)  # không import GPU stack, load, download hoặc generate
# pipeline.generate(original_summary) CHỈ sau approval GPU riêng.
```

CPU demo cũ vẫn an toàn:

```bash
python app.py --demo
python scripts/run_pipeline.py
```

Lệnh dưới đây là **GPU operation chưa chạy**, chỉ sau approval và preflight PASS:

```bash
HF_HUB_DISABLE_XET=1 python app.py --real --story-model-profile qwen7b --image-model-profile flux --story-quantization bnb4 --flux-quantization bnb4 --flux-offload none --story-device cuda:0 --image-device cuda:1 --cache-dir /tmp/comic-generation/hf_cache --output-dir /kaggle/working/experimental/comics --record-private-raw
```

Thay story profile bằng `qwen3b` và bỏ `--story-quantization bnb4` để dùng3B baseline;
thay image profile bằng `sdxl` và bỏ hai `--flux-*` để dùng SDXL. Không tự thêm
`--allow-uncertain-language`: mặc định uncertain block; explicit opt-in được ghi
uncertain_advisory/strict_policy_blocked/operator_override. Unsupported luôn block.
Không có semantic-triggered repair hoặc fallback. Raw capture cần quyền dữ liệu riêng.

## Lazy runtime và low-memory policy

Một Qwen instance dùng chung initial/repair, cache runtime sau load. 7B NF4 dùng
Transformers BitsAndBytesConfig, compute FP16, double quant và `device_map={"":"cuda:0"}`;
không gọi `.to()` sau load quantized model, không auto/balanced partition nhiều GPUs.
FLUX NF4 lượng tử transformer và T5 bằng hai BitsAndBytesConfig tương ứng Diffusers/
Transformers; tất cả components ở cùng pinned revision. CLIP/VAE không quantize.

Default `flux_offload=none`: hai components quantized được nạp trên GPU1; chỉ chuyển
CLIP/VAE, không whole-pipeline `.to()` hoặc BF16 cast. Optional `model` dùng
`enable_model_cpu_offload(gpu_id=1,device="cuda")`, không kết hợp pipeline device_map
multi-GPU. VAE slicing/tiling được bật. Offload có thể giảm VRAM nhưng tăng RAM/PCIe
latency; chưa xác nhận tương thích 4bit/offload trên stack Kaggle thực tế.

Guard trước download cho experimental CLI/loaders:

- Explicit CUDA devices riêng; GPU0 không chia sẻ VRAM với GPU1.
- Qwen NF4 cần free VRAM8GiB; 7B FP16 cần18GiB nên T4 bị chặn. FLUX NF4 cần12GiB;
  FLUX không quant cần26GiB nên T4 bị chặn. Đây là operational floors, không phải
  dự đoán peak hoặc bằng chứng memory fit.
- Shared cache explicit:70GiB free ở preflight chung trước hai models khi có FLUX,40GiB cho CLI7B+SDXL; FLUX loader kiểm52GiB cho payload riêng31.41GiB sau Qwen download, tránh tính lại payload Qwen. Standalone
  experimental Qwen loader giữ25GiB. FLUX payload gốc31.41GiB + Qwen7B14.19GiB;
  quantize lúc load vẫn tải checkpoint gốc. Không tải root single-file FLUX trùng.
- Host MemAvailable tối thiểu24GiB cho FLUX resident NF4,32GiB khi model offload;
  đây không phải bảo đảm không OOM. Notebook Kaggle phổ thông có thể không đạt.
- Output reserve1GiB được cộng vào cache budget nếu cùng st_dev; nếu khác filesystem
  kiểm riêng, không cộng/trừ trùng dung lượng.
- HF_HUB_DISABLE_XET=1 phải hiệu lực trước Hub import. Late-import mismatch dừng,
  không thay package hay sửa guard. Dependencies/API/available CUDA được kiểm lại.

Full FP16 hoặc offload với RAM không đủ sẽ bị chặn; không tự downgrade/offload/fallback.
Nếu T4 NF4 vẫn OOM hoặc FP16 activation không ổn định, giữ failure evidence và dùng
môi trường GPU24GiB+ với host RAM lớn hơn để verification riêng; không khởi chạy dịch
vụ trả phí. Không thể khẳng định cấu hình T4 stable trước smoke thật.

## Dependencies và quyền sử dụng

`requirements-experimental.txt` là **optional API floors**, không phải lockfile đã
GPU-test. Không cài hoặc nâng dependencies trong task này. Kiểm tra phiên bản CUDA
của torch và đúng BnB wheel; không suy compatibility từ lower bounds. `pip check`
không chứng minh kernels hoạt động. Nguồn/API caveats và model metadata xem
[research chính thức](qwen7b_flux_research.md).

Qwen7B và FLUX schnell được upstream công bố Apache-2.0; FLUX hiện có access gate
trên Hub. Người vận hành phải chấp nhận điều khoản model bằng tài khoản của mình,
đặt HF_TOKEN qua Kaggle Secrets nếu cần; không đưa token vào CLI, JSON hoặc Git.
Không tự ký quyền dùng input hay phép public sharing của ảnh/annotation cũ.

## Diagnostic và UI

UI dùng model/image profile thực từ factory provenance, không hardcode3B/SDXL cho
run experimental. `--output-dir` là root comics; private recorder ở sibling
`private_<root-name>_runs`, ngoài allowed_paths và trong blocked_paths. Trên Kaggle
chọn thư mục con của `/kaggle/working` như lệnh trên để cả hai được persist.

Recorder giữ ID/revision/model profile/quantization/NF4 settings, generation kwargs,
controller history, gates, raw opt-in, counters `flux_scene_calls` độc lập SDXL và
image parameters/provenance. Khi opt-in raw capture, recorder lưu thêm bốn source PNG nguyên ảnh backend trong private run directory, riêng với panel/comic artifacts; hashes và injected/real execution mode giữ rõ. Không opt-in thì không thêm source PNG. Tokens/VRAM không có thì null. FLUX đo GPU allocated
peak nếu runtime thật, process maxRSS là peak cộng dồn toàn process, không là RAM
riêng từng scene. Không cộng các nested timings thành tổng.

Schnell không dùng negative_prompt/CFG như SDXL; ScenePrompt giữ nguyên contract,
negative text không truyền vào pipeline và metadata ghi `not_used_by_schnell`.
Backend kiểm tra bốn prompts trước batch, seed/index/dimensions/PIL/black-blank image;
lỗi không tạo ảnh thay thế. Fake CPU images chỉ là fixtures, không phải FLUX evidence.

## Notebook và verification riêng

Notebook mới `notebooks/Comic_Generation_Kaggle_Qwen7B_FLUX_Experimental.ipynb` có
source SHA cố định, outputs rỗng, mọi permission/download/inference/share flags false.
Các cell phân biệt checkout/preflight/metadata-only/launch. Không có pip install.
Chỉ dừng child process app do notebook sở hữu; port bị process khác chiếm thì báo
block, không pkill ứng dụng khác. Public Gradio không mặc định: tunnel cần auth qua
Secrets và xác nhận public share riêng. Kaggle localhost không truy cập trực tiếp
từ laptop; không hứa một proxy/tunnel sẽ hoạt động trên mọi account.

## Benchmark dự kiến — NOT RUN

[Plan](../benchmarks/experimental_profiles/plan.template.json) và
[phiếu](../benchmarks/experimental_profiles/human_review.template.json) chưa freeze,
rights/GPU approval false, results null. Sáu inputs: ba case Hạnh–Sơn/chó–mèo/thợ mộc
chỉ ở private manifest, ba truyện mới độc lập. Không đưa inputs/outputs/labels riêng tư
lên public Git. Checklists events/ending phải được chốt trước inference; không tune
vào official Test. Không tự điền human verdict từ gate không block.

So sánh4combos cùng input/prompt/budget/seed integers. Đây là model+quantization
profile comparison, không cô lập hiệu ứng parameter count. Image-only comparison
phải giữ **cùng accepted Storyboard/prompts** cho SDXL/FLUX; end-to-end comparison báo
riêng. Hai kiến trúc dùng cùng seed không tạo cùng noise. Giữ resolution1024, public
recommended/default steps6vs4/guidance2vs0 và báo rõ; không áp SDXL parameters vàoFLUX.

Human checks: count real actors, composite character, key events/order/ending,
caption/prompt parity; từng ảnh kiểm action/count/caption, illustration score1–5
(1: không dùng được,3: dùng được nhưng lỗi rõ,5: rõ nét/đúng nội dung theo reviewer),
consistency xuyên4scenes và evidence. Finding uncertain giữ riêng; adjudication do
người thật. Software metrics: planned/attempted/completed/gate block/failure counts,
structural acceptance planned denominator, repair count/conditional success (null
nếu không có eligible attempted failures), wall time/VRAM/RAM có nguồn đo. Không suy
semantic accuracy hoặc quality improvement khi chưa có outputs và human labels.
