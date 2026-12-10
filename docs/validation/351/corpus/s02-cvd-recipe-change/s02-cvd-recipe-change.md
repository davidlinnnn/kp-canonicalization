# 薄膜沉積 Recipe 變更管理程序

文件編號：PRC-CVD-0021　版次：3　權責單位：薄膜模組製程課

## 1. 目的

規範化學氣相沉積（CVD）Recipe 之變更申請、驗證、簽核與生效流程，避免未經驗證之參數進入量產。

## 2. 變更類別

<table>
  <thead>
    <tr><th rowspan="2">類別</th><th rowspan="2">定義</th><th colspan="3">必要驗證</th><th rowspan="2">簽核層級</th></tr>
    <tr><th>DOE</th><th>厚度 / 均勻度</th><th>試產批</th></tr>
  </thead>
  <tbody>
    <tr><td>Class A</td><td>氣體種類、膜層結構變更</td><td>需要</td><td>需要</td><td>3 批</td><td rowspan="2">模組主管、品保、整合</td></tr>
    <tr><td>Class B</td><td>參數調整超過 ±5 %</td><td>需要</td><td>需要</td><td>2 批</td></tr>
    <tr><td>Class C</td><td>參數調整在 ±5 % 以內</td><td colspan="2">僅厚度 / 均勻度</td><td>1 批</td><td>製程負責人</td></tr>
  </tbody>
</table>

## 3. 流程

下圖為氧化層沉積的流程，變更的參數須標示在對應站點。

![CVD 氧化層流程](assets/process-flow.svg)

1. 於 Recipe 管理系統建立新版本草稿，標示變更的步驟與參數。

   ![Recipe 編輯畫面](assets/recipe-editor.png)

2. 填寫變更申請單，附 DOE 與試產資料。

   ![變更申請單](assets/change-request-form.png)

3. 依類別送簽核，簽核狀態可在 Approvals 頁查詢。

   ![簽核清單](assets/approval-list-en.png)

<p align="center"><img src="assets/sign-flow.png" alt="簽核流程" width="600"></p>

## 4. 驗證方法

### 4.1 沉積速率

沉積速率以下式估算，變更 RF 功率或壓力後須以實測厚度回推 $k_0$：

$$
R_{dep} = k_0 * P^{\alpha} * \exp\left(-\frac{E_a}{k_B * T}\right)
$$

簡化為固定溫度時寫成 $$R = k*P*t$$，$t$ 為沉積時間。

其中 $P$ 為 RF 功率、$T$ 為基座溫度，$\alpha$ 與 $E_a$ 由 DOE 擬合。

### 4.2 厚度均勻度

九點厚度之均勻度以 (max − min) / (2 × mean) 計算，需小於 1.5 %。

![九點厚度比較](assets/thickness-uniformity.png)

膜層位置如下（未依比例）：

![膜層結構示意](assets/film-stack.png)

## 5. 主沉積 Recipe 對照（CVD-OX-450，示意值）

<table>
  <tr><th rowspan="2">Step</th><th rowspan="2">名稱</th><th rowspan="2">時間 (s)</th><th rowspan="2">壓力 (Torr)</th><th colspan="2">RF (W)</th><th colspan="3">氣體 (sccm)</th><th rowspan="2">溫度 (°C)</th></tr>
  <tr><th>v7</th><th>v8</th><th>SiH4</th><th>N2O</th><th>He</th></tr>
  <tr><td>1</td><td>Stabilize</td><td>20</td><td>2.4</td><td colspan="2">0</td><td>0</td><td>1500</td><td>2000</td><td rowspan="5">400</td></tr>
  <tr><td>2</td><td>Pre-coat</td><td>15</td><td>2.4</td><td colspan="2">320</td><td>180</td><td>1500</td><td>2000</td></tr>
  <tr><td>3</td><td>Main dep</td><td>62</td><td>2.6</td><td>350</td><td>380</td><td>210</td><td>1800</td><td>2000</td></tr>
  <tr><td>4</td><td>Purge</td><td>10</td><td>2.4</td><td colspan="2">0</td><td>0</td><td>0</td><td>3000</td></tr>
  <tr><td>5</td><td>Pump</td><td>8</td><td>base</td><td colspan="2">0</td><td>0</td><td>0</td><td>0</td></tr>
</table>

## 6. 生效與追蹤

<details>
<summary>生效後 30 天追蹤項目</summary>

- 每日厚度 SPC 無異常警報
- 缺陷密度不高於變更前四週平均
- 電性測試無偏移

</details>

生效後如發現異常，立即回復前一版本 Recipe，並開立異常報告。
