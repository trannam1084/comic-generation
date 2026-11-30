# TV1: real actors, event planning và consistency trước sinh ảnh

## Phạm vi và nguồn bằng chứng

Bản sửa xuất phát từ ba JSON xuất từ model và ba comic do người dùng cung cấp riêng.
Không đưa dữ liệu thật, ảnh, raw outputs hay nhãn riêng tư vào Git. CPU replay dùng
nguyên JSON: cả ba được JSON/schema/exact-summary chấp nhận; content gate cũ không
block. Summary trong từng export khớp SHA-256 input ở diagnostic độc lập. Không có
record final prompts/output hash để xác minh đầy đủ execution liên kết JSON với PNG;
ảnh/caption phù hợp với các cặp người dùng bàn giao. Không suy ra generation params.

Quan sát có căn cứ ở Storyboard: một catalog entry gộp hai con vật; một cảnh human
mô tả secondary actor nhưng thiếu reference; một truyện bỏ phần kết trả đồ/chấp nhận
xin lỗi; một truyện lặp hành động thử ở hai cảnh và catalog visual chứa thao tác/tool.
Đây là các quan sát kỹ thuật, không phải official human gold. Root cause đầu tiên
nằm ở JSON được bàn giao, không do renderer tự tạo. Không biết lỗi xuất hiện ở initial
hay repair khi thiếu raw history tương ứng.

## Prompt grounded v1.4

Initial và repair dùng cùng quy trình **nội bộ**, không thêm trường schema:

1. Xác định từng cá thể thực từ independent original summary; một ID qua các cảnh.
   Nhóm, quan hệ, hành động, cảnh không là Character mới. Không suy giới tính/tuổi
   hoặc cảm xúc từ tên hay một đồ vật bị hỏng; ưu tiên appearance trung tính, ổn định.
2. Liệt kê actors/actions/props/changes/ending từ input, không lấy candidate trước
   làm nguồn chuẩn. Hints abstain không có nghĩa truyện không có kết thúc.
3. Phân bổ bốn visible moments khác nhau; gộp setup khi cần dành chỗ cho resolution.
   Không dùng hai cảnh filler thay cho sự kiện hoặc kết thúc của nguồn.
4. Viết caption_vi và image_prompt_en cho cùng actors/action/prop/relationship;
   reference mọi catalog actor được mô tả, gồm secondary actors. Không thêm drama.
5. Audit lại source, ID, references, events/order/ending, JSON và arrays trước trả lời.

Stable visual không chứa thao tác, địa điểm, tool đang cầm hoặc cảm xúc hiện tại
để tránh mang chúng sang mọi final prompt. Không hardcode lời giải hay story riêng.
Prompt v1.4 chỉ có bằng chứng construction/wiring bằng CPU, **chưa chứng minh Qwen
thực tế sinh tốt hơn**. Model revisions, kwargs, max retries=2, Shared Schema, baseline
và Semantic Reviewer prompts, language gate và SDXL implementation giữ nguyên.

## Content gate v2: hai kiểm tra hẹp

`literal-content-consistency-v2` giữ checks về primary actor, role và ending cues.
Thêm:

- `CHARACTER_CATALOG_COMPOSITE`: một visual bắt đầu bằng hai noun phrases cá thể
  nối trực tiếp bởi `and` như `A girl and a boy`. Đây là engineering diagnostic,
  không phải mã human semantic thứ chín. Không tự tách entry hoặc tạo IDs.
- `SCENE_CHARACTER_REFERENCE_MISSING`: mô tả base prompt có actor khai báo rõ,
  catalog có duy nhất một entry cùng loại và identity anchor độc lập: exact ID dạng
  tên có trong original input, hoặc unique literal species theo guard cũ. Kiểm tra
  cả scene.characters và final ScenePrompt.character_ids; không đoán/chèn IDs.

