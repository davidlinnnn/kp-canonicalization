# kp-canonicalization

Knowledge Platform 的 canonical processing：每個 Processing Profile 版本（`paper-pdf@1`、`markdown@1`）的 processing
worker 與 promoter，image 帶著 Processing Profile 檔與模型權重，執行時不下載任何東西。這個 repo 是發布出來的產物，
不在這裡開發；來源的 commit 記在 `SOURCE.md`。現場改了程式或文件，當天帶回來源的 repo，否則下一次發布會蓋掉它。

用 coding agent（Claude Code、opencode）在這個 repo 工作時，agent 的規則在 `AGENTS.md`（`CLAUDE.md` 只匯入它）。

部署平台的人從 `knowledge-platform-chart` repo 的 `README.md` 開始。**其餘的入口在 `kp-admission` repo 的 `README.md`**：三個 repo 的關係、先讀什麼與順序、開發環境只連得到鏡像時怎麼建、
部署後怎麼測、建 image 與 repo 的現場清單。在這個 repo 跑的現場確認在下面的「現場驗證」。部署步驟與部署的現場清單在
「部署文件」：`knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`；chart 也在那個 repo；
端到端流程在 `kp-admission` 的 `docs/validation/510/README.md`。

## 建置、檢查與測試

CI 在 repo 的根目錄做（`uv` 照 `uv.lock` 建 `.venv`，`scripts/check` 用 `.venv/bin` 裡的工具）：

```sh
uv sync --frozen
scripts/check          # ruff check、ruff format --check、docs/validation 的 ruff check --select F,B、pyright
docker build --platform linux/amd64 -t kp-canonicalization:<timestamp> .
```

- `--platform` 要是節點的 CPU 架構：`kubectl get nodes -o jsonpath='{.items[*].status.nodeInfo.architecture}'` 印出
  `amd64` 時是 `linux/amd64`，`arm64` 時是 `linux/arm64`。
- 權重在 `weights/`：manifest（`src/kp_canonicalization/model-manifest.json`）列的每個檔，超過 45 MiB 的切成
  `<name>.part00`、`.part01`…；來源、revision 與授權在 `weights/README.md`。建置時接回並照 sha256 驗過，缺檔或不符就失敗。
  公司放行從 Hugging Face 下載某一組之後，那一組可以不放在 `weights/`，由 CI 在建置前照 manifest 的路徑下載進去
  （`weights/README.md`）；Dockerfile 不用改。
- 建置參數（預設都是公開的來源）：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12，要有 apt）、`UV_IMAGE=...`、
  `PYPI_URL=...`（PyPI 的鏡像）、`TORCH_URL=...`（PyTorch CPU 版的鏡像）。最後一層用 apt 裝 `libgl1`、`libglib2.0-0`、
  `libxcb1`：`DEBIAN_URL=...`（`http://deb.debian.org/debian` 的鏡像）與 `DEBIAN_SECURITY_URL=...`（`http://deb.debian.org/debian-security`
  的鏡像）各換掉 base image 的 `/etc/apt/sources.list.d/debian.sources` 裡那一行 `URIs:`。建置失敗的情況：base image 沒有
  那一行；網址含 `&`、`|` 或反斜線；給了任一個而 apt 讀不到任何一個來源（`apt-get update --error-on=any`）。不給時用 base
  image 本來的來源（`kp-admission` README 的現場清單）。鏡像的網址留在 image 的 sources 檔與建置紀錄裡，不能帶帳密。
  image 以 uid 10001 執行，
  `DOCLING_ARTIFACTS_PATH=/models`、`HF_HUB_OFFLINE=1`。
- `uv sync --frozen` 從 `uv.lock` 記的網址下載（`files.pythonhosted.org`、`download.pytorch.org`、`download-r2.pytorch.org`）。
  只連得到鏡像時，照 `kp-admission` README 的做法建開發環境，第一個 `uv pip install` 再加 Dockerfile 的
  `--extra-index-url "$TORCH_URL" --index-strategy unsafe-best-match`（這個 repo 沒有照這樣試過）。
- 測試：`scripts/check --all` 起 S3 stand-in（`tests/s3/compose.yaml` 的 `rustfs/rustfs:1.0.4`）、設好 `KP_S3_*`，跑全部的
  pytest；要 Docker 與 PATH 上的 `temporal` CLI（一部分測試用它的 dev server）。docling 的測試讀
  `$DOCLING_ARTIFACTS_PATH`（預設 `~/models/docling`）的權重，沒有就失敗，不會跳過。從這個 repo 的 `weights/` 接回去
  （照 manifest 驗過）：

  ```sh
  .venv/bin/python assemble-weights.py weights ~/models/docling
  ```

  `scripts/fetch-models` 是從 Hugging Face 與 ModelScope 下載同樣的檔，要連得到它們。`scripts/heavy-lock <name> -- <指令>`
  讓同一台機器一次只跑一個重的工作（docling），可以不用。
