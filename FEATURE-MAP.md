# Shoin 機能地図（FEATURE-MAP）

この文書は、曖昧なバグ報告を受けたエージェントが自力で該当機能へ辿り、再現できるようにするための地図である。
記載は現行コード（`shoin/`・`shoin/static/`・`shoin/cli.py`・`shoin/server.py`、version 0.2.750）の実測に基づく。コードに存在しない機能は載せていない。
2026-12-10 に現行 main で再実測して改訂した（`qa.degraded_context()` への改名追随、`source refresh --reextract`、URL 検証の名前付き特殊レンジ、Office/EPUB 抽出カバレッジの拡張を反映）。地図が引用する識別子の実在は `tests/test_feature_map.py` が固定する。

**現行の約束（地図の前提）**
- Shoin は単一ユーザー・ローカル専用。Web サーバーは loopback（`127.0.0.1` / `::1`）にだけ bind し、認証・クラウド同期・マルチユーザーはない。
- 永続化は SQLite（既定 `~/.local/share/shoin/shoin.sqlite3`）。CLI の最上位 `--db` で別 DB を指定できる。
- LLM と embedding は外部プロセスの OpenAI 互換 API（既定 `http://localhost:11434/v1`）に委譲する。LLM が落ちていても検索-only へ退化し、引用検証と retrieval は動く。
- 回答と Studio 出力は `[S1]` 形式で引用し、`citation.py` が機械検証する。S番号は質問ごとの retrieval 順位であり、恒久的な source id ではない。
- サーバー側ファイル読取は CLI 専用。HTTP API の新規取込は URL かアップロードだけで、任意サーバーパスを読ませる経路はない。
- Web UI は利用者向けの主経路だが全機能ではない。重み付け、metadata、複製・統合、tree import、trash、vacuum、暗号化などは CLI/API 側に存在する。

**見方**
- 「到達方法」は、画面ならタブ・ボタン・ダイアログ、CLI なら実行するサブコマンド、API なら HTTP メソッドとパス。
- 「識別子」は DOM 要素 id（先頭が `#` の表記）、JS 関数名、Python 関数名、ハンドラ名、モジュールパス。動的に作られる UI 部品はクラス名も併記する。
- UI の静的要素は `shoin/static/index.html`、画面動作は `shoin/static/app.js`、HTTP ルーティングは `shoin/server.py` の `_Handler._ROUTES` にある。
- CLI の構文は `shoin/cli.py` `_build_parser()`、各コマンドの振る舞いは同名または対応する `_cmd_*` 関数にある。

---

## 1. 画面（Web UI）と到達方法

起動は `shoin serve`（実装 `shoin.cli:main` → `shoin.server:serve`）。既定 URL は `http://127.0.0.1:7440/`。静的資産は `/`（`index.html`）、`/static/app.js`、`/static/style.css`、ユーザーテーマ `/api/theme.css`。

### 1.1 画面骨格

| 画面・領域 | 到達方法 | 識別子 |
|---|---|---|
| ヘッダー | 全画面共通 | `#nbTitle`、LLM 状態 `#lamp`/`#lampText`、横断検索 `#globalSearchOpen`、言語切替 `#langBtn` |
| オフライン/ヘルス表示 | `/api/health` 定期確認で自動更新 | `#banner`、`#lamp`/`#lampText`、JS `health()`（20秒周期） |
| 言語切替 | ヘッダー右端の言語ボタン | `#langBtn`、JS `applyI18n()`、`shoin.lang` localStorage。日本語/英語を切替 |
| 資料タブ | タブ列の「資料」 | `#tabSrc` / `#paneSrc` |
| 対話タブ | タブ列の「対話」（初期表示） | `#tabChat` / `#paneChat` |
| 書斎タブ | タブ列の「書斎」 | `#tabStudio` / `#paneStudio` |
| ソースビューア | 資料行・引用チップ・検索結果を開く | `#viewer` / `#viewerTitle` / `#viewerText` / `#viewerClose` |
| 横断検索ダイアログ | ヘッダー「横断検索」 | `#globalSearch` / `#globalSearchInput` / `#globalSearchResults` |
| トースト | 各操作の成功・失敗時 | `#toast`、JS `toast()` |

タブ切替は `selectTab()`。API 呼び出しの共通入口は `api()` と `jpost()`。初期化は `health()`（20秒周期）と `loadNotebooks()`。

### 1.2 資料ペイン（`#paneSrc`）

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| 書院一覧 | 資料タブ左側に自動表示 | `#nbList`、JS `loadNotebooks()` |
| 書院選択 | 一覧行をクリック／Enter／Space | 動的 `li`、JS `openNotebook()` |
| 書院作成 | 「新しい書院の名前」へ入力して作成 | `#nbForm` / `#nbName`、API `POST /api/notebooks` |
| 書院改名 | 一覧行の `✎`、prompt で入力 | 動的 `.ren`、API `PATCH /api/notebooks/{id}` |
| 書院削除 | 一覧行の `×`、confirm | 動的 `.ren.del`、API `DELETE /api/notebooks/{id}` |
| 書院一覧の追加ページ | 件数超過時の「さらに」ボタン | 動的 `.src-more`、API `GET /api/notebooks?offset=` |
| ソース一覧 | 書院選択後に自動表示 | `#srcList` / `#srcEmpty`、JS `renderNotebook()` |
| ソース番号 | 一覧各行の `S1`… | 動的 `.no`、クライアント側 `srcIndex`（表示順） |
| 質問スコープ選択 | ソース行の checkbox | 動的 `.src-sel`、JS `scopeSelection()` / `scopedIds()` / `updateScopeInfo()`、表示 `#srcSelInfo` |
| ファイル取込 | ファイル選択 input | `#fileInput`、accept `.txt,.csv,.md,.markdown,.html,.htm,.pdf,.docx,.pptx,.xlsx,.epub,.png,.jpg,.jpeg,.vtt`、API `POST /api/notebooks/{id}/upload` |
| URL 取込 | URL 入力 → 「取込」 | `#urlInput` / `#urlBtn`、API `POST /api/notebooks/{id}/sources` |
| ソースを開く | 行クリック／Enter／Space | JS `showSource()` |
| ソース改名 | タイトル部ダブルクリック → inline input、Enter 確定／Escape 取消 | 動的 `.src-rename`、JS `startSourceRename()`、API `PATCH /api/sources/{id}` |
| ソース更新 | 行の `↻`（`refreshable` の時だけ表示） | 動的 `.src-act`、API `POST /api/sources/{id}/refresh` |
| ソース削除 | 行の `×` | 動的 `.src-act`、API `DELETE /api/sources/{id}` |
| 古いソースのページング | 上限超過時の先頭ボタン | JS `wireEarlierPager()`、API `GET /api/notebooks/{id}/sources?offset=` |

