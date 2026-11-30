# Ba chế độ Comic Generation và kiểm chứng AI thật

## Diagnostic real mode và text eligibility — CPU engineering sau PR #55

Các mốc audit/GPU bên dưới là lịch sử. Bản sửa này bổ sung quan sát từng request và
chặn text SDXL chưa đủ điều kiện; **chưa chạy GPU với source mới**. Không coi CPU
tests, supported_english hoặc gate không block là semantic/visual acceptance.

### Lưu hồ sơ mỗi lần bấm tạo

`python app.py --real --story-device cuda:0 --image-device cuda:1` vẫn là lệnh real
experimental, chỉ chạy sau phê duyệt GPU riêng. Mỗi lần bấm có UUID `run_id` và
manifest được tạo **trước trạng thái đang xử lý**. Hủy trước generation giữ record
interrupted, không tự sinh lại. Context chỉ bao quanh synchronous pipeline call,
không giữ context qua Gradio generator yields hoặc monkeypatch global methods.

Private ledger nằm tại `outputs/private_real_runs/run-<id>-<unique>/diagnostics.json`,
ngoài `outputs/real_ui` được phục vụ. Tất cả launch modes thêm private root vào
Gradio `blocked_paths`. Directories 0700, file atomic 0600 trên POSIX; Windows ACL và
trình duyệt/máy trình chiếu vẫn cần kiểm riêng. Không tự xóa các records trước.
Không mở được recorder thì dừng trước Qwen; lỗi ghi giữa chừng dừng downstream,
không retry. Worker chết đột ngột có thể để record in_progress/partial; không dựng
lại raw hoặc suy ra model calls từ số attempts để lấp chỗ trống.

Ledger lưu source commit/tracked-dirty nếu Git có sẵn (không có thì null), cấu hình
models/revisions/profile/versions, controller status, actual initial/repair attempts,
ValidationReports, feedback/hash, fresh backend metadata, các gate reports kể cả
abstentions, số SDXL method invocations và diffusion calls thực sự được gọi, outcome,
hashes comic/panels và pixel hashes/metadata của ảnh khi hoàn thành. Pixel hash
không phải PNG hash; app không tự persist bốn source PNG. Model.generate count nội bộ
không quan sát được giữ null. Các timings backend/controller/pipeline không cộng trùng.

Mặc định **không lưu nguyên story/raw**: validation giữ statuses/codes/locations,
feedback giữ errors và hashes; evidence quotes và summary/raw được lược bỏ.
Khi người vận hành có quyền lưu nội dung riêng tư, chọn rõ:

```bash
# Chỉ sau phê duyệt GPU riêng và quyền lưu input/output:
python app.py --real --story-device cuda:0 --image-device cuda:1 --record-private-raw
```

Cờ này lưu nguyên raw Qwen/history, feedback đã gửi và ValidationReports vào private
ledger, không đưa vào stdout, exception display hoặc public download. Không dump
environment/credentials hoặc arbitrary backend logs. Messages đầy đủ không được lấy
từ private attributes; prompt versions/message hashes trong backend metadata vẫn có.
Không dùng --share cho private evidence nếu chưa được duyệt riêng.

Gradio `Thông tin lần chạy` hiển thị run_id, controller status, initial/repairs và từng
gate. `accepted_initial/accepted_after_repair` vẫn có thể đi cùng content/language
blocked; không đổi nó thành schema failure. Gate chưa tới ghi `not_reached`.
Success UI nói rõ hoàn tất **kỹ thuật**, semantic_validity vẫn not_checked.
Public errors/logs chỉ dùng categories/type/stage allowlist, không tùy ý echo str(exc).

### Eligibility English có phạm vi hữu hạn

Factory chọn `image_backend=sdxl` luôn bật pre-image check sau structural acceptance
và các consistency gates hiện có. Kiểm referenced catalog visuals, bốn base prompts,
toàn bộ final prompts và negative prompts **trước scene1/model loader**. Không yêu
cầu English cho caption/input hoặc ép character IDs thành ASCII. IDs là metadata,
không tự được nối vào prompt. Unused visual không được giả nhận đã gửi tới SDXL.

