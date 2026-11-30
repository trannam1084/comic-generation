# Level B: content consistency — CPU engineering, GPU chưa chạy

## Evidence và vị trí lỗi đầu tiên

Grounded v1.2 trên source `31497fab25457582975a146ab7be402d17a80f4d` có technical E2E
PASS: một initial, một repair, bốn SDXL images, panels/comic và Gradio. ZIP private
SHA `4815d2324571df75e3e5d6babf46dffa667f8e74c889d889d71fb35825adcfcd` được kiểm tra
25 members, CRC và 24/24 checksums. Không đưa input/raw/ảnh private vào repository.

| Vấn đề quan sát | Vị trí đầu tiên | Giới hạn upstream/downstream |
|---|---|---|
| Ending chưa thể hiện cảm ơn/chia sẻ | Raw Qwen initial, giữ lại trong repair | Schema không kiểm events; gate cũ chỉ kiểm loài; PromptBuilder chuyển tiếp |
| References scenes1–3 rỗng dù có actor | Raw Qwen initial, giữ lại trong repair | Empty arrays hợp lệ theo Schema; gate cũ abstain; thiếu shared visuals trong final prompts |
| Giỏ rơi xuống nước không rõ trong ảnh3 | SDXL pixels: giỏ vẫn được giữ, đồ ăn ở dưới nước | Base prompt đã nói giỏ rơi; prompt gộp ý định/kết quả là risk, chưa chứng minh causal effect |
| Thỏ/trợ giúp/số nhân vật không rõ trong ảnh4 | SDXL pixels, cần human review | Catalog visuals từ Qwen chứa actions; PromptBuilder append đúng text, làm lặp actor/action |

Đây là quan sát Codex, không human gold/adjudication. Không sửa ZIP, ảnh hoặc metadata gốc.

## Thay đổi nhỏ, giữ nguyên hợp đồng

Grounded initial/repair chuyển sang `storyboard-v1.3-character-grounded-001` và
`storyboard-repair-v1.3-character-grounded-001`. Baseline/Semantic Reviewer prompts,
Shared Schema, model revisions, seeds/parameters và controller max hai repairs không đổi.
PR #52 contradiction check giữ nguyên, chạy trước content check mới và trước SDXL.
Không có semantic-triggered repair, thêm inference/model/dependency hoặc sửa TV2/UI/renderer.

Prompt yêu cầu plan bốn scenes cùng nhau, dành chỗ cho ending, một visible moment rõ
actor/action/prop/spatial relationship, giữ helper/recipient, không lẫn object với contents.
Catalog visual chỉ mô tả ngoại hình ổn định; không thêm scene action vào shared visual.
Không tự sửa output Qwen hoặc chèn reference/nhân vật/hành động vào prompts sau generation.

`derive_ending_grounding(original_summary)` chỉ lấy exact final sentence/span nếu có
cue literal `cảm ơn` hoặc `chia sẻ`, không negation/quote/ambiguity. Data vào user JSON,
không vào system instructions, không lấy candidate làm chuẩn. Đây là reminder và cue
inventory nhỏ, **không** full key-event gold/extractor hoặc lời giải Cáo–Thỏ hardcode.
Không có cue thì abstain; full original summary vẫn là nguồn cho mọi events/ending.

## Content check có phạm vi giới hạn

`check_content_consistency(summary, storyboard, prompts)` trả structured report; không
mutate data, không gọi model. Shared Storyboard phải valid và summary exact trước đó.

- **Missing reference:** chỉ ghép primary singular subject khi caption Việt và base
  English cùng loài, input literal có evidence, và đúng một catalog visual primary
  subject tương ứng. ID lấy từ catalog, không đoán từ tên ID. Nếu ID thiếu trong
  scene hoặc final prompt references thì block với `SCENE_CHARACTER_REFERENCE_MISSING`,
  source/location/actual references và evidence quotes. Đây là engineering diagnostic,
  không thêm mã thứ chín vào bộ human semantic rubric/SemanticReviewResponse.