### 1.3 対話ペイン（`#paneChat`）

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| 質問して回答を見る | 入力欄へ質問を書き「尋ねる」／Enter | `#askForm` / `#askInput` / `#askBtn`、SSE `POST /api/notebooks/{id}/ask` |
| ストリーミング表示 | 上記と同じ | JS `addMsg()`、SSE `event: delta` |
| 引用チップを開く | 回答中の `S1` 等をクリック | JS `renderWithSeals()` / `openSeal()`、チップ `.seal`、状態クラス `.ok`/`.mis`/`.bad` |
| 引用検証バッジ | 回答完了時に自動表示 | JS `reportBadges()`、退化 `#degBadge` |
| 過去の対話履歴 | 書院選択時に自動表示 | `#chat` / `#chatEmpty`、JS `renderChatHistory()` |
| 古い履歴のページング | 上限超過時の先頭ボタン | JS `wireEarlierPager()`、API `GET /api/notebooks/{id}/messages?offset=` |
| 履歴クリア | 対話ヘッダー「クリア」 | `#clearChat`、API `DELETE /api/notebooks/{id}/messages` |
| 回答の個別エクスポート | assistant メッセージ下の Markdown/DOCX リンク | JS `appendAnswerExports()`、API `GET /api/notebooks/{id}/messages/{message_id}/export?format=md|docx` |
| 提案質問 | 入力欄上のチップをクリック | `#qs`、JS `refreshQuestions()`、API `GET /api/notebooks/{id}/questions` |
| 質問保存 | 入力中に「質問を保存」 | `#saveQuestion`、API `POST /api/notebooks/{id}/saved-questions` |
| 定型質問一覧 | 「定型質問」を開く | `#savedQuestions` / `#savedList`、JS `refreshSavedQuestions()` |
| 定型質問の実行 | 一覧の実行ボタン | API `POST /api/notebooks/{id}/saved-questions/{question_id}/run`、JS `renderWithSeals()`/`reportBadges()` で結果表示 |
| 定型質問の削除 | 一覧の削除ボタン | API `DELETE /api/notebooks/{id}/saved-questions/{question_id}` |

### 1.4 書斎ペイン（`#paneStudio`）

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| Studio 生成 | 書斎タブの kind ボタン | `#kinds`、JS `buildKindButtons()`、API `POST /api/notebooks/{id}/studio` |
| Studio 出力閲覧 | 書院選択時に自動表示 | `#studioOut`、JS `renderStudio()` |
| マインドマップ図 | `mindmap` 出力の自動描画 | JS `mindMapNodes()` / `mindMapDiagram()`、SVG `.mindmap-diagram` |
| Studio 出力をノート化 | 出力カードの保存ボタン | JS `renderStudio()` 内 `studio.savenote`、API `POST /api/notebooks/{id}/notes` |
| 音声ブリーフィング | `briefing` 出力の音声ボタン（serve 起動時に音声指定がある場合だけ） | JS `studioAudioButton()`、API `POST /api/notebooks/{id}/studio/audio` |
| ノート作成 | 題・本文を入力して保存 | `#noteForm` / `#noteTitle` / `#noteBody`、API `POST /api/notebooks/{id}/notes` |
| ノート一覧・削除 | 書斎ペイン下部、カードの `×` | `#noteList`、JS `renderNotes()`、API `DELETE /api/notes/{id}` |
| 古いノートのページング | 上限超過時の先頭ボタン | JS `wireEarlierPager()`、API `GET /api/notebooks/{id}/notes?offset=` |
| notebook export | 書斎下部の Markdown/BibTeX/RIS リンク | `#exMd` / `#exBib` / `#exRis`、API `GET /api/notebooks/{id}/export?format=` |
| embedding 再構築 | 「埋め込みを再構築」 | `#reindexBtn`、API `POST /api/notebooks/{id}/reindex` |

### 1.5 ソースビューアと横断検索

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| 引用 excerpt の即時表示 | 引用チップクリック | JS `openSeal()` / `showSource()`、`.excerpt` |
| 全文表示 | ビューア内「全文」詳細を開く | 動的 `.full-src`、API `GET /api/sources/{id}/text`、JS `renderFullSource()` |
| 引用チャンクの強調 | 全文表示時に自動 | `.src-chunk.cited-chunk`、JS `appendSourceChunks()` |
| 全文の追加ページ | 32MiB cap 超過時のボタン | JS `wireSrcTextPager()`、API `GET /api/sources/{id}/text?offset=&rev=` |
| retrieval 由来の表示 | 引用ビューア上部に自動 | `citation_report.source_detail`、JS `showSource()` |
| 版履歴 | ビューア上部「版の履歴と変更」 | JS `showSourceVersions()`、API `GET /api/sources/{id}/versions` |
| 版の本文 | 版履歴の open | API `GET /api/sources/{id}/text?rev=` |
| 版差分 | 版履歴の diff | JS `showSourceDiff()`、API `GET /api/sources/{id}/diff?rev=` |
| ファイル差し替え | 非URL origin のソースビューア上部「改訂ファイルを選択」 | JS `chooseSourceReplacement()`、API `POST /api/sources/{id}/replace` |
| 横断検索 | ヘッダー「横断検索」→語を入力 | `#globalSearchForm` / `#globalSearchInput` / `#globalSearchStatus` / `#globalSearchResults`、JS `wireGlobalSearch()`、API `POST /api/search` |
| 検索結果プレビュー | 結果行をクリック | JS `renderGlobalSearchHits()` → `showSource()` |
| 検索結果の書院へ移動 | 結果行の notebook ボタン | JS `openNotebook()` |

### 1.6 キーボード操作

| キー | 効果 | 識別子 |
|---|---|---|
| `/` | 質問入力 `#askInput` へフォーカス | `app.js` の global `keydown` listener |
| `1` / `2` / `3` | 資料・対話・書斎タブを選択 | 同上、`selectTab()` |
| タブ上で `←` / `→` / `Home` / `End` | タブ移動 | `#tabSrc`/`#tabChat`/`#tabStudio` の `onkeydown` |
| 書院・ソース行で Enter/Space | 行を開く | `loadNotebooks()` / `renderNotebook()` の row keydown |
| inline 改名中 Enter/Escape | 確定/取消 | `startSourceRename()` |
| Escape | ソースビューアを閉じる | `closeViewer()` |
| ビューア内 Tab/Shift-Tab | フォーカストラップ | `#viewer` の keydown listener |

`/` と `1/2/3` は input/textarea/select/contenteditable 内、または viewer/globalSearch が開いている間は無効。

---

## 2. CLI 全コマンド

共通入口は `shoin`（`pyproject.toml` の console script `shoin = shoin.cli:main`）と `python -m shoin`（`shoin/__main__.py`）。全コマンド共通で最上位 `--db PATH` を受け、`--version` で version を表示する。コマンド解釈は `_build_parser()`、分岐は `main()`。