Report riêng có `supported_english`, `unsupported`, `uncertain`; chỉ trạng thái đầu
được đi tiếp. UTF-8/control checks, reviewed English vocabulary và English verb /
determiner noun slots cung cấp bằng chứng eligibility. Một số tên riêng có căn cứ
trong **independent input**, Unicode loanwords như café/naïve và thuật ngữ mới ở noun
slot có ngữ cảnh rõ được hỗ trợ. Không dùng ASCII=English, non-ASCII=Vietnamese hoặc
IDs/candidate tự bịa làm authority cho tên. Unknown clauses, scripts và mixed lexemes
abstain/uncertain; các construction tiếng Việt rõ hoặc unsafe controls bị chặn.

Đây là profile quy tắc, **không phải language detector tổng quát**: có thể chặn English
hợp lệ ngoài coverage, hoặc bỏ sót code-switch/thuật ngữ lạ nằm trong English frame.
Reviewed words không chứng minh câu có nghĩa hay actor đúng. Analysis dùng NFC/casefold
trên bản sao; raw, original summary, IDs và text đưa model không bị sửa/dịch.
Standalone TV2 SDXL backend vẫn giữ transport/image checks; eligibility ở shared
factory/pipeline cần original-input/catalog context và bảo vệ batch real mode.

Không đổi Shared Schema/ValidationReport, ba hard errors hoặc tối đa hai repairs.
Language failure có report/exception riêng, không giả thành SCHEMA_VIOLATION và không
gọi lại Qwen. Character contradiction/content gates giữ nguyên thuật toán và có thể
block trước language check. Ending completeness, đúng hành động, số nhân vật, hybrid
images và ngoại hình xuyên cảnh vẫn cần đánh giá nội dung/ảnh độc lập bởi con người.

### CPU regression và bước Kaggle sau merge

```bash
python -m pytest tests/test_real_run_observation.py tests/test_app.py tests/test_repair_controller.py -q
python -m pytest -q
python -m pip check
```

Tests dùng injected Qwen/SDXL runtimes, pixel fixtures và localhost UI. Không phải ảnh
SDXL thật hoặc benchmark model quality. Chỉ sau review/merge mới freeze exact accepted
source, dependencies, prompts/models/seeds, storage/Xet guards, private diagnostics
path, input và budget vào approval package mới (disabled, flags false). Xin phê duyệt
riêng trước bất kỳ GPU request, weights download hoặc public Gradio; không tự rerun.

---

**Cập nhật 30/11/2026 — TECHNICAL_GPU_E2E_PASS / SEMANTIC_ACCEPTANCE_FAIL:** một execution Qwen + SDXL thật đã tạo đủ ảnh, panels, comic và localhost Gradio download; nội dung cáo bị dịch thành cow/cattle. Chưa nghiệm thu nội dung, chưa release. [Gate mới](character_consistency_gate.md) chỉ kiểm thử CPU, chưa GPU rerun. Các audit 29/11 bên dưới là lịch sử; không coi chúng hoặc CPU tests là quality acceptance.

**REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT YET VERIFIED**

PR #44 đã merge vào main tại `32fe9fc43cff99475f0d00bc99199b06676f5b21`.
Audit này sửa boundary/configuration và chạy CPU doubles; chưa chạy Qwen hoặc SDXL thật.
Sau audit, PR #45 đã merge vào `main` tại `4eca243c216cd85cd79c5e49ebca70ab130d45d7` và CI CPU đã PASS (run `46172773825`). PR #41 được đóng không merge vì tài liệu cũ đã được thay thế. **Chưa có bằng chứng GPU E2E**.
Issue #13 còn open. Không dùng CPU tests hoặc các experiments model riêng để kết luận
pipeline Qwen → SDXL → Gradio đã được nghiệm thu.

## 1. CPU mock demo

Sau khi chuẩn bị Python 3.12 và các dependencies UI theo [environment.md](environment.md):

```bash
python app.py --demo --port 7860
```

Mở `http://127.0.0.1:7860`, chọn ví dụ Thỏ/Rùa rồi bấm **Tạo truyện tranh**.
Mock chỉ nhận đúng summary fixture; ảnh là các ô màu có số cảnh/seed, không phải diffusion.
Kết quả nằm dưới `outputs/demo_ui/comic-<unique>/`: bốn panel PNG và comic 1060×1320.
CLI không cần Gradio: `python scripts/run_pipeline.py --output-dir outputs/demo`.

## 2. Offline preview không inference

Chỉ đưa PNG SDXL đã có và được phép trình bày vào thư mục riêng, không đưa private
artifacts lên GitHub. Mỗi album có hai file:

```text
outputs/offline_previews/<story_id>/comic.png
outputs/offline_previews/<story_id>/provenance.json
```