- Profile literal gồm cáo/thỏ/bò/chó/mèo/rùa/sói và English tương ứng (hare/cattle aliases).
  Names/groups/compounds/quotes/negation, repeated prefixed species mentions, catalog
  nhiều cá thể cùng loài hoặc không align rõ thì abstain, không chọn ID hộ model.
  Secondary actors không được kiểm đầy đủ; không claim complete reference coverage.
- **Help roles:** chỉ một literal active `actor giúp recipient` trong input, hai loài
  khác nhau; caption/base prompt có direct active relation bị đảo thì block canonical
  `CHARACTER_ROLE_MISMATCH` kèm hai exact quotes. Nhiều `giúp`, reciprocal relations,
  passive/synonyms/names/modality ngoài profile không suy diễn. Không hiểu mọi role/event.
- **Ending coverage:** report những cue literal thấy/chưa thấy trong captions. Missing
  cue là advisory `unobserved_ending_cues`, **không block**, vì paraphrase có thể đúng.
  Cue xuất hiện không chứng minh actor/object/order/meaning hoặc semantic correctness.
  Full event coverage, thanking/sharing trong ảnh và semantic acceptance vẫn cần người chấm.

`blocked` không đồng nghĩa toàn bộ semantic verdict: missing references vẫn giữ
semantic_validity=not_checked; demonstrated literal role contradiction có thể failed.
Không có issues luôn not_checked, human_review_required luôn true. Không tạo human labels.

Content gate nằm sau controller; block thì không gọi SDXL/render, không gọi lại Qwen.
`ContentConsistencyError` có safe display message và `.report`; không đưa raw ra exception text.
Production evidence observer gọi original content check một lần và restore qua ExitStack,
lưu `content_gate.json` (kể cả advisory/abstention). Nếu block, `semantic_gate.json` cũng
được lưu dù Gradio bắt exception; archive whitelist/checksums có cả hai. Không tạo fake PNG.

## CPU verification và rủi ro còn lại

Tests tại `tests/test_content_consistency.py` dùng synthetic fixtures riêng: đủ events,
missing/paraphrased ending, reversed help, empty/wrong/ambiguous refs, unrelated/other
animals, grammar ambiguity, strict strings/arrays, raw/input preservation, no additional
repair, no downstream/SDXL load và Gradio-caught evidence. Existing array/controller,
identity gate và metadata regressions tiếp tục chạy. CPU doubles không chứng minh model quality.

Rule profile cố ý hẹp và vẫn có false negatives; unknown language không được coi là PASS.
Ending chỉ advisory nên có thể tiếp tục tới SDXL khi không có hard content issue.
Prompts dài hơn có thể vẫn bị model bỏ qua; pixel identity/count/actions/consistency chưa
được giải quyết bằng code này. SDXL không được tự coi là đúng vì PNG hợp lệ hoặc gate không block.

## Bước nghiệm thu sau merge — hiện DISABLED

Chỉ **sau review/merge** mới freeze exact accepted SHA, source/config/font/dependencies,
v1.3 system/full-message hashes, độc lập input và package/metadata/stop conditions mới.
Không tái dùng source/approval/enabled notebook v1.2. Notebook disabled, outputs rỗng,
execution/upload approval false; task này không upload/submit, tải weights hay cài package.

Proposed budget không tăng: private Kaggle, hai T4, tối đa1800s, một pipeline, tối đa3Qwen/
4SDXL; same revisions/seeds/cache `/tmp/comic-generation/hf_cache`, evidence `/kaggle/working`,
25GiBfloor/reserves/Xet và worker guards. Cần user approval riêng, không retry/fallback.

Điều kiện nghiệm thu phải tách: schema/reference correctness, limited gate results,
đủ events/ending, bốn SDXL originals không extra actors, caption–ảnh khớp, renderer/Gradio
gallery/download và người được phân công xem đủ bốn ảnh theo [rubric](visual_acceptance_rubric.md).
Technical PASS, cue observed hoặc CPU PASS không là human semantic PASS/100% hoặc release.
