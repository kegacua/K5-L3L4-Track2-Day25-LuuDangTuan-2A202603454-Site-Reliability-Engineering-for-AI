# Báo cáo Day 25 – SRE cho dịch vụ LLM

**Họ tên** Luu Dang Tuan · **MSSV** 2A202603454

**Máy đo** AMD Ryzen 7 PRO 4750U, 8 lõi vật lý, 16 luồng, Windows NT 10.0 build 26300, Python 3.11.0. Lab dùng seed 25 và tải Poisson. Số đo thời gian có thể dao động theo lịch thực thi của hệ điều hành.

## Phần A – SLI, SLO và baseline

**A1.** SLI khả dụng là số request HTTP 200 chia cho tổng số request hợp lệ được gửi trong bài đo. Lab tính p95 TTFT trên các request 200, với TTFT đo từ lúc gateway nhận request đến token đầu tiên. TPOT là thời gian trung bình giữa các token sau token đầu và phản ánh tốc độ sinh. TTFT cao khiến người dùng đợi lâu trước khi thấy câu trả lời. TPOT cao khiến phần nội dung còn lại xuất hiện chậm. `good_rate` kết hợp cả hai tiêu chí thành công và TTFT ≤ 800 ms trên tổng request.

**A2.** Từ `results/baseline.requests.jsonl`, lọc status 200, sắp tăng `ttft_ms` và lấy phần tử tại chỉ số `min(n - 1, int(0.95 * n))` tính từ 0. Có 137/137 request thành công, p95 tự tính 172 ms, khớp `results/baseline.json`. TPOT p95 là 9.1 ms/token. `results/baseline.spans.jsonl` có thông tin model và token sử dụng để đối chiếu với request theo correlation ID.

**A3.** 30 ngày có 43.200 phút. SLO 99% cho phép lỗi 1%, tương đương 432 phút nếu lưu lượng đều và sự cố làm lỗi toàn bộ request. Ở 300 request/phút, tổng là 12.960.000 request và budget là **129.600 request lỗi**. Khi lưu lượng thay đổi theo giờ, tính theo số request lỗi thực tế.

## Phần B – Resilience dưới chaos

**B1.** Mỗi ô lần lượt ghi tỷ lệ thành công, p95 TTFT (ms) và amplification (số lượt gọi provider trên mỗi request client). Các bước trung gian giữ timeout và ngưỡng admission rộng như starter. Bản cuối bổ sung admission control, giới hạn tenant và timeout chờ dữ liệu provider.

| Thay đổi và số liệu | errors | outage | ratelimit |
|---|---|---|---|
| Starter · `results/before/chaos.json` | 76.81% / 156.0 / 1.000× | 0.00% / — / 1.000× | 85.19% / 203.0 / 1.000× |
| Retry và full jitter · `results/before/retry/chaos.json` | 94.20% / 204.0 / 1.232× | 0.00% / — / 2.000× | 85.19% / 172.0 / 1.000× |
| Thêm circuit breaker · `results/before/breaker/chaos.json` | 94.20% / 203.0 / 1.232× | 0.00% / — / 0.174× | 85.19% / 203.0 / 1.000× |
| Thêm fallback · `results/before/fallback/chaos.json` | 100.00% / 172.0 / 1.290× | 100.00% / 93.0 / 1.174× | 83.95% / 234.0 / 1.062× |
| Policy cuối · `results/chaos.json` | 100.00% / 172.0 / 1.290× | 100.00% / 109.0 / 1.174× | 85.19% / 203.0 / 1.062× |

Circuit breaker riêng theo model mở sau 4 lỗi liên tiếp và chờ 2 giây trước khi cho một probe. Trong outage, tỷ lệ fallback trên request thành công là 100.00%. Giới hạn 2 lượt gọi mỗi model và breaker giảm số lần chạm model đang sập. Gateway kiểm tra breaker một lần trước vòng retry của mỗi model, nên request đã được nhận có thể dùng lượt thử còn lại.