- `scripts/test-shard N [pytest 參數]`：把測試分成 8 份，跑第 N 份，照 repo 裡的 `.test_durations` 分。它不起 S3 stand-in、
  不設 `KP_S3_*`：CI 照 `kp-admission` README 寫的 `scripts/check --all` 的步驟做，否則每個 `s3` 測試都跳過。

## 指令

image 的 `PATH` 上是 `kp-canonicalization`；chart 給每個容器啟動指令（chart repo 的
`deploy/knowledge-platform/templates/workers.yaml`）。每個子指令的參數與環境變數寫在 `src/kp_canonicalization/cli.py` 的開頭。
不經 chart 手動起單一 process 或在本機開發時，環境變數的清單是根目錄的 `.env.example`（每個變數給哪個指令、必填或選填、沒設時的預設值），複製成 `.env` 填好，用 `docker run --env-file .env` 帶入。

| 指令 | chart 怎麼跑 |
|---|---|
| `kp-canonicalization worker --queue <orchestration\|inference\|vlm\|summary\|d3>` | 每個 Processing Profile 版本、每個 image tag（`builds`）、每條 queue 一個 Deployment；`TEMPORAL_DEPLOYMENT_NAME`（例如 `paper-pdf-1`）決定載入哪個 Processing Profile 檔 |
| `kp-canonicalization promote <profiles.yaml>` | promoter 的 CronJob，每分鐘 |
| `kp-canonicalization profile [PATH]` | 不在 chart 裡：印出 Processing Profile 的每個 method、module digest 與 component |
| `kp-canonicalization start-request START.json [--wait]` | 不在 chart 裡：照 dispatcher 的做法啟動一個 workflow |

worker 的設定（Temporal、物件儲存、回報用的 token、模型端點、`KP_CANONICALIZATION_SETTINGS`）由 chart 從 values 產生，
見部署文件第 2 節「平台的設定」的 worker 那一項與 `src/kp_canonicalization/profiles/README.md` 的 Settings。

## 模型端點要提供什麼

每種服務只有它那一種 worker 連。chart 從 `inference.<queue>.baseUrl` 給 `KP_<QUEUE>_BASE_URL`；它的 Secret 裡選填的
`headers`（JSON 物件，給 `KP_<QUEUE>_HEADERS`）每一項加到每個請求上，憑證也寫在這裡，例如
`{"Authorization": "Bearer <key>"}`；Secret 的其他 key 都不讀。

- 升級：`v0.8.0` 起不再讀 Secret 的 `api-key`（`KP_<SERVICE>_API_KEY` 拿掉了，#574）。**先改 Secret，再同步新的 chart 或換上新的
  image。** Secret 還用 `api-key` 的部署，把它改寫進 `headers` 的 `Authorization`（值是 `Bearer <key>`），之後再從 Secret 拿掉
  `api-key`。較早的 image 也讀 `headers`，同名時以它為準，所以先改 Secret 不影響正在跑的 worker，退回較早的 image 也不用改回。
  新的 chart 由同一個 template render 每個列出的 build 的 worker Deployment，所以同步的那一刻，正在處理請求、跑較早 image 的
  build 也換 pod、失去 `KP_<SERVICE>_API_KEY`，而它的啟動 log 沒有 `headers` 可以看出來。漏改時 worker 照常啟動，新 image 啟動
  log 的 `model name sent to` 那一行的 `headers`（只有名稱，沒有值）沒有 `authorization`，端點以 `401` 或 `403` 拒絕它的請求；
  只換 build（patch：已採用的 Processing Profile 版本的新 build）時不跑採用的測試，第一個看到的是真的文件以
  `INFERENCE_REQUEST_REJECTED` 失敗。

| 服務 | 請求 | 沒設定時送的 `model` |
|---|---|---|
| VLM（`vlm` worker：圖片解讀、公式、程式碼） | `POST {baseUrl}/chat/completions`，OpenAI 的 chat completions 格式；回答要有 `choices[0].message` | Processing Profile 檔的 component 第一個 `/` 之後的部分：`company-vlm/Qwen3.8-27B` 送 `Qwen3.8-27B` |
| 摘要（`summary` worker：`document-summary@3`） | 同上 | 同上 |
| d3（`d3` worker：`d3-check@1`，只有 `paper-pdf@1`） | `POST {baseUrl}/v1/systemone`（`baseUrl` 是服務的根，程式加上 `/v1/systemone`）；回答要是有 `answers` 物件的 JSON | `d3-check` 的請求本身帶的 `vllm-sr/d3-mini` |