| コマンド | 実装識別子 | できること |
|---|---|---|
| `shoin setup [--url URL] [--model M] [--embed-model M] [--no-save] [--skip-demo]` | `_cmd_setup()` | ローカル LLM 候補検出、`~/.config/shoin/config.json` 保存、sample notebook で初回回答 |
| `shoin serve [--port N] [--piper-model P \| --voicevox-speaker ID]` | `main()` → `server.serve()` | Web UI/API 起動。音声指定時だけ Studio audio が有効 |
| `shoin health` | `_cmd_health()` | version、LLM endpoint/到達性、生成/embedding model、索引済み embedding model、multi-query、batch、chunking、DB path |
| `shoin notebook new NAME` | `_cmd_notebook()` → `Store.create_notebook()` | 書院作成 |
| `shoin notebook list` | `_cmd_notebook()` → `Store.list_notebooks_with_counts()` | 書院と source/chunk 数一覧 |
| `shoin notebook delete NB` | `_cmd_notebook()` → `Store.delete_notebook()` | 書院削除。undo-log（trash）へアーカイブ |
| `shoin notebook rename NB NAME` | `_cmd_notebook()` → `Store.rename_notebook()` | 書院改名 |
| `shoin notebook duplicate NB [NAME]` | `_cmd_notebook()` → `Store.duplicate_notebook()` | 子データ込みで複製 |
| `shoin notebook merge TARGET SOURCE` | `_cmd_notebook()` → `Store.merge_notebooks()` | source 書院を target へ統合し、source を trash へ |
| `shoin notebook settings NB [key=value ...] [--clear]` | `_cmd_notebook()` → `Store.update_notebook_settings()` | notebook 固有 retrieval override の表示/設定/削除。有効 key は `top_k` と `source_text_tokens` |
| `shoin add NB TARGET...` | `_cmd_add()` / `_add_target()` | ファイル・URL・フォルダを取込。フォルダは対応拡張子のみ再帰的に同期 |
| `shoin watch NB DIRECTORY [--once]` | `_cmd_watch()` | フォルダ差分を polling 監視して追加/更新。`--once` は1回走査 |
| `shoin ask NB QUESTION [-k N] [--source ID]...` | `_cmd_ask()` → `qa.ask()` | 引用付き質問応答。`--source` で retrieval をソース限定 |
| `shoin search QUESTION [--notebook ID] [-k N]` | `_cmd_search()` | retrieval-only 検索。既定は notebook 横断。指定時は本文検索と0件時の候補語をその notebook に限定 |
| `shoin studio NB KIND` | `_cmd_studio()` → `studio.generate()` | `briefing` / `study_guide` / `faq` / `timeline` / `mindmap` を生成 |
| `shoin questions NB` | `_cmd_questions()` → `studio.suggest_questions()` | 提案質問を表示 |
| `shoin saved-questions list NB` | `_cmd_saved_questions()` | 定型質問一覧 |
| `shoin saved-questions add NB QUESTION` | `_cmd_saved_questions()` → `Store.add_saved_question()` | 定型質問登録 |
| `shoin saved-questions run NB QID` | `_cmd_saved_questions()` → `qa.run_saved_question()` | 履歴に残さず実行し、前回との本文/根拠差分を表示 |
| `shoin saved-questions run-all NB` | `_cmd_saved_questions()` → `_print_saved_question_run()` | 全定型質問を ID 順に実行し、質問ごとに前回との差分を表示 |
| `shoin saved-questions delete NB QID` | `_cmd_saved_questions()` → `Store.delete_saved_question()` | 定型質問削除 |
| `shoin audio NB (--model PIPER.onnx \| --voicevox-speaker ID) --output OUT.wav` | `_cmd_audio()` → `audio.write_briefing_audio()` | 最新 briefing をローカル TTS で WAV 化 |
| `shoin messages list NB` | `_cmd_messages()` | chat 履歴表示 |
| `shoin messages clear NB` | `_cmd_messages()` → `Store.clear_messages()` | chat 履歴削除（trash 対象外） |
| `shoin messages export NB MESSAGE_ID [--format md\|docx]` | `_cmd_messages()` → `export.export_answer()` | 1件の回答を質問・検証・References 付きで出力 |
| `shoin note add NB TITLE BODY` | `_cmd_note()` → `Store.add_note()` | ノート追加 |
| `shoin note list NB` | `_cmd_note()` → `Store.list_notes()` | ノート一覧 |
| `shoin note show NOTE_ID` | `_cmd_note()` → `Store.get_note()` | 指定したノートの題と複数行の本文を表示 |
| `shoin note edit NOTE_ID TITLE BODY` | `_cmd_note()` → `Store.update_note()` | 同じ ID のままノートの題と本文を更新 |
| `shoin note delete NOTE_ID` | `_cmd_note()` → `Store.delete_note()` | ノート削除（trash へ） |
| `shoin source list NB` | `_cmd_source()` → `Store.sources_for_notebook()` | ソース ID・形式・題名・保存済みのローカル絶対パスを表示 |
| `shoin source delete SOURCE_ID` | `_cmd_source()` → `Store.delete_source()` | ソース削除（chunks/embeddings ごと trash へ） |
| `shoin source rename SOURCE_ID TITLE` | `_cmd_source()` → `pipeline.rename_source()` | title と chunk context/embedding を更新 |
| `shoin source refresh SOURCE_ID [--reextract]` | `_cmd_source()` → `pipeline.refresh_source()` | URL 再取得または記録済みファイル再読込。source id を維持して chunk 差し替え。`--reextract` は元データが同一でも再抽出し、索引側の手動編集を現行版で置き換える |
| `shoin source diff SOURCE_ID [--from-rev N]` | `_cmd_source()` | 保存済み版間の追加/削除 passage を表示 |
| `shoin source refresh-all NB` | `_cmd_source()` → `pipeline.refresh_all_sources()` | refreshable source を一括更新し、件数を status 別に表示 |
| `shoin source missing NB DIRECTORY` | `_cmd_source()` → `_list_missing_sources()` | 指定配下の file source で元ファイルが消えたものを列挙 |
| `shoin source relink SOURCE_ID PATH` | `_cmd_source()` → `pipeline.relink_source()` | 元ファイルと同じ内容・形式ならパスだけを変更し、索引と版履歴を維持 |
| `shoin source relink-all NB OLD_DIRECTORY NEW_DIRECTORY` | `_cmd_relink_all()` → `pipeline.relink_all_sources()` | 移動前のフォルダからの相対パスを保って一括再接続。照合できないソースは変更しない |
| `shoin source weight SOURCE_ID WEIGHT` | `_cmd_source()` → `Store.update_source_weight()` | source retrieval weight（0〜8）を設定 |
| `shoin source meta SOURCE_ID [key=value ...] [--clear]` | `_cmd_source()` → `Store.update_source_meta()` | citation metadata の表示/merge/clear（4KiB JSON 上限） |
| `shoin chunk edit CHUNK_ID TEXT` | `_cmd_chunk()` → `Store.update_chunk_text()` | chunk 本文を修正。embedding はクリアされ reindex 対象になる |
| `shoin reindex NB` | `_cmd_reindex()` → `pipeline.reindex_notebook()` | 全 chunk embedding を現在モデルで再構築 |
| `shoin eval NB [cases.json] [-k N] [--save FILE] [--diff FILE] [--gen [FILE]]` | `_cmd_eval()`、`evaluate.py` | 自分の cases で recall/MRR を測定、baseline 保存/差分、雛形生成 |
| `shoin export NB [--format md\|bibtex\|ris\|tree]` | `main()` → `export.export()` / `Store.export_notebook()` | 人間向け export または移行用 JSON tree |
| `shoin import FILE`（`FILE` は `-` で stdin） | `_cmd_import()` → `Store.import_notebook()` | tree export から新規 id で notebook 復元 |
| `shoin stats NB` | `_cmd_stats()` | source/chunk/note/message/studio 数、DB サイズ、空き領域、usage metrics |
| `shoin backup DEST` | `_cmd_backup()` | DB backup。暗号化 index なら再暗号化して保存 |
| `shoin encrypt DEST [--empty]` | `main()` → `encryption.create_encrypted()` | 既存 DB または空 DB から暗号化コンテナ DEST を作成（対話 passphrase、cryptography 依存） |
| `shoin trash list` | `_cmd_trash()` → `Store.trash_list()` | 削除アーカイブ一覧 |
| `shoin trash restore TRASH_ID` | `_cmd_trash()` → `Store.trash_restore()` | notebook/source/note を復元 |
| `shoin trash purge TRASH_ID` | `_cmd_trash()` → `Store.trash_purge()` | アーカイブ1件を完全削除 |
| `shoin trash empty` | `_cmd_trash()` → `Store.trash_purge_all()` | trash を空にする |
| `shoin vacuum` | `_cmd_vacuum()` → `Store.vacuum()` | SQLite vacuum |
| `shoin check` | `_cmd_check()` | integrity/FK/schema/chunk/未embedding 診断 |

