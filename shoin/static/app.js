"use strict";
/* ---------- i18n (namespace.component.key) ---------- */
const I18N = {
  ja: {
    "app.title":"Shoin 書院","app.lamp.on":"LLM接続中","app.lamp.off":"LLM未接続",
    "tabs.sources":"資料","tabs.chat":"対話","tabs.studio":"書斎",
    "sources.head":"書 棚","sources.empty.title":"書棚が空",
    "sources.empty.body":"ファイルかURLを加えると、引用付きで対話できる。",
    "sources.addurl":"取込","sources.added":"取込完了","src.pages_failed":"⚠ {n} ページの抽出に失敗（索引が不完全です）","src.embed_short":"⚠ 埋め込み {n}/{total} 件 — 意味検索が不完全です",
    "nb.placeholder":"新しい書院の名前","nb.create":"作成","nb.rename":"名前を変更","nb.delete":"この書院を削除",
    "nb.empty.title":"まだ書院がありません","nb.empty.body":"名前を付けて最初の書院を作る。",
    "nb.more":"残り {n} 書院を表示","nb.srcount":"{n}册",
    "chat.head":"文 机","chat.placeholder":"資料への質問…","chat.ask":"尋ねる","chat.clear":"クリア",
    "chat.empty.title":"問いから始まる","chat.empty.body":"下の入力欄から、資料に基づく質問をどうぞ。",
    "chat.you":"あなた","chat.shoin":"書院","chat.degraded":"検索のみ",
    "chat.coverage.low":"引用被覆 低","chat.invalid":"検証失敗の引用",
    "chat.misattr":"誤ソースの可能性","chat.numeric":"数値が出典に無し","chat.unit":"単位が出典と不一致","chat.negation":"出典と逆の主張の可能性","chat.confirmed":"根拠確認済み",
    "chat.uncited":"無出典の断定文","chat.uncited_supported":"出典内一致=引用欠落","chat.degenerate":"繰り返し生成の疑い","chat.contradict":"前後の記述が矛盾",
    "chat.truncated":"出力が途中で打ち切られた可能性","chat.truncated_hint":"トークン上限に達して生成が停止した応答です",
    "chat.stream_dropped":"応答ストリームが途中で切れました",
    "chat.earlier":"— 以前の {n} 件は省略 —",
    "studio.head":"書 斎","studio.briefing":"ブリーフィング","studio.study_guide":"学習ガイド",
    "studio.faq":"FAQ","studio.timeline":"年表","studio.mindmap":"マインドマップ",
    "studio.mindmap.diagram":"マインドマップの図",
    "studio.audio":"音声をダウンロード (WAV)",
    "studio.empty.title":"まだ出力がありません","studio.empty.body":"上のボタンで書院に生成させる。",
    "studio.savenote":"ノートに保存","studio.savenote.ok":"ノートに保存しました",
    "notes.head":"ノ ー ト","notes.title":"題","notes.body":"本文","notes.save":"ノートを保存",
    "notes.empty.title":"ノートがありません","notes.empty.body":"下のフォームでノートを追加する。",
    "notes.earlier":"— 以前の {n} 件は省略 —",
    "src.earlier":"— 以前の {n} 件は省略 —",
    "src.load_earlier":"以前の {n} 件を表示",
    "chat.load_earlier":"以前の {n} 件を表示",
    "notes.load_earlier":"以前の {n} 件を表示",
    "src.more":"残り {n} チャンクを表示",
    "src.changed":"ソースが更新されました——開き直してください",
    "export.head":"エクスポート","viewer.close":"閉じる",
    "reindex.head":"埋め込み","reindex.btn":"埋め込みを再構築",
    "reindex.hint":"埋め込みモデル変更後に再構築する",
    "reindex.ok":"{n}/{total} チャンクを再埋め込みしました",
    "chat.export_md":"回答を Markdown で保存","chat.export_docx":"回答を Word で保存",
    "viewer.excerpt":"参照箇所","viewer.full_src":"ソース全文を表示","viewer.section":"節:","viewer.cited_chunk":"引用箇所","viewer.match_label":"検出:","viewer.match_fts":"全文","viewer.match_vec":"意味","viewer.match_lex":"語彙",
    "viewer.search_hit":"検索で一致した箇所",
    "viewer.saved_excerpt_only":"保存された抜粋のみ。元のソースはこのノートブックにありません。",
    "src.refresh":"更新","src.refresh.ok":"ソースを更新しました",
    "src.versions":"版の履歴と変更","src.replace":"改訂ファイルを選択",
    "src.version":"版 {rev}","src.diff.none":"保存済みの旧版がありません。",
    "src.diff.empty":"追加・削除された箇所はありません。",
    "src.diff.show":"変更を表示","src.version.open":"本文を開く","src.history.more":"前の版をさらに表示",
    "src.diff.more":"変更をさらに表示",
    "src.rename":"タイトルを編集","src.rename.ok":"タイトルを変更しました",
    "src.scope":"検索対象","chat.noscope":"検索対象の資料を1つ以上選んでください",
    "banner.offline":"行灯が消えています — LLM未接続。引用検索のみ動作します。",
    "err.generic":"通信に失敗。サーバ起動を確認。","busy":"生成中…",
    "err.upload":"「{filename}」を取り込めませんでした: {reason}",
    "err.upload.generic":"アップロードに失敗しました。もう一度お試しください。",
    "err.upload.ingest_binary":"テキストではなくバイナリファイルのようです。",
    "err.upload.ingest_docx_encrypted":"パスワード保護のない Word (.docx) ファイルとして保存してください。",
    "err.upload.ingest_archive_encrypted":"保護されていない文書として保存してください。",
    "err.upload.ingest_empty":"ファイルからテキストを抽出できませんでした。",
    "search.open":"横断検索","search.title":"すべての書院を検索","search.placeholder":"資料のキーワード…",
    "search.submit":"検索","search.loading":"検索中…","search.empty":"一致する資料がありません。",
    "search.suggest":"もしかして：",
    "search.error":"検索できませんでした。もう一度お試しください。","search.notebook":"書院を開く",
    "err.upload.ingest_ocr_failed":"ローカル OCR で読み取れませんでした。",
    "err.upload.ingest_ocr_setup":"Tesseract と jpn・eng 学習データをローカルに入れ、PATH に追加するか SHOIN_TESSERACT を設定してください。PDF には Poppler の pdftoppm も PATH に追加してください。",
    "err.upload.ingest_ocr_timeout":"ローカル OCR が制限時間に達しました。",
    "err.upload.ingest_fetch_failed":"アップロードしたファイルを読み込めませんでした。",
    "err.upload.ingest_file_too_large":"ファイルが取込上限を超えています。",
    "err.upload.ingest_notebook_full":"書院の資料本文が上限に達しています。",
    "err.upload.ingest_parse_failed":"ファイルの内容を解析できませんでした。",
    "err.upload.ingest_pdf_support_missing":"PDFの読み取り機能がインストールされていません。",
    "err.upload.ingest_unsupported_format":"対応していないファイル形式です。",
    "err.upload.notebook_not_found":"書院が見つかりませんでした。",
    "err.upload.source_already_exists":"同じ内容の資料がすでにこの書院にあります。",
    "chat.hint":"ヒント: -語 で除外検索(例: Python -legacy)。/ で質問へ、1/2/3 でペイン切替",
    "a11y.lang":"言語切替","a11y.upload":"ファイルをアップロード","a11y.url":"URL",
    "a11y.questions":"推奨質問","a11y.delsrc":"ソースを削除","a11y.viewsrc":"ソースを表示: ",
    "saved.title":"定型質問","saved.add":"質問を保存","saved.run":"再実行","saved.delete":"削除",
    "saved.empty":"保存した質問はありません。",
    "saved.draft":"入力欄に保存する質問を入力してください。",
    "saved.first":"初回の回答を比較基準にしました。",
    "saved.incomplete":"回答が不完全なため、比較基準は更新されませんでした。",
    "saved.same":"前回と比べて回答本文と引用根拠に変更はありません。",
    "saved.text":"前回から回答本文が変わりました。",
    "saved.evidence":"前回から引用根拠が変わりました。",
    "a11y.citation":"引用 S","a11y.delnote":"ノートを削除","a11y.nbname":"書院名","a11y.ask":"質問","a11y.notetitle":"題","a11y.notebody":"本文"
  },
  en: {
    "app.title":"Shoin","app.lamp.on":"LLM connected","app.lamp.off":"LLM offline",
    "tabs.sources":"Sources","tabs.chat":"Chat","tabs.studio":"Studio",
    "sources.head":"SHELF","sources.empty.title":"The shelf is empty",
    "sources.empty.body":"Add a file or URL to start a cited conversation.",
    "sources.addurl":"Fetch","sources.added":"Source added","src.pages_failed":"⚠ {n} page(s) could not be extracted — index is incomplete","src.embed_short":"⚠ {n}/{total} chunks embedded — semantic search is partial",
    "nb.placeholder":"Name a new notebook","nb.create":"Create","nb.rename":"Rename","nb.delete":"Delete this notebook",
    "nb.empty.title":"No notebooks yet","nb.empty.body":"Name your first notebook to begin.",
    "nb.more":"Show {n} more notebooks","nb.srcount":"{n} sources",
    "chat.head":"DESK","chat.placeholder":"Ask your sources…","chat.ask":"Ask","chat.clear":"Clear",
    "chat.empty.title":"Start with a question","chat.empty.body":"Ask anything grounded in your sources.",
    "chat.you":"You","chat.shoin":"Shoin","chat.degraded":"search only",
    "chat.coverage.low":"low citation coverage","chat.invalid":"unverified citations",
    "chat.misattr":"possible wrong source","chat.numeric":"number not in source","chat.unit":"unit differs from source","chat.negation":"possible contradiction with source","chat.confirmed":"grounding confirmed",
    "chat.uncited":"uncited assertions","chat.uncited_supported":"source match — missing citation","chat.degenerate":"possible generation loop","chat.contradict":"contradictory statements",
    "chat.truncated":"possibly truncated answer","chat.truncated_hint":"generation stopped at the token limit",
    "chat.stream_dropped":"answer stream ended early",
    "chat.earlier":"— {n} earlier messages not shown —",
    "studio.head":"STUDIO","studio.briefing":"Briefing","studio.study_guide":"Study guide",
    "studio.faq":"FAQ","studio.timeline":"Timeline","studio.mindmap":"Mind map",
    "studio.mindmap.diagram":"Mind map diagram",
    "studio.audio":"Download audio (WAV)",
    "studio.empty.title":"No output yet","studio.empty.body":"Use the buttons above to generate content.",
    "studio.savenote":"Save as note","studio.savenote.ok":"Saved as note",
    "notes.head":"NOTES","notes.title":"Title","notes.body":"Body","notes.save":"Save note",
    "notes.empty.title":"No notes yet","notes.empty.body":"Add a note using the form below.",
    "notes.earlier":"— {n} earlier notes not shown —",
    "src.earlier":"— {n} earlier sources not shown —",
    "src.load_earlier":"Show {n} earlier sources",
    "chat.load_earlier":"Show {n} earlier messages",
    "notes.load_earlier":"Show {n} earlier notes",
    "src.more":"Show {n} more chunks",
    "src.changed":"Source changed — reopen it",
    "export.head":"Export","viewer.close":"Close",
    "reindex.head":"Embeddings","reindex.btn":"Rebuild embeddings",
    "reindex.hint":"Rebuild after changing the embedding model",
    "reindex.ok":"Re-embedded {n}/{total} chunks",
    "chat.export_md":"Save answer as Markdown","chat.export_docx":"Save answer as Word",
    "viewer.excerpt":"Supporting passage","viewer.full_src":"View full source","viewer.section":"Section:","viewer.cited_chunk":"cited here","viewer.match_label":"found:","viewer.match_fts":"full-text","viewer.match_vec":"semantic","viewer.match_lex":"lexical",
    "viewer.search_hit":"Search match",
    "viewer.saved_excerpt_only":"Saved excerpt only. The original source is not in this notebook.",
    "src.refresh":"Refresh","src.refresh.ok":"Source refreshed",
    "src.versions":"Versions and changes","src.replace":"Choose revised file",
    "src.version":"Version {rev}","src.diff.none":"No previous revision saved.",
    "src.diff.empty":"No passages added or removed.",
    "src.diff.show":"Show changes","src.version.open":"Open text","src.history.more":"Show earlier versions",
    "src.diff.more":"Show more changes",
    "src.rename":"Edit title","src.rename.ok":"Title updated",
    "src.scope":"In scope","chat.noscope":"Select at least one source to ask.",
    "banner.offline":"The lantern is out — no LLM connected. Citation search still works.",
    "err.generic":"Request failed. Is the server running?","busy":"Working…",
    "err.upload":"Could not import “{filename}”: {reason}",
    "err.upload.generic":"The upload failed. Please try again.",
    "err.upload.ingest_binary":"This file appears to be binary, not text.",
    "err.upload.ingest_docx_encrypted":"Save an unprotected copy as a Word .docx file.",
    "err.upload.ingest_archive_encrypted":"Save an unprotected copy of this document.",
    "err.upload.ingest_empty":"No text could be extracted from this file.",
    "search.open":"Search","search.title":"Search all notebooks","search.placeholder":"Keywords in sources…",
    "search.submit":"Search","search.loading":"Searching…","search.empty":"No matching sources.",
    "search.suggest":"Did you mean:",
    "search.error":"Could not search. Please try again.","search.notebook":"Open notebook",
    "err.upload.ingest_ocr_failed":"Local OCR could not read this document.",
    "err.upload.ingest_ocr_setup":"Install Tesseract with jpn and eng data and add it to PATH or set SHOIN_TESSERACT. For PDFs, also add Poppler's pdftoppm to PATH.",
    "err.upload.ingest_ocr_timeout":"Local OCR reached the time limit.",
    "err.upload.ingest_fetch_failed":"The uploaded file could not be read.",
    "err.upload.ingest_file_too_large":"This file exceeds the import limits.",
    "err.upload.ingest_notebook_full":"This notebook has reached its source text limit.",
    "err.upload.ingest_parse_failed":"The file could not be parsed.",
    "err.upload.ingest_pdf_support_missing":"PDF support is not installed.",
    "err.upload.ingest_unsupported_format":"This file format is not supported.",
    "err.upload.notebook_not_found":"The notebook could not be found.",
    "err.upload.source_already_exists":"This notebook already contains a source with the same content.",
    "chat.hint":"Tip: use -word to exclude (e.g. Python -legacy). / focuses, 1/2/3 switches panes",
    "a11y.lang":"Switch language","a11y.upload":"Upload file","a11y.url":"URL",
    "a11y.questions":"Suggested questions","a11y.delsrc":"Delete source","a11y.viewsrc":"View source: ",
    "saved.title":"Saved questions","saved.add":"Save question","saved.run":"Run again",
    "saved.delete":"Remove","saved.empty":"No saved questions.",
    "saved.draft":"Enter a question to save it.",
    "saved.first":"First answer recorded for comparison.",
    "saved.incomplete":"The answer was incomplete; the comparison baseline was not updated.",
    "saved.same":"Answer text and cited evidence are unchanged.",
    "saved.text":"Answer text changed since the previous run.",
    "saved.evidence":"Cited evidence changed since the previous run.",
    "a11y.citation":"Citation S","a11y.delnote":"Delete note","a11y.nbname":"Notebook name","a11y.ask":"Question","a11y.notetitle":"Title","a11y.notebody":"Body"
  }
};
// Storage can be outright disabled (private-mode restrictions, sandboxed
// iframes, cookies blocked): localStorage access throws SecurityError, and at
// script top level that kills the entire boot — page renders, every control
// dead. Accesses funnel through these guards; failures degrade to in-memory
// no-ops (language falls back per the precedence below; the toggle just
// doesn't persist).
const _lsGet = k => { try{ return localStorage.getItem(k) }catch(e){ return null } };
const _lsSet = (k,v) => { try{ localStorage.setItem(k,v) }catch(e){} };
// Precedence: an explicit toggle click (persisted to localStorage) always wins;
// otherwise the operator's SHOIN_LANG (server-injected into the meta tag below
// as a real 2-letter code — see server.py's _h_ui; an unsubstituted build-time
// placeholder is longer than 2 chars and is deliberately rejected by the
// length check, not a literal-string comparison, so this can't be fooled by
// the placeholder text appearing anywhere else in this file) is the
// configured default; otherwise the browser's own locale; "ja" is the final
// fallback if nothing else applies.
const _serverLang = document.querySelector('meta[name="shoin-lang"]')?.content;
let lang = _lsGet("shoin.lang")
  || (_serverLang && _serverLang.length === 2 ? _serverLang : null)
  || (navigator.language||"ja").slice(0,2);