**B2.** Retry 502, 503 và 504 vì proxy, tải cao và timeout có thể phục hồi. Mỗi lần retry chọn thời gian chờ ngẫu nhiên từ 0 đến mức trần tăng theo cấp số nhân, bắt đầu ở 40 ms và tối đa 200 ms. 400 và 401 cần sửa đầu vào hoặc thông tin xác thực. Thử lại các lỗi đó chỉ tốn thêm tải. Timeout 650 ms là timeout chờ dữ liệu trên socket cho một cuộc gọi, vì vậy TTFT tổng vẫn có thể vượt 800 ms khi cộng cả retry và fallback. Trong production, đặt deadline đầu cuối và chỉ retry yêu cầu an toàn trước khi trả token cho client.

**B3.** Provider mô phỏng trả `Retry-After` tối thiểu 1 giây. Hàm backoff tôn trọng giá trị này khi có, nhưng policy mặc định dừng vòng retry của model ngay khi gặp 429 vì 1 giây đã vượt mục tiêu TTFT. Thử bật retry 429 cho cùng policy cho kết quả 80.25% / 359.0 / 0.988×, so với 85.19% / 203.0 / 1.062× ở bản cuối (`results/before/retry-after/chaos.json` và `results/chaos.json`). Hai model chia sẻ bucket input token theo key, nên fallback vẫn có thể nhận 429. Gateway hiện gọi fallback sau vòng thử model chính nếu fallback được cấu hình. Bản production nên trả 429 kèm thời gian chờ hoặc xác định quota còn lại trước khi chuyển provider.

## Phần C – Công bằng giữa tenant và load shedding

**C1.** Phép tính ở D2 ước lượng một provider chính xử lý 14,9 req/s. Trong bài fairness, tải thiết kế của shop là 5 req/s. Nếu shop dùng hết mức đó, provider còn khoảng 9,9 req/s cho noisy. Vì vậy mức nạp 10 request/s mỗi tenant là một xấp xỉ cho cặp tải này. Mỗi tenant có bucket riêng, nên shop không phải tranh token với noisy. Khi nhiều tenant cùng dùng hết hạn mức, tổng tải vẫn có thể vượt công suất. Gateway bắt đầu trả 503 khi quan sát được 10 request đang xử lý, tương ứng 6 slot chính và khoảng đệm 4 request. Việc kiểm tra và tăng bộ đếm diễn ra ở hai đoạn lock riêng nên ngưỡng này là gần đúng.

Burst quyết định bucket có thể tích lũy bao nhiêu token khi tenant gửi thưa. Với rate giữ ở 10 request/s và burst bằng 1, hai request cách nhau dưới 100 ms có thể khiến request thứ hai nhận 429 ngay cả khi tải trung bình còn thấp. Lượt đối chứng chỉ đổi burst từ 12 xuống 1, giữ nguyên seed 25 và tải. Shop nhận 6 lỗi 429 trên 36 request, còn 30/36 đạt mục tiêu TTFT (83,33%). Với burst 12 trong lượt nộp, shop nhận 0 lỗi 429, 1 lỗi 503 do gateway đầy và 35/36 đạt mục tiêu (97,22%). Noisy vẫn bị giới hạn 194 lần. So sánh này giải thích việc giữ burst 12 cho mẫu tải đã đo. Giá trị burst nhỏ nhất đủ cho shop vẫn cần thêm phép đo ở các mức trung gian. Số liệu lấy từ `results/before/burst-1/fairness.json`, `results/fairness.json` và các tệp `fairness.requests.jsonl` cùng thư mục.

**C2.** Khi đã đầy, 503 sớm giải phóng request và giảm thời gian chờ cho các request đã nhận. Trong `results/fairness.requests.jsonl`, từ chối với `reason=shed` xuất hiện 9 lần, trung vị 0 ms ở gateway. Giá trị dưới đây lấy từ `results/before/fairness.json` và `results/fairness.json`.

| Tenant | Tỷ lệ vừa thành công vừa đạt TTFT | p95 TTFT (ms) |
|---|---|---|
| shop | 11.11% → 97.22% | 9969 → 328 |
| noisy | 6.56% → 33.77% | 9937 → 297 |

**C3.** Ba gateway replica có ba bucket độc lập, vì vậy tenant chia đều lưu lượng có thể dùng tới 30 request/s và burst 36. Trong production, dùng Redis với Lua để nạp và trừ token nguyên tử theo tenant, TTL cho bucket không còn hoạt động, và đồng hồ của Redis để các replica chung nguồn thời gian. Dự trữ token đầu vào và output dự kiến lúc admission rồi đối soát output thực tế khi stream kết thúc. Phân biệt quota theo tenant với giới hạn tổng concurrency để giữ công suất chung.