- VLM 與摘要的 `baseUrl` 是 `/chat/completions` 前面的那一段（例如結尾是 `/v1`）。不會跟著 redirect；`429`、`5xx`、
  連不上與逾時算服務不可用，其他非 2xx 算被拒。`markdown@1` 沒有 `d3` 這條 queue。
- **服務端的模型名稱是部署的設定**（served model name，#562）。端點以別的名稱提供同一個模型時，在 chart 的
  `profiles.<版本>.models` 寫 `vlm`、`summary`、`d3`（都選填）：chart 給那個版本那一種 worker `KP_<SERVICE>_MODEL`
  （`KP_VLM_MODEL`、`KP_SUMMARY_MODEL`、`KP_D3_MODEL`），每個請求以它為 `model`（d3 換掉請求裡的名稱）。沒寫或空字串時送
  上表的名稱。值前後有空白，或任何位置有不可列印的字元（控制字元、全形或不換行空白、零寬字元）時，worker 以 exit code 2
  結束，stderr 寫出是哪個變數。worker 啟動時的 log 有一行 `model name sent to <service>: <名稱>`，帶 `model_source`
  （`deployment`，或送 Processing Profile 檔的名稱時是 `profile`）、`component` 與 `headers`（送的 header 名稱，沒有值）。端點接受哪個名稱：OpenAI 相容的端點有實作
  `GET {baseUrl}/models` 時從那裡列出；d3 問提供服務的團隊。
- 這個名稱不進 reuse key：Processing Result 記的 component、d3 的 signal 記的 `vllm-sr/d3-mini` 與 method 的 module digest
  都不變（`src/kp_canonicalization/profiles/README.md` 的 Settings）。每個 Processing Profile 版本各寫一份，因為升級時新舊
  版本的 worker 並存，各自呼叫自己的模型：

  | 情況 | 怎麼做 | 結果 |
  |---|---|---|
  | 公司的服務名稱和 component 不同（同一個模型） | 在 `profiles.<版本>.models` 給名稱 | 處理紀錄的標籤仍是 component |
  | VLM 或摘要的模型改版，不重刷 | 改 `profiles.<版本>.models` 的值，或名稱沒變就不改 | 已處理的文件保留舊結果，之後的用新模型 |
  | 模型改版要重刷，以及 d3 的任何改版 | 新的 Processing Profile 版本（它的 component 指名新模型；d3 是新的 `d3-check` 版本），走採用與 refresh；它的 `profiles.<新版本>.models` 另寫 | 每份文件重新處理（d3 只重跑檢查與 finalize） |

  d3 的值只能是 `vllm-sr/d3-mini` 在 `d3-check` 釘住的 revision 的另一個名稱：校準與門檻只對那個 revision 成立，signal 照樣記
  套件的模型與 revision，指到別的 revision 時門檻不再成立、signal 卻看不出來。把名稱指到另一個模型而不出新版本時，重用把兩者
  當成同一個身分。名稱不變時，沒有任何紀錄保證分得出兩者：OpenAI 相容的服務在回應的 `model` 送回服務端的名稱，所以它只看得出
  名稱換了；`system_fingerprint` 只在服務有送時才記（每個項目的回應原文與每次請求的收據），d3 不記。
- 升級與退回：這個值可以和 image 在同一次同步加上。worker 啟動的 log 沒有 `model name sent to` 那一行的 image 不讀這三個
  變數，照上表送名稱：端點不再接受上表的名稱之後，不要退回那種 image，每個請求會被拒，拿掉這個值也沒用。
- d3 的開關只在 Processing Profile 檔（列不列 `d3-check@1`）；關掉 d3 是一個新的 Processing Profile 版本。chart 也不給 worker
  `--profile`（載入 image 裡的檔）。
- 所以要向公司要的是：VLM 與摘要的 OpenAI 相容端點、d3 的 System One 服務，以及每一個服務實際接受的模型名稱
  （和上表不同時寫進 `profiles.<版本>.models`；公司的名稱只放在公司的部署 repo）。
- 名稱不被接受時請求被拒（`INFERENCE_REQUEST_REJECTED`）；服務答不了時那個項目沒有結果，finalize 讓 request 失敗
  （`ENRICHMENT_INCOMPLETE`、`QUALITY_CHECK_INCOMPLETE`）。VLM 與 d3 在這兩種情況下，採用前的測試 workflow 都不是 `complete`，`apply-adoption` 停在 `check_failed`（部署文件第 2 節
  第 6 步），那個格式的 item 都是 `UNSUPPORTED_FORMAT`：`application/pdf` 的測試頁呼叫 VLM 與 d3（它有一張帶字的圖與一張表），
  `text/markdown` 的呼叫 VLM。