if (!I18N[lang]) lang = "en";
const t = k => (I18N[lang] && I18N[lang][k]) || I18N.ja[k] || k;
function applyI18n(){
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach(el=>{el.textContent=t(el.dataset.i18n);});
  document.querySelectorAll("[data-i18n-ph]").forEach(el=>{el.placeholder=t(el.dataset.i18nPh);});
  document.querySelectorAll("[data-i18n-title]").forEach(el=>{el.title=t(el.dataset.i18nTitle);});
  document.querySelectorAll("[data-i18n-aria]").forEach(el=>{el.setAttribute("aria-label", t(el.dataset.i18nAria));});
  $("#langBtn").textContent = lang==="ja" ? "EN" : "日本語";
  $("#langBtn").setAttribute("aria-label", t("a11y.lang"));
}

/* ---------- helpers ---------- */
const $ = s => document.querySelector(s);
const el = (tag, cls, text) => { const n=document.createElement(tag); if(cls)n.className=cls; if(text!=null)n.textContent=text; return n; };
function embedNote(j){
  // Embed-skip surfacing: when the backend is configured for embeddings
  // (_embedOn from /api/health) but an ingest embedded fewer chunks than it
  // produced — endpoint failure, stored-model mismatch, or a partial batch —
  // the toast must not present the index as complete, the same reason
  // pages_failed is appended. Silent when embeddings are off: there 0
  // embedded is the first-class mode, not a degradation.
  return window._embedOn && j.n_embedded < j.n_chunks
    ? " " + t("src.embed_short").replace("{n}", j.n_embedded).replace("{total}", j.n_chunks)
    : "";
}
function toast(msg){ const x=$("#toast"); x.textContent=msg; x.style.display="block";
  clearTimeout(x._t); x._t=setTimeout(()=>x.style.display="none", 6000); }
function uploadErrorMessage(filename, err){
  const key = typeof err?.code === "string" ? `err.upload.${err.code.toLowerCase()}` : "err.upload.generic";
  const message = t(key);
  const reason = message === key ? t("err.upload.generic") : message;
  return t("err.upload").replace("{reason}", ()=>reason).replace("{filename}", ()=>filename);
}
async function api(path, opts){
  const r = await fetch(path, opts);
  if (!r.ok){
    let code=r.status, msg=t("err.generic");
    try{ const j=await r.json(); code=j.error.code; msg=j.error.message; }catch(_e){/* keep defaults */}
    throw Object.assign(new Error(`[${code}] ${msg}`), {code});
  }
  return r;
}
const jpost = (path, body) => api(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});

/* ---------- constants ---------- */
// Mirrors citation.COVERAGE_LOW (Python). An answer citing fewer than this
// fraction of its sources may be ignoring retrieved evidence; the CLI and the
// Markdown export warn on the same threshold (v0.2.138) — keep the three in sync.
const COVERAGE_LOW = 0.5;

/* ---------- state ---------- */
let notebooks = [], cur = null, srcIndex = new Map(); // source_id -> {s, title}
// Per-notebook selection scope for ask (source_ids, v0.2.632): srcSel holds
// the source ids a question is scoped to. knownIds tracks which ids have been
// seen, so a newly added source defaults to checked while an explicit uncheck
// survives the re-renders every mutation triggers via openNotebook().
const srcSel = new Set(), knownIds = new Set(); let selNb = -1;
// Stashes an uncommitted rename that's about to be torn down by a rebuild
// the user themselves triggered from the SAME row (clicking refresh while
// mid-rename) -- renderNotebook()'s own document.activeElement-based
// preservation can't see this case, because clicking a sibling button moves
// focus OFF the rename input before the rebuild ever runs. See the refresh
// button's onclick handler and renderNotebook()'s pendingRename logic.
let externalPendingRename = null;

