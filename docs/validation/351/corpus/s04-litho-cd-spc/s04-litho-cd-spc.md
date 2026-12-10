# 黃光 CD 量測與 SPC 管制作業標準

文件編號：SOP-LI-0208　版次：4　權責單位：黃光模組製程課

## 1. 目的

規範黃光製程關鍵尺寸（CD）與疊對（overlay）之量測、SPC 管制與超規處置（OCAP）。

> 注意：本標準之規格值與 Recipe 參數皆為示意，僅供訓練與系統測試使用。
>
> 量產判定以產品規格書與當月有效之管制界限為準；兩者不一致時，以較嚴者為準。

## 2. CD 規格

各層 CD 規格如下（由規格系統截圖）：

![CD 規格表](assets/cd-spec-table.png)

## 3. 量測

1. CD-SEM 依 Recipe 自動量測，每片 13 點。

   ![CD-SEM 量測畫面](assets/cdsem-screen-en.png)

2. 量測影像需確認線條邊緣清楚、無充電效應。

   ![線寬 / 間距俯視影像](assets/line-space-topdown.jpg)

3. 參考外部量測準則（需連網）：

   ![量測準則示意](https://example.com/metrology/cd-guideline.png)

## 4. 曝光 Recipe（示意值）

| Layer | 光阻 | 膜厚 (nm) | 劑量 (mJ/cm²) | 焦距 (µm) | NA | 照明 | 曝後烤 (°C / s) | 顯影 (s) |
|---|---|---:|---:|---:|---:|---|---|---:|
| Poly | PR-A | 90 | 28.5 | -0.04 | 1.20 | Dipole | 105 / 60 | 30 |
| M1 | PR-B | 100 | 31.0 | -0.02 | 1.20 | Annular | 100 / 60 | 30 |
| Via1 | PR-C | 120 | 42.0 | 0.00 | 1.10 | Quadrupole | 110 / 60 | 45 |
| M2 | PR-B | 100 | 32.5 | -0.03 | 1.20 | Annular | 100 / 60 | 30 |
| Via2 | PR-C | 120 | 43.0 | 0.01 | 1.10 | Quadrupole | 110 / 60 | 45 |
| M3 | PR-D | 130 | 25.0 | 0.02 | 0.93 | Conventional | 95 / 90 | 60 |

## 5. SPC 管制

### 5.1 X-bar 管制圖

![CD X-bar 管制圖](assets/xbar-chart.png)

判定規則：單點超出 UCL / LCL，或連續 7 點落在中心線同一側，即觸發警報。

![SPC 警報](assets/spc-alarm.png)

### 5.2 CD 分佈

![CD 分佈](assets/cd-histogram.png)

### 5.3 疊對

![疊對誤差](assets/overlay-scatter.png)

## 6. OCAP

1. 收到 SPC 警報後 30 分鐘內開立 OCAP。
2. 重測同片 13 點；若仍超規，Hold 批次。
3. 檢查曝光機焦距與劑量監控片結果，必要時重工（rework）。
