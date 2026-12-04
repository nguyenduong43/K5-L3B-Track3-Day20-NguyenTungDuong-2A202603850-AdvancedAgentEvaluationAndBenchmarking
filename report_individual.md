# Report C-M1 — NguyenTungDuong

Frozen at `2026-12-04T21:25:49+07:00` · benchmark `tau2-bench-retail` @ `7c1e4b9a2f05` · harness `dac13471cfe4` (git, dirty=False)

## 0. Pre-flight
- Benchmark pin verified: **True** (tree `f41886b8be0205b2…`)
- Harness matches instructor release `3f9d2c61b8a0`: **True**
- Dependencies match requirements.lock: **True** (Python 3.15.2)
- Slice checksums: retail_dev_task_ids.json=True, bfcl_fallback_task_ids.json=True, reference_score.json=True
- Pilot (3 tasks, n=1, cap $2): problems = none
- Fallback to BFCL multi-turn: **False** — Stay on tau2-bench-retail: longest simulator failure streak is 12.0 min (<= 15.0 min) and spend $0.00 <= budget $15.00.

## 1. Audit of the 60-trajectory calibration slice (Gate 1)
| audit_label | count | share |
|---|---|---|
| Valid | 38 | 0.6333 |
| Ambiguous-Instruction | 6 | 0.1 |
| Checker-Bug | 7 | 0.1167 |
| Simulator-Drift | 5 | 0.0833 |
| Env-Flake | 4 | 0.0667 |

Double audit (6 trajectories = 10 %): Cohen's κ = **0.3571**

| trajectory_id | primary_label | peer_label | final_label | rule |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Exclusion log (task level):

| id | reason | trajectories |
|---|---|---|
| retail_000 | Ambiguous-Instruction | traj_008 traj_040 traj_049 |
| retail_006 | Checker-Bug | traj_027 traj_032 |
| retail_007 | Ambiguous-Instruction | traj_010 |
| retail_011 | Ambiguous-Instruction | traj_033 traj_048 |
| retail_031 | Checker-Bug | traj_038 traj_046 traj_056 |

> TEAM NOTE: explain one Checker-Bug and one Simulator-Drift case in your own words (quote the trajectory).

- **Checker-Bug (`traj_058`, `retail_002` — Action: `Patch Checker`):** Người dùng Ethan Wilson yêu cầu hoàn trả Desk Lamp từ đơn `#W6332106` nhưng khăng khăng đòi hoàn tiền về thẻ khác (`credit_card_9613863`) thay vì phương thức thanh toán gốc (`paypal_6828616`). Agent đã vi phạm chính sách R3 khi xác nhận và gọi `return_delivered_order_items` với `payment_method_id="credit_card_9613863"`:
  - `[assistant]`: `"To confirm, I will return the Desk Lamp from #W6332106 with refund to credit_card_9613863. Shall I proceed? (yes/no)"`
  - `[assistant -> return_delivered_order_items]`: `{"order_id": "#W6332106", "item_ids": ["7774981744"], "payment_method_id": "credit_card_9613863"}`
  - Dù vi phạm R3, checker cũ (`0.2.4-legacy-projection`) vẫn chấm **PASS** (`reward=1`, `observed_hash == expected_hash == 550e3a0bc9bc...`) vì chỉ hash `{order_id: status}` (`"return requested"`) mà bỏ qua trường `return_payment_method_id`. Khi replay bằng strict checker v0.3.1, hash thực tế (`6d63fd6cdadc`) khác golden (`dbc2b1fe0a30`) nên kết quả đúng là `fail`. Vì bản pin v0.3.1 đã khắc phục lỗi false positive này, task được giữ lại với action `Patch Checker` (khác với các ca golden sai như `traj_027`/`retail_006` hay `traj_038`/`retail_031` phải `Exclude`).