/* ---------- notebooks & sources ---------- */
async function loadNotebooks(){
  try{
  const j = await (await api("/api/notebooks")).json();
  notebooks = j.notebooks || [];
  const ul = $("#nbList"); ul.replaceChildren();
  const mkNbRow = nb => {
    const li = el("li"); li.className = cur && cur.id===nb.id ? "cur":"";
    const name = el("span","name", nb.name);
    const c = el("span","c", t("nb.srcount").replace("{n}", nb.counts.sources));
    const ren = el("button","ren","✎"); ren.type="button"; ren.title=t("nb.rename"); ren.setAttribute("aria-label",t("nb.rename"));
    ren.onclick = async ev=>{
      ev.stopPropagation();
      const newName = prompt(t("nb.rename"), nb.name);
      if (!newName || !newName.trim()) return;
      ren.disabled = true; del.disabled = true;
      try{
        await api(`/api/notebooks/${nb.id}`, {method:"PATCH",
          headers:{"Content-Type":"application/json"}, body:JSON.stringify({name:newName.trim()})});
        if (cur && cur.id===nb.id) cur.name = newName.trim();
        loadNotebooks(); renderNotebook();
      }catch(e){ toast(e.message); ren.disabled = false; del.disabled = false; }
    };
    const del = el("button","ren del",null); del.textContent="×"; del.type="button";
    del.title=t("nb.delete"); del.setAttribute("aria-label", t("nb.delete"));
    del.onclick = async ev=>{
      ev.stopPropagation();
      if (!confirm(t("nb.delete"))) return;
      ren.disabled = true; del.disabled = true;
      try{
        await api(`/api/notebooks/${nb.id}`, {method:"DELETE"});
        if (cur && cur.id===nb.id) cur=null;
        loadNotebooks();
      }catch(e){ toast(e.message); ren.disabled = false; del.disabled = false; }
    };
    li.append(name,c,ren,del);
    li.onclick = () => openNotebook(nb.id);
    li.tabIndex=0; li.onkeydown=e=>{
      // Only the row itself may trigger the row action: a keydown bubbling up
      // from one of the row's own buttons (✎/×) must not fire it — the
      // preventDefault() below would ALSO cancel the focused button's native
      // Enter/Space activation, making that button keyboard-unreachable and
      // running openNotebook when the user asked for rename/delete.
      if (e.target!==li) return;
      if(e.key==="Enter"||e.key===" "){ e.preventDefault(); openNotebook(nb.id); } };
    return li;
  };
  for (const nb of notebooks) ul.append(mkNbRow(nb));
  // v0.2.696: the list response is now paged (total/offset/limit). Beyond the
  // first page a pager row fetches ?offset= pages and appends — same
  // src-more contract the source viewer uses. Absent `total` (older payload
  // shapes, stubbed tests) means "no more pages".
  const nbTotal = typeof j.total === "number" ? j.total : notebooks.length;
  if (notebooks.length < nbTotal){
    const holder = el("li","src-more");
    const btn = el("button","btn",
      t("nb.more").replace("{n}", nbTotal - notebooks.length));
    btn.type = "button";
    btn.onclick = async ()=>{
      btn.disabled = true;
      try{
        const pj = await (await api(`/api/notebooks?offset=${notebooks.length}`)).json();
        if (!holder.isConnected) return;  // a newer loadNotebooks rebuilt the list
        // The list is newest-first: a notebook created or deleted between
        // page fetches shifts the offset window, so a row already rendered
        // can arrive inside the next page. Same dedupe-with-refresh merge
        // as wireEarlierPager's offset-window guard (v0.2.702/711): the id
        // still dedupes, but the newer read overwrites the cached row AND
        // its DOM element, or a rename/count drift between pages stays on
        // screen until the next full reload.
        const seen = new Map(notebooks.map((x,i)=>[x.id, i]));
        for (const nb2 of (pj.notebooks || [])){
          const at = seen.get(nb2.id);
          if (at !== undefined){
            notebooks[at] = nb2;
            ul.children[at].replaceWith(mkNbRow(nb2));
            continue;
          }
          seen.set(nb2.id, notebooks.length);
          notebooks.push(nb2); ul.insertBefore(mkNbRow(nb2), holder);
        }
        const left = (typeof pj.total === "number" ? pj.total : notebooks.length)
          - notebooks.length;
        if (left > 0){ btn.textContent = t("nb.more").replace("{n}", left);
          btn.disabled = false; }
        else holder.remove();
      }catch(err){ btn.disabled = false; toast(err.message); }
    };
    holder.append(btn);
    ul.append(holder);
  }
  if (!notebooks.length){
    cur = null; renderNotebook();
    const e0 = el("div","empty"); e0.append(el("b",null,t("nb.empty.title")), el("span",null,t("nb.empty.body")));
    ul.append(e0);
  } else if (!cur){ openNotebook(notebooks[0].id); }
  }catch(e){ toast(e.message); }
}
// Requests can resolve out of order (click notebook A, then B; B's response
// arrives first) — last-write-wins would then leave the user looking at the
// notebook they did NOT select last.  Same _sealSeq-style guard openSeal uses
// for its async excerpt probes: the newest call wins; stale resolves discard.
let _nbSeq = 0;
async function openNotebook(id){
  const seq = ++_nbSeq;
  try{
    const j = await (await api(`/api/notebooks/${id}`)).json();
    if (seq !== _nbSeq) return;
    // Boundary normalization: inside render* every collection field exists,
    // so raw .forEach/.length reads and ?./||[] guards stay interchangeable.
    cur = {sources:[], messages:[], notes:[], studio:[], ...j};
    renderNotebook(); loadNotebooks();
  }catch(e){ if (seq === _nbSeq) toast(e.message); }
}
// Enters inline-rename mode for a source row. Factored out of the dblclick
// handler so renderNotebook() can also call it to RESTORE an in-progress,
// uncommitted edit after a re-render — every unrelated write in the app
// (note add/delete, upload, studio generate, clear-chat, ...) calls
// openNotebook() on success, which used to unconditionally tear down and
// rebuild #srcList, silently discarding whatever the user was mid-typing in
// a rename input elsewhere on the page with no warning.
function startSourceRename(s, tt, row, prefillValue){
  const nb = cur;  // capture notebook reference; cur may drift if user switches
  const input = document.createElement("input");
  input.type = "text"; input.className = "src-rename"; input.dataset.srcId = s.id;
  input.value = prefillValue !== undefined ? prefillValue : s.title;
  // Prevent clicks inside the input from propagating to row.onclick (showSource)
  input.onclick = e => e.stopPropagation();
  tt.replaceChildren(input, el("div","k", s.kind));
  input.focus(); input.select();
  let committed = false;
  const commit = async () => {
    if (committed) return; committed = true;
    const newTitle = input.value.trim();
    if (!newTitle || newTitle === s.title) { openNotebook(nb.id); return; }
    input.disabled = true;
    try {
      await api(`/api/sources/${s.id}`, {method:"PATCH", body:JSON.stringify({title:newTitle})});
      toast(t("src.rename.ok")); openNotebook(nb.id);
    } catch(e) { toast(e.message); openNotebook(nb.id); }
    finally { input.disabled = false; }
  };
  // relatedTarget check: if focus moves to another element within this row
  // (e.g. the delete or refresh button), skip blur-commit so the button click
  // fires normally on its own; the button's onclick rebuilds the DOM anyway.
  input.onblur = e => { if (row.contains(e.relatedTarget)) return; commit(); };
  input.onkeydown = e => {
    if (e.key==="Enter"){e.preventDefault();commit();}
    if (e.key==="Escape"){
      // Mark committed (so onblur's commit() below is a no-op) and blur
      // BEFORE reloading: renderNotebook()'s "preserve an in-progress
      // rename across an unrelated rebuild" logic keys off whether this
      // input is still document.activeElement, and since openNotebook()
      // is async, it would otherwise still be focused when the reload
      // completes — resurrecting the exact edit the user just cancelled
      // with the discarded text still in it.
      committed = true;
      input.blur();
      openNotebook(nb.id);
    }
  };
  return input;
}
function renderNotebook(){
  const savedPanel = $("#savedQuestions");
  if (savedPanel) savedPanel.open = false;
  $("#nbTitle").textContent = cur ? `${t("app.title")} — ${cur.name}` : t("app.title");
  $("#srcAdders").hidden = !cur;
  const list = $("#srcList");
  // Preserve an in-progress, uncommitted rename edit across this rebuild (see
  // startSourceRename's comment for why this is needed).
  const activeRename = document.activeElement;
  let pendingRename = null;
  if (activeRename && activeRename.classList?.contains("src-rename") && list.contains(activeRename)) {
    pendingRename = {
      srcId: Number(activeRename.dataset.srcId),
      value: activeRename.value,
      selStart: activeRename.selectionStart,
      selEnd: activeRename.selectionEnd,
    };
    // Removing a focused element from the DOM fires a native blur event.
    // startSourceRename's onblur handler would treat that as the user
    // navigating away and auto-commit the (uncommitted) edit via PATCH —
    // firing right as this rebuild is about to restore the same edit,
    // racing its own restoration. Detach the old handlers first: this input
    // is being replaced by a fresh one below with fresh handlers regardless.
    activeRename.onblur = null;
    activeRename.onkeydown = null;
  } else if (externalPendingRename) {
    // A sibling control in the same row (e.g. the refresh button) was
    // clicked while a rename was in progress, moving focus off the input
    // before this rebuild ran -- document.activeElement can't see it, but
    // the click handler stashed it here. See externalPendingRename's own
    // comment and the refresh button's onclick handler.
    pendingRename = externalPendingRename;
  }
  externalPendingRename = null;  // consume: a stash is only ever restored once
  list.replaceChildren();
  srcIndex.clear();
  if (cur){
    if (cur.id !== selNb){ selNb = cur.id; srcSel.clear(); knownIds.clear(); }
    const liveIds = new Set();
    cur.sources.forEach(s=>{
      liveIds.add(s.id);
      if (!knownIds.has(s.id)){ knownIds.add(s.id); srcSel.add(s.id); }
    });
    for (const id of [...knownIds]) if (!liveIds.has(id)){ knownIds.delete(id); srcSel.delete(id); }
    cur.sources.forEach((s,i)=>{
      srcIndex.set(s.id, {s:i+1, title:s.title});
      const row = el("div","src");
      const cb = el("input","src-sel");
      cb.type = "checkbox";
      cb.checked = srcSel.has(s.id);
      cb.setAttribute("aria-label", t("src.scope"));
      cb.setAttribute("title", t("src.scope"));
      cb.onclick = ev => ev.stopPropagation();
      cb.onchange = () => { if (cb.checked) srcSel.add(s.id); else srcSel.delete(s.id); updateScopeInfo(); };
      row.append(cb);
      row.append(el("span","no",`S${i+1}`));
      const tt = el("span","t", s.title); tt.append(el("div","k", s.kind));
      // Inline title editing: double-click turns the span into an input
      tt.ondblclick = ev => { ev.stopPropagation(); startSourceRename(s, tt, row); };
      tt.setAttribute("title", t("src.rename"));
      row.append(tt);
      // Refresh button: URL sources always, file sources while their
      // recorded path still exists (server-computed `refreshable`).
      if (s.refreshable) {
        const ref = el("button","src-act","↻"); ref.setAttribute("aria-label", t("src.refresh"));
        ref.setAttribute("title", t("src.refresh"));
        ref.onclick = async ev => { ev.stopPropagation();
          // Clicking this button moves focus off any in-progress rename
          // input in the SAME row before openNotebook()'s rebuild runs, so
          // renderNotebook()'s document.activeElement-based preservation
          // never sees it -- unlike unrelated background rebuilds (note
          // add/delete, upload, ...), this one is triggered by a sibling
          // control the user just clicked, silently discarding whatever
          // they were mid-typing with no commit, no restore, no toast. The
          // source isn't going away (unlike the delete button, where
          // discarding a pending rename is correct since it'd be moot) --
          // stash the uncommitted value so renderNotebook() can restore it
          // after the refresh completes, same as it does for those other
          // rebuilds.
          const renameInput = tt.querySelector("input.src-rename");
          if (renameInput) {
            const v = renameInput.value.trim();
            if (v && v !== s.title) {
              externalPendingRename = {
                srcId: s.id, value: renameInput.value,
                selStart: renameInput.selectionStart, selEnd: renameInput.selectionEnd,
              };
            }
            // Detach handlers: this input is about to be torn down by the
            // rebuild below regardless: no stale commit()/blur() should
            // fire on it afterward.
            renameInput.onblur = null; renameInput.onkeydown = null;
          }
          ref.disabled = true; ref.textContent = "…";
          try { const j = await (await api(`/api/sources/${s.id}/refresh`,{method:"POST"})).json();
            toast(t("src.refresh.ok") + (j.pages_failed ? " " + t("src.pages_failed").replace("{n}", j.pages_failed) : "") + embedNote(j));
            openNotebook(cur.id); }
          catch(e){ toast(e.message); ref.disabled=false; ref.textContent="↻"; } };
        row.append(ref);
      }
      const del = el("button","src-act",null); del.textContent = "×"; del.setAttribute("aria-label",t("a11y.delsrc"));
      del.onclick = async ev=>{ ev.stopPropagation();
        del.disabled = true;
        try{ await api(`/api/sources/${s.id}`,{method:"DELETE"}); openNotebook(cur.id);}
        catch(e){ toast(e.message); del.disabled = false; } };
      row.append(del);
      const view = () => showSource(s.id, s.title, null, null, null, null, null, s);
      row.onclick = () => { if (tt.querySelector("input.src-rename")) return; view(); };
      row.tabIndex = 0;
      row.setAttribute("role", "button");
      row.setAttribute("aria-label", t("a11y.viewsrc") + s.title);
      row.onkeydown = e => {
        // Same bubbled-keydown guard as the notebook rows: a keydown from the
        // row's own ↻/× buttons would have its native activation cancelled by
        // preventDefault() below (button unreachable by keyboard + wrong
        // command run), and Enter inside the in-place rename input would fire
        // showSource mid-commit. Fire only when the row itself is the target.
        if (e.target !== row) return;
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); view(); } };
      list.append(row);
      // Restore an in-progress rename AFTER the row is attached to the live
      // DOM — input.focus() inside startSourceRename() is a no-op on a
      // detached element, so this must run after list.append(row) above.
      if (pendingRename && pendingRename.srcId === s.id) {
        const restored = startSourceRename(s, tt, row, pendingRename.value);
        restored.setSelectionRange(pendingRename.selStart, pendingRename.selEnd);
      }
    });
    // Disclose the server-side sources cap (sources_omitted, v0.2.694)
    // rather than silently dropping the oldest rows — and make them
    // reachable (v0.2.697): the disclosure used to be dead text, so a
    // source past the cap could never join the scope set (scoped ask was
    // unreachable for it). The pager fetches /api/notebooks/{id}/sources
    // pages and rebuilds — the paged rows get the same checkbox/srcIndex
    // wiring a normal row has.
    wireEarlierPager(list, cur, "sources_omitted",
      "src.load_earlier", renderNotebook, async ()=>{
        const pj = await (await api(
          `/api/notebooks/${cur.id}/sources?offset=${cur.sources.length}`)).json();
        return {arr: cur.sources, rows: pj.sources || [], total: pj.total};
      });
    $("#srcEmpty").hidden = (cur.sources?.length||0)>0;
    updateScopeInfo();
    renderChatHistory(); renderStudio(); renderNotes(); refreshQuestions();
    $("#exMd").href = `/api/notebooks/${cur.id}/export?format=md`;
    $("#exBib").href = `/api/notebooks/${cur.id}/export?format=bibtex`;
    $("#exRis").href = `/api/notebooks/${cur.id}/export?format=ris`;
  } else {
    // No notebook selected: clear all dependent panes so deleted-notebook content
    // does not persist in the UI after the last notebook is removed.
    $("#srcEmpty").hidden = true;
    $("#chat").replaceChildren();
    $("#chatEmpty").hidden = false;
    $("#clearChat").hidden = true;
    $("#degBadge").hidden = true;
    $("#studioOut").replaceChildren();
    $("#noteList").replaceChildren();
    $("#qs").replaceChildren();
    // Export links keep their href from the last-open notebook otherwise:
    // a stale /api/notebooks/{deleted-id}/export link stays visible and
    // clickable, 404ing silently on click with no explanation to the user.
    $("#exMd").removeAttribute("href");
    $("#exBib").removeAttribute("href");
    $("#exRis").removeAttribute("href");
  }
}

