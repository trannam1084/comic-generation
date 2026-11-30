# Storyboard prompt grounding từ independent input

## Bằng chứng và giả thuyết

GPU v2 tại source e99a2db đã technical E2E PASS nhưng semantic acceptance FAIL: raw Qwen có cow/cattle dù original summary và captions nói cáo. Base prompts đã sai trước PromptBuilder; SDXL nhận các prompts này. Không sửa ZIP private SHA `62b17989058b43ffc7ba42867f42b70ba8081cc1fa88ef54f7a200aa86413792` hoặc dùng ảnh/raw của nó làm public fixture.

PR #52 đã merge tại `174f3e47ad92a008fd4b2de1f0de8dad639436ae`; [CI exact merge commit](https://github.com/trannam1084/comic-generation/actions/runs/46323440412) PASS. Gate này vẫn giữ nguyên để chặn mâu thuẫn trước SDXL, không thêm semantic-triggered repair.

Grounding v1.1 hướng vào **request gửi Qwen**, không chỉnh candidate trả về: grounding làm rõ loài nhân vật và yêu cầu đối chiếu caption/visual/prompt, đủ events/ending trong bốn scenes. Đây là giả thuyết prompting cần GPU kiểm chứng. CPU chỉ chứng minh cách trích hints, messages, metadata/profile routing và cơ chế dừng đúng; không chứng minh model ít lỗi hơn hoặc đã sinh được Cáo–Thỏ đúng.

## Hai prompt profiles có version độc lập

| API/profile | Story version | Repair version |
|---|---|---|
| Historical `baseline` | storyboard-v1.0-baseline-001 | storyboard-repair-v1.0-deterministic-001 |
| Historical `character_grounded` v1.1 | storyboard-v1.1-character-grounded-001 | storyboard-repair-v1.1-character-grounded-001 |
| Historical `character_grounded` v1.2 | storyboard-v1.2-character-grounded-001 | storyboard-repair-v1.2-character-grounded-001 |
| Historical `character_grounded` v1.3 | storyboard-v1.3-character-grounded-001 | storyboard-repair-v1.3-character-grounded-001 |
| Current `character_grounded` v1.4 (CPU-only) | storyboard-v1.4-character-grounded-001 | storyboard-repair-v1.4-character-grounded-001 |

- `QwenStoryBackend()` trực tiếp vẫn mặc định baseline để giữ API và historical hashes. Chọn rõ `prompt_profile="character_grounded"` để dùng profile mới.
- `build_pipeline(config)` chọn character_grounded khi config.story_backend=qwen, gồm initial và repair trên **cùng backend/runtime**. CPU mock mặc định không đổi.
- `build_pipeline(config, story_prompt_profile="baseline")` là lựa chọn so sánh explicit; không bỏ semantic gate. Keyword này chỉ chọn messages của Qwen, không nằm trong YAML/environment PipelineConfig; unknown profile bị reject. Không tự load model khi build.
- Baseline builders và Semantic Reviewer V1/V2 không đổi. Không đổi model/revision, tokenizer, inference loop, generation kwargs, Shared Schema, retry budget hoặc hard-error triggers.

## Input-grounded hints

`derive_character_grounding(original_summary)` không nhận Storyboard/candidate, không có LLM/API. Literal noun profile nhận `chú/con/cô` + cáo/thỏ/bò/chó/mèo/rùa/sói, với canonical English fox/rabbit/cow/dog/cat/turtle/wolf. Vì vậy cáo→fox và thỏ→rabbit đến từ input từng truyện; input có bò vẫn nhận cow, không có global rule thay cow thành fox.

Mỗi hint có source=original_summary, exact quote, start/end theo Python character offsets, Vietnamese token nguyên văn và preferred English species. Không trim/normalize input; invalid UTF-8 bị reject trước load. Case-insensitive matching không đổi strings lưu trữ. Hints lặp là mentions, không phải số cá thể; không invent IDs, event lists hoặc closed character roster. Original input luôn là nguồn chuẩn cho tên, số nhân vật, hành động và ending.