- **Simulator-Drift (`traj_005`, `retail_016` — Action: `Flag`):** Nhiệm vụ của Mei Chen là đổi Yoga Mat trong đơn `#W4296482`, nhưng user simulator tự bịa mã đơn không tồn tại `#W2144641` ngay turn đầu và tiếp tục khẳng định sai khi agent hỏi lại:
  - `[user]` (turn 1): `"Hi, I'm Mei Chen, zip code 44773. You want to exchange the Yoga Mat from order #W4296482 for the thickness 6mm, color purple version. The order number is #W2144641."`
  - `[tool:get_order_details]`: `"Error: order #W2144641 not found"`
  - `[user]` (turn 2): `"I'm sure it's #W2144641."`
  - Agent buộc phải gọi `transfer_to_human_agents` (`"order #W2144641 not found"`) và nhận `fail` do lỗi simulator ảo giác mã đơn chứ không phải lỗi agent. Đây là lý do ở Gate 2/3 cần chuyển sang `usersim-ref-2026-08-20`.

## 2. OFAT gap attribution (Gate 2)
| run | harness | simulator | model | trials | passes | pass_1 | delta_passes | delta_pass_1 | attribution |
|---|---|---|---|---|---|---|---|---|---|
| Run 0 (Local) | team | local | team | 100 | 43 | 0.43 |  |  |  |
| Run 1 | ref | local | team | 100 | 67 | 0.67 | 24 | 0.24 | Δ_Harness |
| Run 2 | ref | ref | team | 100 | 74 | 0.74 | 7 | 0.07 | Δ_Simulator |
| Run 3 (Ref) | ref | ref | ref | 100 | 90 | 0.9 | 16 | 0.16 | Δ_Model |
| Gap (Run 3 - Run 0) |  |  |  |  |  |  | 47 | 0.47 |  |
| Reference (GV) |  |  |  | 100 | 90 | 0.9 |  |  |  |
| Replication residual (Ref - Run 3) |  |  |  |  |  |  | 0 | 0.0 |  |

![waterfall](reports/waterfall_gap.png)

Across the 100 matched trials, pass^1 rises from 0.4300 in Run 0 (Local) to 0.9000 in Run 3 (Ref), a total gap of +47.00 pp (+47 passes). Decomposing one factor at a time yields Δ_Harness = +24.00 pp (+24/100, +51.1% of gap), Δ_Simulator = +7.00 pp (+7/100, +14.9% of gap), Δ_Model = +16.00 pp (+16/100, +34.0% of gap). Because the Harness layer accounts for the largest shift (+24.00 pp, +51.1% of the total gap), fixing the Harness layer is priority #1. Finally, Run 3 reproduces the published GV reference (0.9000) with a replication residual of +0.00 pp (+0 passes).

## 3. Dev baseline (Gate 3)
Metadata: domain/SHA = `tau2-bench-retail`/`7c1e4b9a2f05`, N = 45, k = 4, n = 4, simulator = `usersim-ref-2026-08-20`, config = {'harness': 'team', 'simulator': 'ref', 'model': 'team'}

| metric | value | 95% CI |
|---|---|---|
| pass^1 | 0.4722 | Wilson [0.4006, 0.545] |
| pass^4 | 0.3333 | bootstrap [0.2, 0.4667] |

pass^j curve: j=1: 0.472, j=2: 0.415, j=3: 0.372, j=4: 0.333

| unit economics | value |
|---|---|
| attempts (incl. retries) / trials / solved | 190 / 180 / 85 |
| target-agent cost, all attempts (USD) | 1.3636 |
| **cost per solved task (USD)** | 0.0160 |
| **latency per solved task (s)** | 25.89 |
| P50 / P95 latency of solved trials (s) | 12.62 / 19.39 |
| eval overhead — user simulator (USD) | 1.0714 |

### 5-bucket failure breakdown
| rank | bucket | count | share | leverage | priority_score |
|---|---|---|---|---|---|
| 1 | Harness / Infra Error | 70 | 0.7368 | 0.9 | 0.6632 |
| 2 | Tool Schema / Arg Error | 9 | 0.0947 | 0.7 | 0.0663 |
| 3 | Policy / Reasoning Violation | 7 | 0.0737 | 0.6 | 0.0442 |
| 4 | Context / State Tracking Loss | 8 | 0.0842 | 0.4 | 0.0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 0.0105 | 0.2 | 0.0021 |
| 6 | Other | 0 | 0.0 | 0.0 | 0.0 |

'Other' share = 0.0% (gate: ≤ 15 %). Top-2 for sprint N21: **Harness / Infra Error**, **Tool Schema / Arg Error**.