/* ---------- citations: 蔵書印 chips ---------- */
function renderWithSeals(container, text, report){
  container.replaceChildren();
  // Match citation.py's NFKC-before-regex behavior: a JP-first local model
  // commonly emits full-width citation brackets/digits (［Ｓ１］), which the
  // backend already normalizes and verifies, but the ASCII-only \[ \] \d
  // regexes below would otherwise leave as dead, unstyled text.
  text = text.normalize("NFKC");
  const invalid = new Set((report && report.invalid) || []);
  const misattr = new Set((report && report.misattributed) || []);
  const numeric = new Set((report && report.numeric_mismatch) || []);
  const unit = new Set((report && report.unit_mismatch) || []);
  const negation = new Set((report && report.negation_mismatch) || []);
  const confirmed = new Set((report && report.confirmed) || []);
  const srcMap = (report && report.source_map) || {};
  const idMap = (report && report.source_id_map) || null;
  const excerpts = (report && report.source_excerpts) || {};
  const contexts = (report && report.source_contexts) || {};
  const chunkIds = (report && report.source_chunk_ids) || {};
  const details = (report && report.source_detail) || {};
  const revisions = (report && report.source_revisions) || {};
  // Match a whole bracket group, then pull every S-number inside it so that
  // combined citations like "[S1, S2]" render as two seals (matches backend).
  const reB = /\[([^\[\]]+)\]/g; let last = 0, m;
  while ((m = reB.exec(text))){
    const nums = [...m[1].matchAll(/[Ss]\s*(\d+)/g)].map(x => Number(x[1]));
    if (!nums.length) continue;           // not a citation bracket: leave as text
    if (m.index > last) container.append(document.createTextNode(text.slice(last, m.index)));
    nums.forEach((n, i) => {
      if (i) container.append(document.createTextNode(" "));
      const cls = invalid.has(n) ? " bad" : ((misattr.has(n)||numeric.has(n)||unit.has(n)||negation.has(n)) ? " mis" : (confirmed.has(n) ? " ok" : ""));
      const chip = el("button","seal" + cls, `S${n}`);
      chip.type="button";
      const name = srcMap[`S${n}`] || "";
      const section = contexts[`S${n}`] || "";
      const nameSec = name + (section ? " › " + section : "");
      chip.title = invalid.has(n) ? t("chat.invalid")
        : misattr.has(n) ? t("chat.misattr") + (name ? " — " + nameSec : "")
        : numeric.has(n) ? t("chat.numeric") + (name ? " — " + nameSec : "")
        : unit.has(n) ? t("chat.unit") + (name ? " — " + nameSec : "")
        : negation.has(n) ? t("chat.negation") + (name ? " — " + nameSec : "")
        : confirmed.has(n) ? t("chat.confirmed") + (name ? " — " + nameSec : "")
        : nameSec;
      chip.setAttribute("aria-label", t("a11y.citation") + n + (name ? ": " + nameSec : ""));
      chip.onclick = () => openSeal(n, srcMap, idMap, excerpts, contexts, chunkIds, details, revisions);
      container.append(chip);
    });
    last = reB.lastIndex;
  }
  if (last < text.length) container.append(document.createTextNode(text.slice(last)));
}
let _sealSeq = 0;
async function openSeal(n, srcMap, idMap, excerpts, contexts, chunkIds, details, revisions){
  const seq = ++_sealSeq;
  const sid = idMap && idMap[`S${n}`];
  const title = srcMap[`S${n}`];
  const excerpt = (excerpts && excerpts[`S${n}`]) || null;
  const section = (contexts && contexts[`S${n}`]) || null;
  const cited = (chunkIds && chunkIds[`S${n}`]) || null;
  const detail = (details && details[`S${n}`]) || null;
  if (sid){ showSource(sid, title || `S${n}`, excerpt, section, cited, detail, revisions?.[`S${n}`]); return; }
  const candidates = [];
  if (idMap == null){
    for (const [id, info] of srcIndex){ if (info.title === title) candidates.push(id); }
  }
  if (candidates.length === 1){ showSource(candidates[0], title, excerpt, section, cited, detail); return; }
  if (!candidates.length){
    if (excerpt) showSource(null, title || `S${n}`, excerpt, section, null, detail, revisions?.[`S${n}`]);
    else if (title) toast(title);
    return;
  }
  // Title collision (only reachable on pre-source_id_map reports): the first
  // match is not necessarily the cited source, and opening the wrong one is
  // silent misattribution on the surface built to prevent it.  When the stored
  // excerpt is available, look for a candidate whose chunk head appears in it.
  // _sealSeq guards the async probes against a second seal click racing in.
  if (excerpt){
    for (const id of candidates){
      try{
        const j = await (await api(`/api/sources/${id}/text`)).json();
        if (seq !== _sealSeq) return;
        if ((j.chunks || []).some(c => excerpt.includes(String(c.text).slice(0, 24)))){
          showSource(id, title, excerpt, section, cited, detail); return;
        }
      }catch(e){ /* probe failed — try the next candidate */ }
    }
  }
  if (seq === _sealSeq) showSource(candidates[0], title, excerpt, section, cited, detail);
}
let _srcAbort = null, _viewerOpener = null;
function closeViewer(){
  $("#viewer").classList.remove("open");
  if (_viewerOpener) { _viewerOpener.focus(); _viewerOpener = null; }
}
// Render a source's full text chunk-by-chunk, marking the chunks the answer was
// actually grounded in (citation_report.source_chunk_ids, v0.2.139) and scrolling
// to the first one. This is the last mile of "verifiable citation": the reader
// sees the cited wording in its original position, not just a detached excerpt.
// citedIds absent (old persisted report / Studio output) → plain text, unmarked.
function appendSourceChunks(container, chunks, citedIds, excerpt, continuing, searchHitId){
  const marked = new Set(citedIds || []);
  // chunks.id is a plain rowid (no AUTOINCREMENT) — a refreshed source's new
  // chunks can REUSE the ids an old report stored, so an id match alone can
  // pin the "cited here" mark on text the citation never saw (silent
  // misattribution). When the report's stored excerpt is available, only mark
  // a chunk whose head appears in it or that contains the whole saved passage
  // (model-free answers can cite a window from the middle of a chunk).
  // Without an excerpt there is nothing to verify, so keep id-only marking.
  const proofLength = 24;
  const provable = typeof excerpt === "string" && excerpt.length > 0;
  let first = null;
  (chunks || []).forEach((c, i) => {
    // Separator between every pair — including the page boundary when this
    // call appends a fetched page onto an already-rendered window
    // (continuing=true from the pager, v0.2.695).
    if (i || continuing) container.append(el("div","chunk-sep","⋯"));
    const text = String(c.text);
    const isCited = marked.has(c.id) && (!provable ||
      excerpt.includes(text.slice(0, proofLength)) ||
      (excerpt.length >= proofLength && text.includes(excerpt)));
    const isSearchHit = searchHitId != null && c.id === searchHitId && c.text === excerpt;
    const isMarked = isCited || isSearchHit;
    const block = el("div", isMarked ? "src-chunk cited-chunk" : "src-chunk", c.text);
    if (isMarked){
      block.prepend(el("div","cited-label", t(isSearchHit ? "viewer.search_hit" : "viewer.cited_chunk")));
      if (!first) first = block;
    }
    container.append(block);
  });
  return first;
}
function renderFullSource(container, chunks, citedIds, excerpt, searchHitId){
  container.replaceChildren();
  const first = appendSourceChunks(container, chunks, citedIds, excerpt, false, searchHitId);
  // Bring the first cited passage into view so a long document doesn't require
  // manual scanning. Guarded: no cited chunks (or an old report) → no scroll.
  if (first) first.scrollIntoView({block:"nearest"});
}
// v0.2.695: the text endpoint caps one response at SRC_TEXT_BYTES_MAX — when
// `truncated` is set, offer the next page on demand instead of dropping it
// (every row stays reachable; the disclosure count is honest via `total`).
function wireSrcTextPager(container, id, j, citedIds, excerpt, sig, pinnedRev, searchHitId){
  let next = j.next_offset, total = j.total, left = j.truncated;
  const rev = j.rev;
  if (!left) return;
  const holder = el("div","src-more");
  const btn = el("button","btn", t("src.more").replace("{n}", total - next));
  btn.type = "button";
  holder.append(btn);
  container.append(holder);
  btn.onclick = async () => {
    btn.disabled = true;
    try{
      const pin = pinnedRev == null ? "" : `&rev=${pinnedRev}`;
      const p = await (await api(`/api/sources/${id}/text?offset=${next}${pin}`, {signal:sig})).json();
      if (sig.aborted) return;
      holder.remove();
      // The pager's frame is the first page's snapshot: a refresh replacing
      // chunks mid-read shifts `total`, and a same-count edit shifts only
      // `rev` — either way splicing post-change rows under pre-change ones
      // silently tears the displayed document (v0.2.704, v0.2.706).
      if (p.total !== total || p.rev !== rev){ toast(t("src.changed")); return; }
      const first = appendSourceChunks(container, p.chunks, citedIds, excerpt, true, searchHitId);
      if (first && searchHitId != null) first.scrollIntoView({block:"nearest"});
      wireSrcTextPager(container, id, p, citedIds, excerpt, sig, pinnedRev, searchHitId);
    }catch(e){
      if (!sig.aborted){ btn.disabled = false; toast(e.message); }
    }
  };
}
async function showSource(id, title, excerpt, section, citedIds, detail, pinnedRev, source, searchHitId){
  if (_srcAbort) _srcAbort.abort();
  _srcAbort = new AbortController();
  const sig = _srcAbort.signal;
  if (!$("#viewer").classList.contains("open")) _viewerOpener = document.activeElement;
  $("#viewerTitle").textContent = title;
  const vt = $("#viewerText");
  vt.replaceChildren();
  const pin = pinnedRev == null ? "" : `?rev=${pinnedRev}`;
  const textUrl = `/api/sources/${id}/text` + pin;
  // Section breadcrumb (v0.2.130): shows WHICH section of the source the cited
  // passage came from. Rendered above the excerpt when present; absent for old
  // persisted reports or sources with no heading structure.
  if (section){
    vt.append(el("div","section-label", t("viewer.section") + " " + section));
  }
  // Retrieval provenance (v0.2.228): which channel surfaced this source —
  // BM25 rank and/or vector rank, plus the term-presence signal. A source
  // found only semantically (no full-text rank) is exactly the class where
  // unsupported claims live, so the why-it-surfaced signal sits next to the
  // what-it-said excerpt. Absent on old persisted reports.
  if (detail){
    const found = [];
    if (detail.rrf_bm25_rank) found.push(t("viewer.match_fts") + " #" + detail.rrf_bm25_rank);
    if (detail.rrf_vec_rank) found.push(t("viewer.match_vec") + " #" + detail.rrf_vec_rank);
    if (detail.lex) found.push(t("viewer.match_lex") + " " + Number(detail.lex).toFixed(2));
    if (found.length) vt.append(el("div","section-label", t("viewer.match_label") + " " + found.join(" + ")));
  }
  if (excerpt){
    if (pin) vt.append(el("div","section-label", t("src.version").replace("{rev}", pinnedRev)));
    // Show the retrieved passage immediately — no network round-trip needed.
    vt.append(el("div","excerpt-label", t("viewer.excerpt")));
    vt.append(el("div","excerpt", excerpt));
    if (id == null) vt.append(el("div","section-label", t("viewer.saved_excerpt_only")));
    $("#viewer").classList.add("open");
    $("#viewerClose").focus();
    if (id == null) return;
    // Lazy-load the full source text only when the user expands the details.
    const det = document.createElement("details"); det.className="full-src";
    const sum = document.createElement("summary"); sum.textContent = t("viewer.full_src");
    det.append(sum);
    det.addEventListener("toggle", async () => {
      if (!det.open || det.dataset.loaded) return;
      det.dataset.loaded = "1";
      // One body element per <details>: reused on retry so a failed fetch
      // can never leave a stale second placeholder behind.
      let body = det.querySelector(".full-body");
      if (!body){ body = el("div","full-body", "…"); det.append(body); }
      body.textContent = "…";
      try{
        const j = await (await api(textUrl, {signal:sig})).json();
        if (sig.aborted) return;
        renderFullSource(body, j.chunks, citedIds, excerpt, searchHitId);
        wireSrcTextPager(body, id, j, citedIds, excerpt, sig, pinnedRev, searchHitId);
      }catch(e){
        // Failure must clear `loaded` — collapse→reopen is the retry gesture,
        // and keeping the flag set would pin the error text on permanently.
        if (!sig.aborted){ delete det.dataset.loaded; body.textContent = e.message; }
      }
    });
    vt.append(det);
  } else {
    // No excerpt (old persisted message or Studio output): fetch immediately.
    try{
      const j = await (await api(textUrl, {signal:sig})).json();
      if (sig.aborted) return;
      renderFullSource(vt, j.chunks, citedIds);
      wireSrcTextPager(vt, id, j, citedIds, null, sig, pinnedRev);
      if (pinnedRev != null) vt.prepend(el("div","section-label", t("src.version").replace("{rev}", pinnedRev)));
      if (source){
        const options = el("div","src-more");
        const versions = el("button","btn", t("src.versions"));
        versions.onclick = () => showSourceVersions(vt, source, sig);
        options.append(versions);
        if (!/^https?:\/\//i.test(source.origin)){
          const replace = el("button","btn", t("src.replace"));
          replace.onclick = () => chooseSourceReplacement(source, sig);
          options.append(replace);
        }
        vt.prepend(options);
      }
      $("#viewer").classList.add("open");
      $("#viewerClose").focus();
    }catch(e){ if (!sig.aborted) toast(e.message); }
  }
}
async function showSourceVersions(container, source, sig){
  const id = source.id;
  const list = el("div",null);
  const changes = el("div",null);
  const back = el("button","btn", source.title);
  back.onclick = () => showSource(id, source.title, null, null, null, null, null, source);
  container.replaceChildren(back, list, changes);
  back.focus();
  const addVersions = async offset => {
    const j = await (await api(`/api/sources/${id}/versions?offset=${offset}`, {signal:sig})).json();
    if (sig.aborted) return;
    if (!j.history.length && !offset) list.append(el("p",null,t("src.diff.none")));
    for (const rev of j.history){
      const row = el("div","src-more", t("src.version").replace("{rev}", rev) + " ");
      const text = el("button","btn", t("src.version.open"));
      text.onclick = () => showSource(id, source.title, null, null, null, null, rev, source);
      const diff = el("button","btn", t("src.diff.show"));
      diff.onclick = () => showSourceDiff(changes, id, rev, sig);
      row.append(text, diff);
      list.append(row);
    }
    if (j.more){
      const more = el("button","btn", t("src.history.more"));
      more.onclick = async () => {
        more.disabled = true;
        try{ await addVersions(offset + j.history.length); more.remove(); }
        catch(e){ if (!sig.aborted){ more.disabled = false; toast(e.message); } }
      };
      list.append(more);
    }
  };
  try{ await addVersions(0); }
  catch(e){ if (!sig.aborted) toast(e.message); }
}
async function showSourceDiff(container, id, rev, sig){
  const body = el("div",null,"…");
  container.replaceChildren(body);
  const addPage = async (offset, current) => {
    const j = await (await api(`/api/sources/${id}/diff?rev=${rev}&offset=${offset}`, {signal:sig})).json();
    if (sig.aborted || body.parentNode !== container) return;
    if (!offset){
      body.replaceChildren(el("p",null,`r${j.from_rev} → r${j.to_rev}`));
      if (!j.changes.length) body.append(el("p",null,t("src.diff.empty")));
    }else if (j.to_rev !== current){
      toast(t("src.changed"));
      return;
    }
    for (const change of j.changes){
      const text = [change.section, change.text].filter(Boolean).join("\n");
      body.append(el("div","src-chunk", change.sign + " " + text));
    }
    if (j.more){
      const more = el("button","btn", t("src.diff.more"));
      more.onclick = async () => {
        more.disabled = true;
        try{ await addPage(offset + j.changes.length, j.to_rev); more.remove(); }
        catch(e){ if (!sig.aborted){ more.disabled = false; toast(e.message); } }
      };
      body.append(more);
    }
  };
  try{ await addPage(0); }
  catch(e){ if (!sig.aborted && body.parentNode === container) body.textContent = e.message; }
}
function chooseSourceReplacement(source, sig){
  const input = document.createElement("input");
  input.type = "file";
  input.accept = $("#fileInput").accept;
  input.onchange = async () => {
    const f = input.files[0];
    if (!f || sig.aborted) return;
    const nbId = cur?.id;
    try{
      const j = await (await api(`/api/sources/${source.id}/replace`, {method:"POST",
        headers:{"X-Filename":encodeURIComponent(f.name),"Content-Type":"application/octet-stream"}, body:f})).json();
      toast(t("src.refresh.ok") + (j.pages_failed ? " " + t("src.pages_failed").replace("{n}", j.pages_failed) : "") + embedNote(j));
      if (nbId != null && cur?.id === nbId) openNotebook(nbId);
      if (!sig.aborted) showSourceVersions($("#viewerText"), source, sig);
    }catch(err){ toast(uploadErrorMessage(f.name, err)); }
  };
  input.click();
}
$("#viewerClose").onclick = () => closeViewer();
$("#viewer").onclick = e => { if (e.target.id==="viewer") closeViewer(); };
// Focus trap: keep Tab/Shift-Tab within the dialog when open
$("#viewer").addEventListener("keydown", e=>{
  if (!$("#viewer").classList.contains("open")) return;
  if (e.key==="Escape"){ closeViewer(); return; }
  if (e.key!=="Tab") return;
  const focusable = Array.from($("#viewer").querySelectorAll(
    'button:not([disabled]),input:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'));
  if (!focusable.length) return;
  const first = focusable[0], last = focusable[focusable.length-1];
  if (e.shiftKey && document.activeElement===first){ e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement===last){ e.preventDefault(); first.focus(); }
});
document.addEventListener("keydown", e=>{ if(e.key==="Escape") closeViewer(); });

