# Ghi chú nguồn chính thức: Qwen 7B và FLUX schnell

Ngày kiểm tra: 2026-12-06. Chỉ đọc tài liệu, mã nguồn upstream và metadata Hub; không tải trọng số, cài thư viện hay chạy inference. Đây là cơ sở cho profile thử nghiệm bổ sung; chưa chứng minh chạy được trên T4 hoặc cải thiện chất lượng comic.

## Revision và giấy phép

| Model | Commit SHA đã đọc từ API chính thức | Giấy phép metadata |
| --- | --- | --- |
| `Qwen/Qwen2.5-7B-Instruct` | `a09a35458c702b33eeacc393d103063234e8bc28` | Apache-2.0 |
| `black-forest-labs/FLUX.1-schnell` | `169573f54945f633efbe126a40a5676b4228363c` | Apache-2.0 |

Nguồn: [Qwen API](https://huggingface.co/api/models/Qwen/Qwen2.5-7B-Instruct), [FLUX API](https://huggingface.co/api/models/black-forest-labs/FLUX.1-schnell). Tại thời điểm đọc, FLUX có `gated="auto"`; tải sau này có thể cần đăng nhập và chấp thuận chia sẻ thông tin. Không thực hiện chấp thuận trong đợt này. [Model card BFL](https://huggingface.co/black-forest-labs/FLUX.1-schnell).

Truyền cùng SHA vào `revision=` ở mọi lần tải: Qwen tokenizer/model; FLUX transformer, T5 `text_encoder_2` và pipeline còn lại. Một component được truyền sẵn vào pipeline giữ revision của chính lần tải component đó. `revision="main"` có thể trôi. Hub hỗ trợ commit hash đầy đủ. [Hub revisions](https://huggingface.co/docs/huggingface_hub/guides/download), [Transformers from_pretrained](https://huggingface.co/docs/transformers/v4.48.0/en/main_classes/model).

## Qwen: 4-bit NF4 và một GPU rõ ràng

`transformers.BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16, bnb_4bit_use_double_quant=True)` kết hợp `torch_dtype=torch.float16`. Double quant là lựa chọn tiết kiệm thêm bộ nhớ. Đây là cấu hình inference thử nghiệm, không phải checkpoint NF4 được Qwen công bố. [Transformers bitsandbytes](https://huggingface.co/docs/transformers/v4.48.0/en/quantization/bitsandbytes).

`AutoModelForCausalLM.from_pretrained(..., device_map={"": "cuda:0"}, revision=SHA, quantization_config=...)` chỉ định toàn bộ model trên GPU 0; không dùng `auto` nếu profile yêu cầu một GPU. Kiểm tra CUDA trước loader và chuyển input sang đúng GPU. [Device-map API](https://huggingface.co/docs/transformers/v4.48.0/en/main_classes/model).

Qwen dùng `AutoTokenizer`, `apply_chat_template(..., add_generation_prompt=True)` và cắt phần input khỏi generated IDs trước decode. Model card cảnh báo Transformers dưới 4.37.0 không nhận `qwen2`; ngưỡng này chỉ là hỗ trợ kiến trúc, không đủ chứng minh cả stack FLUX tương thích. [Qwen model card được pin](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/raw/a09a35458c702b33eeacc393d103063234e8bc28/README.md).

## FLUX schnell: API riêng và lượng tử hóa

Dùng `FluxPipeline` với scheduler `FlowMatchEulerDiscreteScheduler` do pipeline upstream định nghĩa; không thay bằng scheduler SDXL. [Mã FluxPipeline v0.32.2](https://github.com/huggingface/diffusers/blob/v0.32.2/src/diffusers/pipelines/flux/pipeline_flux.py).

Schnell yêu cầu `guidance_scale=0.0`, `max_sequence_length<=256`; ví dụ chính thức dùng `num_inference_steps=4`. Profile đặt 256/4/0.0, không kế thừa CFG và số bước SDXL. FP16 hỗ trợ Turing/Volta nhưng có thể đổi ảnh vì clipping activation text encoder so với FP32/BF16. Vì vậy T4 dùng FP16 và không tuyên bố đầu ra tương đương BF16. [Diffusers Flux](https://huggingface.co/docs/diffusers/en/api/pipelines/flux).

Lượng tử hóa cả hai phần lớn bằng hai loại config riêng:

- `diffusers.BitsAndBytesConfig` → `FluxTransformer2DModel.from_pretrained(..., subfolder="transformer", revision=SHA, quantization_config=..., torch_dtype=torch.float16)`.
- `transformers.BitsAndBytesConfig` → `T5EncoderModel.from_pretrained(..., subfolder="text_encoder_2", revision=SHA, quantization_config=..., torch_dtype=torch.float16)`.
- Cả hai có thể đặt 4-bit NF4 và compute FP16 như Qwen; truyền chúng vào `FluxPipeline.from_pretrained(..., transformer=..., text_encoder_2=..., revision=SHA, torch_dtype=torch.float16)`. CLIP/VAE giữ FP16.

[Hướng dẫn Diffusers bitsandbytes v0.32.2](https://huggingface.co/docs/diffusers/v0.32.2/en/quantization/bitsandbytes) xác nhận hỗ trợ transformer và T5, cùng tham số NF4/compute dtype. Những tham số trên là thiết kế profile dựa trên API, chưa phải kết quả thử GPU.

## CPU offload, tài nguyên và tương thích

`pipe.enable_model_cpu_offload(device="cuda", gpu_id=N)` chuyển nguyên component khi cần; VRAM vẫn phải chứa component đang chạy. Sequential offload tiết kiệm VRAM hơn nhưng chậm hơn do chuyển nhiều submodule. Không gọi `.to("cuda")` trước sequential offload. CPU offload dùng RAM và truyền dữ liệu CPU–GPU, không phải CPU inference. [Memory guide](https://huggingface.co/docs/diffusers/v0.32.2/en/optimization/memory).

Không kết hợp pipeline `device_map="balanced"`/multi-device map với offload hooks; upstream yêu cầu reset map trước. Mã v0.32.2 bỏ qua hooks cho module BnB 8-bit, còn đường 4-bit có hooks. Chỉ truyền một trong `device="cuda:N"` hoặc `device="cuda", gpu_id=N`. Không hứa 4-bit + offload hoạt động với mọi phiên bản. [Pipeline offload source](https://github.com/huggingface/diffusers/blob/v0.32.2/src/diffusers/pipelines/pipeline_utils.py).

Lượng tử hóa lúc load không làm checkpoint gốc trên đĩa thành 4-bit. Qwen khoảng 7.61B tham số, riêng trọng số 16-bit đã khoảng 15.2 GB; transformer FLUX khoảng 11.89B nên khoảng 23.8 GB trước T5/CLIP/VAE. Đây là phép tính dung lượng thô, không phải peak RAM/VRAM đo được. Metadata Hub liệt kê cả bản single-file và component FLUX: không dùng tải cả repo để tránh lấy trùng trọng số. Không có số RAM/đĩa tối thiểu bảo đảm; cần dự phòng hàng chục GB đĩa, RAM cho loading/offload và đo thực tế trước chạy nhiều panel. [Qwen metadata](https://huggingface.co/api/models/Qwen/Qwen2.5-7B-Instruct), [FLUX metadata](https://huggingface.co/api/models/black-forest-labs/FLUX.1-schnell).

Đã kiểm tra thêm metadata `blobs=true` đúng SHA, chỉ đọc JSON:

| Nhóm file | Tổng byte trọng số |
| --- | ---: |
| Qwen: 4 shard `model-0000*-of-00004.safetensors` | 15,231,271,888 |
| FLUX CLIP: `text_encoder/model.safetensors` | 246,144,352 |
| FLUX T5: 2 shard `text_encoder_2/model-*` | 9,524,648,584 |
| FLUX transformer: 3 shard `transformer/diffusion_pytorch_model-*` | 23,782,494,032 |
| FLUX VAE: `vae/diffusion_pytorch_model.safetensors` | 167,666,902 |
| FLUX các component trên | 33,720,953,870 (31.4051 GiB) |
| Qwen + FLUX | 48,952,225,758 (45.5903 GiB) |

Nguồn có kích thước từng file: [Qwen pinned metadata](https://huggingface.co/api/models/Qwen/Qwen2.5-7B-Instruct/revision/a09a35458c702b33eeacc393d103063234e8bc28?blobs=true), [FLUX pinned metadata](https://huggingface.co/api/models/black-forest-labs/FLUX.1-schnell/revision/169573f54945f633efbe126a40a5676b4228363c?blobs=true). Tổng chưa gồm tokenizer/config, thư viện, file tạm hay cache trùng; bỏ hai file root single-file FLUX vì dùng layout Diffusers. Guard **70 GiB đĩa trống** là biên dự phòng vận hành do dự án chọn dựa trên 45.59 GiB trọng số, không phải yêu cầu tối thiểu từ upstream. Implementation chọn floor **24 GiB MemAvailable** cho NF4 resident, **32 GiB** cho model CPU offload. Các mức RAM cũng chỉ là ngưỡng vận hành để từ chối máy quá nhỏ, không bảo đảm tránh OOM khi load/offload.

Mốc API có thể tham chiếu là Diffusers 0.32.2 + Transformers 4.48.0. Quantizer Diffusers 0.32.2 kiểm tra CUDA, `accelerate>=0.26.0`, `bitsandbytes>=0.43.3`; bảng dependency của release đặt Accelerate >=0.31.0, Transformers >=4.41.2, Hub >=0.23.2. Chọn ngưỡng cao hơn khi phối hợp, không suy ra mọi tổ hợp phiên bản mới hơn đều ổn. Cần khóa stack thực tế sau GPU smoke test. [Quantizer source](https://github.com/huggingface/diffusers/blob/v0.32.2/src/diffusers/quantizers/bitsandbytes/bnb_quantizer.py), [Release dependency table](https://github.com/huggingface/diffusers/blob/v0.32.2/setup.py).

BnB 0.43.3 công bố CUDA 11.0–12.5; tài liệu hiện hành đã thay đổi phạm vi hỗ trợ. Vì vậy phải đối chiếu đúng phiên bản BnB với CUDA của PyTorch/driver, không dùng phạm vi CUDA mới cho wheel cũ. [BnB 0.43.3 installation](https://huggingface.co/docs/bitsandbytes/v0.43.3/installation), [Transformers current hardware guide](https://huggingface.co/docs/transformers/en/quantization/bitsandbytes). Giữ profile bất hoạt mặc định; CPU-only chỉ kiểm tra cấu hình và hợp đồng loader bằng mocks, chưa xác nhận memory fit, tốc độ hay chất lượng.