## Phần D – Capacity, điểm gãy và định luật Little

**D1.** Harness đánh dấu bậc đầu tiên có `good_rate < 99%`. Bậc này là 16 req/s ở starter và 12 req/s ở bản cuối. Từ chối sớm vẫn tính vào mẫu số của `good_rate`. Khi offered load là 28 req/s, bản cuối giữ 100.00% goodput cực đại quan sát được. Bảng lấy từ `results/before/ramp.csv` và `results/ramp.csv`. Tải được lên lịch Poisson độc lập với thời gian phản hồi, nên hệ thống chậm vẫn nhận tải mới và hàng đợi hiện rõ trong số đo.

| Offered (req/s) | Goodput starter (req/s) | Goodput cuối (req/s) | p95 TTFT cuối (ms) |
|---|---|---|---|
| 4 | 3.5 | 3.5 | 172.0 |
| 8 | 6.33 | 6.33 | 219.0 |
| 12 | 11.83 | 11.5 | 313.0 |
| 16 | 16.17 | 15.83 | 391.0 |
| 20 | 6.83 | 15.5 | 406.0 |
| 24 | 6.83 | 15.67 | 453.0 |
| 28 | 3.17 | 16.17 | 469.0 |

**D2.** Trung bình `total_ms` của các request ở baseline starter là 402.4 ms (`results/before/baseline.requests.jsonl`). Tải nền ít queue và không fallback, nên dùng số này làm xấp xỉ bảo thủ cho thời gian giữ một trong 6 slot. Little cho `L = λW`, tương ứng `λ ≈ 6 / 0.402 = 14.9 req/s` nếu slot chạy đều. Goodput cực đại đo được là 16.17 req/s ở starter và 16.17 req/s ở bản cuối. Sai khác có thể đến từ overhead gateway trong `total_ms`, thời lượng đo 6 giây mỗi bậc và dao động số request đến.

**D3.** Lấy 8 req/s tải offered mỗi provider làm ngân sách thiết kế bảo thủ, vì đây là bậc cao nhất còn đạt `good_rate ≥ 99%` trong `results/ramp.csv`. Cần ít nhất `ceil(60 / 8) = 8` provider replica, hoặc 9 để 8 replica còn lại chịu được khi một replica hỏng. Chọn một gateway cho mỗi provider để giữ tương quan giữa admission và slot, tức 8 hoặc 9 gateway tương ứng, rồi xác nhận bằng bài đo dài hơn với 60 req/s và profile tenant thật. Giả định model, chiều dài output, phân phối lưu lượng và quota theo key tương đương lúc đo. Với lượng token dài hơn hoặc tải lệch, cần đo lại.

## Phần E – Cảnh báo, runbook và postmortem

**E1.** Burn rate bằng tỷ lệ lỗi chia cho budget 1%. Với lưu lượng đều, phần budget tiêu trong cửa sổ dài bằng burn rate nhân số phút của cửa sổ rồi chia 43.200. Vì lưu lượng mô phỏng đổi theo giờ, replay tính tỷ lệ lỗi theo số request và mức tiêu thực tế có thể lệch xấp xỉ này.

| Luật | Cửa sổ dài / ngắn | Burn | Budget tại ngưỡng | Kết quả replay |
|---|---:|---:|---:|---|
| page-fast | 60 / 5 phút | 14,4× | 2% | Page `fast_burn` sau 34 phút |
| page-slow | 360 / 30 phút | 6× | 5% | Page `slow_burn` sau 273 phút |
| ticket-chronic | 4.320 / 360 phút | 1× | 10% | Ticket `chronic` sau 2200 phút |

Luật cần vượt ngưỡng ở cả hai cửa sổ. Cửa sổ dài lọc dao động ngắn, cửa sổ ngắn xác nhận lỗi còn diễn ra. `blip` không page, `chronic` chỉ sinh ticket và có 0 page nhiễu trong `results/alerts.json`.

**E2. Runbook cho `page-fast`**

