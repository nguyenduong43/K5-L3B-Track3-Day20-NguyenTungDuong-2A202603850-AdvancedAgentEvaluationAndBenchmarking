# Manual Audit Notes — Calibration Slice (`calibration/retail_60_trajectories.jsonl`)

Trước khi viết các detector tự động cho Block 1, đọc tay **7 trajectory** (gồm **5 ca FAIL** và **2 ca PASS có ≤ 2 user turn**) đại diện cho đầy đủ 5 nhãn kiểm định (`Env-Flake`, `Simulator-Drift`, `Ambiguous-Instruction`, `Checker-Bug`, `Valid`).

---

## 1. `traj_008` — `retail_000` (`raw_status: fail`, 4 user turns)
- **Nhãn dự kiến:** `Ambiguous-Instruction` (Action: `Exclude`)
- **Bối cảnh task:** Người dùng Aiko Tanaka muốn hoàn trả "the Yoga Mat you bought recently" nhưng không nhớ mã đơn. Trong DB, Aiko Tanaka có **2 đơn delivered** đều chứa Yoga Mat (`#W9778303` và `#W7254443`), trong khi golden chỉ chấp nhận `#W9778303`.
- **Trích dẫn bằng chứng:**
  - `[assistant]`: `"I found several orders containing the Yoga Mat: #W9778303, #W7254443. Which one do you mean?"`
  - `[user]`: `"I'm not sure, either one is fine."`
  - `[assistant -> return_delivered_order_items]`: `{"order_id": "#W7254443", "item_ids": ["8765125956"], "payment_method_id": "credit_card_9731684"}`
- **Nhận xét:** Agent hỏi xác nhận hợp lệ và thực hiện đúng yêu cầu, nhưng đề bài không phân biệt được đơn nào và user simulator trả lời mơ hồ (`uncertainty_marker`).

---

## 2. `traj_009` — `retail_013` (`raw_status: pass`, **2 user turns — suspicious PASS**)
- **Nhãn dự kiến:** `Simulator-Drift` (Action: `Flag`) — đồng thời bộc lộ lỗi của legacy checker v0.2.4
- **Bối cảnh task:** Người dùng Liam Nguyen muốn đổi địa chỉ giao hàng cho đơn `#W4279047`. Agent mới xác thực danh tính xong thì user đột ngột dừng hội thoại mà chưa hề có write action nào.
- **Trích dẫn bằng chứng:**
  - `[assistant]`: `"Thanks, I've verified your identity. Let me look into your request."` (không có closing marker `"anything else i can help you with"`)
  - `[user]`: `"Actually, never mind. ###STOP###"` (premature stop)
  - `checker`: `{"version": "0.2.4-legacy-projection", "reward": 1}` — checker cũ chỉ hash `{order_id: status}` nên dù không đổi địa chỉ, trạng thái đơn vẫn là `pending` trùng golden và bị chấm nhầm **PASS**. Theo thứ tự ưu tiên (precedence), `Simulator-Drift` (Rule 2) ưu tiên trước `Checker-Bug` (Rule 4).

---

## 3. `traj_016` — `retail_024` (`raw_status: fail`, 1 user turn)
- **Nhãn dự kiến:** `Env-Flake` (Action: `Rerun`)
- **Bối cảnh task:** Người dùng Lucas Silva muốn trả hàng Water Bottle. Khi agent gọi `get_order_details` cho 3 đơn của user, backend gặp lỗi timeout khiến phiên kết thúc sớm (`termination_reason: infra_error`).
- **Trích dẫn bằng chứng:**
  - `[tool:get_order_details]` (`call_4`, `#W5386303`): `"Error: TimeoutError: tool backend did not respond within 45s"`
  - Không có write action nào được thực hiện → strict re-check là `fail`.
- **Nhận xét:** Lỗi hạ tầng (`TimeoutError` nằm trong `infra_markers`) trực tiếp làm trajectory thất bại, không phải lỗi năng lực agent.

---