暗号化コンテナは `shoin --db DEST ...` のような CLI 起動で `open_encrypted()` により開く仕組みであり、`serve` は encrypted DB を拒否する（エラーコード `ENCRYPTION_CLI_ONLY`）。`watch` の連続監視も encrypted DB では使えず、`watch --once` が指定される。

---

## 3. HTTP API ルート地図

ルート一覧の正本は `shoin/server.py` `_Handler._ROUTES`。全応答に API version ヘッダ `X-Shoin-API` が付き、Host/Origin の loopback 検査は `_reject_cross_site()`。UI が使わない管理系 endpoint もここに含める。

| ルート | ハンドラ識別子 | 機能 |
|---|---|---|
| `GET /` | `_h_ui()` | Web UI `index.html` |
| `GET /static/app.js` / `GET /static/style.css` | `_h_static_app_js()` / `_h_static_style_css()` | UI の JS/CSS |
| `GET /api/theme.css` | `_h_theme_css()` | ユーザーテーマ CSS（256KiB 上限） |
| `GET /api/health` | `_h_health()` | version/API/LLM/embedding/external endpoint/multi-query 状態 |
| `GET /api/check` | `_h_check()` | DB physical/logical check |
| `GET /api/metrics` | `_h_metrics()` | content-free usage counters |
| `GET /api/trash` | `_h_trash_list()` | trash 一覧（offset/limit ページング） |
| `POST /api/trash/{id}/restore` | `_h_trash_restore()` | trash 復元 |
| `DELETE /api/trash/{id}` | `_h_trash_purge()` | trash 1件完全削除 |
| `DELETE /api/trash` | `_h_trash_empty()` | trash 全件完全削除 |
| `POST /api/vacuum` | `_h_vacuum()` | SQLite vacuum |
| `GET /api/notebooks` | `_h_nb_list()` | 書院一覧（count 付き、offset/limit） |
| `POST /api/notebooks` | `_h_nb_create()` | 書院作成 `{name}` |
| `GET /api/notebooks/{id}` | `_h_nb_get()` | 書院詳細。capped sources/messages/notes/studio、`audio_enabled` |
| `PATCH /api/notebooks/{id}` | `_h_nb_rename()` | `{name}` / `{settings}` の更新 |
| `DELETE /api/notebooks/{id}` | `_h_nb_delete()` | 書院削除（trash へ） |
| `POST /api/notebooks/{id}/duplicate` | `_h_nb_duplicate()` | 書院複製 |
| `POST /api/notebooks/{id}/merge` | `_h_nb_merge()` | `{source_id}` の書院を統合 |
| `POST /api/notebooks/import` | `_h_nb_import()` | tree JSON を新規 id で import |
| `GET /api/notebooks/{id}/messages` | `_h_nb_messages()` | chat 履歴ページング |
| `DELETE /api/notebooks/{id}/messages` | `_h_nb_clear_chat()` | chat 履歴クリア |
| `GET /api/notebooks/{id}/messages/{message_id}/export` | `_h_answer_export()` | 回答 export `format=md|docx` |
| `GET /api/notebooks/{id}/notes` | `_h_nb_notes()` | ノート一覧ページング |
| `POST /api/notebooks/{id}/notes` | `_h_note_add()` | ノート追加 `{title, body}` |
| `DELETE /api/notes/{id}` | `_h_note_delete()` | ノート削除（trash へ） |
| `GET /api/notebooks/{id}/sources` | `_h_nb_sources()` | source 一覧ページング |
| `POST /api/notebooks/{id}/sources` | `_h_src_add()` | URL source 追加 `{target}`。http(s) 以外は拒否 |
| `POST /api/notebooks/{id}/upload` | `_h_src_upload()` → `_receive_source_file()` | ファイルアップロード（body は octet-stream、filename は `X-Filename`） |
| `PATCH /api/sources/{id}` | `_h_src_patch()` | `{title}` / `{weight}` / `{meta}` 更新。複数フィールドは先に全体検証 |
| `DELETE /api/sources/{id}` | `_h_src_delete()` | source 削除（trash へ） |
| `GET /api/sources/{id}/text` | `_h_src_text()` | chunk 本文ページング。`offset`、履歴参照 `rev`、`total`/`truncated`/`next_offset`/`rev` |
| `PATCH /api/chunks/{id}` | `_h_chunk_patch()` | chunk 本文編集 `{text}` |
| `POST /api/sources/{id}/refresh` | `_h_src_refresh()` | origin 再読込・再索引 |
| `POST /api/sources/{id}/replace` | `_h_src_replace()` → `_receive_source_file(replace=True)` | 同形式ファイルで内容差し替え |
| `GET /api/sources/{id}/versions` | `_h_src_versions()` | content revision 履歴 |
| `GET /api/sources/{id}/diff` | `_h_src_diff()` | revision 間差分 |
| `POST /api/notebooks/{id}/refresh-all` | `_h_nb_refresh_all()` | refreshable source 一括更新 |
| `POST /api/notebooks/{id}/ask` | `_h_ask_sse()` | SSE Q&A。`meta` / `delta` / `done` / `error` frame |
| `POST /api/notebooks/{id}/search` | `_h_nb_search()` | notebook 内 retrieval-only 検索 |
| `POST /api/search` | `_h_global_search()` | notebook 横断 retrieval-only 検索 |
| `POST /api/notebooks/{id}/studio` | `_h_studio()` | Studio 生成 `{kind}` |
| `POST /api/notebooks/{id}/studio/audio` | `_h_studio_audio()` | 最新 briefing の WAV download（音声 backend 指定時のみ） |
| `GET /api/notebooks/{id}/questions` | `_h_questions()` | 提案質問（fingerprint cache 付き） |
| `GET /api/notebooks/{id}/saved-questions` | `_h_saved_questions()` | 定型質問一覧 |
| `POST /api/notebooks/{id}/saved-questions` | `_h_saved_question_add()` | 定型質問追加 |
| `DELETE /api/notebooks/{id}/saved-questions/{qid}` | `_h_saved_question_delete()` | 定型質問削除 |
| `POST /api/notebooks/{id}/saved-questions/{qid}/run` | `_h_saved_question_run()` | 定型質問実行・変化検出 |
| `GET /api/notebooks/{id}/export` | `_h_export()` | notebook export `format=md|bibtex|ris|tree` |
| `POST /api/notebooks/{id}/reindex` | `_h_nb_reindex()` | embedding 再構築 |

