# 部署新版 Processing Profile

發布前先讀[升級流程說明](https://example.com/upgrade)。

## 步驟

1. 建立 release 分支。
2. 部署 worker：
   1. 更新映像檔標籤。
   2. 確認新 build 開始輪詢：

      ```bash
      temporal worker deployment describe --name kp
      ```

3. 切換路由，觀察十分鐘。

![路由切換示意](assets/routing.png "切換前後")

## 檢查項目

| 項目 | 期望值 | 說明 |
|---|---|---|
| 輪詢佇列數 | 5 | 每個佇列都要有 poller |
| 失敗率 | < 1% | 看 **十分鐘** 平均 |

> 注意：舊 build 在排空前不可刪除。