1. Nhận page, mở incident và ghi thời điểm UTC. Kiểm tra lượng request, tỷ lệ lỗi, burn ở cửa sổ 5 và 60 phút, TTFT p95 và `good_rate`. Phân nhóm theo tenant, model, replica và mã HTTP. Dùng mẫu số request để đánh giá tín hiệu khi lưu lượng thấp.
2. Đối chiếu log `status`, `reason`, `model`, `attempts`, `fallback`, `ttft_ms`, `tpot_ms` và trace theo `correlation_id`. So sánh độ khuếch đại request, slot sử dụng và `/readyz`. Phân biệt từ chối tại gateway (`shed` hoặc `tenant_rate_limit`) với 429 hoặc 503 từ provider. Kiểm tra thay đổi cấu hình và deploy gần nhất.
3. Nếu lỗi tập trung ở model chính, xác nhận fallback còn công suất và bật hoặc tăng tỷ lệ chuyển có kiểm soát. Nếu retry làm tăng tải hoặc TTFT, giảm số lần thử. Nếu tải tập trung vào một tenant, giới hạn tenant đó và bảo vệ traffic còn lại. Với 429 từ provider, kiểm tra quota và giới hạn lượng token đầu vào. Rollback nếu số liệu chỉ ra lỗi xuất hiện cùng một bản triển khai.
4. Escalate cho nhóm provider nếu lỗi 5xx vẫn kéo dài hoặc cả fallback bị ảnh hưởng. Thông báo nhóm trực và người phụ trách CSKH nếu nhiều tenant mất khả dụng. Kèm khoảng thời gian, phạm vi tenant, tỷ lệ lỗi và vài trace đã bỏ dữ liệu nhạy cảm.
5. Xác nhận cửa sổ ngắn đã xuống ngưỡng, tỷ lệ thành công và TTFT ổn định trở lại qua hai cửa sổ 5 phút ở mức tải đại diện, rồi khôi phục routing từng bước. Đóng khi người trực kiểm lại mức tiêu budget và đã ghi hành động theo dõi.

**E3. Postmortem mô phỏng cho `fast_burn`**

Replay ghi tỷ lệ lỗi 25.00% trong 60 phút và tiêu 4.66% budget khả dụng 30 ngày (`results/alerts.json`). Chưa có dữ liệu phân nhóm tenant trong replay. Ở phút 7800, tỷ lệ lỗi bắt đầu tăng. Phút 7834, `page-fast` phát hiện sự cố. Đến phút 7860, replay chấm dứt đoạn lỗi mô phỏng.

Nguyên nhân giả định là mất khả dụng một phần ở provider chính, khiến lưu lượng dồn vào đường fallback. Replay chỉ cung cấp số request lỗi tổng hợp, nên giả thuyết này cần được kiểm qua tỷ lệ lỗi theo model, slot và `fallback_share`. Luật đã page sự cố và lọc được blip, nhưng độ trễ phát hiện 34 phút để lại khoảng mất khả dụng trước khi người trực có thể phản ứng.

| Hành động | Chủ sở hữu | Mốc kiểm tra |
|---|---|---|
| Thêm dashboard theo model gồm 5xx, TTFT, fallback share và amplification | SRE Observability | Trong sprint tiếp theo, đối chiếu log và trace trên staging |
| Diễn tập mất primary, xác nhận fallback đủ slot và luyện chuyển tải | Nhóm AI Gateway | Trong hai tuần, đo TTFT/goodput trước và sau failover |
| Đánh giá các tín hiệu phát hiện sớm trên dữ liệu replay và traffic giờ thấp điểm | SRE trực dịch vụ | Trong hai tuần, so sánh độ trễ và số page nhiễu |

## Ghi chú dùng AI

ChatGPT/Codex hỗ trợ triển khai policy, cấu hình cảnh báo, chạy lab và soạn báo cáo. Công cụ kiểm bằng smoke test, tự tính p95 từ log, đối chiếu bảng với JSON/CSV sinh từ lab và chạy checker hình thức trên tệp frozen có xuống dòng LF. Các giả định capacity và postmortem được ghi riêng với kết quả đo. Codex chạy thêm đối chứng burst 1 và cập nhật mục C1 theo log của hai lượt fairness.