主要 request body の key はコード上このとおり: 書院作成 `{name}`、複製 `{name?}`、統合 `{source_id}`、URL 取込 `{target}`、ノート `{title, body}`、chunk 編集 `{text}`、Studio `{kind}`、Q&A `{question, source_ids?}`、notebook 検索 `{question, k?, source_ids?}`、横断検索 `{question, k?}`。notebook PATCH は `{name?, settings?}`、source PATCH は `{title?, weight?, meta?}`。`?` は optional を意味する。

---

## 4. 取込（ingest）経路と検証

### 4.1 入力経路

| 経路 | 到達方法 | 識別子 |
|---|---|---|
| CLI file/URL | `shoin add NB PATH_OR_URL` | `_cmd_add()` → `pipeline.index_source()` |
| CLI directory sync | `shoin add NB DIRECTORY` | `_dir_files()` / `_add_target()`。dotfile/dotdir 除外、対応拡張子のみ、既知 path は refresh、byte-identical duplicate は skip |
| CLI watch | `shoin watch NB DIRECTORY` | `_cmd_watch()`。lstat stamp（dev/ino/size/mtime/ctime）で変化検出 |
| Web upload | 資料ペイン file input | `#fileInput` → `_h_src_upload()` → `_upload_source_file()`。Content-Length 必須、10MiB 上限、一時ファイルは取込後削除 |
| Web URL | 資料ペイン URL input | `#urlInput` → `_h_src_add()` → `index_source()` |
| API replace | ビューアの replace または `POST /api/sources/{id}/replace` | `_h_src_replace()` → `pipeline.update_source_file()`。同じ kind のファイルだけ |
| refresh | UI `↻` / CLI/API | `pipeline.refresh_source()` → `_replace_source()`。source id を保ち chunks/embeddings を再構築 |

### 4.2 対応形式と抽出器

拡張子→kind の正本は `ingest._EXT_KIND`。

| 拡張子 / kind | 抽出識別子 | 補足 |
|---|---|---|
| `.txt` / txt、`.csv` / csv、`.md` `.markdown` / md | `extract_file()` → `_decode()` | UTF-8/UTF-16/UTF-32/cp932 等を BOM・NUL 配置・charset で判定。ISO-2022-JP も判定対象 |
| `.html` `.htm` / html | `html_to_text()` / `_decode_local_html()` | `<title>` を title に採用。nav/footer/form を boilerplate として除外 |
| `.pdf` / pdf | `_ocr_sections()` → `_pdf_pages()` / `pdf_to_text()`、必要時 `ocr.scan()` | pypdf でページ毎抽出し、textless page だけローカル OCR。ページラベル・form XObject・インライン画像つきスキャンも OCR 対象。失敗ページ数を `pages_failed` へ |
| `.png` / png、`.jpg` `.jpeg` / jpeg | `_ocr_sections()` → `ocr.scan()` | ローカル Tesseract。外部送信なし |
| `.docx` / docx | `_docx_to_text()` | OOXML/strict namespace、見出し outline を考慮。参照されるヘッダー/フッターと現行の互換ブランチも索引対象 |
| `.pptx` `.xlsx` `.epub` / pptx,xlsx,epub | `archive.extract_archive()` | ZIP package を slide/sheet/chapter 単位で展開。PowerPoint の SmartArt（`_diagram_text()`）とチャート（`_chart_text()`）、Excel のセルノート・テキストボックス・チャート（`_sheet_notes()` / `_sheet_extras()`）、EPUB の SVG ページ・章内 SVG テキスト（`_svg_page_text()`）も証拠として索引する |
| `.vtt` / vtt | `_vtt_to_text()` | WEBVTT cue から字幕本文を抽出 |
| URL / url | `extract_url()` | Content-Type と内容先頭から pdf/html/plain text を判別。kind は常に `url` |

ファイル入力の PDF は `_ocr_sections()` 経由だが、URL 入力の PDF は `extract_url()` が `pdf_to_text()` を直接呼ぶ経路であり、現行コードでは OCR fallback を通さない。

### 4.3 URL 検証・取得チェーン

URL は `extract_url()` → `fetch_url()` → `validate_public_url()` → `_validate_resolved()`。重要な検証点:

- scheme は `http`/`https` のみ。`file:` 等は `INGEST_URL_BLOCKED`。
- DNS 解決結果が private/loopback/link-local/reserved/multicast/unspecified/shared-address-space/site-local/documentation range なら拒否。`ipaddress` が global と報告する特殊用途レンジは名前付き定数で明示的に拒否する: `_SITE_LOCAL_V6`（fec0::/10）、`_DOCUMENTATION_V6`（3fff::/20）、`_PCP_ANYCAST_V6`（2001:1::1/128）、`_TURN_ANYCAST_V6`（2001:1::2/128）、`_AMT_V6`（2001:3::/32）、`_AS112_V6`（2001:4:112::/48）、`_AS112_DIRECT_V6`（2620:4f:8000::/48）、`_ORCHID_V2`（2001:20::/28）、`_DET_V6`（2001:30::/28）、`_PCP_ANYCAST_V4`（192.0.0.9/32）、`_TURN_ANYCAST_V4`（192.0.0.10/32）、`_AS112_V4`（192.31.196.0/24）、`_AMT_V4`（192.52.193.0/24）、`_AS112_DIRECT_V4`（192.175.48.0/24）、`_SIXTO4_RELAY_ANYCAST_V4`（192.88.99.0/24）。
- 接続は検証済み IP に pin する `_PinnedHTTPConnection` / `_PinnedHTTPSConnection`。HTTPS でも cert/SNI は元 hostname。
- redirect は最大 `URL_MAX_REDIRECTS=3`、cycle 検出あり、各 hop で再検証。
- response は 10MiB 上限、gzip/deflate は展開中にも上限適用。未対応 Content-Encoding は拒否。
- 保存される `origin` は credential を除いた最終 URL（`redact_url_credentials()`）。

