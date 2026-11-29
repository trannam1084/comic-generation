# Gate đối chiếu nhân vật Việt–Anh trước Image Generation

## Bằng chứng và phạm vi

GPU execution v2 ngày 30/11/2026 tại source `e99a2db4fcd1d38b030bc5e7a50a260b21e55663` đã có **TECHNICAL_GPU_E2E_PASS**, nhưng **SEMANTIC_ACCEPTANCE_FAIL**. Một initial Qwen, không repair, bốn SDXL calls tạo đủ bốn source images, panels và comic; Gradio localhost gallery/download qua kiểm tra HTTP. Đây không phải official evaluation hoặc release acceptance.

ZIP private SHA-256 `62b17989058b43ffc7ba42867f42b70ba8081cc1fa88ef54f7a200aa86413792` được bảo toàn. Raw Qwen đã có `cow/cattle` trong English character visual và base prompts thay vì cáo từ input/captions. PromptBuilder giữ nguyên base prompts; SDXL nhận cow prompts. Vì vậy lỗi dịch nhân vật có trước diffusion; ảnh còn có lỗi hình thể riêng. Không sửa raw, Storyboard, prompts, ảnh hoặc metadata để báo PASS. Không đưa nội dung/private evidence vào repository.

## Contract và integration

`src/storyboard/character_consistency.py` cung cấp:

```python
report = check_character_consistency(original_summary, storyboard, scene_prompts)
# report.blocked, report.issues, report.semantic_validity, report.abstentions
```

ComicPipeline gọi gate sau structural/summary checks và PromptBuilder/alignment checks, **trước image.generate**, nên không load/download SDXL khi gate block. Gate áp dụng cả injected prompt builders; không chỉnh implementation TV2. API ComicResult không đổi. `CharacterConsistencyError.report` chứa structured evidence; display message không chứa raw text/paths.

Issue dùng canonical `CHARACTER_IDENTITY_MISMATCH`, severity error, expected/observed species, exact location và evidence source/location/quote. Evidence nguồn riêng gồm original_summary, storyboard và scene_prompts. Đây là rule finding, không phải SemanticReviewResponse, human annotation hoặc gold label. Không nới Shared Schema/StoryboardValidator/RepairResult.

Không gọi Semantic Reviewer hoặc thêm semantic-triggered repair. BoundedRepairController giữ nguyên max_retries mặc định 2 và ba hard-error triggers. Nếu gate block sau accepted Storyboard, pipeline dừng; không gọi controller lần nữa, không thay cow thành fox, không fallback hoặc tự sinh scene. Việc repair semantic tự động cần thiết kế/phê duyệt riêng.

## Quy tắc có thể kiểm tra

Version `character-subject-translation-v1` chỉ nhận literal animal subjects:

- Input phải có cụm `chú/con/cô` + `cáo/thỏ/bò` (không phân biệt hoa/thường).
- Caption phải bắt đầu bằng cùng một loài có evidence trong independent input, có thể bắt đầu bằng `Một` hoặc bare animal noun. Caption nhiều loài không được tự giải actor/action alignment.
- English base prompt/final prompt phải bắt đầu bằng animal noun phrase thuộc profile nhỏ: fox, rabbit/hare, cow/cattle, optional article và danh sách tính từ hữu hạn trong source.
- Visual chỉ được gắn với caption khi scene có đúng một character reference. ID là opaque, không đoán loài từ tên ID. Shared visual lặp được deduplicate theo source/location/expected/observed.
- Chặn khi primary English subject khác primary Vietnamese subject, không có loài expected trong English text và observed species không phải một actor khác đã có trong input. Đây là giới hạn tránh nhầm đổi thứ tự actor hoặc background thành lỗi dịch chắc chắn.

Phủ được lỗi thực tế và các trường hợp rõ như cáo→cow/cattle, thỏ→cow, reference hợp lệ nhưng visual sai, caption đúng nhưng base/final prompt sai. Không cần character references để kiểm tra base/final prompt; thiếu reference không làm bypass lỗi primary subject.

## Abstention và giới hạn

