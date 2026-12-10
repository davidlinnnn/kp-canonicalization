---
title: 乾式蝕刻機台日常點檢作業標準
doc_no: SOP-ET-0107
version: 5
owner: 蝕刻模組設備課
effective: 2026-11-01
---

# 乾式蝕刻機台日常點檢作業標準

## 1. 目的

規範乾式蝕刻機台（ET 系列）每日開機與交接班時的點檢項目、判定標準與異常處置，確保機台在投片前處於可生產狀態[^1]。

## 2. 適用範圍

本標準適用於蝕刻區所有 ET 系列機台之 Chamber A、B、C 與 Load Lock。工程試片與監控片（monitor wafer）之點檢亦依本標準辦理。

## 3. 權責

- **設備工程師**：執行點檢、記錄結果，判定異常時開立維修單。
- **製程工程師**：確認 Recipe 版本與監控片結果。
- **值班主管**：簽核點檢紀錄，決定是否停機。

## 4. 點檢步驟

1. 於設備自動化系統開啟機台主畫面，確認各 Chamber 狀態與目前 Recipe。

   ![ET-03 主畫面](assets/etch-main-screen.png)

2. 進入 Chamber 即時參數頁，逐項比對設定值與實際值，超出容許範圍者以紅字顯示。

   ![Chamber A 即時參數](assets/chamber-status-en.png "Chamber A live parameters")

3. 執行洩漏率測試，結果需小於 2.0 mTorr/min。

   ![洩漏率測試結果](assets/leak-check-dialog.png)

4. 投入監控片執行顆粒檢查（particle check），新增顆粒數依下表判定。

   ![顆粒檢查結果](assets/particle-result-en.png)

5. 將結果填入點檢表並送值班主管簽核。

## 5. 點檢表

| 項目 | 標準 | Chamber A | Chamber B | Chamber C |
|---|---|:---:|:---:|:---:|
| 基準壓力 | ≤ 0.5 mTorr | ![OK](assets/ok.png) | ![OK](assets/ok.png) | ![NG](assets/ng.png) |
| 洩漏率 | ≤ 2.0 mTorr/min | ![OK](assets/ok.png) | ![OK](assets/ok.png) | — |
| He backside | 8.0 ± 1.0 Torr | ![NG](assets/ng.png) | ![OK](assets/ok.png) | — |
| 顆粒新增數 (≥ 0.06 µm) | ≤ 25 | ![OK](assets/ok.png) | ![OK](assets/ok.png) | — |

Chamber C 目前為 PM 狀態，僅檢查基準壓力。

## 6. 標準 Recipe 參數（ETX-OX-210，示意值）

下表為氧化層蝕刻 Recipe 的步驟參數，點檢時以第 3、4 步的設定值比對即時參數。

| Step | 名稱 | 時間 (s) | 壓力 (mTorr) | Source RF (W) | Bias RF (W) | CF4 (sccm) | CHF3 (sccm) | O2 (sccm) | Ar (sccm) | ESC 溫度 (°C) | Endpoint |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | Gas stabilize | 15 | 15 | 0 | 0 | 40 | 20 | 0 | 100 | 40 | — |
| 2 | Strike | 3 | 15 | 400 | 0 | 40 | 20 | 0 | 100 | 40 | — |
| 3 | BARC open | 25 | 10 | 600 | 80 | 60 | 0 | 8 | 80 | 40 | OES 483 nm |
| 4 | Main etch | 70 | 15 | 800 | 150 | 30 | 45 | 0 | 150 | 40 | OES 440 nm |
| 5 | Over etch | 20 | 20 | 700 | 120 | 20 | 50 | 0 | 150 | 40 | Time |
| 6 | Pump | 5 | base | 0 | 0 | 0 | 0 | 0 | 0 | 40 | — |
| 7 | Ash stabilize | 10 | 60 | 0 | 0 | 0 | 0 | 300 | 0 | 40 | — |
| 8 | In-situ ash | 30 | 60 | 1000 | 0 | 0 | 0 | 300 | 0 | 40 | Time |
| 9 | Pump | 5 | base | 0 | 0 | 0 | 0 | 0 | 0 | 40 | — |
| 10 | Dechuck | 8 | 50 | 200 | 0 | 0 | 0 | 0 | 200 | 40 | — |
| 11 | Season (dummy) | 60 | 15 | 800 | 150 | 30 | 45 | 0 | 150 | 40 | Time |
| 12 | Chamber clean | 120 | 80 | 1200 | 0 | 80 | 0 | 200 | 0 | 40 | OES 777 nm |
| 13 | Purge | 20 | 100 | 0 | 0 | 0 | 0 | 0 | 500 | 40 | — |
| 14 | Pump | 10 | base | 0 | 0 | 0 | 0 | 0 | 0 | 40 | — |

## 7. 趨勢監控

洩漏率每日記錄於趨勢圖，連續三天上升或高於警戒值 1.5 mTorr/min 時，需提前安排 PM。

![Chamber A 洩漏率趨勢](assets/leak-rate-trend.png)

## 8. 異常處置

- 任一項目判定 NG：機台狀態設為 DOWN，開立維修單，並依「機台異常處理 runbook」處置。
- 顆粒超規：重測一次；仍超規則執行 chamber clean 後重測[^2]。

[^1]: 本標準之數值皆為示意，實際值以各機台規格書為準。
[^2]: 重測需使用新的監控片，不得重複使用已量測過的片子。
