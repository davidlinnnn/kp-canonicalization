# kp-canonicalization

Knowledge Platform 的 canonical processing：每個 Processing Profile 版本（`paper-pdf@1`、`markdown@1`）的 processing
worker 與 promoter，image 帶著 Processing Profile 檔與模型權重，執行時不下載任何東西。這個 repo 是發布出來的產物，
不在這裡開發；來源的 commit 記在 `SOURCE.md`。現場改了程式或文件，當天帶回來源的 repo，否則下一次發布會蓋掉它。

**入口在 `kp-admission` repo 的 `README.md`**：三個 repo 的關係、先讀什麼與順序、開發環境只連得到鏡像時怎麼建、
部署後怎麼測（物件儲存的探測程式與契約測試也在那裡）、現場清單。部署步驟在 `kp-admission` 的
`docs/design/knowledge-platform-file-upload.md` 第 6.9 節；chart 在 `knowledge-platform-chart`；端到端流程在
`kp-admission` 的 `docs/validation/510/README.md`。

## 建置、檢查與測試

CI 在 repo 的根目錄做（`uv` 照 `uv.lock` 建 `.venv`，`scripts/check` 用 `.venv/bin` 裡的工具）：

```sh
uv sync --frozen
scripts/check          # ruff check、ruff format --check、docs/validation 的 ruff check --select F,B、pyright
docker build --platform linux/amd64 -t kp-canonicalization:<timestamp> .
```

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

| 指令 | chart 怎麼跑 |
|---|---|
| `kp-canonicalization worker --queue <orchestration\|inference\|vlm\|summary\|d3>` | 每個 Processing Profile 版本、每個 image tag（`builds`）、每條 queue 一個 Deployment；`TEMPORAL_DEPLOYMENT_NAME`（例如 `paper-pdf-1`）決定載入哪個 Processing Profile 檔 |
| `kp-canonicalization promote <profiles.yaml>` | promoter 的 CronJob，每分鐘 |
| `kp-canonicalization profile [PATH]` | 不在 chart 裡：印出 Processing Profile 的每個 method、module digest 與 component |
| `kp-canonicalization start-request START.json [--wait]` | 不在 chart 裡：照 dispatcher 的做法啟動一個 workflow |

worker 的設定（Temporal、物件儲存、回報用的 token、模型端點、`KP_CANONICALIZATION_SETTINGS`）由 chart 從 values 產生，
見指南第 6.9 節「平台的設定」的 worker 那一項與 `src/kp_canonicalization/profiles/README.md` 的 Settings。

## 模型端點要提供什麼

每種服務只有它那一種 worker 連。chart 從 `inference.<queue>.baseUrl` 給 `KP_<QUEUE>_BASE_URL`；它的 Secret 裡選填的
`api-key` 變成 `Authorization: Bearer <key>`，選填的 `headers`（JSON 物件）每一項加到每個請求上，同名的 header 以它為準。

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
  （`deployment`，或送 Processing Profile 檔的名稱時是 `profile`）與 `component`。端點接受哪個名稱：OpenAI 相容的端點有實作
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
  （`ENRICHMENT_INCOMPLETE`、`QUALITY_CHECK_INCOMPLETE`）。VLM 與 d3 在這兩種情況下，採用前的測試 workflow 都不是 `complete`，`apply-adoption` 停在 `check_failed`（指南第 6.9 節
  第 6 步），那個格式的 item 都是 `UNSUPPORTED_FORMAT`：`application/pdf` 的測試頁呼叫 VLM 與 d3（它有一張帶字的圖與一張表），
  `text/markdown` 的呼叫 VLM。
- **採用前的測試不呼叫摘要服務**：`document-summary` 只為 500 字元以上的段落寫句子（`MIN_SECTION_SIZE`），測試頁的段落都比它短。
  摘要服務的位址或名稱錯了，採用照樣通過，第一份有這種段落的文件才失敗：名稱被拒是 `INFERENCE_REQUEST_REJECTED`，連不到是 `ENRICHMENT_INCOMPLETE`。摘要的名稱在 summary
  worker 的啟動 log（`model name sent to summary`）對，採用之後送一份有 500 字元以上段落的文件確認。

## `paper-pdf@1` 的狀態

`src/kp_canonicalization/profiles/README.md` 開頭的 **Not in force yet** 那一段記錄：`paper-pdf@1` 還沒有發布，沒有 tag，
也沒有 release branch；發布它的 pull request 要等 Temporal workflow 上的端到端驗證通過、並由 repo 的擁有者同意才合併。
這個 image 帶著 `src/kp_canonicalization/profiles/paper-pdf@1.yaml` 與 `markdown@1.yaml`，worker 載入 image 裡的這一份；
chart 的範例值採用 `paper-pdf@1` 與 `markdown@1`。另外，`paper-pdf@1.yaml` 與 `markdown@1.yaml` 開頭的註解寫的是：這個目錄裡
在 `dev` 上的檔就是已發布、不可變的。