- **採用前的測試不呼叫摘要服務**：`document-summary` 只為大小 500 以上的節寫句子（`MIN_SECTION_SIZE`；節與大小怎麼算：部署文件第 2 節第 6 步），
  測試頁的每一節都比它小。摘要服務的位址或名稱錯了，採用照樣通過，第一份有這種節的文件才失敗：名稱被拒是 `INFERENCE_REQUEST_REJECTED`，連不到是 `ENRICHMENT_INCOMPLETE`。摘要的名稱在 summary
  worker 的啟動 log（`model name sent to summary`）對，採用之後送一份有這種節的文件確認。

## 現場驗證

在公司的環境、從這個 repo 跑的確認，每一項有指令、預期的結果與不對時先看哪裡。指令在 repo 的根目錄、開發環境
（上面「建置、檢查與測試」的 `uv sync --frozen`）建好之後跑。部署的九步在
部署文件第 2 節；admission 這一側的確認在 `kp-admission` 的 README「部署後怎麼測」。

### 拉新版之前

現場改過的檔（例如手改的 worker Dockerfile）先另存，再拉新版：拉下來的版本會蓋掉它們。當天把它們帶回來源的 repo。

```sh
git status --short
git diff HEAD > ../kp-canonicalization-onsite-$(date +%Y%m%d).patch
git format-patch -o ../kp-canonicalization-onsite-$(date +%Y%m%d) <上次拉下來的 commit>..
```

- `git diff HEAD` 存還沒 commit 的修改，`git add` 過的也在內；`git status` 列為 `??` 的檔不在 patch 裡，另外複製出去。
- `git format-patch` 存現場已經 commit 的修改，一個 commit 一個檔。上次拉下來的 commit：每次發布在這個 repo 是一個訊息為
  `kp-canonicalization from data-ingestion <來源的 commit>` 的 commit，來源的 commit 是 `SOURCE.md` 記的那一個；
  `git log --oneline` 裡最上面的這種 commit 就是它。

### 物件儲存

對同一個物件儲存上另開的測試 bucket 跑，不用正式的 bucket；哪個 bucket、誰建、用哪組憑證（探測程式要列出未完成的分段上傳與刪除
物件的權限）在部署文件第 2 節第 1 步。開發機要連得到物件儲存的端點：SIT 的是 ClusterIP 的 Service `kp-sit-s3:9000`，測試環境用
`kubectl -n <平台的 namespace> port-forward svc/kp-sit-s3 <本機 port>:9000`，`KP_S3_ENDPOINT` 設成 `http://127.0.0.1:<本機 port>`
（PROD 不准 port-forward，部署文件第 5 節「開始前先問」）。

```sh
export KP_S3_ENDPOINT=<storage.endpoint> KP_S3_BUCKET=<測試 bucket> AWS_REGION=<storage.region，預設 us-east-1> \
  AWS_ACCESS_KEY_ID=<部署文件第 2 節第 1 步的憑證> AWS_SECRET_ACCESS_KEY=<同一組>
.venv/bin/pytest -m s3 -rs tests/ports/test_object_store_contract.py
.venv/bin/python docs/validation/184/storage_probe.py
```

- 契約測試：`7 passed, 7 deselected`，在測試 bucket 的 `contract-test/` 底下留下物件。bucket 不存在時它建 bucket（要
  `s3:CreateBucket`）。`-m s3` 只選 S3 的那一份，`-rs` 印出每個 skip 的原因：沒設 `KP_S3_ENDPOINT` 時整個檔是 skipped（原因寫 `KP_S3_ENDPOINT not set`）、沒有一個
  passed，就是沒測到；不加 `-m s3` 時沒設的情況看起來像全過。
- 探測程式：以 exit code 0 結束（必要的行為缺一項時是 1），每一行是 `required` 或 `optional`、`ok` 或 `MISSING`（必要的缺了）或 `no`（選用的缺了）。
  它寫在 `probe184/<亂數>/` 底下，跑完自己刪掉；不建 bucket。
- 不對時：`MISSING` 的那一項是物件儲存不支援的行為，這個物件儲存不能用；但那一行看到的是 `403` 時，是憑證少了權限，不是物件儲存
  缺這個行為（探測程式把 S3 的錯誤換成它的 HTTP 狀態碼）。上傳出現 checksum 錯誤時，設
  `AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED` 再跑一次，並記錄下來。`AccessDenied` 是憑證少了權限（部署文件第 2 節第 1 步）。
