# Hướng dẫn đọc code Cedar Relay

Tài liệu mô tả implementation hiện có, không thay đổi hành vi ứng dụng. Các đoạn đánh số dòng ở cuối được chụp từ source tại thời điểm tạo tài liệu. Khi sửa source cần cập nhật lại số dòng.

## 1. Ba luồng chạy

| Lệnh | Luồng |
|---|---|
| Không có cờ | Lấy bài, chuẩn hóa, ghi Markdown, so sánh metadata, upload delta, in log, thoát |
| --scrape-only | Chỉ lấy bài và ghi Markdown, không cần Gemini key |
| --create-store | Tạo kho Gemini, in tên kho rồi thoát, không scrape |
| --ask "..." | Gọi Gemini với câu hỏi, prompt và File Search store rồi in câu trả lời, không scrape |

`Docker ENTRYPOINT → main.py → modules.sync.controller.run()`

Controller là điểm vào CLI. Các service gọi nhau trực tiếp trong cùng tiến trình Python. Không có HTTP server giữa các module, message broker, UI hay database local. Đây là modular monolith gọn cho batch job.

```mermaid
sequenceDiagram
    participant CLI as main/controller
    participant A as articles service
    participant Z as Zendesk
    participant S as sync service
    participant K as knowledge service
    participant G as Gemini File Search
    CLI->>A: collect(http)
    A->>Z: GET search, GET list, theo trang khi cần
    Z-->>A: JSON có HTML body
    A-->>CLI: list[Article] đã chuẩn hóa
    CLI->>S: inventory(store)
    S->>K: files()
    K->>G: list documents
    G-->>S: metadata trạng thái và phiên bản
    CLI->>A: refresh(ids đã index nhưng ngoài sample)
    A->>Z: GET từng article
    CLI->>CLI: ghi data/articles/id.md
    CLI->>S: sync(articles,store,index,counts)
    loop Mỗi phần tài liệu
        S->>S: so metadata cũ và mới
        opt Phần mới hoặc thay đổi
            S->>K: upload(chunk)
            K->>G: upload và poll indexing
        end
    end
    S->>K: remove(phần cũ sau khi thay thế xong)
    CLI->>CLI: in counts, trả 0
```

## 2. Zendesk API đọc bài như thế nào

OptiSigns có Help Center tại support.optisigns.com. Project dùng các endpoint Help Center trên domain này.

```text
GET https://support.optisigns.com/api/v2/help_center/articles/search.json?query=youtube&locale=en-us
GET https://support.optisigns.com/api/v2/help_center/en-us/articles.json?page[size]=100
GET https://support.optisigns.com/api/v2/help_center/en-us/articles/360051014713.json
```

Endpoint tìm kiếm trả danh sách trong `results`. Endpoint danh sách dùng `articles`. Endpoint đọc một bài dùng `article`. `body` là HTML, `html_url` là URL cho người đọc. Các endpoint công khai chỉ trả nội dung người gọi được phép xem. Request đọc bài công khai của project không gửi Zendesk token. API key Gemini phục vụ dịch vụ AI, không dùng xác thực Zendesk.

