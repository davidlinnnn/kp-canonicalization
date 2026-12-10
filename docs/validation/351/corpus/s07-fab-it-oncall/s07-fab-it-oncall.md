---
title: 廠務 IT 系統監控與 On-call 交接
team: 平台維運組
review: 2026-11-15
---

# 廠務 IT 系統監控與 On-call 交接

本文件說明製造相關 IT 系統（EAP、MES、資料平台）的監控方式與值班交接流程。

## 系統架構

![廠務 IT 系統架構](assets/architecture.png "簡化架構圖")

機台事件經 EAP 閘道進入訊息佇列，再由 MES 與資料平台消費。佇列積壓是最常見的值班事件。

## 監控

### 服務總覽

![Service Overview](assets/monitoring-dashboard-en.png)

| 指標 | 警戒 | 嚴重 | 查看位置 |
|---|---|---|---|
| MES API p95 | > 150 ms | > 300 ms | Service Overview |
| EAP 錯誤率 | > 0.5 % | > 2 % | EAP 面板 |
| 佇列積壓 | > 500 | > 1000 | Queue 面板 |
| DB 連線數 | > 400 | > 480 | DB 面板 |

### 延遲與積壓趨勢

![MES API 延遲 p95](assets/latency-p95.png)

![EAP 佇列積壓](assets/queue-backlog.png)

## 處理佇列積壓

!!! warning "擴充前先確認"
    擴充 consumer 前，先確認資料庫連線數低於 400，否則會讓積壓更嚴重。

1. 確認 consumer 數量與狀態。
2. 擴充 consumer：

   ```sh
   kubectl -n eap scale deploy eap-consumer --replicas=6
   ```

   ![kubectl 擴充 consumer](assets/kubectl-terminal-en.png)

3. 觀察積壓在 30 分鐘內下降；未下降則升級至應用程式負責人。

## 交接

每班結束前在值班系統填寫交接，未結事件需寫明下一步與負責人。

![On-call 交接](assets/oncall-handoff.png)

## 事件回顧

近 30 天事件原因分佈如下，應用程式與設定變更合計過半，下季優先改善變更流程。

![事件原因](assets/incident-causes.png)

<div class="note">
<strong>提醒：</strong>交接時請附上相關面板連結，不要只貼截圖。
</div>
