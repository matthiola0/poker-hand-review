# GTO 翻前圖表資料

本目錄存放翻前 GTO 範圍表資料檔（JSON），供 `preflop_charts.lookup()` 載入。

## 檔案命名
`<action>_<hero_pos>[_vs_<vs_pos>]_<stack_bucket>.json`
例如 `rfi_BTN_20bb.json`、`vs_rfi_BB_vs_BTN_40bb.json`、`vs_limp_BB_vs_SB_30bb.json`。
檔名使用列舉名稱 `UTG1`，畫面與報告的位置顯示 `UTG+1`。

## 資料格式
```json
{
  "meta": { "source": "...", "version": "...", "format": "8-max MTT ante", "source_type": "mtt_chart" },
  "actions": { "AA": { "raise": 0.21, "call": 0.79 }, "72o": { "fold": 1.0 } },
  "freqs":   { "AA": 1.0, "72o": 0.0 }
}
```
- `actions`：範圍鍵 -> 四動作頻率（`raise` / `allin` / `call` / `fold`）。引擎據此區分
  raise vs call vs allin 來評分；任一頻率 ≥ 0.05 的動作視為 GTO 混合策略的一部分（不扣分）。
- `freqs`：範圍鍵 -> 進入頻率（= 1 − fold），與舊單頻率模型相容；`actions` 缺漏時退回此欄。
- `meta.source_type`：`mtt_chart`（本專案 MTT 圖）/ `solver_chart`（外部 solver）/ 預設視為 solver。

## 來源與版本（預設：MTT）
- 預設翻前範圍為 **8-max MTT** 圖，由 `tools/import_mtt_preflop_charts.py` 從
  `gto-preflop/mtt/8max/charts/` 的範圍資料匯入，含完整四動作頻率。
- 各決策以 Hero 和當前加注者或跛入者的起手籌碼較小值查表。尚無人入池時，
  以仍在局中的最深對手為上限。選用最接近的深度，距離相同取較淺者。
- 防守加注的圖表沿用相容檔名。實際深度見 `source_stack_bb`，對照為
  `push_fold←10bb`、`15bb←15bb`、`20bb←20bb`、`25bb←30bb`、`40bb←50bb`、`60bb+←100bb`。
- 桶內位置別名：早位 open（UTG/UTG1/MP）共用 MP 圖；中位（HJ/CO）共用 CO 圖；
  3bettor IP（CO/BTN）共用 BTN 圖；3bettor blind（SB/BB）共用 BB 圖。
- 一般加注與 3-bet 防守缺表時沿用內建近似範圍。單一進入頻率無法評估 Hero 的全押。
- 面對全押、4-bet 以上、多人行動或無對應圖表的跛入，以及圖表含不合法動作時，
  標記 `unknown` 與 `ev_loss_kind=unavailable`，不列入已評分決策。
- 用 `python tools/import_mtt_preflop_charts.py` 重新匯入。舊 RFI 別名檔保留供直接查詢。

## 涵蓋範圍
- RFI 各位置有 3、5、8、10、12、15、17、20、22、26、30、35、40、50、70、100 BB。
- vs RFI 與 BB 對單一 SB limp 有 10、15、20、30、50、100 BB。BB 免費看牌時，
  來源表的 `call` 代表 `check`，不會產生跟注或棄牌建議。
- vs 3-bet 有 30、50、100 BB。20 BB 以下的非全押 3-bet 沿用內建近似範圍。