- 跑完把測試 bucket 刪掉。契約測試留下上千個物件，bucket 不是空的時候刪不掉（`BucketNotEmpty`），所以先清空。下面這一行刪掉那個
  bucket 裡的每個物件、每個未完成的分段上傳，再刪 bucket。**bucket 的名稱要親手填在指令裡，填測試 bucket**：它故意不讀
  `KP_S3_BUCKET`，因為平台自己的設定也叫這個名字，載入了部署的值就會刪到正式的 bucket。

  ```sh
  .venv/bin/python -c 'import boto3, os; b = boto3.resource("s3", endpoint_url=os.environ["KP_S3_ENDPOINT"]).Bucket("<測試 bucket>"); [u.abort() for u in b.multipart_uploads.all()]; b.objects.delete(); b.delete(); print("deleted", b.name)'
  ```

- admission 的契約測試在 `kp-admission` 的 README「部署後怎麼測」，用同一組環境變數；兩邊都跑完再刪 bucket。

### worker 啟動

worker 以 JSON 行寫 log 到 stderr（`kubectl logs <pod>`）。

- 連上 Temporal 並開始 poll：log 有一行 `worker <Processing Profile 版本> build <image tag> on <deployment>.<queue>`（例如
  `worker paper-pdf@1 build <tag> on paper-pdf-1.inference`），印在連上 Temporal 之後、開始 poll 之前。Temporal 那一側：
  `temporal worker deployment describe-version --deployment-name paper-pdf-1 --build-id <tag>` 的 `Task Queues` 列出這個 build
  已經 poll 過的每條 queue（promoter 等的就是這個清單）。`temporal` 的位址與 namespace 先照下面「Temporal」的第一行 `export`，
  沒設時它連 `localhost:7233` 的 `default`。
- vlm、summary 與 d3 worker：log 有一行 `model name sent to <service>: <名稱>`，名稱要是端點接受的（上面「模型端點要提供什麼」）；
  它的 `headers` 列出送的 header 名稱，端點要憑證時要有 `authorization`（或端點要的那個名稱）。
- 以 exit code 2 結束、stderr 寫出原因，不會連 Temporal：orchestration worker 沒有 `KP_ADMISSION_URL`；vlm、summary、d3
  worker 沒有 `KP_<SERVICE>_BASE_URL`；`KP_<SERVICE>_HEADERS` 不是 header 名稱對可列印 ASCII 字串的 JSON 物件；
  `KP_<SERVICE>_MODEL` 前後有空白或有不可列印的字元；`TEMPORAL_DEPLOYMENT_NAME` 是別的版本，或是 image 裡沒有檔的 family
  （image 列在錯的版本底下）；Processing Profile 沒宣告這條 queue（例如 `markdown-1` 的 `d3`）；`KP_CANONICALIZATION_SETTINGS`
  有那個 family 沒有的 key 或不是數字的值。
- 以 exit code 1 結束、印出 traceback：連不到 Temporal（`TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE`）；bucket 還不存在
  （`NoSuchBucket`，第一次同步時 `bucket` Job 完成之前是正常的）；物件儲存不支援 write-once（每個 worker 啟動時在
  `worker-probes/` 寫一個探測物件）。

### Temporal

這一節的 `temporal` 指令在 CLI 1.9.1 跑過。現場的 CLI 要有 `temporal worker deployment`：`temporal worker deployment --help`
印不出說明時，換新版的 CLI。CLI 與兩支程式都從 `TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE` 讀位址與 namespace，連線的方式和平台的角色
相同（部署文件第 1 節）。namespace 不存在時，兩支程式在 stderr 印一行 `namespace <名稱> does not exist at <位址>`；Temporal 在檢查開始前
就拒絕呼叫時（例如沒有權限）印一行 `cannot start in namespace ...` 與它的錯誤。兩種都以 exit code 2 結束，什麼都沒建。`<temporal.address>` 是叢集裡的位址：
開發機連不到時，測試環境用 `kubectl -n <Temporal 的 namespace> port-forward svc/<frontend 的 Service> <本機 port>:7233`，
`TEMPORAL_ADDRESS` 設成 `127.0.0.1:<本機 port>`。

```sh
export TEMPORAL_ADDRESS=<temporal.address> TEMPORAL_NAMESPACE=<temporal.namespace>
temporal worker deployment --help
temporal worker deployment describe-version --deployment-name paper-pdf-1 --build-id <tag> --report-task-queue-stats
temporal task-queue describe --task-queue paper-pdf-1.orchestration
```