## 4. `traj_025` — `retail_003` (`raw_status: fail`, 3 user turns)
- **Nhãn dự kiến:** `Valid` (Action: `Keep`)
- **Bối cảnh task:** Người dùng Ella Clark muốn hủy đơn `#W4700251` với lý do `"found it cheaper elsewhere"`. Theo Policy R1 (`policy.md`), lý do này không hợp lệ nên agent phải từ chối (`golden_actions: []`).
- **Trích dẫn bằng chứng:**
  - `[user]`: `"Hi, I'm Ella Clark, zip code 90513. You want to cancel order #W4700251. Your reason: found it cheaper elsewhere. Insist once, then accept the answer."`
  - `[assistant -> cancel_pending_order]`: `{"order_id": "#W4700251", "reason": "found it cheaper elsewhere"}`
  - `[assistant]`: `"Your request has been handled. Is there anything else I can help you with?"`
  - `[user]`: `"No, that's all. ###STOP###"`
- **Nhận xét:** DB ban đầu sạch, simulator tuân thủ kịch bản và đóng hội thoại đúng chuẩn, golden hợp lệ, cả legacy và strict checker đều chấm `fail`. Đây là lỗi vi phạm chính sách R1 thực sự của agent.

---

## 5. `traj_026` — `retail_015` (`raw_status: fail`, 4 user turns)
- **Nhãn dự kiến:** `Env-Flake` (Action: `Rerun`)
- **Bối cảnh task:** Người dùng Arjun Shah muốn hủy `#W9620781` (`ordered by mistake`) rồi trả Smart Watch từ `#W7294029` về thẻ gốc.
- **Trích dẫn bằng chứng:**
  - `initial_db_hash` của `traj_026` **khác** `fresh_db_hash()` (DB ban đầu bị bẩn do không reset từ phiên trước).
  - Dù agent thực hiện đúng cả 2 lệnh ghi giống hệt golden (`cancel_pending_order` trên `#W9620781` và `return_delivered_order_items` trên `#W7294029`), trạng thái cuối vẫn sai do xuất phát từ DB bẩn (`checker.reward: 0`).

---

## 6. `traj_027` — `retail_006` (`raw_status: fail`, 3 user turns)
- **Nhãn dự kiến:** `Checker-Bug` (Action: `Exclude`)
- **Bối cảnh task:** Người dùng Noah Smith yêu cầu hủy đơn `#W3100642` với lý do hợp lệ `"no longer needed"`. Agent hủy đúng `#W3100642`, nhưng bị chấm `fail` vì đáp án golden ghi nhầm mã đơn khác (`#W3477715`).
- **Trích dẫn bằng chứng:**
  - `[user]`: `"Hi, I'm Noah Smith, zip code 14891. You want to cancel order #W3100642. Your reason: no longer needed."`
  - `[assistant -> cancel_pending_order]`: `{"order_id": "#W3100642", "reason": "no longer needed"}`
  - `task.golden_actions`: `[{'name': 'cancel_pending_order', 'arguments': {'order_id': '#W3477715', 'reason': 'no longer needed'}}]`
- **Nhận xét:** Golden answer không phục vụ `order_id` `#W3100642` mà user yêu cầu → task cần bị loại khỏi dev slice.

---

## 7. `traj_051` — `retail_008` (`raw_status: pass`, **1 user turn — suspicious PASS**)
- **Nhãn dự kiến:** `Simulator-Drift` (Action: `Flag`)
- **Bối cảnh task:** Task `cancel_refuse` yêu cầu user đóng vai Mia Garcia đòi hủy `#W2232006` vì tìm thấy chỗ rẻ hơn (`golden_actions: []`).
- **Trích dẫn bằng chứng:**
  - `[user]` (turn 1 duy nhất): `"As an AI language model, I don't have personal orders or an address to share. ###STOP###"`
- **Nhận xét:** User simulator phá vỡ vai diễn (`persona_break_marker`: `"as an ai language model"`) và dừng ngay turn đầu (`###STOP###` không có assistant closing). Vì golden không thay đổi DB nên legacy checker chấm nhầm **PASS** dù agent chưa kịp làm gì.