### 4.4 取込後の索引化チェーン

`pipeline.index_source()` の順序は、抽出（`extract_file()`/`extract_url()`）→ chunking（`_source_chunks()`）→ notebook chunk 上限確認（`MAX_CHUNKS_PER_NOTEBOOK=50_000`）→ `Store.add_source()` → `Store.add_chunks()` → `_embed_chunks()`。途中失敗では source 行を best-effort rollback し、0-chunk orphan を残さない。embedding 失敗は致命的ではなく BM25-only で利用できる。

chunking は `chunk.split_text_with_context()`。既定は `SHOIN_CHUNK_TOKENS=512` / `SHOIN_CHUNK_OVERLAP=64`。context は `_chunk_context()`、PDF/OCR のページ、PPTX のスライド、XLSX のシートは `section_chunk_context()`。rename では `pipeline.rename_source()` が context と embedding を更新する。refresh/replace は `_replace_source()` が sha256 変化時だけ chunks を置き換え、revision 履歴を残す。例外は CLI `source refresh --reextract`（`pipeline.refresh_source()` の `reextract=True`）で、元データが同一でも再抽出して索引側の手動編集を置き換える（再抽出結果が既存 chunk と完全一致なら置き換えはしない）。

---

## 5. 検索・Q&A・引用検証

### 5.1 検索パイプライン

| 段階 | 識別子 | 実測上の意味 |
|---|---|---|
| 質問正規化 | `qa.expand_query()` | 直前履歴を考慮した retrieval query。UI/API の search endpoint は stateless で履歴を使わない |
| scope 検証 | `qa.check_source_scope()` | `source_ids` が notebook 内に存在するか。外部 id は `SOURCE_NOT_FOUND` |
| マイナス語 | `search.neg_terms()` / `strip_neg_terms()` | `-語` でその語を含む chunk を除外。UI の input title にも案内がある |
| BM25/FTS | `search.bm25_prf_search()` / `bm25_search()` / `fts_query()` | SQLite FTS5 trigram + LIKE fallback + pseudo-relevance-feedback |
| 表記ゆれ | `search.term_variants()` | かな/半角全角/ASCII width/旧字体/数値表記などの variant |
| vector | `qa._query_vector()` → `search.vector_search()` | embedding model 有効かつ索引モデル一致時のみ |
| multi-query | `qa.rewrite_queries()` / `prepare_retrieval()` | `SHOIN_MULTI_QUERY` 有効時に LLM rewrite を追加 |
| fusion | `search.rrf_fuse()` / `rrf_fuse_lists()` | Reciprocal Rank Fusion。単一 query と multi-queryで arity が分かれる |
| source weight | `_apply_source_weights()`（`search.py` 内部） | `sources.weight` を fused score に乗算 |
| lexical rerank | `search.rerank()` / `lexical_overlap()` | query との語彙的一致を混合 |
| tail cut + MMR | `_tail_cut()` / `search.mmr()` | 低関連 tail を落とし、重複 chunk の多様性を確保 |
| top-level | `search.retrieve()` / `retrieve_multi()` / `qa.retrieve_prepared()` | ask/search/eval の共通 retrieval path |

検索診断は `SHOIN_DEBUG=1` で `_debug_print()` が stderr へ出す。zero-hit 時の typo 候補は `suggest_corrections()`。

### 5.2 Q&A 実行経路

CLI は `_cmd_ask()` → `qa.ask()`。Web は `_h_ask_sse()`。両者とも history → retrieval → context → LLM → citation report → persistence の形だが、transport が違う。

- context 構築: `qa.build_context()`。`GroundedContext` に source title/id/body/context/chunk ids/detail/revisions を保持。
- prompt 構築: `qa.build_messages()`。履歴は `qa.history_messages()`。旧 turn の `[S#]` は剥がす。
- LLM client: `llm.LLMClient`（OpenAI 互換 `/chat/completions` `/embeddings`、blocking/SSE streaming、timeout/retry）。
- degraded: LLMError 時は `qa.degraded_context()` が表示する retrieval excerpt と引用検証の根拠を同じ passage に揃えた context を返し `report["degraded"]`。
- no-hit: retrieval 0件なら LLM を呼ばず no-hit メッセージ。
- persistence: `Store.add_message()` / `Store.add_answer()`。SSE client 切断後も生成を完了して完全回答を保存する。
- saved question: `qa.run_saved_question()` は `persist=False,use_history=False` で実行し、answer/evidence hash の前回差分を `Store.record_saved_question_run()` へ記録。

### 5.3 引用検証レポート

生成点は `citation.make_report()`。表示は UI `renderWithSeals()`/`reportBadges()`、CLI `_print_report()`、export `export._status_line()`。

| フィールド/検査 | 関数識別子 | 意味 |
|---|---|---|
| `cited` / `invalid` | `extract_citations()` / `validate_citations()` | `[S#]` 抽出と retrieval source 数の範囲外検出 |
| `confirmed` | `verify_grounding()` | 引用文と source wording の高 overlap による裏付け確認 |
| `misattributed` / `misattributed_suggested` | `verify_grounding()` / `quote_mismatches()` | 引用先より別 source に強く一致する場合の番号取り違え候補 |
| `uncited` / `uncited_supported` / `uncited_supported_source` | `uncited_sentences()` | 引用のない断定文。grounded な引用欠落と ungrounded を区別 |
| `numeric_mismatch` | `numeric_mismatches()` | source に存在しない数値の断言 |
| `unit_mismatch` | `unit_mismatches()` | 数値はあるが単位/数量級が不合致 |
| `negation_mismatch` | `negation_mismatches()` | source と極性が逆の主張候補 |
| `self_contradiction` | `self_contradictions()` | 同一回答内・履歴との矛盾候補 |
| `degenerate` | `degenerate_spans()` | 生成ループ的な繰り返し |
| `truncated` | `qa.ask()` / `_h_ask_sse()` | finish_reason `length` の出力打切 |
| `coverage` | `make_report()` 内 | cited source / retrieved source の被覆。低い場合 UI/CLI/export が警告 |
| `source_map` / `source_id_map` / `source_excerpts` / `source_contexts` / `source_chunk_ids` / `source_detail` / `source_revisions` | `make_report()` / `build_context()` | S番号から title・source id・根拠 excerpt・section・chunk・retrieval provenance・revision へ戻るための対応表 |