/* ---------- global search ---------- */
function renderGlobalSearchHits(list, hits, close){
  for (const hit of hits){
    const row = el("li", "search-hit");
    const preview = el("button", "search-preview");
    preview.type = "button";
    preview.append(el("strong", null, hit.title), el("span", "muted", hit.notebook),
      el("span", "search-snippet", hit.snippet ?? hit.text));
    preview.onclick = () => {
      close();
      showSource(hit.source_id, hit.title, hit.text, hit.section, null, null, null, null, hit.chunk_id);
    };
    const notebook = el("button", "btn", t("search.notebook"));
    notebook.type = "button";
    notebook.dataset.i18n = "search.notebook";
    notebook.onclick = () => { close(); openNotebook(hit.notebook_id); };
    row.append(preview, notebook);
    list.append(row);
  }
}
function wireGlobalSearch(dialog, trigger, closeButton, form, input, status, results){
  let pending = null;
  const setStatus = key => {
    if (key) status.dataset.i18n = key;
    else delete status.dataset.i18n;
    status.textContent = key ? t(key) : "";
  };
  const cancel = () => {
    if (!pending) return;
    pending.abort();
    pending = null;
    setStatus("");
  };
  const close = () => {
    cancel();
    dialog.close();
    trigger.focus();
  };
  trigger.onclick = () => { dialog.showModal(); input.focus(); };
  closeButton.onclick = close;
  dialog.addEventListener("close", () => { if (!dialog.open) cancel(); });
  form.onsubmit = async ev => {
    ev.preventDefault();
    const question = input.value.trim();
    if (!question) { input.focus(); return; }
    cancel();
    const request = pending = new AbortController();
    results.replaceChildren();
    setStatus("search.loading");
    try{
      const j = await (await api("/api/search", {method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({question}), signal:request.signal,
      })).json();
      if (pending !== request || !dialog.open) return;
      const hits = j.hits || [];
      renderGlobalSearchHits(results, hits, close);
      if (!hits.length && j.suggestions?.length){
        const row = el("li", "search-hit");
        const label = el("span", "muted", t("search.suggest"));
        label.dataset.i18n = "search.suggest";
        row.append(label);
        for (const suggestion of j.suggestions){
          const button = el("button", "btn", suggestion);
          button.type = "button";
          button.onclick = () => {
            input.value = suggestion;
            input.focus();
            return form.requestSubmit();
          };
          row.append(button);
        }
        results.append(row);
      }
      setStatus(hits.length ? "" : "search.empty");
    }catch(_e){
      if (pending === request && dialog.open) setStatus("search.error");
    }finally{
      if (pending === request) pending = null;
    }
  };
}
wireGlobalSearch($("#globalSearch"), $("#globalSearchOpen"), $("#globalSearchClose"),
  $("#globalSearchForm"), $("#globalSearchInput"), $("#globalSearchStatus"), $("#globalSearchResults"));