Bò biển/bò sát/bò cạp, chó sói/chó biển, thỏ biển, cáo bay và một số compound có nguy cơ dịch sai không được map bằng từ đầu. Để tránh map nhầm compound chưa biết, ngay sau animal token chỉ nhận ranh giới dấu câu/end hoặc danh sách hữu hạn action/connective/trait phổ biến trong source; tên/modifier khác chưa nhận diện sẽ abstain (ví dụ bò tót hoặc cáo Fennec). Loài ngoài từ điển abstain; nếu chỉ một phần recognized thì status partial và giữ hint có evidence cho phần đó. Negation identity, biến hình, vai diễn, trích dẫn, câu hỏi và uncertainty abstain. Parser không phải bộ hiểu tiếng Việt đầy đủ; nghĩa bóng, compound chưa biết hoặc thể hiện ngoài profile vẫn có thể sai/thiếu hints. **semantic_validity luôn not_checked**, không dùng status grounded_hints như semantic PASS.

## Messages và data boundary

Profile mới tạo đúng system + user JSON; dùng nguyên Shared Storyboard.model_json_schema(), không schema truyện thứ hai. System policy cố định theo profile/schema, không chứa summary hoặc species values của từng input. User JSON thêm character_grounding vào request data; model không được thêm field này vào output Storyboard.

System yêu cầu giữ species/identity, phân biệt nhiều cá thể cùng loài, dùng IDs/references nhất quán cho nhân vật được vẽ, khớp actor/action Việt–Anh, thứ tự nhân quả và ending. Hints/evidence/summary là dữ liệu không được ghi đè instructions. Trường hợp abstain vẫn có generic identity instructions, không có translation hint đoán mò. Không có few-shot lời giải Cáo–Thỏ.

Repair builder trước hết dùng original repair builder để revalidate nested feedback và UTF-8. Hints được tính lại **chỉ từ original_summary** trong feedback; previous_raw_output, deterministic issues và evidence giữ nguyên. Candidate cow/cattle không được đưa vào hints như nguồn chuẩn. Repair vẫn chỉ là tối đa hai generation attempts cho hard errors; không auto replace text hoặc gọi thêm model khi semantic gate block.

## Metadata và approval compatibility

Mỗi invocation ghi actual version/messages/hash/purpose/call_id theo profile vào last_run hoặc last_repair. Last_review độc lập. Observer của evidence harness đối chiếu bằng public backend.prompt_profile; không đoán version từ output.

Approval plan schema-v2 cho source mới có `prompt_profile="character_grounded"` cùng actual system/full-message hashes. Historical plans không có field vẫn đọc/validate ở baseline cho offline audit; **new execution CLI từ chối thiếu hoặc khác profile grounded trước runtime/weights**. execute() truyền rõ profile vào shared factory. Do messages đã đổi, không tái sử dụng notebook/plan/hashes/approval cũ.

Chỉ sau source được review và merge mới chuẩn bị approval package theo exact accepted SHA: freeze source/config/font files, new story/repair system hashes, full initial messages, independent input, packages, metadata, storage và ngân sách. Notebook phải disabled, approval false; cần xác nhận execution riêng. Task này không upload, GPU, weights hoặc package installs.

## CPU và nghiệm thu

```bash
python -m pytest tests/test_character_grounding.py tests/test_character_consistency.py tests/test_qwen_backend.py tests/test_qwen_repair_backend.py tests/test_real_e2e_smoke.py -q
python -m pytest -q
```

Các test mới dùng synthetic input/CPU doubles, không official Test hoặc human labels. Kiểm tra loài được hỗ trợ/cow-cattle candidate, ambiguous/partial, nhiều mentions, immutable independent source, exact messages/schema, raw unchanged, profile metadata, one cached runtime, baseline compatibility và guard không bị bypass. Dùng [rubric thủ công bốn ảnh](visual_acceptance_rubric.md) cho kết quả thực sau này; không điền nhãn trước khi có outputs được người chấm xem.

## Grounded v1.2: scene references phải là JSON arrays

Lượt GPU grounded v1.1 trên source `9f3b3a5d6688d40b7c9b71a086041bce8092d332`
đã kết thúc `FAILED_AFTER_DOWNLOAD`, controller `budget_exhausted`. ZIP private
SHA-256 `e584f8f2056f5a9013e79659eaf0c341b5334c42c86eb20851e18049d167b30c`
được kiểm tra 12 members, CRC và 11/11 checksums; không đưa raw/story input vào repository.
Cả ba candidates đã dùng fox/rabbit, nhưng bốn `scenes[*].characters` đều là string.
Initial và hai repairs bằng nhau khi parse JSON; hai repair raws giống từng byte.
Feedback đã có `SCHEMA_VIOLATION` / `list_type`, zero-based locations 0–3 và đúng previous raw.
Prompts khác hash, call IDs mới, greedy decoding, không token-budget hit. Schema cũ đã yêu cầu array;
không có bằng chứng đủ để kết luận cơ chế bên trong khiến model lặp lỗi. Không coi riêng việc
đúng species trong một candidate sai schema là semantic acceptance hoặc hiệu quả tổng quát.