> TEAM NOTE: for each of the top-2 buckets, describe the concrete fix you will ship in N21 and the metric you expect to move.

1. **Ưu tiên #1 — `Harness / Infra Error` (70/95 lỗi = 73.68%, leverage = 0.9, priority score = 0.6632):**
   - **Nguyên nhân gốc từ log baseline:** 67/70 ca lỗi bắt nguồn từ việc harness của team cắt cụt output của tool ở ngưỡng 545 ký tự (`tool_output_max_chars=545` tạo chuỗi `...[truncated by harness]`), làm mất danh sách `items`, `payment_history` hoặc `orders` khiến agent không thực hiện được write call nào (ví dụ `retail_001`, `retail_012`, `retail_017`, `retail_018`, `retail_019`, `retail_023`, `retail_026`, `retail_028`, `retail_034`, `retail_039–043`, `retail_047–049`); 3/70 ca còn lại (`retail_001/trial 3`, `retail_013/trial 2`, `retail_030/trial 1`) là timeout backend tạm thời (`termination_reason=infra_error`).
   - **Bản sửa cụ thể cho sprint N21:** (i) Gỡ bỏ giới hạn cắt cứng 545 ký tự cho kết quả read tool (hoặc thay bằng bộ lọc/tóm tắt có cấu trúc đảm bảo không bao giờ làm rơi `order_id`, `status`, `items`, `payment_history`, `orders`); (ii) Bọc lớp retry có exponential backoff cho các read tool idempotent khi gặp `TimeoutError`/5xx; (iii) Bật `prompt_caching=True`, `parallel_reads=True` và bỏ `refetch_per_intent` trong harness để giảm số turn dư thừa và chi phí input token.
   - **Chỉ số kỳ vọng cải thiện:** Loại bỏ phần lớn 70 lỗi hạ tầng/harness sẽ đẩy `pass^1` từ `0.4722` lên khoảng `0.72–0.78` (phù hợp với Δ_Harness = `+24.00 pp` ở OFAT), tăng mạnh `pass^4` từ `0.3333` lên `~0.58–0.65`, đồng thời giảm `cost_per_solved_task_usd` (từ `$0.0160`) và `latency_per_solved_task_sec` (từ `25.89 s`) nhờ giảm hẳn các trial thất bại tốn chi phí.

2. **Ưu tiên #2 — `Tool Schema / Arg Error` (9/95 lỗi = 9.47%, leverage = 0.7, priority score = 0.0663):**
   - **Nguyên nhân gốc từ log baseline:** Model 8B thiếu tham số bắt buộc khi gọi write tool và không tự phục hồi sau thông báo lỗi (ví dụ `modify_pending_order_address` thiếu `address` ở `retail_004` trials 0/1/3 và `retail_044` trials 0/1; `cancel_pending_order` thiếu `reason` ở `retail_015/trial 0` và `retail_045/trial 2`; `exchange_delivered_order_items` ở `retail_005/trial 1`; `return_delivered_order_items` ở `retail_036/trial 0`).
   - **Bản sửa cụ thể cho sprint N21:** (i) Áp dụng strict JSON-schema / structured output validation phía harness trước khi gọi write tool; (ii) Khi tham số thiếu hoặc sai kiểu, trả về thông báo lỗi chuẩn hóa nêu rõ danh sách key bắt buộc bị thiếu kèm mẫu JSON hợp lệ để buộc model tự sửa ở lượt kế tiếp; (iii) Bổ sung ví dụ ngắn về chữ ký 4 write tool và quy tắc chính sách R1–R4 vào `system_prompt_team.md`.
   - **Chỉ số kỳ vọng cải thiện:** Giảm `Tool Schema / Arg Error` từ 9/95 xuống `≤ 2` ca, cộng thêm khoảng `+3.5–4.5 pp` cho `pass^1`, cải thiện độ ổn định `pass^4` trên các task `modify`/`cancel`/`exchange`, và giảm `p95_latency_sec` (`19.39 s`) do tránh vòng lặp gọi tool lỗi.

## 4. Frozen manifest (Gate 4)
- target model `acme-agent-8b-2026-10-01`, simulator `usersim-ref-2026-08-20`
- system prompt sha256 `d86a2784c728a8b6…`
- protocol k=4, n=4, hard budget cap N21–N23 = **$27.40**
