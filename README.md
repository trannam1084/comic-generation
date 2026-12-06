# Comic Generation — Sinh truyện tranh từ tóm tắt tiếng Việt

## 1. Giới thiệu đề tài

Comic Generation là đồ án xây dựng hệ thống chuyển một đoạn tóm tắt truyện tiếng Việt thành truyện tranh bốn khung, có caption tiếng Việt và bố cục 2×2. Nhóm sử dụng LLM Prompting để sinh Storyboard, kiểm tra dữ liệu có cấu trúc, tạo mô tả ảnh và ghép ảnh với caption.

Đóng góp chính là **Story Consistency Validation & Repair**: kiểm tra đầu ra bằng các điều kiện xác định và giới hạn số lần yêu cầu model sinh lại khi có lỗi. Mô tả ngoại hình nhân vật dùng chung được bổ sung vào prompts để hỗ trợ tính nhất quán giữa các cảnh; hiệu quả về ngữ nghĩa và hình ảnh vẫn cần đánh giá riêng.

**Trạng thái audit ngày 29/11/2026 (source và CPU tests, không chạy lại GPU):** CPU mock pipeline và Gradio UI demo đã có trên `main`; Qwen story + CPU mock image có một GPU integration smoke được ghi nhận. Offline Evaluation Harness đã merge qua [PR #33](https://github.com/trannam1084/comic-generation/pull/33); Gradio UI đã merge qua [PR #27](https://github.com/trannam1084/comic-generation/pull/27). [PR #20](https://github.com/trannam1084/comic-generation/pull/20) đã đóng **không merge**, nên không coi dataset/rubric ở PR này là chức năng trên `main`. [PR #44](https://github.com/trannam1084/comic-generation/pull/44) đã merge phần wiring Qwen + SDXL và ba chế độ UI; chưa nghiệm thu GPU end-to-end với ảnh diffusion thực. PR #45 (hardening CUDA/SDXL/Gradio, provenance và regression tests) đã merge vào `main`; GitHub CPU CI trên commit PR #45 PASS. **REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT YET VERIFIED**.

**Cập nhật 30/11/2026:** GPU execution v2 tại source `e99a2db` đã chạy thật Qwen → bốn ảnh SDXL → Renderer → Gradio localhost: **TECHNICAL_GPU_E2E_PASS**, nhưng **SEMANTIC_ACCEPTANCE_FAIL** vì English prompts dùng cow/cattle thay cho cáo. Không nghiệm thu chất lượng nội dung hoặc release. Bản sửa hiện tại thêm [gate đối chiếu nhân vật trước SDXL](docs/character_consistency_gate.md), mới kiểm thử CPU, chưa có GPU rerun; không tự repair semantic hoặc kết luận semantic PASS khi rule abstain.

## 2. Kiến trúc hệ thống

```text
Tóm tắt tiếng Việt độc lập
  → StoryStage: BoundedRepairController
      → Sinh raw Storyboard bằng Qwen hoặc fixture mock
      → Deterministic Validation: JSON, Shared Schema, exact summary
      → Bounded Repair nếu có hard error và còn budget
  → Shared Storyboard gồm đúng 4 scenes
  → PromptBuilder: base prompt + shared character descriptions + art style
  → Image Generation: mock CPU hoặc SDXL CUDA được chọn tường minh
  → ComicRenderer: ảnh + captions tiếng Việt
  → Comic PNG bố cục 2×2
```

Điểm vào dùng chung là `build_pipeline(PipelineConfig(...))`, sau đó gọi `pipeline.generate(summary)`. Kết quả `ComicResult` cung cấp `storyboard`, `prompts`, `images` và `comic_path`. Factory dùng cùng một Qwen backend cho initial generation và repair, giữ model runtime đã load trong backend đó. Backend thật được load khi sinh truyện; import hoặc build factory không tự tải weights.

Xem [pipeline và adapters](docs/pipeline.md), [configuration](docs/configuration.md) và [thiết kế kiến trúc ban đầu](docs/architecture.md). Các tài liệu theo task có thể giữ mô tả lịch sử; cần phân biệt mốc triển khai với mốc thực nghiệm.

## 3. Chức năng đã triển khai

| Thành phần | Chức năng hiện có trên main |
| --- | --- |
| Shared Storyboard Schema | Pydantic schema cho summary, character catalog và đúng 4 scenes; kiểm tra thứ tự 1–4, IDs và references. |
| Deterministic Validation | Kiểm tra JSON syntax, Shared Schema và summary khớp chính xác original input; lưu errors và warnings riêng. |
| Bounded Repair | Hệ thống chỉ yêu cầu mô hình sinh lại Storyboard khi phát hiện lỗi JSON không hợp lệ (`INVALID_JSON`), sai cấu trúc (`SCHEMA_VIOLATION`) hoặc nội dung tóm tắt không khớp với đầu vào (`SUMMARY_MISMATCH`). Số lần sửa được giới hạn, tối đa hai lần đối với cấu hình Qwen mặc định. Quá trình sửa dừng ngay khi Storyboard đạt yêu cầu. |
| Shared factory và configuration | Hỗ trợ mock/mock CPU, Qwen CUDA + mock CPU, hoặc Qwen + SDXL trên hai CUDA GPUs riêng; cấu hình Python trực tiếp hoặc explicit YAML/environment loader. |
| PromptBuilder | Ghép base image prompt với shared visual descriptions và art style, giữ scene alignment. |
| Image Generation và ComicRenderer | MockImageGenerator tạo ảnh kiểm thử bằng Pillow; SDXL backend sinh ảnh thật khi chọn explicit (GPU E2E chưa verified); renderer ghép bốn panels, captions và comic PNG trong unique output directory. |
| Semantic Reviewer V1/V2 | Structured LLM review phục vụ offline analysis; verdict không phải ground truth và không kích hoạt automatic acceptance/repair. |
| Offline Evaluation Harness | Validate frozen plan, paired B0/B1 records, provenance hashes; tính structural/coverage/cost metrics và chuẩn bị human semantic matching. |

Warnings không tự kích hoạt repair. Backend/infrastructure failure được báo lỗi và giữ history, không tự fallback sang mock để tạo kết quả thành công.

| PR liên quan | Trạng thái đã xác minh |
| --- | --- |
| [#33 — Offline Evaluation Harness](https://github.com/trannam1084/comic-generation/pull/33) | Đã merge, gồm root matching và human gold-readiness fixes. |
| [#20 — Dataset và evaluation của TV3](https://github.com/trannam1084/comic-generation/pull/20) | Closed, **not merged**; không đại diện cho official dataset/rubric trên `main`. |
| [#27 — Gradio UI của TV2](https://github.com/trannam1084/comic-generation/pull/27) | **Merged**; `app.py` hỗ trợ `--demo` với shared CPU mock pipeline. |

## 4. Công nghệ sử dụng

| Công nghệ | Vai trò |
| --- | --- |
| Python | Pipeline, configuration, validation, evaluation và scripts. CPU development đã kiểm thử với Python 3.12.3. |
| Pydantic v2 | Shared Schema và structured validation/repair/evaluation records. |
| Qwen/Qwen2.5-3B-Instruct | Mô hình ngôn ngữ được sử dụng để sinh Storyboard và tạo lại nội dung khi hệ thống phát hiện lỗi cấu trúc hoặc dữ liệu không hợp lệ. |
| SDXL / Diffusers | Backend ảnh `Lykon/dreamshaper-xl-v2-turbo`, revision pin; full Qwen + SDXL GPU E2E chưa verified. |
| Gradio | UI ba chế độ, queue concurrency 1; mặc định local, không share. |
| Pillow và Noto Sans | Mock images, caption tiếng Việt và ghép comic PNG. Font có sẵn trong repository. |
| PyYAML | Explicit configuration loader với safe parsing và reject duplicate keys. |
| pytest | CPU unit/integration tests bằng fixtures và injected doubles. |
| Kaggle, Git và GitHub | GPU experiments, lưu provenance và review mã nguồn. |

Các thực nghiệm Qwen nêu dưới đây dùng revision `aa8e72537993ba99e69dfaafa59ed015b17504d1`, FP16, `cuda:0`, batch 1, greedy decoding và `max_new_tokens=1024`. Story prompt là `storyboard-v1.0-baseline-001`; repair prompt là `storyboard-repair-v1.0-deterministic-001`.

Gradio hỗ trợ ba chế độ độc lập: `--demo` dùng fixture và ảnh mock, `--offline` xem PNG có sẵn với provenance/quyền dùng nội bộ, `--real` nhận summary mới qua Qwen và SDXL. Laptop không GPU chạy demo/offline. Chế độ real yêu cầu hai CUDA GPUs riêng, dependencies inference được duyệt và còn chờ GPU E2E; không tự fallback sang mock. Xem [hướng dẫn ba chế độ và GPU acceptance](docs/real_ai_demo.md).

## 5. Cài đặt môi trường

Chạy các lệnh từ repository root. Môi trường CPU không cần PyTorch, Transformers, Diffusers hoặc Gradio. [requirements.txt](requirements.txt) khai báo Pydantic, Pillow, PyYAML và pytest; comments dùng ASCII để tránh lỗi đọc requirements theo Windows cp1258.

**Linux, với Python 3.12 đã cài:**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

**Windows PowerShell, với Python 3.12 và Python Launcher đã cài:**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

Bước cài packages cần nguồn package phù hợp; các ví dụ CPU mock bên dưới không tải model, font hay gọi dịch vụ mạng. Không cần đặt `PYTHONUTF8=1` để che lỗi đọc fixture. Việc chạy toàn bộ main trên Windows 11 vẫn cần xác nhận riêng.

Dependencies GPU được tách trong [requirements-llm.txt](requirements-llm.txt) và [tài liệu môi trường](docs/environment.md), không nằm trong hướng dẫn CPU này. Không tự nâng/hạ packages hoặc tải weights khi chỉ muốn xem demo mock.

## 6. Hướng dẫn chạy CPU mock pipeline

Linux:

```bash
.venv/bin/python scripts/run_pipeline.py
.venv/bin/python scripts/run_pipeline.py --output-dir outputs/demo --base-seed 42
```

Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe scripts/run_pipeline.py
.\.venv\Scripts\python.exe scripts/run_pipeline.py --output-dir outputs/demo --base-seed 42
```

Script gọi shared factory với `story_backend=mock`, `image_backend=mock`, CPU và retry budget 0. Nó dùng đúng independent sample summary tương ứng [examples/storyboard.json](examples/storyboard.json):

> Thỏ thách rùa thi chạy. Thỏ chủ quan ngủ quên giữa đường, còn rùa kiên trì về đích và chiến thắng.

MockStoryBackend chỉ hỗ trợ đúng tóm tắt mẫu này, không sinh truyện tùy ý. CLI hiện không có tham số nhập summary mới hoặc chọn GPU backend.

Thành công sẽ in actual output path. Mỗi lần chạy tạo thư mục riêng, không ghi đè lần trước:

```text
outputs/comic-<unique>/
  panel_1.png
  panel_2.png
  panel_3.png
  panel_4.png
  comic.png
```

Với `--output-dir outputs/demo`, thư mục run nằm bên dưới `outputs/demo/`. Comic mặc định có kích thước **1060 × 1320 pixels**. Các ảnh mock có màu nền, số cảnh và seed để kiểm tra luồng xử lý; chúng không minh họa nội dung truyện bằng diffusion.

### Gradio UI demo (CPU mock)

Cài thêm bộ thư viện UI từ repository root (bao gồm các dependencies CPU thông qua `-r requirements.txt`):

```bash
.venv/bin/python -m pip install -r requirements-ui.txt
.venv/bin/python app.py --demo --port 7860
```

Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
.\.venv\Scripts\python.exe app.py --demo --port 7860
```

Mở địa chỉ local Gradio hiển thị trong terminal (mặc định `http://127.0.0.1:7860`). UI có ví dụ tóm tắt lấy từ `examples/storyboard.json`, gallery 4 cảnh, ảnh 2×2, file PNG tải xuống, Storyboard JSON, image prompts, và thông tin lần chạy. Đầu ra lưu dưới `outputs/demo_ui/comic-<unique>/`. **Chế độ này chỉ hỗ trợ đúng tóm tắt fixture và ảnh mock; không sinh truyện tự do hoặc ảnh diffusion.** UI hiển thị một trạng thái đang chạy rồi kết quả; không cam kết streaming từng panel. Phải chọn một trong ba mode; không có mode ngầm định.

### Offline preview và Real AI Generation

```bash
# CPU: cần PNG SDXL có sẵn và provenance.json được người bàn giao xác nhận.
.venv/bin/python app.py --offline --offline-dir outputs/offline_previews

# Chỉ sau khi được duyệt GPU run; không chạy trên laptop CPU.
.venv/bin/python app.py --real --story-device cuda:0 --image-device cuda:1
```

Offline không inference, không có artifacts hợp lệ thì báo lỗi. Real dùng Qwen trên GPU 0 và SDXL trên GPU 1, nhận summary mới; mặc định lazy-load, không tự tải weights khi import/build. Đầu ra PNG nằm tại `outputs/real_ui/comic-<unique>/`. Không hỗ trợ cùng một GPU cho hai models. Mở địa chỉ Gradio trong môi trường thực thi để xem bốn ảnh, Storyboard, prompts và tải comic. Localhost Kaggle không truy cập trực tiếp từ laptop; tùy chọn tunnel có authentication và các bước cần duyệt được mô tả trong [real_ai_demo.md](docs/real_ai_demo.md). Không tự mở share/public endpoint.

### Kiểm thử CPU

Có thể chạy CPU tests từ repository root:

```bash
.venv/bin/python -m pytest -q
```

Trên Windows dùng `.\.venv\Scripts\python.exe -m pytest -q`. Lần verification Ubuntu ở Task 11A.4 ghi nhận **1002 tests PASS**; đây là kiểm thử phần mềm, không phải số mẫu đánh giá chất lượng model.

Cấu hình nâng cao dùng `PipelineConfig` và `load_pipeline_config`. Precedence của loader là defaults → YAML → supported environment overrides → explicit caller overrides; không tự đọc `.env`. Mock default retry 0, Qwen default retry 2, explicit retry 0 được giữ nguyên. Lệnh demo luôn dùng CPU mock, không ngầm chuyển sang Qwen. Chi tiết tại [configuration](docs/configuration.md).

### Experimental: Qwen 7B và FLUX schnell

Nhánh `feat/qwen7b-flux-experimental` bổ sung lựa chọn Qwen2.5-7B-Instruct NF4 và
FLUX.1-schnell FP16/NF4, giữ nguyên Qwen3B + SDXL baseline. Chọn bằng
`--story-model-profile qwen3b|qwen7b` và `--image-model-profile sdxl|flux` khi dùng
`--real`. Đây là **CPU-tested integration, GPU NOT VERIFIED**; chưa có bằng chứng
model mới tốt hơn hoặc chạy ổn định trên hai T4. Không tải weights ở chế độ demo.
Xem [cấu hình, guards, notebook và benchmark](docs/qwen7b_flux_experimental.md).
Mọi GPU verification/download cần approval riêng; không cài stack optional tự động.

## 7. Kết quả thực nghiệm và phân tích

### Paired B0/B1 development comparison — Task 09D.2B

Mỗi case có một initial Qwen raw output duy nhất, dùng chung cho cả hai variants. B0 có `max_retries=0`; B1 có `max_retries=2` và chỉ repair khi production controller yêu cầu. Bộ 12 inputs gồm bốn summaries đã dùng trong development và tám summaries synthetic exploratory mới.

| Variant | Structural accepted | Tỷ lệ trên 12 planned cases |
| --- | ---: | ---: |
| B0 — no repair | 10/12 | 83,33% |
| B1 — bounded repair | 12/12 | 100% |

Mức tăng Structural Acceptance là **+16,67 điểm phần trăm (percentage points)**. Hai initial failures tự nhiên của lần chạy đều được accepted sau first repair.

Đổi lại, tổng `model.generate` latency quy thuộc B1 tăng khoảng **20,16%** so với B0 trong cùng experiment. Đây là model-generation latency, không phải whole-pipeline wall time. Initial generation chỉ thực thi một lần mỗi case; không cộng hai logical totals để tính physical GPU cost.

Nguồn: `aggregate.json` trong session `20261120T172149Z-1797b06e5c`. Đây là development comparison, không phải official held-out benchmark; không chứng minh generalization hoặc semantic correctness.

### Real Qwen story + CPU mock image smoke — Task 10A.1.3B

Một lần chạy qua production factory và ComicPipeline trên Kaggle sử dụng Qwen trên Tesla T4 và mock images trên CPU:

| Chỉ số | Kết quả ghi nhận |
| --- | ---: |
| Initial generation / repair | 1 initial + 1 repair |
| Accepted controller status | `accepted_after_repair` |
| Image prompts / mock images | 4 / 4 |
| Comic PNG | 1060 × 1320 pixels |
| Peak allocated VRAM | Khoảng 6,11 GiB |
| Pipeline elapsed | Khoảng 108,465 giây |

Nguồn: `timing_summary.json`, `controller_result.json` và `pipeline_outcome.json` trong session `20261120T192019Z-5e2ff11a82`. Pipeline elapsed gồm lazy load và các stages, không tương đương thời gian `model.generate` riêng.

**Structural Acceptance** ở đây nghĩa là JSON, Shared Schema và exact original-summary matching đều PASS. Nó không xác nhận truyện đúng về nhân vật, vai trò, sự kiện hoặc kết thúc. Smoke này cũng không phải full diffusion comic generation.

Evidence ZIPs được lưu ngoài repository, không commit raw outputs hoặc weights. SHA-256 để đối chiếu:

- Task 09D.2B — `20261120T172149Z-1797b06e5c.zip`: `bb8805673c5ad918ae8f818b4d831da7a40a55d492c993411e6e0aa82c62d57b`.
- Task 10A.1.3B — `20261120T192019Z-5e2ff11a82.zip`: `9e7932229b7c95726c8cdb0738f3e466059ba48649b143c32b88398ce37349cd`.

## 8. Thiết kế đánh giá

[Offline Evaluation Harness](docs/evaluation_workflow.md) đã merge qua PR #33 và được kiểm thử bằng synthetic CPU fixtures. Harness xử lý records đã có, không điều phối inference mới.

- Freeze planned case inventory, input/output hashes, source/model/prompt revisions và evaluation policy trước khi scoring.
- B0/B1 phải có cùng initial raw hash. Acceptance dùng planned denominator; báo riêng coverage, failed, partial và not-run cases.
- Conditional Repair Success dùng số eligible initial failures đã thực sự gọi repair backend làm mẫu số; zero denominator trả `null`.
- Tách physical cost khỏi logical B0/B1 cost, backend invocation khỏi observed model.generate count; missing measurements giữ `null/not_available`.

Để đánh giá nội dung truyện có hợp lý và bám sát tóm tắt ban đầu hay không, nhóm dự kiến đối chiếu kết quả của mô hình với các nhận xét do con người thực hiện. Chỉ những nhận xét đã được kiểm tra và thống nhất mới được dùng làm dữ liệu chuẩn để đánh giá. Các trường hợp còn chưa chắc chắn được ghi nhận riêng, không tự động tính là đúng hoặc sai.

- Semantic Evaluation cần human annotations độc lập với reviewer predictions, tám canonical issue codes và evidence truy vết đúng source/path/quote.
- Full gold gate không mở khi còn unresolved uncertain findings. One-to-one matching cần explicit human discrepancy mapping; exact evidence không chứng minh semantic reasoning đúng.

Official dataset/split/rubric ở PR #20 chưa được nghiệm thu. Chưa có official Test scores hoặc semantic precision/recall/F1; không dùng synthetic fixtures làm official gold và không đưa human labels vào model prompts. Real-image comparison cần TV2 bàn giao backend/evidence và quy trình đánh giá ảnh riêng.

## 9. Cấu trúc repository

```text
src/
  story_generator/      # Story backends, prompts và Bounded Repair
  storyboard/           # Shared Schema, deterministic/semantic validators, compat
  image_generator/      # PromptBuilder, mock và SDXL backend
  comic_renderer/       # Captions và ghép comic PNG
  offline_evaluation/   # TV1 offline structural/cost/semantic matching preparation
  evaluation/           # Khu vực evaluation của TV3
  factory.py            # Shared factory
  configuration.py      # Explicit configuration và loader
  pipeline.py           # ComicPipeline và ComicResult
  pipeline_adapters.py  # Story/Prompt/Image/Render integration boundaries
scripts/                # CPU demo và các tiện ích
configs/                # Cấu hình mẫu
examples/               # Storyboard fixture
assets/fonts/           # Font renderer và license/provenance
notebooks/              # Các notebooks đã được version trong repository
tests/                 # Unit và integration tests
docs/                  # Tài liệu kỹ thuật theo từng task
data/                  # Khu vực dữ liệu; official dataset còn chờ review
```

`app.py` có ba entry points `--demo`, `--offline`, `--real`; real mode experimental, chưa GPU E2E verified. Các notebooks thực nghiệm local và ZIP artifacts không mặc nhiên là files đã phát hành trong repository.

## 10. Phân công nhóm

| Thành viên | Trách nhiệm chính |
| --- | --- |
| TV1 — Trần Hải Nam, nhóm trưởng | Story Generation, Shared Schema, Deterministic Validation, Bounded Repair, factory/pipeline integration và offline harness. |
| TV2 — An Hoàng Anh | PromptBuilder, Image Generation, ComicRenderer, character consistency và Gradio UI. |
| TV3 — Nguyễn Công Thành | Dataset, rubric/human annotation, evaluation methodology, ablation và test strategy. |

Ownership và phối hợp review được mô tả trong [CONTRIBUTING.md](CONTRIBUTING.md).

## 11. Giới hạn hiện tại

- B0/B1 mới được so sánh trên 12 development inputs; integration smoke chỉ gồm một input. Chưa đủ bằng chứng để kết luận khả năng tổng quát hóa.
- Structurally accepted vẫn có thể sai ngữ nghĩa. Semantic Reviewer V1/V2 giữ cho offline analysis, không dùng làm production hard gate hoặc automatic repair trigger.
- Mock images không phản ánh khả năng minh họa hoặc character consistency của model ảnh. SDXL đã được nối vào shared factory, nhưng chưa có GPU E2E verification Qwen + SDXL + Gradio.
- Official dataset, human gold, rubric và matching policy còn cần TV1/TV3 sign-off. PR #20 đã đóng không merge; Gradio UI PR #27 và real wiring PR #44 đã merge; PR #41 còn draft/open tại audit.
- Chưa xác nhận toàn bộ main trên Windows 11; môi trường GPU và dependency versions có thể khác giữa các Kaggle sessions.
- Chưa có automatic GPU offloading manager hoặc đánh giá đầy đủ tài nguyên khi kết hợp Qwen với real image backend.
- README chỉ đối chiếu mã nguồn/PR hiện tại; số liệu benchmark được giữ nguyên như bằng chứng lịch sử, **không phải kết quả tái chạy ngày 29/11/2026**.

## 12. Tài liệu tham khảo và quyền sử dụng

- AI VIET NAM — AIO2025 — Project: Comic Generation: tài liệu nhóm dùng làm nguồn tham khảo. Repository chưa lưu PDF/phiên bản/trang để đối chiếu; không gán các cải tiến của nhóm thành nội dung đã xác minh từ tài liệu này.
- Hướng dẫn và provenance Qwen: [Qwen inference](docs/qwen_inference.md), [Qwen repair](docs/qwen_repair.md), [model/license review](docs/model_license.md).
- Contracts: [data contract](docs/data_contract.md), [validation và repair](docs/validation_and_repair.md), [repair controller](docs/repair_controller.md), [semantic validation](docs/semantic_validation.md).
- Thực nghiệm và tái lập: [Kaggle workflow](docs/kaggle_workflow.md), [offline evaluation](docs/evaluation_workflow.md).

Mã nguồn repository sử dụng [MIT License](LICENSE). Model, dataset, tài liệu tham khảo và font có điều kiện sử dụng riêng; xem [font provenance](assets/fonts/PROVENANCE.md) và [font license](assets/fonts/OFL.txt). MIT của repository không thay thế quyền sử dụng các tài sản bên ngoài. Legacy scripts được giữ ngoài pipeline; không phân phối chúng hoặc dữ liệu chưa được xác minh quyền sử dụng.

Công cụ chuẩn bị nghiệm thu: [GPU E2E handoff](docs/gpu_e2e_handover.md) và [release candidate](docs/release_candidate.md). `scripts/real_e2e_smoke.py` mặc định chỉ preflight, không inference; actual GPU run cần frozen plan và phê duyệt riêng. Các tài liệu này không xác nhận GPU E2E hoặc phát hành đã hoàn tất.

Profile mới cho Qwen factory: [input-grounded character prompting](docs/grounded_story_generation.md). Đây là CPU-verified request construction, chưa chứng minh giảm lỗi model bằng GPU. [Rubric thủ công](docs/visual_acceptance_rubric.md) đánh giá nhân vật, hành động, bốn cảnh, ngoại hình và caption–ảnh; chưa có nhãn mới.
