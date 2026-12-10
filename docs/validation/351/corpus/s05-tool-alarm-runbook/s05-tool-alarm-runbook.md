# 機台異常處理 Runbook

適用：所有生產機台之 Critical 與 Warning 警報。值班設備工程師依本文件處理。

## 處理流程總覽

![Critical 警報處理流程](assets/alarm-flowchart.png)

## 步驟

1. 在設備監控系統的警報清單確認警報碼、機台與等級。

   ![警報清單](assets/alarm-list.png)

2. 確認機台狀態：
   - 已自動停機：直接進行第 3 步。
   - 未停機：
     1. 於機台端按下 Pause。
     2. 在系統將狀態設為 DOWN，原因選「ALARM」。
3. 查看 EAP 日誌，確認中斷的晶圓與步驟：

   ```bash
   tail -n 12 /var/log/eap/et03.log
   eapctl status ET-03
   ```

   ![EAP 日誌](assets/terminal-log-en.png)

4. 確認同區機台狀態，評估產能影響：

   ![Etch 區機台狀態](assets/equipment-state-en.png)

5. 15 分鐘內無法排除時，開立維修單並通知主管。~~舊版規定為 30 分鐘。~~

   ![新增維修單](assets/maintenance-ticket.png)

## 常見警報碼

| 警報碼 | 說明 | 初步處置 | 可否自行復機 |
|---|---|---|---|
| A2107 | He backside 壓力超出範圍 | 檢查 ESC 表面、O-ring | 否 |
| A1120 | 真空閥位置不符 | 確認閥位感測器、重新初始化 | 是（一次） |
| W0331 | RF 反射功率偏高 | 檢查匹配器設定 | 是 |
| W0710 | 研磨墊壽命低 | 排程更換 | 是 |

## 復機檢查

- [ ] 警報已清除且 10 分鐘內未再出現
- [ ] 洩漏率與基準壓力符合日常點檢標準
- [ ] 監控片結果通過
- [ ] 中斷晶圓已完成判定（重工、報廢或續做）

## 統計

上週各機台警報數如下，ET-03 的 Critical 警報偏多，已列入本週檢討。

![上週警報數](assets/alarm-count-by-tool.png)

    註：本 runbook 之警報碼與數值皆為示意。