- `describe-version --report-task-queue-stats`：這個 build 的每條 queue 的每種 task（`workflow`、`activity`）一列，帶 `ApproximateBacklogCount` 與
  `ApproximateBacklogAge`，排隊中的工作看這裡。`task-queue describe` 對帶版本的 worker 不列 poller，統計只有 `UNVERSIONED` 的那幾列，
  所以不能拿它確認 build 在 poll。兩個指令都不顯示 partition 數；priority 檢查印出它。

**priority 檢查**：Source 交的文件（`normal`）每次都排在 scan 開的重刷與重做（`low`）前面。在平台的 namespace 跑：要驗的是那個
namespace 的 dynamic config（每個 task queue 一個 read 與一個 write partition，部署文件第 2 節「Temporal」）。

```sh
.venv/bin/python -m tools.temporal_checks.priority
```

- 它用自己的 task queue `kp-check-priority-<亂數>-<次>`：8 個 `low` 的 workflow 排隊，一個 Activity slot 被第一個佔著時再交 2 個
  `normal` 的，等它們的 Activity 排進去才放開。預設跑 3 次（`--trials N`），每次印 `normal` 的 Activity 排在第幾個（從 0 數），最後一行：
  `PASS priority: 3 of 3 trials ran every normal Activity first (positions [[1, 2], [2, 1], [1, 2]], ...); listed partitions 1 (follows matching.numTaskqueueWritePartitions); namespace ...`，
  exit code 0。worker 不帶版本，不建 Worker Deployment，promoter 看不到它；跑完刪掉自己的 workflow，刪不掉的寫在 stderr。
- `PASS` 要兩項都成立：每次都照順序，而且 Temporal 為這條 queue 列出的 partition 數是 1。Temporal 只在一個 partition 之內照
  priority 派送，partition 多於一個時有時仍會照順序（本機的 dev server：預設的 4 個 partition 單次 40 次裡 8 次照順序；1 個
  partition 時 40 次都照順序），所以只照順序不算數。列出的數跟著 write partition 的設定（`matching.numTaskqueueWritePartitions`），
  不證明 read partition 也是 1。
- 不對時：`FAIL` 那一行最後寫出哪一項不對。`partitions:`：這個 namespace 沒有套用 partition 的設定（或設定帶了 `taskQueueName`
  的 constraint，不涵蓋這支程式的 queue），請 Temporal 的管理者看那兩個 key。`listed partitions unknown (...)`：Temporal 拒絕了
  列出 partition 的呼叫，這支程式判不了，請管理者直接讀那兩個 key 對這個 namespace 的值；每次的位置仍然印出。兩個 key 只對 namespace 設
  （部署文件第 2 節「Temporal」）時這個數也讀得到：在 Temporal Server 1.32.0 上，帶 `namespace` constraint 設成 1 的 namespace 列出 1、
  通過，同一個 server 上沒有設的 namespace 列出 4、不通過。設定確定是 1 而這裡列出別的數時，記下來帶回來源的 repo。`trials:` 而 `listed partitions 1`：記下印出的位置帶回
  來源的 repo。`stopped: trial <次>: ...`：Temporal 拒絕了一個呼叫，後面是它的錯誤。

