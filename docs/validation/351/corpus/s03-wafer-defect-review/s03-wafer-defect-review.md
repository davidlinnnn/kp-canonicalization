# 晶圓缺陷檢測與 Wafer Map 判讀作業標準

| 文件編號 | 版次 | 權責單位 |
|---|---|---|
| SOP-YD-0315 | 2 | 良率工程課 |

## 1. 目的

說明線上缺陷檢測後之 wafer map 判讀、缺陷複檢（review）與分類方式，使各班判讀結果一致。

## 2. Wafer map 圖例

點選圖例可開啟原圖：

[![Wafer map 圖例](assets/wafermap-legend.png)](assets/wafermap-legend.png)

## 3. 常見分佈型態

### 3.1 中心聚集（center cluster）

失效晶粒集中於晶圓中心，常見原因為沉積或 CMP 中心偏厚、或吸盤中心污染。

![中心聚集 wafer map](assets/wafermap-center.png)

### 3.2 邊緣環狀（edge ring）

失效晶粒集中於外圈，常見原因為邊緣蝕刻速率偏高或光阻邊緣去除（EBR）異常。

![邊緣環狀 wafer map](assets/wafermap-edge.png)

### 3.3 刮痕（scratch）

失效晶粒呈直線或弧線排列，多為傳送或 CMP 刮傷。

![刮痕 wafer map](assets/wafermap-scratch.png)

## ![缺陷](assets/icon-defect.png) 4. 缺陷分類

1. 於 Review Station 逐顆檢視自動分類結果。

   ![Review Station](assets/review-station-en.png)

2. 自動分類信心低於 0.9 者，需人工確認分類。

   ![人工分類](assets/classify-dialog.png)

### 4.1 典型 SEM 影像

| 類別 | 特徵 | 影像 |
|---|---|---|
| Particle | 表面隆起、邊界模糊 | 見下圖左 |
| Bridge | 相鄰線條間連接 | 見下圖右 |

![顆粒缺陷 SEM 影像](assets/sem-particle.jpg) ![線路橋接 SEM 影像](assets/sem-bridge.jpg)

## 5. 統計與追蹤

每週彙整缺陷類別 Pareto，前三大類別需提出改善對策。

![缺陷 Pareto](assets/defect-pareto.png)

缺陷密度（D0）趨勢如下，Line 1 於 W44–W45 上升，對應 3.1 的中心聚集事件：

![缺陷密度趨勢](assets/defect-density-trend.png)

回顧該事件的 wafer map：

![中心聚集 wafer map（回顧）](assets/wafermap-center.png)

## 6. 判定與處置

- 同一批次有 2 片以上出現相同分佈型態：Hold 批次並通知模組工程師。
- 刮痕型態：檢查傳送手臂與 CMP 研磨墊。
- 數值與型態皆為示意，判定門檻以各產品規格為準。