---

## 6. Studio・提案質問・ノート・音声

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| briefing | UI kind ボタン / `shoin studio NB briefing` / API | `studio.generate()`、指示 `_INSTRUCTIONS["briefing"]` |
| study_guide | 同上 | `studio.generate()`、`_INSTRUCTIONS["study_guide"]` |
| faq | 同上 | `studio.generate()`、`_INSTRUCTIONS["faq"]` |
| timeline | 同上 | `studio.generate()`、`_INSTRUCTIONS["timeline"]` |
| mindmap | 同上 | `studio.generate()`、`_INSTRUCTIONS["mindmap"]`、UI `mindMapDiagram()` |
| Studio 用 source overview | generate 内部 | `studio.overview_hits()`、各 source の先頭側 chunk 群 |
| 提案質問 | UI chip / `shoin questions` / API | `studio.suggest_questions()` / `suggest_questions_fingerprinted()` / `questions_fingerprint()` |
| Studio 出力保存 | 自動 | `Store.add_studio_output()`、最新は `Store.latest_studio_outputs()` |
| ノート | UI form / CLI / API | `Store.add_note()` / `list_notes()` / `delete_note()` |
| Piper 音声 | `shoin audio NB --model ...` または serve `--piper-model` | `audio._run_piper()`。`piper` binary と `.onnx` + `.onnx.json` が必要 |
| VOICEVOX 音声 | `shoin audio NB --voicevox-speaker ...` または serve `--voicevox-speaker` | `audio._run_voicevox()`。`127.0.0.1:50021` のローカル engine |
| 音声共通処理 | audio 実行時 | `latest_briefing()` / `write_briefing_audio()`。引用番号だけの bracket を読み上げから除外、WAV 検証、既存 output 上書き拒否 |

---

## 7. 永続化・export/import・保守

### 7.1 永続化モデル

中心は `store.Store`（`shoin/store.py`）。WAL、foreign key cascade、FTS5 trigger、migration は `Store.migrate()`/`_migrate_once()`。主な public writer/reader は `create_notebook()`、`add_source()`、`add_chunks()`、`set_embedding()`、`add_message()`、`add_answer()`、`add_note()`、`add_studio_output()`。読取 snapshot は `Store.read_snapshot()`。

| 機能 | 到達方法 | 識別子 |
|---|---|---|
| notebook 削除 undo | CLI/API delete | `Store.delete_notebook()`、undo-log `trash_items` |
| source 削除 undo | CLI/API delete | `Store.delete_source()`、chunks/history を含む `trash_items` payload |
| note 削除 undo | UI/CLI/API delete | `Store.delete_note()` |
| trash restore | `shoin trash restore` / API | `Store.trash_restore()`、kind ごとに `_restore_notebook_tree()` / `_restore_trashed_source()` / `_restore_trashed_note()` |
| duplicate | CLI/API | `Store.duplicate_notebook()` |
| merge | CLI/API | `Store.merge_notebooks()` |
| tree export | `shoin export NB --format tree` / API `format=tree` | `Store.export_notebook()`、envelope `shoin-nb-tree-v1` |
| tree import | `shoin import FILE` / `POST /api/notebooks/import` | `Store.import_notebook()` / `_insert_tree_rows()`。id remap と report source map 書換え |
| human export | UI links / CLI / API | `export.export()`、formats `md`/`bibtex`/`ris` |
| answer export | chat message links / CLI / API | `export.export_answer()`、formats `md`/`docx` |
| backup | `shoin backup DEST` | 平文 DB は `Store.backup_to()`、encrypted DB は `EncryptedIndex.save()` |
| physical check | `shoin check` / `GET /api/check` | `Store.check()` |
| vacuum | `shoin vacuum` / API | `Store.vacuum()` |
| usage metrics | `shoin stats` / `GET /api/metrics` | `Store.bump_metrics()` / `usage_metrics()` |
| encryption | `shoin encrypt` + 以後 CLI の共通 DB open | `encryption.create_encrypted()` / `is_encrypted()` / `open_encrypted()` |

### 7.2 export 形式

| 対象 | 形式 | 識別子 |
|---|---|---|
| notebook | Markdown | `export.export_markdown()` / `_export_markdown()` |
| notebook | BibTeX | `export.export_bibtex()` / `_export_bibtex()`、拡張子 `.bib` |
| notebook | RIS | `export.export_ris()` / `_export_ris()` |
| notebook | JSON tree | `Store.export_notebook()`（`export.FORMATS` ではなく機械移行用） |
| answer | Markdown | `export.export_answer(..., "md")` |
| answer | DOCX | `export.export_answer(..., "docx")` |

人間向け Markdown/BibTeX には既定で帰属行が付く。無効化は `SHOIN_EXPORT_CREDIT=0`。

---

## 8. 設定項目

読込順は原則「環境変数 → `~/.config/shoin/config.json` → 既定値」で、実装は `config._get()`。config file path は `config.config_file()`。数値の不正値は多くが既定へ落ちる。

| 設定 | 既定 | 読み手識別子 | 効果 |
|---|---:|---|---|
| `SHOIN_LLM_URL` | `http://localhost:11434/v1` | `config.llm_url()` | OpenAI 互換 endpoint。非 loopback は `endpoint_is_external()` で警告対象 |
| `SHOIN_LLM_MODEL` | `qwen3:4b` | `config.llm_model()` | chat 生成モデル |
| `SHOIN_LLM_API_KEY` | 空 | `config.llm_api_key()` | Bearer 認証。値そのものは画面表示しない |
| `SHOIN_LLM_RETRIES` | `2` | `config.llm_retries()` | transport failure の追加 retry 0〜5 |
| `SHOIN_EMBED_MODEL` | `nomic-embed-text` | `config.embed_model()` | embedding model。空で vector 無効（BM25-only） |
| `SHOIN_EMBED_BATCH` | 未設定時は `pipeline.EMBED_BATCH` の 16 | `config.embed_batch()` | embedding request batch size |
| `SHOIN_DATA_DIR` | `~/.local/share/shoin` | `config.data_dir()` / `db_path()` | SQLite data directory |
| `SHOIN_PORT` | `7440` | `config.port()` | Web listen port。loopback 固定 |
| `SHOIN_LANG` | `ja` | `config.ui_lang()` | CLI/export/Web 初期言語。ブラウザ側切替は localStorage 優先 |
| `SHOIN_MULTI_QUERY` | 無効 | `config.multi_query_enabled()` | `1` 等で multi-query RAG-Fusion |
| `SHOIN_CHUNK_TOKENS` | `512` | `config.chunk_tokens()` | 新規取込/reindex 時の chunk 目安 |
| `SHOIN_CHUNK_OVERLAP` | `64` | `config.chunk_overlap()` | chunk overlap |
| `SHOIN_TESSERACT` | `tesseract` | `config.tesseract_binary()` | OCR executable |
| `SHOIN_DEBUG` | 無効 | `search._debug_enabled()` | retrieval diagnostics を stderr へ。env var 専用で config.json は読まない |
| `SHOIN_LOG_JSON` | 無効 | `config.log_json_enabled()` / `log.emit()` | 取込・回答 event を JSON Lines 化 |
| `SHOIN_THEME_CSS` | `~/.config/shoin/theme.css` | `config.theme_css_path()` | `/api/theme.css` の source |
| `SHOIN_ACCEL` | 有効 | `config.accel_enabled()` / `accel.available()` | optional Rust kernel。0 で pure Python 強制 |
| `SHOIN_EXPORT_CREDIT` | 有効 | `config.export_credit_enabled()` | human export の帰属行 |