Không có issues **không có nghĩa PASS**: report.semantic_validity luôn `not_checked` khi không tìm được mâu thuẫn, kể cả các cặp từ đã so khớp đúng. Có mâu thuẫn có evidence thì riêng gate report là `failed`; deterministic ValidationReport vẫn giữ semantic_validity=`not_checked` như contract cũ.

Negation/transformation, vai diễn/đồ chơi/mặt nạ/tượng, trích dẫn, English uncertainty hoặc noun không thuộc profile sẽ abstain. Các loài chỉ được nhắc ngoài source noun profile, nhiều loài trong caption, multi-reference visuals, English đổi thứ tự actor, nguồn không phải tiếng Việt, vị trí/grammar ngoài profile và Unicode decomposed chưa nhận diện không được kết luận PASS. Không normalize/trim hoặc sửa text đầu vào. Quy tắc không phải bộ dịch/NER đầy đủ; nghĩa bóng không được nhận diện hoàn hảo, vẫn có nguy cơ false positive/false negative trong câu ngoài literal profile.

Không kiểm tra toàn bộ events, ending, vai trò, quan hệ nhân quả, sự nhất quán ngoại hình giữa bốn ảnh hoặc pixels. Không áp đặt fuzzy discrepancy matching. Phải giữ human evaluation và rubric; không coi gate mới là bằng chứng quality improvement khi chưa có inference/evaluation được duyệt.

## Evidence harness

Observer của `scripts/real_e2e_smoke.py` lưu `semantic_gate.json` khi pipeline block, kể cả khi Gradio bắt exception và trả error response. Artifact này vào explicit ZIP whitelist, đi cùng controller history/partial evidence; không có source images/comic thành công giả. Harness giữ outcome failed/category thay vì silent fallback. Các số đo chưa thực hiện vẫn unavailable. Thành công kỹ thuật vẫn `awaiting_visual_review`, không tự tạo human approval.

## CPU verification

```bash
python -m pytest tests/test_character_consistency.py tests/test_real_e2e_smoke.py tests/test_pipeline_integration.py -q
python -m pytest -q
```

Fixtures mới là synthetic CPU fixtures: rule matching, ambiguity, structured evidence, safe error, downstream spies, original-summary preservation, no semantic repair, real CPU mock PNG và harness ZIP evidence. Không đưa story/raw/images/gold của private experiment vào tests. Rerun GPU theo source mới chưa được phép; hồ sơ private phải freeze source/hashes/plan/notebook/metadata mới, `ENABLE_GPU_RUN=False`, approval flags false và xin duyệt riêng.

## Phiếu review thủ công bốn ảnh

Mỗi người đánh giá điền riêng cho **từng scene 1–4**, đối chiếu original summary → accepted Storyboard → final prompt → source image → rendered panel. Các ô còn trống không được coi là PASS.

| Scene | Nhân vật/loài đúng? | Ngoại hình so với catalog và ảnh khác | Actor/action và object đúng? | Captions/diễn biến/ending | Lỗi hình thể/ảnh trống | Evidence path + mô tả | Kết luận người chấm |
|---|---|---|---|---|---|---|---|
| 1 | | | | | | | |
| 2 | | | | | | | |
| 3 | | | | | | | |
| 4 | | | | | | | |

Kết luận cho từng tiêu chí: confirmed acceptable / confirmed discrepancy / uncertain; nêu evidence và mức tin cậy nếu cần, không đổi uncertain thành clean. Ghi reviewer, ngày, source commit, ZIP/image hashes và rubric version. Cả bốn ảnh phải được xem, không chỉ comic thumbnail. Phân biệt lỗi Storyboard/prompt với diffusion; kiểm tra tiếng Việt/diacritics ở panel, thứ tự 2×2, gallery và download riêng. Ending cần đối chiếu toàn chuỗi, không chỉ caption scene 4. Nếu cần tám mã semantic chính thức, dùng rubric nhóm đã thống nhất; tài liệu này không sửa rubric TV3 hoặc tạo gold/adjudication thay người chấm.

Sau khi ba thành viên review, tổng hợp bất đồng để con người adjudicate. Chỉ người có thẩm quyền chấp thuận ảnh và quyền chia sẻ; không phát hành album/release hoặc giới thiệu đây là truyện đúng nội dung trước bước đó.