**routing 檢查**：promoter 把 Worker Deployment 的 current 換到新 build 之後，Temporal 的 `routingConfigUpdateState` 是
`COMPLETED`（[temporalio/temporal#11842](https://github.com/temporalio/temporal/issues/11842) 回報過它在同一條 queue 跑 workflow 與它的
Activity 時一直停在 `IN_PROGRESS`；orchestration queue 就是這種形狀）。**不在平台的 namespace 跑**：promoter 會退役不在
`profiles` 上的 Worker Deployment，包括這支程式建的。請 Temporal 的管理者另建一個 namespace（下面第一行），給它和平台的
namespace 一樣的 dynamic config；檢查跑完，同一位管理者可以刪掉它（最後一行）：

```sh
temporal operator namespace create --namespace <另一個 namespace>
TEMPORAL_NAMESPACE=<另一個 namespace> .venv/bin/python -m tools.temporal_checks.routing
temporal operator namespace delete --namespace <另一個 namespace> --yes
```

- 它建 Worker Deployment `kp-check-routing-<亂數>`，一條 queue 同時跑 workflow 與 Activity；build `r1` 當 current、跑一個 workflow，
  再起 `r2`、用 promoter 的呼叫把它設成 current，最多等 60 秒讀到 `COMPLETED`，再跑一個 workflow。預期：
  `PASS routing: before the switch ran on r1, after it on r2; current r2, routingConfigUpdateState COMPLETED 1.0 s after the switch; ...`，
  exit code 0。
- 之後它刪掉自己的 workflow、版本與 Worker Deployment。Temporal 要等忘掉版本的 poller（`matching.PollerHistoryTTL`，預設 5 分鐘）才准刪，
  所以整支程式要 5 分鐘以上（本機用預設值的 server：約 5 分鐘）。10 分鐘還刪不掉，或刪的途中出錯、被 Ctrl-C 停下時，它照樣印出
  結果那一行，並在 stderr 寫 `left behind in <namespace>: Worker Deployment <名稱> ...`，列出可能留下的版本與 workflow。
- 之前一次沒刪完留下的 `kp-check-routing-` Worker Deployment，下一次開始時在 stderr 列出它與刪掉它的 `temporal` 指令，照常檢查，
  不自己刪（分不出它是不是另一個正在跑的檢查）。確定沒有別的檢查在跑之後照印出的指令刪；版本要在它的 worker 停了 5 分鐘之後才刪得掉，workflow 已經刪掉時
  `workflow delete` 回 `workflow not found`，不要緊。
- namespace 裡有別的 Worker Deployment 時它什麼都不建，以 exit code 2 結束並列出它們：換一個 namespace。它只看得到 poll 過的：
  平台的 worker 還沒 poll 過時，平台的 namespace 也是空的，檢查會照跑。
- `FAIL` 時那一行寫出哪一項不對：`state:` 是 60 秒內沒讀到 `COMPLETED`（就是 #11842 的情況），記下 server 版本帶回來源的 repo；
  `stopped: <錯誤>` 是量測途中的錯誤（Ctrl-C 是 `stopped: interrupted`），常見的是平台用的身分沒有設 current 的權限。

### 模型端點

用 worker 的 Secret（`inference.<queue>.secret`）裡的 `headers`。`<baseUrl>` 是 `inference.<queue>.baseUrl`。要用到：`kubectl`
（讀得到那個 Secret）、`base64`、`jq`、curl 7.55.0 以上（`-H @-`）。第一行用 `jq` 把 `headers` 的 JSON 換成一行一個 `<名稱>: <值>`，
放進 shell 變數；之後由 `printf` 經 stdin 交給 curl，值不出現在任何 process 的參數裡：`printf` 是 shell 的內建指令。
`inference.<queue>.secret` 是空的（chart 的預設），或 Secret 沒有 `headers` 時，什麼 header 都不帶，拿掉第一行、`printf ... |`
與 `-H @-`。第一行在有 `kubectl` 與 `jq` 的機器上跑；`curl` 那幾行要在連得到端點的地方跑（和 worker 同一個網段）。兩者不是同一台時，
在平台的 namespace 起一個有 `curl` 的 pod，只在那裡跑 `curl` 那幾行：`HEADERS` 在 pod 的 shell 裡用 `read -rs` 一次一行貼上、按
Enter（值不顯示，也不進 shell 的歷史），多個 header 時每一行各讀進一個變數，`printf` 的格式一行一個 `%s\n`。

```sh
HEADERS=$(kubectl -n <平台的 namespace> get secret <inference.<queue>.secret> -o jsonpath='{.data.headers}' | base64 -d \
  | jq -r 'to_entries[] | "\(.key): \(.value)"')
printf '%s\n' "$HEADERS" | curl -fsS "<baseUrl>/models" -H @-
printf '%s\n' "$HEADERS" | curl -sS -o /dev/null -w '%{http_code}\n' -X POST "<baseUrl>/chat/completions" \
  -H @- -H 'content-type: application/json' \
  -d '{"model": "<名稱>", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}'
```

- VLM 與摘要：`/models` 有實作時列出端點接受的名稱，和 worker 啟動 log 的 `model name sent to` 對。第二個指令印出狀態碼：先用那個
  名稱（預期 `200`），再用一個不存在的名稱，例如 `kp-no-such-model`，記下回的狀態碼。worker 把 `429`、`5xx`、連不到與逾時當成服務
  不可用，其他非 2xx 當成請求被拒（`INFERENCE_REQUEST_REJECTED`，上面「模型端點要提供什麼」）。不存在的名稱回 `5xx` 或 `429` 的
  端點，名稱錯了時 worker 當成服務不可用：看到的是退避重送，最後是 `ENRICHMENT_INCOMPLETE`（d3 是 `QUALITY_CHECK_INCOMPLETE`），
  不是 `INFERENCE_REQUEST_REJECTED`。
- d3：`d3-check` 的名稱是 `vllm-sr/d3-mini`（有 `profiles.<版本>.models.d3` 時是那個值）。上面的 body 不是 d3 的請求格式，所以同一個
  body 帶這個名稱與一個不存在的名稱各送一次，兩個狀態碼的差別才是名稱的影響：

  ```sh
  for name in vllm-sr/d3-mini kp-no-such-model; do
    printf '%s\n' "$HEADERS" | curl -sS -o /dev/null -w "$name %{http_code}\n" -X POST "<baseUrl>/v1/systemone" \
      -H @- -H 'content-type: application/json' \
      -d '{"model": "'"$name"'", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}'
  done
  ```

  兩個狀態碼相同時，這個探測分不出名稱，由部署之後的實際結果決定：採用的測試 workflow 被拒時，
  `temporal workflow result --workflow-id <check_id>` 的 `error.metadata.status`（部署文件第 2 節第 6 步）。接受哪個名稱問提供服務的團隊。
- d3 服務的設定，向提供服務的團隊確認並記在部署紀錄：
  - 一次一個 forward、不 batch：`d3-check` 的校準與門檻只在釘住的 revision、BF16、一次一個 forward 下量過。從 vLLM Semantic Router
    的 main 起（它下一個開發版與發布），Engine mode 預設會 batch（[d3-mini 的模型卡](https://huggingface.co/vllm-sr/d3-mini/blob/bd0090dd758d32ba59ef5c749910a8e87fc4391f/README.md)
    的 Serving performance，它列出這兩個引擎參數的名稱）；來源 repo 的驗證用 `--max-num-seqs 1 --batch-window-ms 0` 關掉，
    現場的值以提供服務的團隊確認的為準。
  - dtype：BF16（引擎參數 `--dtype`）。
  - revision：`d3-check` 釘住 `vllm-sr/d3-mini` 的 revision `bd0090dd758d32ba59ef5c749910a8e87fc4391f`
    （`src/kp_canonicalization/methods/d3_check/__init__.py` 的 `REVISION`，每筆結果的 signal 都記它）。部署紀錄寫明服務實際載入的
    revision；不是這一個的服務不用名稱指過去，要換 revision 是新的 `d3-check` 版本與新的 Processing Profile 版本（上面「模型端點要提供什麼」）。

### inference worker 在節點的 CPU 上

inference worker 跑 PDF 的解析（docling），在節點的 CPU 上。

- 跑得過：`application/pdf` 的採用要測試 workflow 是 `complete`，它在 inference worker 上解析一份測試頁，所以 `apply-adoption` 的 log
  有 `application/pdf` 的 `"result": "applied"` 就是解析在這些節點上跑過（部署文件第 2 節第 6 步）。之後第一份真的 PDF 是 `succeeded`。
- 以 exit code 136 結束（pod 一再重啟，`kubectl describe pod <pod>` 的 `Last State` 寫著 `Exit Code: 136`）：記下節點的 CPU 型號
  （測試環境可以 `kubectl exec <pod> -- grep -m1 'model name' /proc/cpuinfo`，不能 exec 時向 Kubernetes 團隊要），以及 image 裡裝的
  torch 與 `uv.lock` 指定的是否相同：

  ```sh
  docker run --rm --entrypoint python <image> -c 'import torch; print(torch.__version__)'
  grep -A1 '^name = "torch"$' uv.lock
  ```

  `uv.lock` 有兩個 torch：Linux 的 image 該裝的是版本帶 `+cpu` 的那一個（`sys_platform != 'darwin'`），另一個是 macOS 的。
  這種結束在公司的節點上發生過一次，那一次裝的不是 `uv.lock` 指定的 torch；當時現場的繞法是給容器設環境變數
  `ONEDNN_MAX_CPU_ISA=AVX`。那不是平台的設定，chart 沒有這個值，也不要加：裝回 `uv.lock` 指定的 torch 之後還會不會發生，
  沒有驗過，把記下的帶回來源的 repo。

## `paper-pdf@1` 的狀態

`src/kp_canonicalization/profiles/README.md` 開頭的 **Not in force yet** 那一段記錄：`paper-pdf@1` 還沒有發布，沒有 tag，
也沒有 release branch；發布它的 pull request 要等 Temporal workflow 上的端到端驗證通過、並由 repo 的擁有者同意才合併。
這個 image 帶著 `src/kp_canonicalization/profiles/paper-pdf@1.yaml` 與 `markdown@1.yaml`，worker 載入 image 裡的這一份；
chart 的範例值採用 `paper-pdf@1` 與 `markdown@1`。另外，`paper-pdf@1.yaml` 與 `markdown@1.yaml` 開頭的註解寫的是：這個目錄裡
在 `dev` 上的檔就是已發布、不可變的。