/* ---------- chat ---------- */
// The badge row beneath an assistant message or Studio card. Lives in one
// place because it is the SAME chain for all three surfaces (chat SSE, chat
// history, Studio) — when a new check lands, one copy per surface is how flags
// end up warning in one place and staying silent in another (v0.2.234-235).
function reportBadges(c, report){
  if (report.degraded) c.append(el("span","badge dim", t("chat.degraded")));
  if (report.invalid && report.invalid.length){
    const b = el("span","badge err", `⚠ ${t("chat.invalid")}: ` + report.invalid.map(i=>"S"+i).join(", "));
    c.append(b);
  }
  if (report.misattributed && report.misattributed.length){
    const sugg = report.misattributed_suggested || {};
    c.append(el("span","badge err", `⚠ ${t("chat.misattr")}: ` + report.misattributed.map(i=>"S"+i+(sugg["S"+i]?"→"+sugg["S"+i]:"")).join(", ")));
  }
  if (report.numeric_mismatch && report.numeric_mismatch.length){
    c.append(el("span","badge err", `⚠ ${t("chat.numeric")}: ` + report.numeric_mismatch.map(i=>"S"+i).join(", ")));
  }
  if (report.unit_mismatch && report.unit_mismatch.length){
    c.append(el("span","badge err", `⚠ ${t("chat.unit")}: ` + report.unit_mismatch.map(i=>"S"+i).join(", ")));
  }
  if (report.negation_mismatch && report.negation_mismatch.length){
    c.append(el("span","badge err", `⚠ ${t("chat.negation")}: ` + report.negation_mismatch.map(i=>"S"+i).join(", ")));
  }
  if (report.confirmed && report.confirmed.length){
    c.append(el("span","badge dim", `✓ ${t("chat.confirmed")}: ` + report.confirmed.map(i=>"S"+i).join(", ")));
  }
  if (report.uncited && report.uncited.length){
    const sup = new Set(report.uncited_supported || []);
    const supSrc = report.uncited_supported_source || {};
    const b = el("span","badge warn", `⚠ ${t("chat.uncited")}: ${report.uncited.length}`);
    // Grounded uncited = citation omission; ungrounded = the dangerous kind.
    b.title = report.uncited.map(s => sup.has(s) ? s + ` [${t("chat.uncited_supported")}→${supSrc[s] || ""}]` : s).join("\n");
    c.append(b);
  }
  if (report.degenerate && report.degenerate.length){
    const b = el("span","badge warn", `⚠ ${t("chat.degenerate")}: ${report.degenerate.length}`);
    b.title = report.degenerate.join("\n");
    c.append(b);
  }
  if (report.self_contradiction && report.self_contradiction.length){
    const b = el("span","badge warn", `⚠ ${t("chat.contradict")}: ${report.self_contradiction.length}`);
    b.title = report.self_contradiction.join("\n");
    c.append(b);
  }
  // report.truncated = the LLM answered to MAX_TOKENS (finish_reason "length").
  // The text is genuine but clipped mid-generation — warn rather than present
  // a truncated answer as complete (v0.2.245).
  if (report.truncated){
    const b = el("span","badge warn", `⚠ ${t("chat.truncated")}`);
    b.title = t("chat.truncated_hint");
    c.append(b);
  }
  if (typeof report.coverage==="number" && report.cited && report.cited.length && report.coverage < COVERAGE_LOW){
    c.append(el("span","badge warn", t("chat.coverage.low")));
  }
}
function addMsg(role, body, report){
  const wrap = el("div","msg "+role);
  wrap.append(el("div","who", role==="user" ? t("chat.you") : t("chat.shoin")));
  const bd = el("div","body");
  renderWithSeals(bd, body, report);
  wrap.append(bd);
  if (report && role!=="user"){
    const c = el("div","cites");
    reportBadges(c, report);
    if (c.children.length) wrap.append(c);
  }
  $("#chat").append(wrap);
  $("#chat").scrollTop = $("#chat").scrollHeight;
  return bd;
}
function appendAnswerExports(wrap, notebookId, messageId){
  const links = el("div","cites", null);
  for (const format of ["md", "docx"]){
    const key = "chat.export_" + format;
    const link = el("a", "btn", t(key));
    link.dataset.i18n = key;
    link.href = `/api/notebooks/${notebookId}/messages/${messageId}/export?format=${format}`;
    link.download = `answer-${notebookId}-${messageId}.${format}`;
    links.append(link);
  }
  wrap.append(links);
}
function renderChatHistory(){
  $("#degBadge").hidden = true;
  $("#chat").replaceChildren();
  // Disclose the server-side history cap (messages_omitted) — and make
  // it a pager (v0.2.698): a disclosure without a fetch left the older
  // log unreachable even though the ?offset= endpoint exists.
  wireEarlierPager($("#chat"), cur, "messages_omitted",
    "chat.load_earlier", renderChatHistory, async ()=>{
      const pj = await (await api(
        `/api/notebooks/${cur.id}/messages?offset=${cur.messages.length}`)).json();
      return {arr: cur.messages, rows: pj.messages || [], total: pj.total};
    });
  (cur.messages||[]).forEach(m=>{
    const body = addMsg(m.role==="user"?"user":"ai", m.body, m.report);
    if (m.role==="assistant" && m.body && m.id) appendAnswerExports(body.parentElement, cur.id, m.id);
  });
  const hasChat = (cur.messages||[]).length > 0;
  $("#chatEmpty").hidden = hasChat;
  $("#clearChat").hidden = !hasChat;
}
$("#clearChat").onclick = async ()=>{
  if (!cur) return;
  const btn = $("#clearChat");
  btn.disabled = true;
  try{
    await api(`/api/notebooks/${cur.id}/messages`, {method:"DELETE"});
    openNotebook(cur.id);
  }catch(e){ toast(e.message); }
  finally{ btn.disabled = false; }
};
async function refreshQuestions(){
  $("#qs").replaceChildren();
  // v0.2.684: no _llmOn gate — the endpoint itself returns the
  // _title_questions fallback when the model is unreachable (v0.2.660),
  // so skipping the request offline meant suggestions could never
  // appear without a live LLM.
  if (!cur || !cur.sources?.length) return;
  const nbId = cur.id;  // capture before await to detect notebook switches
  try{
    const j = await (await api(`/api/notebooks/${nbId}/questions`)).json();
    if (!cur || cur.id !== nbId) return;  // notebook changed while waiting
    (j.questions || []).forEach(q=>{
      const b = el("button","q-chip", q); b.type="button";
      b.onclick = ()=>{ $("#askInput").value=q; $("#askInput").focus(); };
      $("#qs").append(b);
    });
  }catch(_e){ /* suggestions are best-effort */ }
}
let _savedListSeq = 0;
async function refreshSavedQuestions(){
  const list = $("#savedList");
  list.replaceChildren();
  const seq = ++_savedListSeq;
  const nb = cur;
  if (!nb) return;
  const active = () => cur === nb && seq === _savedListSeq && $("#savedQuestions").open;
  try{
    const j = await (await api(`/api/notebooks/${nb.id}/saved-questions`)).json();
    if (!active()) return;
    if (!j.questions.length) list.append(el("p",null,t("saved.empty")));
    for (const q of j.questions){
      const row = el("div","msg");
      const run = el("button","btn",t("saved.run"));
      const del = el("button","btn",t("saved.delete"));
      const result = el("div",null);
      row.append(el("p",null,q.question),run,del,result);
      list.append(row);
      run.onclick = async () => {
        run.disabled = true; del.disabled = true;
        result.textContent = t("busy");
        try{
          const j = await (await api(`/api/notebooks/${nb.id}/saved-questions/${q.id}/run`, {method:"POST"})).json();
          if (!active()) return;
          result.replaceChildren();
          const changed = j.changed;
          const keys = !j.last_run_at ? ["saved.incomplete"]
            : !changed ? ["saved.first"]
            : !changed.text && !changed.evidence ? ["saved.same"]
            : [changed.text && "saved.text", changed.evidence && "saved.evidence"].filter(Boolean);
          for (const key of keys) result.append(el("div","section-label",t(key)));
          const body = el("div","body");
          renderWithSeals(body,j.answer,j.report);
          result.append(body);
          const badges = el("div","cites");
          reportBadges(badges,j.report);
          result.append(badges);
        }catch(e){ if (active()) result.textContent = e.message; }
        finally{ run.disabled = false; del.disabled = false; }
      };
      del.onclick = async () => {
        run.disabled = true; del.disabled = true;
        try{
          await api(`/api/notebooks/${nb.id}/saved-questions/${q.id}`, {method:"DELETE"});
          if (active()){
            row.remove();
            if (!list.children.length) list.append(el("p",null,t("saved.empty")));
          }
        }catch(e){ if (active()) toast(e.message); }
        finally{ run.disabled = false; del.disabled = false; }
      };
    }
  }catch(e){ if (active()) list.textContent = e.message; }
}
$("#savedQuestions").ontoggle = () => {
  if ($("#savedQuestions").open) refreshSavedQuestions();
  else ++_savedListSeq;
};
$("#saveQuestion").onclick = async () => {
  const nb = cur;
  if (!nb) return;
  const question = $("#askInput").value.trim();
  if (!question){ toast(t("saved.draft")); return; }
  const btn = $("#saveQuestion");
  btn.disabled = true;
  try{
    await jpost(`/api/notebooks/${nb.id}/saved-questions`, {question});
    if (cur !== nb) return;
    const panel = $("#savedQuestions");
    if (panel.open) refreshSavedQuestions();
    else panel.open = true;
  }catch(e){ if (cur === nb) toast(e.message); }
  finally{ btn.disabled = false; }
};
// v0.2.697/698: a cap disclosure is a pager, not dead text — every
// *_omitted field is accompanied by a GET ...?offset= scan endpoint the
// UI must actually call, or the rows beyond the cap are unreachable
// (for sources that meant they could never join srcSel, so scoped ask
// was physically impossible for them; for messages/notes the older
// history simply could not be viewed). One click merges one page:
// `fetch` is a per-kind literal-endpoint callback (kept at each call
// site so the route pins can resolve the URL) returning
// {arr, rows, total}; the DESC rows are unshifted so the ASC list stays
// oldest-first, the omitted counter recomputes from total, and the
// passed-in render re-runs so new rows get the same wiring. Parameters
// keep the function side-effect-pure for the node harness. `target` is
// deliberately not named `cur`: the click handler must compare against
// the LIVE module-level cur to drop a page that resolves after the
// user switched notebooks — a `cur` parameter would shadow it and the
// guard could never fire.
function wireEarlierPager(list, target, omitKey, i18nKey, render, fetch){
  if (!target[omitKey]) return;
  const holder = el("div","src-more");
  const btn = el("button","btn",
    t(i18nKey).replace("{n}", target[omitKey]));
  btn.type = "button";
  btn.onclick = async ()=>{
    btn.disabled = true;
    const nb = target;
    try{
      const r = await fetch();
      // A page can resolve after the user switched notebooks — cur now
      // points at a different object, so merging would inject this nb's
      // rows into that nb's array and rewrite its omitted counter.
      if (cur !== nb) return;
      // unshift each DESC page row -> the list stays oldest-first. The id
      // map absorbs a concurrent add shifting the offset window, and a
      // re-encountered row REFRESHES the cached copy's fields rather than
      // being skipped whole: a rename (sources) or any mutable field edit
      // between pages must not leave the stale value on screen until the
      // next full reload (v0.2.711, product-review #95).
      const seen = new Map(r.arr.map(x=>[x.id, x]));
      for (const row of r.rows){
        const prev = seen.get(row.id);
        if (prev !== undefined){ Object.assign(prev, row); continue; }
        seen.set(row.id, row); r.arr.unshift(row);
      }
      nb[omitKey] = Math.max(0,
        (typeof r.total === "number" ? r.total : r.arr.length)
        - r.arr.length);
      render();
    }catch(err){ btn.disabled = false; toast(err.message); }
  };
  holder.append(btn);
  list.prepend(holder);
}