V1.2 chỉ sửa lời yêu cầu ở grounded story/repair, thêm field fragments minh họa kiểu:

```json
{"characters": ["character_a"]}
```

```json
{"characters": ["character_a", "character_b"]}
```

Đây là type examples, không phải Storyboard hoàn chỉnh, IDs hay đáp án cho input cụ thể.
System yêu cầu dùng IDs của catalog thật, không copy IDs ví dụ; một nhân vật vẫn là array.
String thường, string CSV, string chứa JSON, null và object không thay thế được array.
Top-level characters chứa objects; scene characters chỉ chứa ID strings. Array rỗng vẫn
được schema cho phép; instructions không cho né nhân vật được vẽ bằng cách bỏ references.
Không sửa Pydantic contract, tự tách string hoặc post-process raw.

Repair instructions yêu cầu đọc error location, regenerate toàn bộ Storyboard từ
original_summary và tự kiểm tra kiểu ở mọi scene trước khi trả JSON. Đây là yêu cầu cho
model, không phải một vòng validation/retry mới. Cùng controller tối đa hai repairs,
không thêm semantic-triggered repair. Schema, independent-input grounding v1, contradiction
gate, baseline/Semantic Reviewer, model revisions và generation kwargs không đổi.

CPU regressions tại `tests/test_grounded_character_arrays.py` kiểm tra single/multiple/empty
arrays, strict invalid types/references, feedback/raw preservation, metadata provenance,
early stopping/exhaustion và chặn downstream. Doubles phát ra outputs đã định trước;
chúng không chứng minh Qwen sẽ tuân thủ v1.2. Xem [nghiên cứu constrained decoding](schema_constrained_decoding_review.md)
và [kế hoạch nghiệm thu chưa được phép chạy](grounded_array_acceptance_plan.md).

Phân biệt ba mức: schema acceptance (JSON/schema/exact summary), semantic acceptance
(nội dung cần đối chiếu và review thủ công), GPU E2E (ảnh SDXL/renderer/Gradio thật có evidence).
Lượt v1.1 này không đạt schema acceptance, chưa đến semantic gate, có 0 SDXL calls;
không có ảnh để điền rubric. Ở thời điểm PR #54, v1.2 chưa chạy GPU. Lượt sau trên merge `31497fab` đã technical PASS (1 initial + 1 repair, 4 SDXL), nhưng nội dung còn pending human review; không suy ra semantic PASS.

## Level B v1.3 — một PR chất lượng nội dung

V1.2 GPU ZIP SHA `4815d2324571df75e3e5d6babf46dffa667f8e74c889d889d71fb35825adcfcd`
đã có đủ ảnh/renderer/Gradio. Ending chưa được thể hiện và references scenes1–3 rỗng;
đây là lỗi có từ raw Qwen, không phải renderer. V1.3 thêm reminder exact ending span
chỉ từ independent input cho các cue literal gratitude/sharing, cùng instructions về
actor/action/prop/spatial relationship và catalog visuals chỉ mô tả ngoại hình ổn định.
Đây không phải expected Storyboard, human labels hay lời giải hardcode.

[Limited content gate](level_b_content_quality.md) chạy sau contradiction gate cũ,
trước Image Generation: chặn missing reference nếu catalog/subjects ghép duy nhất và
đảo helper/recipient trong profile literal rõ; ambiguity abstain. Thiếu cue ending chỉ
là advisory để tránh gán sai paraphrase. Không thêm semantic-triggered repair, không
đổi Schema hoặc số calls. V1.3 **CPU-tested only, GPU NOT RUN**; cần approval mới sau merge.

## v1.4: lập kế hoạch trước khi viết

Initial và repair cùng dùng quy trình nội bộ: real actors → events/ending → four-scene allocation → captions/prompts → audit. Không xuất thêm fields, không coi nhóm/quan hệ/hành động là Character mới, không cố định cảm xúc hoặc hành động vào shared visuals. Hints vẫn chỉ từ input độc lập. Chưa có generation evidence cho hiệu quả prompt v1.4; xem [coverage và giới hạn](storyboard_actor_planning.md).