Receipt JSON có đúng các trường sau; điền từ **run thật và xác nhận của người bàn giao**:

| Trường | Nội dung |
|---|---|
| schema_version | chuỗi `1` |
| image_backend | `sdxl` |
| model_id | model sinh ảnh thực tế |
| model_revision | commit model 40 hex |
| source_commit | source commit chạy inference, 40 hex |
| source_run_id | định danh run thực tế |
| comic_sha256 | SHA-256 của đúng comic PNG, 64 hex |
| usage_permission | `approved_internal_use`, chỉ sau khi con người xác nhận |
| approved_by | người thực sự xác nhận quyền sử dụng |

Không tự tạo receipt để biến ảnh mock thành bằng chứng SDXL. Receipt là tuyên bố của
người bàn giao, không phải chứng nhận pháp lý hay chữ ký xác thực run. Chương trình
kiểm tra schema, PNG, checksum và từ chối symlinks; không thể tự chứng minh quyền
phân phối hoặc nguồn AI chỉ từ pixel. Missing/invalid receipt phải dừng trước mở viewer.
`discover_offline_comics()` mặc định chỉ inventory PNG cho backward compatibility;
viewer luôn yêu cầu receipt, không coi inventory đơn thuần là approval.

```bash
python app.py --offline --offline-dir outputs/offline_previews --port 7860
```

Chọn truyện để xem/tải PNG. Không gọi factory, Qwen, SDXL hoặc Kaggle. Không có artifacts
được duyệt thì báo hướng dẫn; không tạo ảnh thay thế. PNG synthetic trong CPU tests chỉ
kiểm tra file/UI, không phải SDXL evidence. Hash và path được kiểm tra lại khi chọn truyện.

## 3. Real generation: hai CUDA GPUs riêng

```bash
python app.py --real --story-device cuda:0 --image-device cuda:1 --port 7860
```

Lệnh này chỉ dùng **sau khi được duyệt GPU run**. Nó mở UI, chưa tải weights cho đến
khi người dùng bấm tạo. Factory tạo một Qwen backend dùng chung initial/repair và một
SDXL backend cache runtime qua bốn cảnh. Pipeline, validators, repair controller,
PromptBuilder và renderer đều là production modules; không viết lại orchestration.
Không chọn ảnh cũ hoặc mock khi Qwen/SDXL/render/save thất bại.

| Thành phần | Cấu hình |
|---|---|
| Qwen | `Qwen/Qwen2.5-3B-Instruct` @ `aa8e72537993ba99e69dfaafa59ed015b17504d1` |
| Story / Repair prompt | `storyboard-v1.0-baseline-001` / `storyboard-repair-v1.0-deterministic-001` |
| Qwen inference | cuda:0, FP16, batch 1, greedy, 1024 new tokens, repetition penalty 1, beams/return sequences 1 |
| SDXL | `Lykon/dreamshaper-xl-v2-turbo` @ `f70ad5bce436c640d23fc02cd0a6ccc787280b6e` |
| SDXL inference | cuda:1, FP16 safetensors, 1024×1024, 6 steps, guidance 2.0 |
| Scheduler | `DPMSolverMultistepScheduler.from_config` theo backend hiện có; không đổi trong audit |
| Seeds | base 42 → scene seeds 43, 44, 45, 46 |
| Repair | tối đa 2, chỉ INVALID_JSON / SCHEMA_VIOLATION / SUMMARY_MISMATCH |
| Output | `outputs/real_ui/comic-<unique>/panel_1.png` … `panel_4.png`, `comic.png` |

Scheduler file tại revision model ghi Euler; backend của nhóm chủ động chuyển sang
DPM như các lần thử image riêng, không giả định đây là default của checkpoint.
SDXL kiểm tra đúng một ảnh PIL mỗi call, kích thước, grayscale mean/std để bắt ảnh
gần đen/trống. Các checks này không đánh giá ảnh có minh họa đúng truyện hay không.
UI xác minh PNG, bốn ảnh/prompts đúng thứ tự và backend phù hợp mode trước báo success.

Không hỗ trợ Qwen + SDXL cùng một GPU: kể cả `cuda:0` và `cuda:00` phải bị từ chối.
Không auto device_map, offload, quantization, model replacement hoặc CPU fallback.
Hai T4 không bảo đảm hết OOM: cần đo GPU E2E; context precheck hiện **not_checked**.
PromptBuilder thêm English shared visuals/style; không có hard gate xác nhận tiếng Anh
hoặc semantic correctness. Nếu model vi phạm ngôn ngữ, phải ghi nhận, không sửa raw.