Phạm vi noun phrases chỉ một số động vật và girl/boy/man/woman. Mapping human dựa
vào **catalog tự khai báo + tên độc lập**, không chứng minh gender/visual đó đúng.
Hai entry cùng loại, nguồn mơ hồ/negation/transformation, toy/statue/picture/costume,
mental scenes hoặc grammar ngoài profile phải abstain. Không hiểu mọi tên, nhóm,
pronoun, plural hoặc actor chỉ ngầm hiện diện. Không block vì một từ lạ đơn thuần.
Có thể false-positive ở diễn đạt ngoài scope; cần review rule và controls.

Structured issues giữ locations/evidence quotes, không mutate board/raw. Gate nằm
sau structural acceptance, trước images; block không là SCHEMA_VIOLATION và không
kích hoạt semantic repair. `semantic_validity` vẫn `not_checked` với catalog/reference
issues; human_review_required vẫn true. Rule-specific findings không chứng minh
semantic PASS của cả truyện.

## Kết quả replay và regression evaluation

Private regression package có input manifest, hashes, nguyên export và expected
**event checklist/four-scene outline** cho từng case. Các outline là tiêu chí kỹ
thuật đề xuất, không phải Storyboard mới của Qwen hoặc bộ human gold đã duyệt.

| Case shape | Trước | Sau | Chưa tự động xác minh |
|---|---|---|---|
| Two named humans | Không block | Block thiếu secondary reference | Ending, emotions, honesty/apology, genders |
| Dog–cat, composite catalog | Không block | Block composite entry | Help, gratitude, event coverage, image count |
| Single craftsman | Không block | Không block, human review | Discovery/setup omission, repeated moments, stable outcome |

**2/3 exports lỗi được block**, nhưng đây là paired CPU replay trên ba incidents,
không phải accuracy hoặc quality improvement của model. Không regenerate output.
Không tự động chấm checklist bằng keyword search: paraphrase và causal order cần
người đọc input/caption/prompt. Schema acceptance của cả ba vẫn không đổi.

Public synthetic controls kiểm tra reference đúng/sai, nhóm, cùng loại nhiều IDs,
nonliteral/hypothetical, source/evidence preservation, strict arrays từ suite cũ,
prompt provenance và việc không gọi image stage/không thêm repair khi gate block.
Test construction prompt không thay thế evaluation output thực tế.

## Tách lỗi Storyboard, PromptBuilder và SDXL

- Schema/validator đảm bảo kiểu/references tồn tại/bốn scenes, không đảm bảo catalog
  gồm cá thể thực, không kiểm đủ mọi ending hoặc identity semantics.
- PromptBuilder nối nguyên base prompts + referenced shared visuals + style. Nó
  có thể khuếch đại catalog/action sai nhưng không tạo catalog group. CPU dựng lại
  prompts phải ghi là reconstructed, không gọi là captured historical prompts.
- Ảnh thực có duplicate animals và thay đổi appearance/clothes. Stable IDs/text không
  ràng buộc pixels của bốn independent diffusion calls. Không quy mọi chi tiết ảnh
  sai cho Qwen hoặc khẳng định bản sửa prompt giải quyết SDXL.
- Renderer ghép ảnh/caption; chưa có bằng chứng nó gây identity drift trong ảnh.

## Verification và giới hạn nghiệm thu

```bash
python -m pytest tests/test_storyboard_actor_planning.py tests/test_content_consistency.py tests/test_character_grounding.py tests/test_grounded_character_arrays.py -q
python -m pytest -q
python -m pip check
git diff --check
```

Không GPU, model downloads hoặc dependency upgrades trong task này. Sau review/merge
mới freeze exact source/prompt hashes và xin GPU approval riêng. Phải đánh giá output
mới với checklist đã định trước, không tune theo nhãn Test. Báo riêng structural
acceptance, content findings/abstentions, event/ending human review và visual review.
Người được phân công phải duyệt bốn ảnh thật; không dùng CPU PASS làm nghiệm thu nội dung.
