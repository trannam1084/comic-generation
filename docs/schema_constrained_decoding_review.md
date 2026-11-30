# Khả năng schema-constrained decoding — CPU review

## Kết luận hiện tại

Chưa bật constrained decoding trong production hoặc gói GPU. Bản sửa grounded v1.2
chỉ thay messages/version. Không đổi model revision, tokenizer, greedy decoding,
`num_beams=1`, `max_new_tokens=1024`, dependencies hoặc số lần generate.

Đưa JSON Schema vào prompt không ràng buộc các token mà model có thể phát ra.
Đây là khác biệt quan trọng khi phân tích lỗi string thay array của grounded v1.1.
Schema hiện hành và validator vẫn là acceptance boundary; không được coercion raw.

## Các phương án và bằng chứng tài liệu

Tài liệu chính thức [Transformers generate](https://huggingface.co/docs/transformers/en/main_classes/text_generation)
expose `prefix_allowed_tokens_fn` và `logits_processor`. Đây là điểm mở rộng giới hạn
token theo prefix; bản thân hook không biên dịch Shared JSON Schema hoặc kiểm tra
references của Storyboard. [PrefixConstrainedLogitsProcessor](https://huggingface.co/docs/transformers/en/internal/generation_utils#transformers.PrefixConstrainedLogitsProcessor)
nhận danh sách allowed token IDs cho mỗi prefix. Cần một grammar/parser và tích hợp
đúng tokenizer/chat template, không chỉ cấm một từ hoặc ép token `[`.

[LM Format Enforcer, README của tác giả](https://github.com/noamgat/lm-format-enforcer)
mô tả JSON Schema parser kết hợp Transformers prefix callback. Đây là ứng viên nghiên
cứu, không là dependency đã được cài/duyệt hoặc implementation có trong dự án. Không
khẳng định tương thích Transformers 5.20.2/Qwen tokenizer hiện đã pin khi chưa thực sự test.

`force_words_ids`/lexical constraints không chứng minh toàn bộ document tuân thủ schema:
chèn dấu ngoặc hoặc tên trường không đủ bảo đảm đúng kiểu tại đúng path. Không đổi
beam strategy hoặc dùng `custom_generate`/remote implementation để vượt scope hiện tại.

Ngay cả grammar đúng JSON Schema cũng không thay các Python validators của dự án:
scene indices 1–4 đúng thứ tự, ID case-sensitive/unique, cross-field references,
nonblank strings và exact original summary. Các điều kiện này không được biểu diễn
đầy đủ bởi JSON Schema sinh từ Pydantic. Semantic identity/actions/ending và chất
lượng ảnh càng không được suy ra từ constrained syntax.

## CPU verification thực sự và giới hạn

Project `.venv` tại lần review này dùng Python 3.12.3, không cài torch, transformers,
lm-format-enforcer, outlines hoặc xgrammar. Không cài package hoặc tải tokenizer/weights.
Vì vậy **chưa chạy actual Transformers constraint processor, grammar compiler hay
Qwen tokenizer compatibility test**; runtime GPU lịch sử 5.20.2 không phải thư viện
đang chạy trong CPU suite. Không dùng test doubles để gọi phần này là đã verified.

CPU tests `tests/test_grounded_character_arrays.py` dùng production schema/validator
để chứng minh array syntax và catalog/reference rules vẫn được giữ, kiểm tra raw
không bị rewrite, và injected concrete backend không truyền constraint/processor kwargs.
Đây là regression của đường hiện hành; không là benchmark constrained decoding.

Trước một PR constrained decoding riêng phải có phê duyệt dependencies/version pins,
actual CPU tests với tokenizer từ đúng revision và thư viện grammar: UTF-8 tiếng Việt,
JSON escaping, multi-character tokens, whitespace, arrays rỗng/một/nhiều phần tử,
mọi field order được schema cho phép, EOS/unsatisfiable prefix và token budget.
Đo overhead CPU/memory; giữ raw và failed histories. Sau đó mới review opt-in config,
source/prompt hashes và approval GPU riêng. Không tự thêm mode đó vào lượt GPU v1.2.
