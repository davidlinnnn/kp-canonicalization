批次 Hold / Release 作業標準
============================

文件編號：SOP-MFG-0412　版次：6　權責單位：生產管制課

目的
----

規範製造執行系統（MES）中批次 Hold 與 Release 的時機、權責與紀錄方式。

## 1. 批次流程與 Hold 點

批次在每個模組的流程如下，缺陷檢測超規時於該站 Hold：

![批次流程](assets/lot-route.png)

## 2. Hold 代碼

<table>
  <tr><th>代碼</th><th>說明</th><th>負責單位</th><th>Release 權限</th></tr>
  <tr><td>EQ-ALM</td><td>機台警報導致中斷</td><td rowspan="2">設備工程</td><td rowspan="2">設備工程師 + 品保</td></tr>
  <tr><td>EQ-PM</td><td>機台 PM 期間在站批次</td></tr>
  <tr><td>QA-DEF</td><td>缺陷檢測超規</td><td rowspan="2">良率工程</td><td>品保</td></tr>
  <tr><td>QA-SPC</td><td>SPC 超規</td><td>品保 + 製程工程師</td></tr>
  <tr><td>ENG-EXP</td><td colspan="2">工程實驗批，依實驗計畫</td><td>實驗負責人</td></tr>
</table>

## 3. Hold 作業

1. 以批號查詢批次目前站點與狀態。

   ![批次查詢](assets/lot-query.png)

2. 選擇 Hold 代碼、填寫原因與負責單位後確認。

   ![Hold 批次](assets/hold-dialog.png)

## 4. Release 作業

1. 負責單位完成處置，於 Release Approval 逐項勾選。

   ![Release 簽核](assets/release-approval-en.png)

2. 品保確認後 Release，系統自動記錄歷程：

   ![批次歷程](assets/lot-history.png)

## 5. 時限

| Hold 代碼 | 處置時限 | 逾時升級 |
|---|---|---|
| EQ-ALM | 4 小時 | 模組主管 |
| QA-DEF | 8 小時 | 良率主管 |
| QA-SPC | 4 小時 | 製程主管 |
| ENG-EXP | 依實驗計畫 | — |

---

<!-- 下一版將加入分批（split）規則 -->

逾時未處置之批次，每日 08:00 由系統寄送清單給各單位主管。