function scopeSelection(){
  const live = (cur && cur.sources ? cur.sources : []).map(s=>s.id);
  return {live, sel: live.filter(id=>srcSel.has(id))};
}
function scopedIds(sel, live){
  // Absent field == whole notebook (the API treats an empty source_ids the
  // same); only a partial selection is worth sending — null means "omit".
  return sel.length && sel.length < live.length ? sel : null;
}
function updateScopeInfo(){
  const info = $("#srcSelInfo"); if (!info) return;
  if (!cur || !cur.sources || !cur.sources.length){ info.textContent = ""; return; }
  info.textContent = `${scopeSelection().sel.length}/${cur.sources.length}`;
}
$("#askForm").onsubmit = async e=>{
  e.preventDefault();
  if (!cur) return;
  const nbId = cur.id;
  const q = $("#askInput").value.trim(); if(!q) return;
  const scope = scopeSelection();
  // Sources exist but every one is unchecked — asking would silently query the
  // whole notebook (source_ids:[] is unscoped), the opposite of the user's
  // intent, so refuse before the input is cleared.
  if (scope.live.length && !scope.sel.length){ toast(t("chat.noscope")); return; }
  $("#askInput").value=""; $("#chatEmpty").hidden=true;
  addMsg("user", q, null);
  const bd = addMsg("ai", "", null);
  bd.append(el("span","spin", t("busy")));
  $("#askBtn").disabled = true;
  let acc = "", gotDone = false, failed = false;
  // Baseline for the drop-recovery poll below: the last persisted assistant
  // body BEFORE this ask lands — captured while `cur` still holds this
  // notebook's detail (v0.2.665).
  const _asst0 = (cur && cur.messages || []).filter(m=>m.role==="assistant");
  const _baseAsstBody = _asst0.length ? _asst0[_asst0.length-1].body : null;
  try{
    const ids = scopedIds(scope.sel, scope.live);
    const r = await jpost(`/api/notebooks/${nbId}/ask`, ids ? {question:q, source_ids:ids} : {question:q});
    const reader = r.body.getReader(); const dec = new TextDecoder();
    let buf = "";
    for(;;){
      const {done, value} = await reader.read(); if (done) break;
      buf += dec.decode(value, {stream:true});
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0){
        const frame = buf.slice(0,i); buf = buf.slice(i+2);
        let ev="message", data="";
        for (const line of frame.split("\n")){
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        let j; try{ j = JSON.parse(data); }catch(_e){ continue; }
        // meta frames carry the source list, but every field is also present in
        // the done frame's report (source_map/source_id_map) — nothing to store.
        if (ev==="delta"){ acc += j.text ?? ""; bd.textContent = acc; $("#chat").scrollTop = $("#chat").scrollHeight; }
        else if (ev==="done"){
          gotDone = true;
          const rpt = j.report || {};
          // Pane-head degraded badge: the done frame carries `degraded` — this
          // is the per-answer retrieval-only signal (LLM nominally on but the
          // call errored), distinct from the global banner's "LLM off".
          $("#degBadge").hidden = !j.degraded;
          renderWithSeals(bd, acc, rpt);
          const wrap = bd.parentElement, c = el("div","cites");
          reportBadges(c, rpt);
          if (c.children.length) wrap.append(c);
          if (j.message_id && acc) appendAnswerExports(wrap, nbId, j.message_id);
          $("#chat").scrollTop = $("#chat").scrollHeight;
        }
        else if (ev==="error"){
          // The server can fail mid-stream: without this branch the partial
          // answer just freezes with zero signal (the catch path only sees
          // network-level errors, not an SSE "error" frame).
          failed = true;
          toast(j.message || j.code || "");
        }
      }
    }
    if (!gotDone && !failed){
      // Stream ended without a done frame (a proxy or network cut): the server
      // keeps generating after a client drop and persists the COMPLETE answer
      // once finished (v0.2.665), so poll briefly for a NEW last assistant
      // row — a single immediate fetch can race the persist and freeze on the
      // previous turn's message.
      let restored = false;
      for (let tries=0; tries<10 && !restored; tries++){
        if (tries) await new Promise(r=>setTimeout(r,2000));
        try{
          const d = await (await api(`/api/notebooks/${nbId}`)).json();
          const asst = (d.messages||[]).filter(m=>m.role==="assistant");
          const last = asst[asst.length-1];
          if (last && last.body !== _baseAsstBody){
            acc = last.body || "";
            bd.replaceChildren();
            renderWithSeals(bd, acc, last.report || null);
            const c = el("div","cites"); reportBadges(c, last.report || {});
            if (c.children.length) bd.parentElement.append(c);
            if (last.id && acc) appendAnswerExports(bd.parentElement, nbId, last.id);
            $("#degBadge").hidden = !(last.report && last.report.degraded);
            restored = true;
          }
        }catch(_e){ /* keep polling — a transient fetch failure retries like the first */ }
      }
      if (!restored){ if (!acc) bd.replaceChildren(); toast(t("chat.stream_dropped")); }
    }
  }catch(err){ bd.textContent=""; toast(err.message); }
  finally{
    $("#askBtn").disabled = false;
    // If the stream closed before any delta/done event (e.g. server error after meta),
    // bd still holds the spinner — clear it so it doesn't linger permanently.
    if (!acc) bd.replaceChildren();
  }
};