Đối chiếu [Zendesk Articles API](https://developer.zendesk.com/api-reference/help_center/help-center-api/articles/) và [Zendesk Search Articles](https://developer.zendesk.com/api-reference/help_center/help-center-api/search/).

Ví dụ JSON rút gọn dưới đây chỉ minh họa cấu trúc, không phải nguyên response live.

```json
{
  "article": {
    "id": 360051014713,
    "title": "How to Use YouTube with OptiSigns",
    "html_url": "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns",
    "body": "<h2>Instructions</h2><p>Open the YouTube app...</p>"
  }
}
```

Thử đọc một bài trên PowerShell, chỉ GET dữ liệu công khai.

```powershell
$url = 'https://support.optisigns.com/api/v2/help_center/en-us/articles/360051014713.json'
$result = Invoke-RestMethod -Uri $url
$result.article | Select-Object id, title, html_url
$result.article.body
```

Trong implementation, `http.get` gửi request, `raise_for_status()` báo lỗi HTTP, `response.json()` chuyển response thành dict Python. Sau đó mới parse DTO và chuẩn hóa.

`collect()` tìm YouTube trước, lọc tiêu đề có YouTube, rồi chuyển sang feed. Dùng dict theo article ID để bài trùng không làm tăng số lượng. Theo link trang tiếp theo cho đến đủ 30 bài. Search chỉ dùng trang đầu, feed có phân trang. Nếu thiếu 30 bài hoặc không có bài YouTube, hàm báo lỗi.

## 3. Từ JSON tới tài liệu nội bộ

`dict Zendesk → ZendeskArticle → normalize() → Article → article.markdown → Chunk`

- **External DTO ZendeskArticle** giữ tên trường bên ngoài như html_url. parse chỉ lấy trường cần dùng, strip tiêu đề và đổi body null thành chuỗi rỗng.
- **Model Article** dùng url thay html_url và cung cấp header/markdown. Đây là model trong bộ nhớ, không phải ORM entity.
- **Normalizer** xóa script, style, navigation và một số selector quảng cáo rồi dùng markdownify chuyển HTML.
- **Internal DTO Chunk** mang tên file, nội dung và attributes để đồng bộ.
- Type hint hỗ trợ đọc code và công cụ kiểm tra. Dataclass không tự xác thực kiểu runtime. Thiếu trường bắt buộc có thể gây KeyError.

Ví dụ tài liệu sau chuẩn hóa.

```markdown
# How to Use YouTube with OptiSigns

Article URL: https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns

## Instructions

Open the YouTube app...
```

API đã cung cấp body bài nên thường không kèm toàn bộ menu website. Bước làm sạch vẫn được giữ để xử lý HTML lẫn vào nội dung.

## 4. Chia phần và nhận biết thay đổi

Mỗi phần được giới hạn cả 3.900 byte UTF-8 lẫn 512 nhóm ký tự không phải khoảng trắng, tính cả header. Ưu tiên điểm xuống dòng trong nửa sau của đoạn. Không có overlap. Đây là cách chia theo kích thước, chưa phải chia theo ngữ nghĩa.

`remaining[:budget].encode()[:budget].decode(errors="ignore")` lấy một đoạn an toàn theo byte. Decode bỏ các byte cuối không đủ tạo ký tự. Phần còn lại được cắt theo số ký tự thực tế của chuỗi đã decode, nên các ký tự đó sẽ xuất hiện ở vòng kế tiếp.

`re.finditer(r"\S+",part)` tìm các nhóm không phải whitespace. Nếu quá word_budget thì cắt trước nhóm vượt giới hạn. Đây là whitespace token theo cấu hình File Search, không phải bộ đếm token của model sinh văn bản.

Hash SHA-256 dùng để nhận biết nội dung thay đổi, không có mục tiêu mã hóa hay bảo mật dữ liệu. Hash bao gồm tiêu đề, URL và body đã chuẩn hóa. Một thay đổi nhỏ làm digest khác, và implementation sẽ thay mọi phần của bài thuộc revision đó.

```json
{
  "owner": "cedar-v1",
  "article": 360051014713,
  "digest": "<SHA-256 của toàn bài Markdown>",
  "part": 0,
  "total": 3
}
```

Tại biên Gemini, mọi metadata value được chuyển sang chuỗi để tránh làm tròn ID bài viết lớn. Khi đọc về, article/part/total được đổi thành int. Tên file id-part.md cũng giúp khôi phục metadata ID của các upload cũ.

## 5. Đồng bộ delta và phục hồi

`inventory()` nhóm tài liệu remote theo ID bài, chỉ nhận owner cedar-v1. Store là nơi lưu trạng thái qua nhiều lần chạy. data/articles là bản Markdown xuất ra, không phải nguồn quyết định bài đã sync hay chưa.

Ví dụ một bài có bản cũ A0/A1 và bản mới B0/B1.

1. Đọc metadata A0/A1 vào old.
2. obsolete ban đầu chứa cả hai ID cũ.
3. Tính B0/B1 từ nội dung mới.
4. Upload B0 và chờ indexing thành công.
5. Upload B1 và chờ indexing thành công.
6. Khi tất cả phần mới xong mới xóa A0/A1.

Nếu B1 lỗi, hàm dừng trước bước xóa. A0/A1 và B0 còn trong store. Lần chạy sau có thể tái sử dụng B0 và upload tiếp B1. Tuy nhiên, trong thời gian chuyển tiếp store có thể chứa đồng thời bản cũ và mới. Đây chưa phải cập nhật atomic.

- added đếm bài chưa có trong inventory.
- updated đếm bài có upload mới hoặc phần remote dư cần xóa.
- skipped đếm bài giữ nguyên.
- files/chunks cùng tăng sau mỗi upload thành công. Chúng là số phần ứng dụng upload, không phải telemetry số vector do Google báo về.

## 6. Upload và trả lời

`GeminiStore` là adapter tích hợp SDK, được sync service gọi qua methods files/upload/remove. client có thể truyền vào để test bằng Mock.

Upload tạo BytesIO từ Markdown, gọi upload_to_file_search_store, gửi metadata cùng cấu hình chunk 512/overlap 0, rồi poll operation. Upload thành công về HTTP chưa đồng nghĩa indexing xong. operation.done và operation.error quyết định thành công. Có tối đa 90 vòng, nghỉ 2 giây giữa lần poll; thời gian HTTP khiến tổng thời gian có thể lớn hơn 180 giây.

Luồng hỏi riêng biệt.

```mermaid
sequenceDiagram
    participant U as Người dùng CLI
    participant C as Controller
    participant K as GeminiStore
    participant G as Gemini
    participant F as File Search
    U->>C: --ask "How do I add a YouTube video?"
    C->>K: ask(question, model)
    K->>G: question + system_instruction + File Search tool
    G->>F: truy xuất nội dung liên quan khi dùng tool
    F-->>G: tài liệu liên quan
    G-->>K: GenerateContentResponse
    K-->>C: result.text
    C-->>U: in câu trả lời
```

Không gọi collect/sync khi --ask. Prompt và tool được gửi mỗi câu hỏi. Mỗi lần gọi độc lập, không giữ lịch sử chat. Code khai báo tool nhưng chưa kiểm tra grounding_metadata hay bắt buộc model đã dùng tool. URL xuất hiện trong nội dung trả lời và không được hậu kiểm bằng danh sách nguồn. Prompt hướng dẫn tối đa 5 bullet/3 nguồn nhưng code chưa xác thực định dạng sau sinh. Cần phân biệt yêu cầu trong prompt với bảo đảm bằng chương trình.

## 7. Container, cấu hình, AWS và CI

Dockerfile cài requirements rồi copy code, tạo thư mục data cho UID 10001 ghi được. Container chạy user không phải root. ENTRYPOINT gọi python -B main.py; -B tránh tạo pyc. Docker --env-file nạp biến từ .env. Python hiện không tự đọc file .env.

`SystemExit(0)` tạo exit code thành công. Exception không bị nuốt nên job lỗi có exit code khác 0. finally vẫn in counts khi lỗi, vì vậy chỉ nhìn counts chưa đủ kết luận thành công.

Không mount volume thì Markdown trong container bị mất sau --rm. Trạng thái remote trên Gemini vẫn còn. --scrape-only có thể mount thư mục data để giữ file trên máy.

Terraform 1.13.4 và AWS provider khóa trong .terraform.lock.hcl tạo ECR, SSM, IAM, security group, Batch, log group và scheduler. State local nằm trong infra, không commit Git.

| Khối Terraform | Vai trò |
|---|---|
| variables | account, key ephemeral, store, phiên bản key, tag image, bật/tắt lịch |
| provider.allowed_account_ids | Ngăn apply nhầm tài khoản |
| data aws_vpc/aws_subnets | Đọc VPC và subnet mặc định, không tạo mới |
| security group | Không inbound, outbound TCP 443 |
| ECR + lifecycle | Giữ image immutable và tối đa ba image theo chính sách |
| SSM SecureString | Giữ Gemini key; value_wo không ghi giá trị vào state |
| log group | Giữ log bảy ngày |
| execution role | Cho Fargate pull ECR, lấy SSM và ghi log |
| Batch compute environment | Dùng Fargate, giới hạn max vCPU của môi trường |
| queue | Nhận job chờ chạy |
| job definition | Image, 0.25 CPU, 512 MB, environment, secret, logging, timeout 1800 giây |
| scheduler role | Chỉ cho submit job vào queue/definition tương ứng |
| daily schedule | 02:17 UTC mỗi ngày, tương đương 09:17 Việt Nam |

Fargate task có public IP và HTTPS outbound để gọi Zendesk/Gemini, tránh chi phí NAT Gateway. Batch quản lý thực thi; timeout 30 phút tính khi job RUNNING, không bao gồm mọi thời gian chờ hàng đợi. max_vcpus=1 không phải cơ chế mutex giữa hai job và không phải hạn mức chi phí bằng tiền.

deploy.ps1 xác nhận account, đọc .env, đặt TF_VAR, init/validate/plan, yêu cầu xem plan trước apply. Key được xóa khỏi biến môi trường TF_VAR trong finally. Bootstrap build image Linux, test, login/push ECR rồi submit smoke job. enable chỉ chấp nhận khi tìm thấy smoke thành công. pause tắt lịch tương lai và giữ tài nguyên hiện có.

Image được tag theo Git SHA. Commit code mới không tự cập nhật image AWS. GitHub workflow hiện checkout, build, test và scrape-only. Nó không upload Gemini hay deploy Terraform. Muốn triển khai code mới phải chạy quy trình deploy riêng.

## 8. Các test đang chứng minh gì

| Test | Điều kiểm tra |
|---|---|
| test_markdown | Heading, link tương đối, code block được giữ và nav bị loại |
| test_pagination_deduplicates | Theo feed trang tiếp, bài trùng không tăng count |
| test_insufficient_data | Báo lỗi khi không đủ bài |
| test_utf8 | Chia chuỗi Unicode và ghép lại không mất nội dung |
| test_delta | Thêm 30, bỏ qua 30, chỉ cập nhật bài thay đổi |
| test_resume_without_retiring_old_version_on_failure | Upload dở không xóa bản cũ, lần sau tái sử dụng phần thành công |
| test_upload_waits_for_completion | Poll indexing trước khi coi upload xong |
| test_failed_index | Operation lỗi phải raise |
| test_missing_key | Thiếu key bị từ chối |
| test_gemini_chunk_limit | Giới hạn phần và config 512 đúng |
| test_inventory_metadata | Chuyển metadata về dạng đồng bộ nội bộ |
| test_large_article_id_survives_provider_rounding | Khôi phục ID lớn từ tên file |
| test_delete_requires_own_store | Không xóa document thuộc store khác |
| test_ask_uses_store_and_prompt | Payload dùng đúng prompt và File Search store |

MemoryStore mô phỏng remote bằng list trong RAM. Mock mô phỏng SDK. Những test này không chứng minh API provider live luôn ổn hay AI luôn trả lời đúng. Ảnh CLI, ảnh AI Studio và log AWS là bằng chứng chạy thật riêng.

## 9. Các giới hạn cần nói đúng khi trình bày

- Chỉ sample 30 bài cộng các bài đã index trước đây, không crawl toàn bộ website. Nếu một bài mới không vào sample/search thì có thể chưa được phát hiện.
- Feed không chỉ định sort_by=updated_at, vì vậy không nên tuyên bố luôn lấy 30 bài cập nhật mới nhất.
- Search YouTube chỉ đọc trang đầu và lọc tiêu đề. Nếu API đổi dữ liệu, thiếu YouTube sẽ fail.
- Nếu bài cũ trả 404 thì giữ bản remote. Chưa có chính sách xóa bài đã bị gỡ.
- Không có database local, distributed lock, atomic cutover hay chat session history.
- Retry HTTP trong controller áp dụng session Zendesk. SDK Gemini là client riêng, không dùng Retry đó.
- Không có retry toàn batch trên AWS (attempts=1); scheduler cũng không retry submit trong cấu hình hiện tại.
- Poll timeout sau upload có thể để lại operation đang chạy ở provider.
- Code block/relative link được markdownify giữ trong bài, nhưng cắt theo kích thước có thể chia đôi code fence. Relative link trong chunk không tự thành URL tuyệt đối.
- Thiếu timeout HTTP riêng cho SDK và chưa close SDK client rõ ràng. Tiến trình one-shot thoát sẽ kết thúc tài nguyên.
- frozen dataclass ngăn gán lại field, không làm dict attributes bất biến sâu.
- Đây là ranh giới module thực dụng. knowledge.internal_dto phụ thuộc Article và sync phụ thuộc implementation của knowledge; chưa phải ports/adapters đầy đủ.
- Ảnh AI Studio dùng file đính kèm. Không coi đó là bằng chứng giao diện AI Studio nối trực tiếp remote File Search store.
- Docker đọc GEMINI_API_KEY, chưa có alias API_KEY.
- Secret AWS đã gửi trong chat phải được thay. Không đưa .env, key, Terraform state hoặc plan vào báo cáo công khai.

## 10. Cách trình bày trong phỏng vấn

“Tôi xây một modular monolith Python có ba module Articles, Sync và Knowledge. Tôi lấy nội dung công khai qua Zendesk API, chuyển HTML body thành Markdown kèm URL gốc. Tôi chia bài thành các phần giới hạn kích thước, tính hash toàn bài và lưu revision metadata trong Gemini File Search. Mỗi lần chạy chỉ upload phần thiếu hoặc thay đổi và chỉ xóa bản cũ sau indexing thành công. Docker chạy một lần rồi thoát, AWS EventBridge gửi job hằng ngày tới Batch/Fargate. Tôi kiểm tra bằng unit test, ảnh câu trả lời có nguồn và log chạy thật. Giới hạn hiện tại là sample 30 bài, giữ bài 404 và chưa có atomic cutover.”

## 11. Đọc từng dòng ứng dụng

Bảng sau giải thích từng dòng không trống; các dòng nhiều phần của một biểu thức được giữ đúng số dòng. Dòng trống chỉ phân tách bố cục.

### main.py


```python
  1 from modules.sync.controller import run
  2 
  3 if __name__ == "__main__":
  4     raise SystemExit(run())
```

| Dòng | Giải thích |
|---|---|
| 1 | Import hàm điều phối CLI. |
| 3 | Chỉ chạy khi file được thực thi trực tiếp, không chạy lúc import. |
| 4 | Gọi run rồi chuyển kết quả thành exit code của process. |

### modules/articles/external_dto.py


```python
  1 from dataclasses import dataclass
  2 
  3 
  4 @dataclass(frozen=True)
  5 class ZendeskArticle:
  6     id: int
  7     title: str
  8     html_url: str
  9     body: str
 10 
 11     @classmethod
 12     def parse(cls, row: dict):
 13         return cls(row["id"], row["title"].strip(), row["html_url"], row["body"] or "")
```

| Dòng | Giải thích |
|---|---|
| 1 | Import dataclass. |
| 4 | Tự tạo constructor, equality và repr; frozen ngăn gán lại field. |
| 5 | DTO mô tả dữ liệu Zendesk. |
| 6 | ID bài viết. |
| 7 | Tiêu đề từ API. |
| 8 | URL bài cho người đọc. |
| 9 | HTML body từ API. |
| 11 | Decorator cho method nhận class thay vì instance. |
| 12 | Parse dict JSON, cls chính là ZendeskArticle. |
| 13 | Đọc bốn trường, strip title, body null thành chuỗi rỗng; trả DTO mới. |

### modules/articles/model.py


```python
  1 from dataclasses import dataclass
  2 
  3 
  4 @dataclass(frozen=True)
  5 class Article:
  6     id: int
  7     title: str
  8     url: str
  9     body: str
 10 
 11     @property
 12     def header(self):
 13         return f"# {self.title}\n\nArticle URL: {self.url}\n\n"
 14 
 15     @property
 16     def markdown(self):
 17         return self.header + self.body + "\n"
```

| Dòng | Giải thích |
|---|---|
| 1 | Import dataclass. |
| 4 | Model bất biến ở mức field. |
| 5 | Model bài chuẩn hóa trong ứng dụng. |
| 6 | ID ổn định dùng làm key. |
| 7 | Tiêu đề chuẩn hóa. |
| 8 | URL gốc. |
| 9 | Body Markdown, không còn HTML đầu vào. |
| 11 | Cho phép đọc header như thuộc tính. |
| 12 | Hàm tính header, không cache. |
| 13 | Sinh heading H1 và dòng Article URL để citation. |
| 15 | Cho phép đọc markdown như thuộc tính. |
| 16 | Hàm tính Markdown đầy đủ. |
| 17 | Nối header và body, thêm newline cuối. |

### modules/articles/normalizer.py


```python
  1 from bs4 import BeautifulSoup
  2 from markdownify import markdownify
  3 
  4 from .external_dto import ZendeskArticle
  5 from .model import Article
  6 
  7 
  8 def normalize(source: ZendeskArticle) -> Article:
  9     """Map the external Zendesk DTO to the application's normalized article model."""
 10     html = BeautifulSoup(source.body, "html.parser")
 11     # Remove page chrome before conversion so it cannot pollute retrieval results.
 12     for element in html.select("nav, aside.ad, .ads, .advertisement, script, style, [role=navigation]"):
 13         element.decompose()
 14     body = markdownify(str(html), heading_style="ATX", bullets="-", escape_underscores=False).strip()
 15     return Article(source.id, source.title, source.html_url, body)
```

| Dòng | Giải thích |
|---|---|
| 1 | BeautifulSoup đọc và thao tác DOM HTML. |
| 2 | markdownify chuyển HTML sang Markdown. |
| 4 | Import DTO ngoài qua relative import. |
| 5 | Import model nội bộ. |
| 8 | Nhận external DTO và trả Article. |
| 9 | Docstring giải thích ranh giới chuyển đổi. |
| 10 | Parse body HTML bằng parser có sẵn trong Python. |
| 11 | Comment giải thích lý do làm sạch. |
| 12 | Chọn các phần HTML không cần thiết bằng CSS selectors. |
| 13 | Xóa tag và nội dung con khỏi cây HTML. |
| 14 | Chuyển cây sạch sang Markdown, heading ATX (#), bullet -, giữ underscore, strip. |
| 15 | Tạo model Article bằng ID/title/URL gốc và body mới. |

### modules/articles/service.py


```python
  1 from urllib.parse import urlsplit
  2 
  3 from .external_dto import ZendeskArticle
  4 from .normalizer import normalize
  5 
  6 ROOT = "https://support.optisigns.com/api/v2/help_center"
  7 FEED = ROOT + "/en-us/articles.json?page[size]=100"
  8 SEARCH = ROOT + "/articles/search.json?query=youtube&locale=en-us"
  9 
 10 
 11 def collect(http, minimum=30):
 12     """Collect a unique sample with a YouTube guide for the required demo question."""
 13     articles = {}
 14     visited = set()
 15     url = SEARCH
 16     while url and len(articles) < minimum:
 17         if url in visited or urlsplit(url).netloc != "support.optisigns.com" or not url.startswith("https://"):
 18             raise ValueError("Invalid or repeated pagination URL")
 19         visited.add(url)
 20         response = http.get(url, timeout=40)
 21         response.raise_for_status()
 22         page = response.json()
 23         search = url == SEARCH
 24         for row in page["results" if search else "articles"]:
 25             if row.get("draft") or (search and "youtube" not in row["title"].lower()):
 26                 continue
 27             article = normalize(ZendeskArticle.parse(row))
 28             if article.body:
 29                 articles[article.id] = article
 30             if len(articles) >= minimum:
 31                 break
 32         url = FEED if search else (page.get("links", {}).get("next") or page.get("next_page"))
 33     if len(articles) < minimum or not any("youtube" in a.title.lower() for a in articles.values()):
 34         raise ValueError("Insufficient documents or missing YouTube guide")
 35     return list(articles.values())
 36 
 37 
 38 def refresh(http, ids):
 39     """Keep tracking indexed articles that rolled off the first feed page."""
 40     for article_id in sorted(ids):
 41         response = http.get(f"{ROOT}/en-us/articles/{int(article_id)}.json", timeout=30)
 42         if response.status_code == 404:
 43             print(f"Unavailable article {article_id}, retaining previous version")
 44             continue
 45         response.raise_for_status()
 46         article = normalize(ZendeskArticle.parse(response.json()["article"]))
 47         if article.body:
 48             yield article
```

| Dòng | Giải thích |
|---|---|
| 1 | urlsplit tách scheme/host/path của URL. |
| 3 | Import DTO Zendesk. |
| 4 | Import normalize. |
| 6 | Base URL Help Center trên custom domain OptiSigns. |
| 7 | Feed tiếng Anh, yêu cầu 100 bài/trang. |
| 8 | Tìm bài YouTube, locale tiếng Anh. |
| 11 | Nhận HTTP client qua tham số để tái sử dụng và mock test. |
| 12 | Docstring mục tiêu bộ sample. |
| 13 | Dict khử trùng theo ID. |
| 14 | Set các URL đã gọi để phát hiện lặp trang. |
| 15 | Bắt đầu từ search YouTube. |
| 16 | Lặp khi có URL và chưa đủ minimum. |
| 17 | Chặn URL lặp, sai host hoặc không HTTPS; chưa kiểm tra redirect đích. |
| 18 | Dừng bằng exception nếu pagination bất thường. |
| 19 | Đánh dấu URL trước request. |
| 20 | GET bằng session, timeout kết nối/đọc 40 giây theo requests. |
| 21 | HTTP lỗi làm raise, tránh xử lý error page như dữ liệu. |
| 22 | Parse JSON thành dict. |
| 23 | Nhận biết request search đầu tiên. |
| 24 | Chọn đúng mảng results hoặc articles. |
| 25 | Bỏ bài draft; với search chỉ chấp nhận title có youtube. |
| 26 | Chuyển sang phần tử tiếp theo. |
| 27 | Parse external DTO rồi chuẩn hóa ngay. |
| 28 | Chỉ giữ bài có body sau làm sạch. |
| 29 | Lưu bằng ID, bài trùng ghi đè thay vì cộng thêm. |
| 30 | Kiểm tra số bài duy nhất. |
| 31 | Dừng vòng for khi đủ; vòng while cũng dừng sau đó. |
| 32 | Search xong chuyển feed; feed ưu tiên links.next rồi next_page. |
| 33 | Xác thực đủ số bài và ít nhất một tiêu đề YouTube. |
| 34 | Không đủ điều kiện thì job fail. |
| 35 | Trả list model; không trả raw JSON. |
| 38 | Generator cập nhật những ID không nằm trong sample mới. |
| 39 | Giải thích mục đích refresh. |
| 40 | Sort ID để thứ tự request ổn định. |
| 41 | GET chi tiết article theo ID, locale và timeout 30 giây. |
| 42 | Bắt riêng trường hợp bài không tìm thấy. |
| 43 | Log chính sách giữ bản đã index. |
| 44 | Bỏ qua ID đó. |
| 45 | Các HTTP lỗi khác vẫn raise. |
| 46 | Response một bài dùng key article, parse rồi normalize. |
| 47 | Bỏ qua body rỗng. |
| 48 | yield trả từng bài khi controller tiêu thụ generator. |

### modules/sync/controller.py


```python
  1 import argparse
  2 import os
  3 from dataclasses import asdict
  4 from pathlib import Path
  5 
  6 import requests
  7 from requests.adapters import HTTPAdapter
  8 from urllib3.util.retry import Retry
  9 
 10 from modules.articles.service import collect, refresh
 11 from modules.knowledge.service import GeminiStore
 12 from .service import Counts, inventory, sync
 13 
 14 
 15 def run():
 16     """CLI controller for one-shot ingestion, store creation, or a single question."""
 17     parser = argparse.ArgumentParser()
 18     modes = parser.add_mutually_exclusive_group()
 19     modes.add_argument("--scrape-only", action="store_true")
 20     modes.add_argument("--ask")
 21     modes.add_argument("--create-store", action="store_true")
 22     options = parser.parse_args()
 23     counts = Counts()
 24     try:
 25         store = None
 26         if not options.scrape_only:
 27             store = GeminiStore(os.getenv("GEMINI_API_KEY"),
 28                                 os.getenv("GEMINI_FILE_SEARCH_STORE", ""))
 29         if options.create_store:
 30             print("GEMINI_FILE_SEARCH_STORE=" + store.create())
 31             return 0
 32         if options.ask is not None:
 33             print(store.ask(options.ask, os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"))
 34             return 0
 35         with requests.Session() as http:
 36             retries = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
 37             http.mount("https://", HTTPAdapter(max_retries=retries))
 38             articles = collect(http)
 39             index = inventory(store) if store else {}
 40             # Previously indexed articles still need updates after leaving the sample feed.
 41             articles.extend(refresh(http, index.keys() - {a.id for a in articles}))
 42 
 43         output = Path("data/articles")
 44         output.mkdir(parents=True, exist_ok=True)
 45         for article in articles:
 46             (output / f"{article.id}.md").write_text(article.markdown, encoding="utf-8")
 47         print(f"scraped={len(articles)}", flush=True)
 48         if store:
 49             sync(articles, store, index, counts)
 50         return 0
 51     finally:
 52         if not options.scrape_only and not options.create_store and options.ask is None:
 53             print(" ".join(f"{k}={v}" for k, v in asdict(counts).items()))
```

| Dòng | Giải thích |
|---|---|
| 1 | argparse xử lý tham số CLI. |
| 2 | os đọc biến môi trường. |
| 3 | asdict biến dataclass Counts thành dict. |
| 4 | Path xử lý đường dẫn portable. |
| 6 | HTTP client Zendesk. |
| 7 | HTTPAdapter gắn retry vào session. |
| 8 | Retry cấu hình thử lại HTTP. |
| 10 | Import use case lấy bài và refresh. |
| 11 | Import adapter Gemini. |
| 12 | Import state counters và use case đồng bộ. |
| 15 | Điểm điều phối một lần chạy. |
| 16 | Docstring mô tả ba chế độ. |
| 17 | Khởi tạo parser với --help mặc định. |
| 18 | Các cờ trong nhóm không được dùng đồng thời. |
| 19 | Cờ boolean scrape-only, mặc định False. |
| 20 | --ask nhận chuỗi câu hỏi, mặc định None. |
| 21 | Cờ boolean tạo store. |
| 22 | Parse sys.argv; sai cú pháp exit trước xử lý. |
| 23 | Tất cả bộ đếm bắt đầu bằng 0. |
| 24 | finally bảo đảm in counters dù xử lý lỗi. |
| 25 | Chưa tạo client ở đầu. |
| 26 | Chế độ scrape-only không cần Gemini. |
| 27 | Đọc GEMINI_API_KEY và tạo adapter; không đọc file .env trực tiếp. |
| 28 | Đọc store name, mặc định chuỗi rỗng để cho phép create-store. |
| 29 | Nhánh tạo store. |
| 30 | Tạo qua API và in biến cấu hình để người dùng lưu. |
| 31 | Thoát thành công, finally không in counts chế độ này. |
| 32 | Có --ask thì đi thẳng nhánh chat. |
| 33 | Gửi câu hỏi, model từ env hoặc mặc định, in response text. |
| 34 | Kết thúc nhánh hỏi, không crawl. |
| 35 | Mở session HTTP, tự close khi rời with. |
| 36 | Cho retry tối đa 3 theo Retry, backoff=1 với 429/5xx đã liệt kê. |
| 37 | Gắn policy cho các request HTTPS Zendesk. |
| 38 | Lấy sample list Article. |
| 39 | Có store thì dựng remote index; scrape-only dùng dict rỗng. |
| 40 | Comment lý do phải refresh bài ngoài feed. |
| 41 | Lấy tập ID đã index trừ ID sample, consume refresh rồi extend list. |
| 43 | Đường dẫn relative theo working directory /app trong container. |
| 44 | Tạo thư mục cha và không lỗi khi đã có. |
| 45 | Duyệt bài đã normalize. |
| 46 | Ghi Markdown bằng ID, UTF-8, ghi đè file cùng ID. |
| 47 | In số bài đã lấy, flush để log không bị buffer. |
| 48 | Chỉ sync khi có client Gemini. |
| 49 | Chuyển data/index/counters sang service đồng bộ. |
| 50 | Hoàn tất thành công. |
| 51 | Khối luôn chạy sau try cả khi return hoặc exception. |
| 52 | Chỉ in counts cho chế độ sync đầy đủ. |
| 53 | asdict→items→key=value→join để tạo log một dòng. |

### modules/knowledge/internal_dto.py


```python
  1 from dataclasses import dataclass
  2 from hashlib import sha256
  3 import re
  4 
  5 from modules.articles.model import Article
  6 
  7 
  8 @dataclass(frozen=True)
  9 class Chunk:
 10     name: str
 11     text: str
 12     attributes: dict
 13 
 14 
 15 def split(article: Article):
 16     # Bound both upload bytes and Gemini's whitespace chunk size.
 17     budget = 3900 - len(article.header.encode())
 18     if budget < 256:
 19         raise ValueError("Article metadata too long")
 20     word_budget = 512 - len(article.header.split())
 21     if word_budget < 1:
 22         raise ValueError("Article metadata exceeds whitespace token budget")
 23     # Include the title and source URL in the revision hash, not just the body.
 24     digest = sha256(article.markdown.encode()).hexdigest()
 25     parts = []
 26     remaining = article.body
 27     while remaining:
 28         part = remaining[:budget].encode()[:budget].decode(errors="ignore")
 29         words = list(re.finditer(r"\S+", part))
 30         if len(words) > word_budget:
 31             part = part[:words[word_budget].start()]
 32         if len(part) < len(remaining):
 33             boundary = part.rfind("\n", len(part) // 2)
 34             if boundary >= 0:
 35                 part = part[:boundary + 1]
 36         parts.append(part)
 37         remaining = remaining[len(part):]
 38     # Repeat the source header so every retrieved part can cite the original article.
 39     return [
 40         Chunk(f"{article.id}-{i}.md", article.header + part,
 41               dict(owner="cedar-v1", article=article.id, digest=digest, part=i, total=len(parts)))
 42         for i, part in enumerate(parts)
 43     ]
```

| Dòng | Giải thích |
|---|---|
| 1 | Import dataclass. |
| 2 | Import hàm hash SHA-256 phục vụ so phiên bản nội dung. |
| 3 | Regex phục vụ whitespace splitting. |
| 5 | Nhận model Article từ module Articles. |
| 8 | DTO frozen, dict bên trong vẫn mutable. |
| 9 | Định nghĩa đơn vị upload của ứng dụng. |
| 10 | Tên file ID-part.md. |
| 11 | Markdown gồm header và phần body. |
| 12 | Metadata phục vụ incremental sync. |
| 15 | Tách Article thành list Chunk. |
| 16 | Comment hai giới hạn độc lập. |
| 17 | Trừ byte header khỏi ngân sách tổng 3900 byte. |
| 18 | Đảm bảo còn đủ chỗ chứa body. |
| 19 | Title/URL quá dài thì fail. |
| 20 | Trừ whitespace token header khỏi 512. |
| 21 | Kiểm tra ngân sách token body. |
| 22 | Header quá nhiều từ thì fail. |
| 23 | Comment phạm vi hash toàn tài liệu. |
| 24 | Hash UTF-8 của Markdown đầy đủ, xuất hex. |
| 25 | List tạm chỉ giữ các đoạn body. |
| 26 | Body còn lại chưa xử lý. |
| 27 | Còn body thì lấy thêm phần. |
| 28 | Cắt trước theo ký tự rồi byte, decode tránh ký tự UTF-8 dở dang. |
| 29 | Tìm nhóm không-whitespace, giữ vị trí để cắt đúng. |
| 30 | Kiểm tra vượt ngân sách whitespace token. |
| 31 | Cắt trước từ vượt giới hạn, không giữ nó trong phần hiện tại. |
| 32 | Nếu chưa phải phần cuối thì tìm điểm ngắt đẹp hơn. |
| 33 | Tìm newline cuối trong nửa sau. |
| 34 | Có newline hợp lệ. |
| 35 | Cắt đến hết newline. |
| 36 | Giữ phần body đã chọn. |
| 37 | Loại số ký tự đã lấy khỏi remaining để không mất/nhân đôi nội dung. |
| 38 | Comment lý do lặp title và URL. |
| 39 | List comprehension tạo kết quả. |
| 40 | Tên ổn định theo ID/index, nội dung lặp header. |
| 41 | owner phân biệt app, digest toàn bài, part index và total số phần. |
| 42 | enumerate trả index bắt đầu 0 và text phần tương ứng. |
| 43 | Kết thúc list comprehension. |

### modules/sync/service.py


```python
  1 from collections import defaultdict
  2 from dataclasses import dataclass
  3 
  4 from modules.knowledge.internal_dto import split
  5 
  6 
  7 @dataclass
  8 class Counts:
  9     added: int = 0
 10     updated: int = 0
 11     skipped: int = 0
 12     files: int = 0
 13     chunks: int = 0
 14 
 15 
 16 def inventory(store):
 17     """Rebuild sync state from remote metadata so disposable containers can resume."""
 18     grouped = defaultdict(list)
 19     for item in store.files():
 20         attrs = item.get("attributes") or {}
 21         if attrs.get("owner") == "cedar-v1":
 22             # Leave documents owned by other applications outside this sync's scope.
 23             grouped[attrs["article"]].append(item)
 24     return grouped
 25 
 26 
 27 def sync(articles, store, index, counts):
 28     for article in articles:
 29         old = index.get(article.id, [])
 30         obsolete = {row["id"] for row in old}
 31         uploaded = 0
 32         for chunk in split(article):
 33             # Only completed parts with matching revision metadata can be reused.
 34             existing = next((row for row in old if row["status"] == "completed"
 35                              and row["attributes"] == chunk.attributes), None)
 36             if existing:
 37                 obsolete.remove(existing["id"])
 38                 continue
 39             store.upload(chunk)
 40             # Count a part only after the provider confirms indexing completed.
 41             counts.files += 1
 42             counts.chunks += 1
 43             uploaded += 1
 44 
 45         # Retire the previous revision only after all replacement parts are ready.
 46         for file_id in obsolete:
 47             store.remove(file_id)
 48         if not old:
 49             counts.added += 1
 50         elif uploaded or obsolete:
 51             counts.updated += 1
 52         else:
 53             counts.skipped += 1
```

| Dòng | Giải thích |
|---|---|
| 1 | defaultdict tự tạo list khi gặp article ID mới. |
| 2 | dataclass chứa counters. |
| 4 | Import splitter tạo internal DTO. |
| 7 | Dataclass mutable vì phải tăng counters. |
| 8 | Bộ đếm cho lần chạy. |
| 9 | Số bài mới. |
| 10 | Số bài đổi hoặc được dọn phần dư. |
| 11 | Số bài không đổi. |
| 12 | Số file phần upload thành công. |
| 13 | Số phần app upload; hiện bằng files. |
| 16 | Dựng index từ remote. |
| 17 | Docstring nêu trạng thái bền nằm ở remote. |
| 18 | Khởi tạo mapping article ID → list document. |
| 19 | Duyệt generator từ adapter. |
| 20 | Đảm bảo attrs là dict, fallback khi thiếu/null. |
| 21 | Chỉ nhận tài liệu của owner app. |
| 22 | Comment tránh chạm tài liệu app khác. |
| 23 | Nhóm document theo ID bài. |
| 24 | Trả mapping đã dựng. |
| 27 | Use case đồng bộ, mutate counts truyền vào. |
| 28 | Xử lý tuần tự từng bài. |
| 29 | Lấy documents cũ của bài, [] khi chưa có. |
| 30 | Ban đầu coi mọi file cũ là ứng viên xóa. |
| 31 | Bộ đếm upload mới riêng cho bài. |
| 32 | Tách bài thành parts. |
| 33 | Comment tiêu chí tái sử dụng. |
| 34 | Generator tìm row đầu tiên có status completed. |
| 35 | Metadata phải bằng toàn bộ attributes mới; không thấy trả None. |
| 36 | Có phần dùng lại được. |
| 37 | Bỏ ID đó khỏi tập xóa. |
| 38 | Không upload lại phần đã hoàn tất. |
| 39 | Upload và đợi indexing qua adapter. |
| 40 | Comment thời điểm đếm. |
| 41 | Tăng số file thành công. |
| 42 | Tăng số parts thành công. |
| 43 | Ghi nhận bài có upload mới. |
| 45 | Comment nguyên tắc thay thế sau khi xong tất cả parts. |
| 46 | Duyệt các ID cũ không còn được dùng. |
| 47 | Xóa qua adapter. |
| 48 | Bài chưa tồn tại trong inventory đầu lần chạy. |
| 49 | Đếm added. |
| 50 | Bài đã có nhưng upload hoặc xóa phần dư. |
| 51 | Đếm updated. |
| 52 | Không thay đổi. |
| 53 | Đếm skipped. |

### modules/knowledge/service.py


```python
  1 import io
  2 import re
  3 import time
  4 
  5 from google import genai
  6 
  7 PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
  8 • Tone: helpful, factual, concise.
  9 • Only answer using the uploaded docs.
 10 • Max 5 bullet points; else link to the doc.
 11 • Cite up to 3 "Article URL:" lines per reply."""
 12 
 13 
 14 class GeminiStore:
 15     def __init__(self, key, store_id="", client=None):
 16         if not key or (store_id and not re.fullmatch(r"fileSearchStores/[a-zA-Z0-9_-]+", store_id)):
 17             raise ValueError("Set GEMINI_API_KEY and a valid GEMINI_FILE_SEARCH_STORE")
 18         self.client = client or genai.Client(api_key=key)
 19         self.store_id = store_id
 20 
 21     def create(self):
 22         return self.client.file_search_stores.create(config={"display_name": "Cedar Relay"}).name
 23 
 24     def require_store(self):
 25         if not self.store_id:
 26             raise ValueError("Run --create-store, then set GEMINI_FILE_SEARCH_STORE")
 27 
 28     def files(self):
 29         self.require_store()
 30         for document in self.client.file_search_stores.documents.list(parent=self.store_id):
 31             attrs = {}
 32             for item in document.custom_metadata or []:
 33                 attrs[item.key] = item.string_value if item.string_value is not None else int(item.numeric_value)
 34             # Gemini numeric metadata can round large Zendesk IDs. Recover legacy
 35             # IDs from the exact display name and store all future values as text.
 36             match = re.fullmatch(r"(\d+)-(\d+)\.md", document.display_name or "")
 37             if attrs.get("owner") == "cedar-v1" and match:
 38                 attrs["article"] = int(match[1])
 39                 attrs["part"] = int(match[2])
 40             for key in ("article", "part", "total"):
 41                 if key in attrs:
 42                     attrs[key] = int(attrs[key])
 43             yield dict(id=document.name, attributes=attrs,
 44                        status="completed" if document.state == "STATE_ACTIVE" else "pending")
 45 
 46     def upload(self, chunk):
 47         """Upload through the API and wait for indexing before declaring success."""
 48         self.require_store()
 49         metadata = [
 50             dict(key=k, string_value=str(v))
 51             for k, v in chunk.attributes.items()
 52         ]
 53         stream = io.BytesIO(chunk.text.encode())
 54         operation = self.client.file_search_stores.upload_to_file_search_store(
 55             file=stream, file_search_store_name=self.store_id,
 56             config=dict(display_name=chunk.name, mime_type="text/markdown",
 57                         custom_metadata=metadata,
 58                         chunking_config={"white_space_config": {
 59                             "max_tokens_per_chunk": 512, "max_overlap_tokens": 0}}))
 60         for _ in range(90):
 61             if operation.done:
 62                 if operation.error:
 63                     raise RuntimeError(f"Gemini indexing failed for {chunk.name}")
 64                 return
 65             time.sleep(2)
 66             operation = self.client.operations.get(operation)
 67         raise TimeoutError(chunk.name)
 68 
 69     def remove(self, file_id):
 70         self.require_store()
 71         if not file_id.startswith(self.store_id + "/documents/"):
 72             raise ValueError("Document belongs to another store")
 73         self.client.file_search_stores.documents.delete(name=file_id, config={"force": True})
 74 
 75     def ask(self, question, model):
 76         # Bind each question to the existing store and the assignment's system prompt.
 77         self.require_store()
 78         result = self.client.models.generate_content(
 79             model=model, contents=question,
 80             config={"system_instruction": PROMPT,
 81                     "tools": [{"file_search": {"file_search_store_names": [self.store_id]}}]})
 82         if not result.text:
 83             raise RuntimeError("No assistant response")
 84         return result.text
```

| Dòng | Giải thích |
|---|---|
| 1 | io cung cấp file-like stream trong RAM. |
| 2 | Regex kiểm tra resource name và tên file. |
| 3 | time.sleep phục vụ polling. |
| 5 | SDK chính thức Google GenAI. |
| 7 | System prompt bắt đầu bằng vai trò OptiBot. |
| 8 | Hướng dẫn tone. |
| 9 | Hướng dẫn chỉ dùng tài liệu upload. |
| 10 | Hướng dẫn giới hạn 5 bullet, dài hơn dẫn tài liệu. |
| 11 | Hướng dẫn tối đa 3 dòng Article URL, kết thúc chuỗi prompt. |
| 14 | Adapter chứa tích hợp Gemini. |
| 15 | Constructor hỗ trợ inject client mock, store có thể rỗng cho create. |
| 16 | Cần key; nếu có store thì phải đúng pattern resource name. |
| 17 | Cấu hình sai báo ValueError. |
| 18 | Dùng client truyền vào hoặc tạo client SDK mới. |
| 19 | Giữ tên store cho mọi request sau. |
| 21 | Tạo store mới, không dùng store hiện tại. |
| 22 | Gọi API create và trả .name, ví dụ fileSearchStores/.... |
| 24 | Guard cho các thao tác cần store. |
| 25 | Tên store rỗng. |
| 26 | Báo người dùng chạy create-store và lưu tên store. |
| 28 | Generator liệt kê tài liệu cho sync. |
| 29 | Kiểm tra store trước gọi API. |
| 30 | SDK pager duyệt document trong store; không tự viết cursor Gemini. |
| 31 | Dict metadata nội bộ của một document. |
| 32 | Duyệt metadata, hỗ trợ tài liệu không có metadata. |
| 33 | Đọc string_value nếu có, fallback numeric_value → int. |
| 34 | Comment vấn đề metadata số lớn bị làm tròn. |
| 35 | Comment giải pháp tương thích dữ liệu cũ. |
| 36 | Parse tên file như 360051014713-0.md. |
| 37 | Chỉ sửa metadata thuộc owner app và match tên file. |
| 38 | Khôi phục ID chính xác từ nhóm regex thứ nhất. |
| 39 | Khôi phục part từ nhóm thứ hai. |
| 40 | Các trường cần thống nhất thành số nguyên nội bộ. |
| 41 | Chỉ đổi trường tồn tại. |
| 42 | Chuyển về int để so dict với Chunk.attributes. |
| 43 | yield contract trung lập gồm id và attributes. |
| 44 | Chỉ trạng thái STATE_ACTIVE được coi completed, còn lại pending. |
| 46 | Upload một phần. |
| 47 | Docstring yêu cầu indexing hoàn thành. |
| 48 | Guard store. |
| 49 | Bắt đầu tạo list metadata theo schema SDK. |
| 50 | Mỗi value thành string để tránh sai số lớn. |
| 51 | Duyệt các cặp trong chunk.attributes. |
| 52 | Kết thúc list metadata. |
| 53 | UTF-8 thành bytes, bọc BytesIO để SDK upload như file. |
| 54 | Bắt đầu gọi API upload vào knowledge store. |
| 55 | Truyền stream và resource name store. |
| 56 | Tên hiển thị là chunk.name, MIME Markdown. |
| 57 | Gắn metadata phục vụ sync lần sau. |
| 58 | Cấu hình chunking kiểu whitespace. |
| 59 | 512 token tối đa, không overlap. |
| 60 | Poll tối đa 90 lượt. |
| 61 | Operation đã hoàn tất. |
| 62 | Hoàn tất vẫn có thể có error. |
| 63 | Có error thì raise, không báo upload thành công. |
| 64 | Không error thì return, caller mới tăng counts. |
| 65 | Chờ 2 giây trước lần đọc operation kế. |
| 66 | SDK get operation cập nhật trạng thái. |
| 67 | Chưa xong sau vòng lặp thì raise TimeoutError. |
| 69 | Xóa document cũ theo remote ID. |
| 70 | Guard store. |
| 71 | Chỉ cho phép document có prefix store hiện tại. |
| 72 | Sai store thì không gọi delete. |
| 73 | Xóa document và chunks liên quan với force=True. |
| 75 | Hỏi một câu độc lập. |
| 76 | Comment mục đích prompt và store. |
| 77 | Guard store. |
| 78 | Gọi model generation. |
| 79 | Truyền tên model và câu hỏi. |
| 80 | Truyền system instruction nguyên văn. |
| 81 | Khai báo File Search tool gắn store; chưa ép tool_choice hay kiểm tra grounding. |
| 82 | Kiểm tra có text response. |
| 83 | Không có text thì fail thay vì in None. |
| 84 | Trả text cho controller in ra. |

## 12. Thứ tự tự học và debug

Đọc main.py rồi controller để hiểu nhánh lệnh. Sau đó đọc Articles từ DTO tới service, Knowledge từ Chunk tới adapter, cuối cùng đọc inventory/sync. Đặt breakpoint ở controller.collect, normalizer.normalize, splitter.split, sync.existing và GeminiStore.upload. Tránh in API key hoặc toàn bộ environment khi debug.

Khi sync lỗi, kiểm tra traceback và exit code, xác định đang lỗi HTTP Zendesk, normalize, metadata, upload, indexing hay delete. Khi ask lỗi, kiểm tra model, key, quota, store và nội dung đã index. Khi AWS lỗi, kiểm tra statusReason/container.reason/log stream và phiên bản image đang deploy.
