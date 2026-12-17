# Hand history

## English

1. Download and extract the project. Install Python 3.11+ with Python on PATH. On Windows double-click **Start-Review.cmd**. Keep the terminal open. First use downloads the dependencies. Open http://127.0.0.1:8775/ in your browser. For macOS or Linux follow the [CLI instructions](../README.md).
2. Select **Hand history**, select only `sample.txt`, then **Analyze selected**. Click a hand to review your decisions. Choose **Equity** for local estimates. An external solver is optional.
3. Export complete tournament hands from PokerCraft, extract the ZIP, then use **Load txt / json** for a one-time review. For repeat use, copy your own TXT files into `data/` and reopen **Hand history**. Exclude the sample when analyzing your games. A results summary alone does not contain the actions.
4. Standalone users should select one tournament format at a time and avoid overlapping exports. With a configured shared index, the picker separates Bounty and Regular and prevents mixing them. Direct file selection bypasses the index.

The default server listens on loopback. Reports in `data/analyzed/` may contain cards, names and identifiers. Keep the files and cache private. This project does not sign in to Drive or upload files. External sync tools and solver adapters have their own data policies.

## 繁體中文

1. 安裝 Python 3.11 以上並加入 PATH，下載並解壓專案，雙擊 **Start-Review.cmd**。首次需要網路安裝套件。保留視窗並開啟 http://127.0.0.1:8775/ 。
2. 點「歷史牌譜」，只勾選 `sample.txt` 並分析。點選一手即可看各次決策。使用 Equity 可在本機估算，無需購買解算器。
3. 從 PokerCraft 匯出錦標賽完整牌譜，先解壓 ZIP。單次檢討可用「載入 txt / json」。長期使用可把 TXT 放在 `data/`，再開啟「歷史牌譜」。看自己的牌時取消勾選範例，避免重疊檔案。賽事結果摘要缺少行動紀錄。
4. 單機版請分開選賞金賽和非賞金賽。接上共用索引時，選單會分賽制並阻止混選。直接開檔不會寫入索引。

預設僅限本機。原檔及 `data/analyzed/` 快取可能包含暱稱、底牌與識別碼，請勿提交到公開專案。覆盤程式本身不登入雲端或上傳牌譜。另設同步工具或解算器時請自行確認資料流向。

## 简体中文

安装 Python 3.11 以上并加入 PATH。解压后双击 **Start-Review.cmd**，首次联网安装依赖，保留窗口并打开 http://127.0.0.1:8775/ 。点击 **Hand history**，只勾选 `sample.txt` 进行分析。使用 Equity 可本地估算。

从 PokerCraft 导出完整锦标赛牌谱，解压后用 **Load txt / json** 打开 TXT。也可以把 TXT 放在 `data/`，重新打开历史牌谱。分析自己的牌时不要选示例、重复牌谱或赛事摘要。单机模式请分开选择赏金赛与非赏金赛。接入共享索引后可以切换赛制。直接打开文件不会更新索引。

原始牌谱和 `data/analyzed/` 缓存可能含有昵称、底牌和标识符，请勿公开。程序默认在本机运行，不主动上传数据。

## Optional local index

An external importer can opt in by writing the absolute path of a trusted local folder to `data/shared-history.path`. That folder contains `index.json`, a JSON object keyed by file name, and `review/` with the matching UTF-8 TXT files. Each name is the format (`bounty` or `regular`), numeric tournament ID and first 16 lowercase hex digits of the content SHA-256, joined by hyphens, followed by `.txt`. The importer must deduplicate by hand ID and classify before publishing the index. Use `python tools/refresh_history.py` in the project environment to prepare caches. To return to standalone mode, rename the local marker to `shared-history.path.disabled` and reopen the picker.