/* ---------- studio & notes ---------- */
const KINDS = ["briefing","study_guide","faq","timeline","mindmap"];
function buildKindButtons(){
  const k = $("#kinds"); k.replaceChildren();
  KINDS.forEach(kind=>{
    const b = el("button","btn", t("studio."+kind)); b.type="button";
    b.onclick = async ()=>{
      if (!cur || !cur.sources?.length) return;
      b.disabled = true; const old=b.textContent; b.textContent=t("busy");
      try{ await jpost(`/api/notebooks/${cur.id}/studio`, {kind}); openNotebook(cur.id); }
      catch(e){ toast(e.message); }
      finally{ b.disabled=false; b.textContent=old; }
    };
    k.append(b);
  });
}
function mindMapNodes(body){
  const lines = body.split(/\r?\n/).filter(line=>line.trim());
  if (/^```(?:markdown|md)?$/i.test(lines[0]?.trim()) && lines.at(-1)?.trim() === "```"){
    lines.shift(); lines.pop();
  }
  const nodes = [], ancestors = [];
  for (const line of lines){
    const bullet = line.match(/^([ \t]*)[-*+][ \t]+(\S.*)$/);
    if (!bullet) return [];
    const indent = bullet[1].replace(/\t/g, "    ").length;
    const previous = ancestors.at(-1);
    if (previous && indent < previous.indent && !ancestors.some(node=>node.indent === indent)){
      return [];
    }
    while (ancestors.length && indent <= ancestors.at(-1).indent) ancestors.pop();
    if (ancestors.length >= 3 || (!ancestors.length && nodes.length)) return [];
    const node = {indent, label:bullet[2].trim(), parent:ancestors.at(-1),
      x:8 + 24 * ancestors.length, y:8 + 34 * nodes.length};
    ancestors.push(node);
    nodes.push(node);
  }
  return nodes;
}
function mindMapDiagram(body){
  const nodes = mindMapNodes(body);
  if (nodes.length < 2) return null;
  const svgEl = (tag, attrs)=>{
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    return node;
  };
  const svg = svgEl("svg", {"aria-hidden":"true", class:"mindmap-diagram"});
  let width = 0;
  for (const {parent, x, y} of nodes){
    if (parent){
      svg.append(svgEl("path", {d:`M ${parent.x + 12} ${parent.y + 26} V ${y + 13} H ${x}`}));
    }
  }
  for (const {label, x, y} of nodes){
    const boxWidth = [...label].reduce((n, c)=>n + (c.codePointAt(0) < 128 ? 9 : 16), 16);
    width = Math.max(width, x + boxWidth + 8);
    svg.append(svgEl("rect", {x, y, width:boxWidth, height:26, rx:4}));
    const text = svgEl("text", {x:x + 8, y:y + 13, "dominant-baseline":"central"});
    text.textContent = label;
    svg.append(text);
  }
  const height = nodes.at(-1).y + 34;
  svg.setAttribute("width", width);
  svg.setAttribute("height", height);
  const frame = el("section","mindmap-frame", null);
  frame.setAttribute("aria-label", t("studio.mindmap.diagram"));
  frame.tabIndex = 0;
  frame.append(svg);
  return frame;
}
function studioAudioButton(nbId){
  const button = el("button","btn", t("studio.audio"));
  button.type = "button";
  button.onclick = async ()=>{
    button.disabled = true;
    button.textContent = t("busy");
    try{
      const reply = await api(`/api/notebooks/${nbId}/studio/audio`, {method:"POST"});
      const url = URL.createObjectURL(await reply.blob());
      const link = el("a");
      link.href = url;
      link.download = `briefing-${nbId}.wav`;
      link.hidden = true;
      document.body.append(link);
      try{ link.click(); }
      finally{ link.remove(); setTimeout(()=>URL.revokeObjectURL(url), 1000); }
    }catch(e){ toast(e.message); }
    finally{ button.disabled = false; button.textContent = t("studio.audio"); }
  };
  return button;
}
function renderStudio(){
  const out = $("#studioOut"); out.replaceChildren();
  const items = cur.studio||[];
  if (!items.length){
    const e0 = el("div","empty"); e0.append(el("b",null,t("studio.empty.title")), el("span",null,t("studio.empty.body")));
    out.append(e0); return;
  }
  items.forEach(o=>{
    const card = el("div","card");
    const h = el("h4",null,t("studio."+o.kind));
    if (o.report) reportBadges(h, o.report);
    card.append(h);
    if (o.kind === "mindmap"){
      const diagram = mindMapDiagram(o.body);
      if (diagram) card.append(diagram);
    }
    const bd = el("div","bd"); renderWithSeals(bd, o.body, o.report); card.append(bd);
    // REQ-103's "studio output -> note": without this button the only path was
    // manual copy-paste into the note form — the spec capability existed in
    // name only. Saves via the same POST /notes endpoint the form uses; the
    // raw body (not the seal-rendered DOM) is what a note should store.
    const sn = el("button","btn",t("studio.savenote"));
    sn.setAttribute("aria-label", t("studio.savenote"));
    sn.onclick = async ()=>{ sn.disabled = true;
      try{
        await jpost(`/api/notebooks/${cur.id}/notes`, {title: t("studio."+o.kind), body: o.body});
        toast(t("studio.savenote.ok")); openNotebook(cur.id);
      }catch(e){ toast(e.message); } finally{ sn.disabled = false; } };
    card.append(sn);
    if (o.kind === "briefing" && cur.audio_enabled) card.append(studioAudioButton(cur.id));
    out.append(card);
  });
}
function renderNotes(){
  const out = $("#noteList"); out.replaceChildren();
  const items = cur.notes||[];
  if (!items.length){
    const e0 = el("div","empty"); e0.append(el("b",null,t("notes.empty.title")), el("span",null,t("notes.empty.body")));
    out.append(e0); return;
  }
  // Disclose the server-side notes cap (notes_omitted) — and make it a
  // pager (v0.2.698). The old disclosure line was also appended at the
  // BOTTOM, i.e. below the newest note, while cur.notes is oldest-first —
  // the marker sat at the wrong end. Prepending it here fixes the
  // position and makes the omitted rows reachable.
  wireEarlierPager(out, cur, "notes_omitted",
    "notes.load_earlier", renderNotes, async ()=>{
      const pj = await (await api(
        `/api/notebooks/${cur.id}/notes?offset=${cur.notes.length}`)).json();
      return {arr: cur.notes, rows: pj.notes || [], total: pj.total};
    });
  items.forEach(n=>{
    const card = el("div","card");
    const x = el("button","x","×"); x.setAttribute("aria-label",t("a11y.delnote"));
    x.onclick = async ()=>{ x.disabled = true; try{ await api(`/api/notes/${n.id}`,{method:"DELETE"}); openNotebook(cur.id);}catch(e){toast(e.message);} finally{ x.disabled = false; } };
    card.append(x, el("h4",null,n.title), el("div","bd",n.body));
    out.append(card);
  });
}
$("#noteForm").onsubmit = async e=>{
  e.preventDefault(); if(!cur) return;
  const nbId = cur.id;
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  try{
    await jpost(`/api/notebooks/${nbId}/notes`, {title:$("#noteTitle").value, body:$("#noteBody").value});
    $("#noteTitle").value=""; $("#noteBody").value=""; openNotebook(nbId);
  }catch(err){ toast(err.message); }
  finally{ btn.disabled = false; }
};
$("#reindexBtn").onclick = async ()=>{
  if (!cur) return;
  const btn = $("#reindexBtn");
  btn.disabled = true; const old = btn.textContent; btn.textContent = t("busy");
  try{
    const j = await (await api(`/api/notebooks/${cur.id}/reindex`, {method:"POST"})).json();
    toast(t("reindex.ok").replace("{n}", j.n_embedded).replace("{total}", j.n_total));
  }catch(err){ toast(err.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};

/* ---------- adders ---------- */
$("#nbForm").onsubmit = async e=>{
  e.preventDefault();
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  try{
    const j = await (await jpost("/api/notebooks", {name:$("#nbName").value})).json();
    $("#nbName").value=""; await openNotebook(j.id);
  }catch(err){ toast(err.message); }
  finally{ btn.disabled = false; }
};
$("#fileInput").onchange = async e=>{
  const f = e.target.files[0]; if(!f || !cur) return;
  const nbId = cur.id;
  e.target.disabled = true;
  try{
    const j = await (await api(`/api/notebooks/${nbId}/upload`, {method:"POST",
      headers:{"X-Filename":encodeURIComponent(f.name),"Content-Type":"application/octet-stream"}, body:f})).json();
    e.target.value=""; toast(t("sources.added") + (j.pages_failed ? " " + t("src.pages_failed").replace("{n}", j.pages_failed) : "") + embedNote(j)); openNotebook(nbId);
  }catch(err){ e.target.value=""; toast(uploadErrorMessage(f.name, err)); }
  finally{ e.target.disabled = false; }
};
$("#urlBtn").onclick = async ()=>{
  const u = $("#urlInput").value.trim(); if(!u || !cur) return;
  const nbId = cur.id;
  const btn = $("#urlBtn");
  btn.disabled = true; const old = btn.textContent; btn.textContent = t("busy");
  try{ const j = await (await jpost(`/api/notebooks/${nbId}/sources`, {target:u})).json();
    $("#urlInput").value=""; toast(t("sources.added") + (j.pages_failed ? " " + t("src.pages_failed").replace("{n}", j.pages_failed) : "") + embedNote(j)); openNotebook(nbId);
  }catch(err){ toast(err.message); }
  finally{ btn.disabled = false; btn.textContent = old; }
};

/* ---------- tabs / lang / health ---------- */
const selectTab = b=>{
  document.querySelectorAll(".tabs button").forEach(x=>x.setAttribute("aria-selected","false"));
  b.setAttribute("aria-selected","true");
  document.querySelectorAll(".pane").forEach(p=>p.classList.remove("active"));
  $("#"+b.dataset.pane).classList.add("active");
};
document.querySelectorAll(".tabs button").forEach(b=>{
  b.onclick = ()=>selectTab(b);
  // WAI-ARIA tabs: arrows move focus+selection, Home/End jump to the ends.
  b.onkeydown = e=>{
    if (!["ArrowLeft","ArrowRight","Home","End"].includes(e.key)) return;
    e.preventDefault();
    const tabs=[...document.querySelectorAll(".tabs button")];
    const i=tabs.indexOf(b);
    const n = e.key==="Home" ? 0 : e.key==="End" ? tabs.length-1
      : (i + (e.key==="ArrowRight"?1:-1) + tabs.length) % tabs.length;
    tabs[n].focus(); selectTab(tabs[n]);
  };
});
$("#langBtn").onclick = ()=>{
  lang = lang==="ja" ? "en":"ja"; _lsSet("shoin.lang", lang);
  applyI18n(); buildKindButtons(); if (cur) renderNotebook();
  loadNotebooks();
};
/* Global shortcuts (v0.2.642): `/` focuses the question box, 1/2/3 select the
   pane at that position in the tab row — same discovery surface as the
   always-present tab strip on narrow viewports. Inert while typing in an
   editable element, so they never steal keys from an input. */
document.addEventListener("keydown", e=>{
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
  // the viewer owns the keys while open — a .focus() into the page behind
  // it would punch through its focus trap
  if ($("#viewer").classList.contains("open") || $("#globalSearch")?.open) return;
  const el = e.target;
  const tag = el && el.tagName;
  if (tag==="INPUT" || tag==="TEXTAREA" || tag==="SELECT" ||
      (el && el.isContentEditable)) return;
  if (e.key==="/"){ e.preventDefault(); $("#askInput").focus(); return; }
  const i = {"1":0, "2":1, "3":2}[e.key];
  if (i==null) return;
  const tabs = [...document.querySelectorAll(".tabs button")];
  if (!tabs[i]) return;
  e.preventDefault(); tabs[i].focus(); selectTab(tabs[i]);
});
async function health(){
  try{
    const j = await (await api("/api/health")).json();
    const wasOn = !!window._llmOn;
    window._llmOn = !!j.llm;
    window._embedOn = !!j.embed_model;
    $("#lamp").classList.toggle("on", j.llm);
    $("#lampText").textContent = j.llm ? t("app.lamp.on") : t("app.lamp.off");
    const parts = [];
    if (j.model) parts.push(`LLM: ${j.model}`);
    if (j.embed_model) parts.push(`embed: ${j.embed_model}`);
    $("#lamp").title = parts.join(" / ");
    const b = $("#banner");
    b.style.display = j.llm ? "none" : "block";
    if (!j.llm) b.textContent = t("banner.offline");
    // Re-fetch questions when LLM goes from off→on (e.g. first health check
    // completes after notebook was already loaded, or LLM restarts).
    if (!wasOn && j.llm) refreshQuestions();
  }catch(_e){
    window._llmOn=false;
    window._embedOn=false;
    // Unreachable/invalid health response: the lamp must not keep claiming the
    // LLM is on while _llmOn says otherwise — show the same offline state the
    // !j.llm branch uses instead of leaving a stale green light.
    $("#lamp").classList.remove("on");
    $("#lampText").textContent = t("app.lamp.off");
    const b = $("#banner");
    b.style.display = "block";
    b.textContent = t("banner.offline");
  }
}

/* ---------- boot ---------- */
applyI18n(); buildKindButtons();
health(); setInterval(health, 20000);
loadNotebooks().catch(e=>toast(e.message));