## 4. Dependencies và truy cập Kaggle

Laptop chỉ cần CPU/UI dependencies. Không tự cài GPU stack khi demo CPU.
`requirements-image.txt` và `requirements-llm.txt` là nhóm optional, **không phải lockfile**.
Không tự nâng/hạ phiên bản. Trước run, audit Python, torch/CUDA, transformers, diffusers,
accelerate, huggingface_hub, safetensors, Pillow, Pydantic, Gradio và kiểm tra `pip check`.
Đối chiếu model/license và các revision; không tải weights trước approval.

```bash
python -m pip check
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.device_count())"
python app.py --help
```

Localhost trong Kaggle thuộc worker, không phải localhost laptop. Không có cam kết
notebook proxy cố định. Nếu chính sách Kaggle/account cho phép tunnel, ứng dụng hỗ trợ
**opt-in** `--share` qua cơ chế [Gradio sharing](https://www.gradio.app/guides/sharing-your-app).
Cấp `COMIC_UI_USER` và `COMIC_UI_PASSWORD` từ Secrets/môi trường trong worker; không
in chúng, không đưa vào CLI, Git hoặc artifact. Khi chạy từ notebook, truyền môi trường
cho subprocess mà không echo; không dùng shell command chứa literal password.

```bash
# Chỉ sau khi user cho phép GPU run và truy cập tunnel; credentials đã cấp qua Secrets.
python app.py --real --story-device cuda:0 --image-device cuda:1 --share
```

`--share` thiếu authentication sẽ dừng trước build. Mặc định luôn `share=False`, bind
127.0.0.1, chỉ allow output root của mode. Tunnel là truy cập qua dịch vụ Gradio, không
phải một endpoint Kaggle mặc định; URL có thể truy cập bên ngoài, phải giữ mật khẩu,
không dùng private evaluation data và đóng app/session sau demo. Tunnel/network support
chưa kiểm thử trên Kaggle trong audit này. Giới hạn generation concurrency bằng 1.
UI hiển thị bản tóm lược metadata allowlist; không dump params/logs/env tùy ý.

## 5. Kế hoạch GPU xin duyệt riêng — NOT RUN

Trước khi xin duyệt: pin full **PR HEAD SHA**, source/config/font hashes, dependency
versions và exact input bytes; kiểm tra hai GPUs/quota trên session đã chọn. Không tự
thay môi trường khi drift. Chuẩn bị private notebook/staging có hash, không upload/run
trong audit CPU này.

- Một input mới: “Một chú cáo đi trong khu rừng và phát hiện một chiếc giỏ thức ăn bên bờ suối. Khi cố lấy chiếc giỏ, cáo làm rơi nó xuống nước. Một chú thỏ giúp cáo lấy lại chiếc giỏ. Cáo cảm ơn thỏ và cả hai cùng chia sẻ thức ăn.”
- Một pipeline invocation; một initial + tối đa hai repairs; bốn SDXL scene calls nếu StoryStage accepted; không semantic review, không retry execution.
- Hai Tesla T4, cuda:0/cuda:1; timeout đề xuất 1800 giây, là budget đề xuất chứ không phải benchmark.
- Capture Qwen public last_run/last_repair, controller histories qua temporary public-method observer đã review; không gọi lại để đo, không đổi return/exception semantics, restore sau run. ComicResult chưa expose trực tiếp successful RepairResult; UI hiện không tự persist Qwen raw/history.
- Lưu riêng ngoài Git: independent input, SHA/source/models/prompts, package/hardware audit, raw/messages và metadata an toàn, validation/repair history, bốn prompts, bốn **SDXL source images** + metadata, bốn rendered panels, comic PNG, outcome và checksums. Pipeline mặc định chỉ lưu panel/comic PNG; source images và history phải được approval harness capture trước render, không được mô tả chúng đã tự lưu.
- Ghi actual tokens, model latency, backend/pipeline wall time, VRAM nếu đo được; unavailable giữ null. Không cộng nested timings thành tổng.
- Story/image/render/save failure: dừng, giữ partial artifacts/history; không retry/fallback. Worker chết có thể không có ZIP, không rerun để tái tạo.
- Xem bằng mắt cả bốn ảnh và comic, kiểm tra nhân vật/sự kiện, captions, gallery và tải PNG qua Gradio. Chỉ khi mọi điều kiện có evidence mới ghi **Real AI End-to-End PASS**.

## 6. Kiểm thử CPU và release gates

```bash
python -m pytest tests/test_final_system_audit.py tests/test_real_ui_wiring.py tests/test_app.py tests/test_sdxl_generator.py -q
python -m pytest -q
python scripts/run_pipeline.py --output-dir outputs/audit_mock
python -m pip check
git diff --check
```

Injected Qwen/SDXL doubles kiểm tra lazy load, initial/repair/second/exhaustion,
backend/save errors, seed/order, concrete factory, Gradio callback và PNG download path.
Chúng không chứng minh GPU memory compatibility, model quality hoặc live diffusion.

- CPU demo: cần actual mock smoke và UI/download verification trên môi trường hiện tại.
- Offline: phần mềm CPU-tested; readiness cho trình bày thật cần PNG + receipts do nhóm duyệt.
- GPU experiment: cần frozen approval package, dependency audit và explicit approval.
- GPU E2E: NOT RUN trong audit này.
- Final release: chưa đạt khi GPU E2E, evidence/license/PDF và human review còn mở.

AGENTS.md còn các mốc lịch sử: placeholder pipeline, chưa có configuration loader,
image model chưa chọn và max_new_tokens 256. Không coi chúng là trạng thái hiện tại;
audit không sửa ownership/rubric hoặc các prompts đã freeze.

## 10. Sửa overblocking của language eligibility — CPU verification

Policy `sdxl-english-eligibility-v2` giữ ba trạng thái `supported_english`,
`unsupported`, `uncertain`. Chỉ trạng thái đầu cho phép đi tiếp. Đây là điều kiện
vận hành trong một profile giới hạn, **không phải xác nhận ngôn ngữ tổng quát hoặc
semantic PASS**. Không đổi Qwen prompts/model/seed, strict schema, ba hard errors
hay giới hạn hai repairs; language failure không gọi repair.

V1 yêu cầu mỗi từ lạ nằm ngay sau determiner trong một noun slot đơn. Vì vậy các
cụm English nhiều adjective/noun hoặc preposition ít gặp có thể bị chặn. V2 không
thêm các từ nội dung vào whitelist để chạy theo từng truyện. Nó giữ vocabulary cũ
và thêm một tập đóng grammatical prepositions cùng các khung English giới hạn:

- Subject bắt đầu bằng article/determiner hoặc proper name có trong independent
  summary; tiếp theo có predicate đã được hỗ trợ hoặc mô tả `with`.
- Subject giới hạn vị trí predicate; mỗi fragment tối đa 80 tokens; ít nhất một
  nửa tokens phải có bằng chứng lexical/grammatical hoặc tên từ input. Không quá
  ba tokens chưa biết liên tiếp. Cần ít nhất ba grammatical anchors và một từ
  nội dung đã hỗ trợ hoặc tên được input xác lập; không nhận chuỗi chỉ có từ lạ
  xen article/preposition. Đây là ngưỡng heuristic, không phải benchmark.
- Kiểm tra từng fragment ngăn text ngoài phạm vi ở câu sau mượn English context
  từ câu trước. Vocabulary cũ và noun-slot đơn vẫn được hỗ trợ.
- Giữ chặn các Vietnamese constructions có bằng chứng; mixed/unknown text không
  đủ context tiếp tục abstain/block. Unicode không đồng nghĩa Vietnamese; ASCII
  không đồng nghĩa English. Tên riêng và loanwords có dấu không tự động bị cấm.
- Kiểm tra đủ bốn base/final/negative prompts và mọi referenced visual trước
  image loader. Không dịch, sửa raw hoặc đổi character IDs.

Có thể vẫn false-block English ngoài các khung này hoặc bỏ sót code-switching
chưa có trong tập nhận diện, đặc biệt ở noun slots. Không dùng gate này như bộ
phát hiện mọi ngôn ngữ, moderation hoặc bằng chứng chất lượng ảnh. Mục đích của
bản sửa là **tăng availability có giới hạn**, không chứng minh nội dung tốt hơn.

### Báo cáo gate và bằng chứng ba run

Ba diagnostics thực tế được cung cấp trong ZIP private đều có controller
`accepted_after_repair`, hai attempts/một repair, language `uncertain` và zero
SDXL calls. Chúng chứa character/content reports: `blocked=false`, abstentions
và semantic `not_checked`. Như vậy các gate **đã chạy nhưng abstain**. Không có
raw summary/prompts vì `raw_capture_authorized=false`; hash không thể khôi phục
text. Chưa chứng minh English thực tế hợp lệ hoặc bản sửa sẽ unblock cả ba run.
Các fixture English trong tests là synthetic, không phải raw được dựng lại từ ZIP.
Không commit ZIP, story text, run IDs hoặc private labels.

Recorder `real-run-diagnostics-v2` thêm `executed` và `execution_state` riêng:
`not_reached`, `running`, `completed`, `error`. Mỗi gate được gọi đúng một lần;
exception giữ nguyên và dừng downstream. Report hoàn thành giữ nguyên các trường
rule/coverage/abstentions, bổ sung status hiển thị:

- Character: `blocked`, `abstained` khi zero comparisons,
  `checked_with_abstentions` hoặc `checked_not_blocked`.
- Content: `blocked`, `not_blocked_with_abstentions` hoặc `checked_not_blocked`.
  Không suy ra số comparisons khi report không cung cấp.
- Language: giữ nguyên ba trạng thái eligibility và `blocked`.

`checked_not_blocked` chỉ nói các rule không tìm thấy mâu thuẫn; không có semantic
PASS. Gate lỗi hiển thị `error`; gate sau đó giữ `not_reached`. UI busy trước
pipeline có thể còn `not_reached`; đọc bản cuối và `finished_utc` để phân biệt.
Không đưa exception text/raw/story vào logs công khai. Reports cũ không bị sửa
hoặc được bổ sung giả các trường mới.

### Kiểm chứng và bước tiếp theo

```bash
python -m pytest tests/test_language_overblocking.py tests/test_real_run_observation.py tests/test_content_consistency.py tests/test_app.py -q
python -m pytest -q
python -m pip check
git diff --check
```

CPU tests dùng injected backends: kiểm tra uncommon English, proper names,
accented terms, Vietnamese/mixed clauses, ba field-inventory shapes tổng hợp,
all-four-scene blocking, controller/raw preservation và trạng thái gate khi
accepted/blocked/error/not reached. Không model inference hoặc download.
Sau merge cần freeze exact source/hashes mới và xin approval riêng trước mọi
Kaggle run; không tái dùng approval/notebook cũ. Visual identity, actor/action,
key events/ending, ngoại hình xuyên cảnh và caption–ảnh vẫn cần evidence thực
và human review. Không công bố GPU hoặc semantic PASS từ CPU tests.

Kết quả CPU local của bản sửa: **231 targeted PASS, 1697 full suite PASS**,
0 failed/skipped. `pip check`, AST/tabnanny, whitespace, secret-pattern và relative
link checks PASS. Mock CLI PNG 1060×1320 đã được Pillow kiểm tra; không phải ảnh SDXL.


## 11. Operator opt-in for language=uncertain (post-PR #57)

The finite language heuristic can return `uncertain` for authentic, grammatical English in free-form Qwen visual descriptions. Three real Kaggle sessions at source `c52b005ef11043f5044e162dce5e33f3ce4ec368` show accepted-after-one-repair, all image attempts blocked before loading SDXL, zero scene calls. Their redacted diagnostics cannot establish the exact prompt text or image correctness.

Default `--real` remains strict: `uncertain` and `unsupported` stop before SDXL. For a **separately authorized** supervised evaluation, the operator may explicitly opt into:

```bash
python app.py --real --story-device cuda:0 --image-device cuda:1 --allow-uncertain-language
```

Only `uncertain` is advisory under this flag. `unsupported` still blocks. The private recorder records policy `uncertain_advisory` and `operator_override=true`, retaining `strict_policy_blocked=true` to show the strict gate would have rejected the input. `supported_english` requires no override. The option is invalid in demo/offline mode.

This opt-in is **not** language validation, translation, semantic repair or evidence of visual quality. Unrecognized Vietnamese/mixed text can still be classified `uncertain` and may reach SDXL. Only use with permission to consume GPU, human review of storyboard/prompt outputs where available, and explicit acknowledgement of this limitation. Never automatically use it for untrusted public input or claim that a comic is semantically correct.

CPU regressions verify four injected SDXL calls for an opt-in `uncertain` mock storyboard, while an explicit Vietnamese clause remains a hard block. They do **not** establish actual Kaggle inference success, prompt fidelity, or cross-panel character consistency.