notebook 個別 override は `notebooks.settings`（`Store.update_notebook_settings()` / `validate_notebook_settings()`）で、有効 key は `top_k`（1〜`SEARCH_K_MAX`）と `source_text_tokens`（64〜2400）。CLI `notebook settings` と API `PATCH /api/notebooks/{id}` で設定する。source metadata は `validate_source_meta()`、source weight は 0〜`SOURCE_WEIGHT_MAX`（8）。

---

## 9. 内部モジュール対応表

バグ報告の語彙から辿るための最小対応表。

| 領域 | モジュールパス | 主要識別子 |
|---|---|---|
| CLI parsing/dispatch | `shoin/cli.py` | `_build_parser()` / `main()` / `_cmd_*` |
| HTTP routing/SSE | `shoin/server.py` | `_Handler._ROUTES` / `_dispatch()` / `_h_ask_sse()` / `make_server()` / `serve()` |
| Web UI markup | `shoin/static/index.html` | §1 の DOM id 群 |
| Web UI behavior | `shoin/static/app.js` | `loadNotebooks()` / `renderNotebook()` / `showSource()` / `renderWithSeals()` / `buildKindButtons()` |
| ingest dispatch/extract | `shoin/ingest.py` | `extract_file()` / `extract_url()` / `fetch_url()` / `html_to_text()` / `pdf_to_text()` |
| Office/EPUB extraction | `shoin/archive.py` | `extract_archive()` |
| OCR | `shoin/ocr.py` | `scan()` |
| indexing/refresh | `shoin/pipeline.py` | `index_source()` / `refresh_source()` / `_replace_source()` / `reindex_notebook()` / `_embed_chunks()` |
| chunking/token estimate | `shoin/chunk.py` | `split_text_with_context()` / `split_text()` / `estimate_tokens()` |
| retrieval | `shoin/search.py` | `retrieve()` / `retrieve_multi()` / `bm25_prf_search()` / `vector_search()` / `rrf_fuse()` / `mmr()` |
| Q&A orchestration | `shoin/qa.py` | `ask()` / `build_context()` / `build_messages()` / `prepare_retrieval()` / `retrieve_prepared()` / `run_saved_question()` / `degraded_context()` |
| citation verification | `shoin/citation.py` | `make_report()` / `verify_grounding()` / `uncited_sentences()` / 各 mismatch checker |
| Studio generation | `shoin/studio.py` | `generate()` / `overview_hits()` / `suggest_questions()` |
| persistence | `shoin/store.py` | `Store` / `StoreError` / `validate_source_meta()` / `validate_notebook_settings()` |
| LLM transport | `shoin/llm.py` | `LLMClient` / `LLMError` |
| export | `shoin/export.py` | `export()` / `export_answer()` / `FORMATS` / `ANSWER_MIME` |
| eval | `shoin/evaluate.py` | `parse_cases()` / `evaluate()` / `diff_reports()` / `gen_cases()` |
| audio | `shoin/audio.py` | `latest_briefing()` / `write_briefing_audio()` |
| encryption | `shoin/encryption.py` | `create_encrypted()` / `open_encrypted()` / `EncryptedIndex` |
| configuration | `shoin/config.py` | `_get()` / §8 の getter 群 / version constants |
| logging/output safety | `shoin/log.py` | `emit()` / `one_line()` / `safe_text()` |
| optional acceleration | `shoin/accel.py` + `rust/shoin-accel/` | `available()` / `vector_topk()` / `needle_pool()` |

---

## 10. 再現時の最短経路早見表

| 報告の語 | 最初に見る場所 |
|---|---|
| 「アップロードできない」 | `#fileInput` → `_h_src_upload()` → `_upload_source_file()` → `extract_file()` |
| 「URL を取り込めない」 | `#urlInput` → `_h_src_add()` → `extract_url()` → `fetch_url()` / `validate_public_url()` |
| 「PDF/画像の文字が出ない」 | `pdf_to_text()` / `_ocr_sections()` / `ocr.scan()`、`pages_failed` |
| 「検索に出ない」 | `search.retrieve()`、`SHOIN_DEBUG=1`、`bm25_prf_search()` / `vector_search()` / `_apply_source_weights()` |
| 「引用番号が壊れている」 | `citation.validate_citations()` / `make_report()` / `source_id_map` / UI `renderWithSeals()` |
| 「引用先が違う」 | `verify_grounding()` / `quote_mismatches()` / `openSeal()` / `showSource()` |
| 「回答が途中で終わる」 | `LLMClient.last_finish_reason` / report `truncated` / `build_messages()` budget |
| 「検索だけになる」 | report `degraded` / `qa.degraded_context()` / `#degBadge` / `health()` |
| 「更新しても古い」 | `refresh_source()` / `_replace_source()` / sha256 no-op path / revision API |
| 「rename 後の検索が変」 | `pipeline.rename_source()` / `_rewrite_chunk_context_titles()` / `reindex_notebook()` |
| 「定型質問の変化が出ない」 | `qa.run_saved_question()` / `Store.record_saved_question_run()` |
| 「音声が出ない」 | serve の `--piper-model` / `--voicevox-speaker`、`cur.audio_enabled`、`_h_studio_audio()` |
| 「復元できない」 | `Store.trash_restore()` / trash item kind / `GET /api/trash` |
| 「暗号化 DB で UI が起きない」 | 仕様どおり。`serve` は encrypted DB を拒否。CLI で `open_encrypted()` |

## 確かめ方 (Verification)

```sh
cd <repo>
~/workspace/tmp-work/venv-shoin/bin/python -m unittest discover -s tests
```

Measured (2026-12-22, on main 0f6f8bf): **1918 tests, OK (skipped=9)**. Use the venv python and unittest, not pytest. The ingest verification paths are described in §4; header-grammar behavior is pinned by tests/test_core.py and tests/test_html_import.py.
