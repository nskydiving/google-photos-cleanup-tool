"use strict";
const app = document.getElementById("app");
const STATUS_JA = { running: "解析中", reviewing: "レビュー中", exported: "書き出し済み", approved: "承認済み", executed: "削除実行済み", error: "エラー" };

function bindBack() {
  const b = document.getElementById("back");
  if (b) b.onclick = (e) => { e.preventDefault(); clearInterval(pollTimer); viewHome(); };
}

function runHeadHTML(run) {
  return `<div class="page-head"><button id="back">← 一覧へ戻る</button><h2>${esc(run.label)} <span class="status" data-s="${esc(run.status)}">${STATUS_JA[run.status] || run.status}</span></h2></div>`;
}

async function api(method, path, body) {
  const r = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}
const fmtKB = (kb) => (kb >= 1024 ? (kb / 1024).toFixed(1) + " MB" : Math.round(kb) + " KB");
const thumbURL = (m) => `/runs/${cur.run.id}/thumbs/${esc(m.thumb || "")}`;
const stripPhotoHTML = (m, meta) => `<div class="photo"><img loading="lazy" src="${thumbURL(m)}" data-lb="${m.item_id}" alt=""><div class="fn" title="${esc(m.filename)}">${esc(m.filename)}</div>${meta || ""}</div>`;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------------- ホーム ---------------- */

/* ---------------- ページ振り分け（URLのパスで画面を区別する） ---------------- */
function setRoute(path) {
  if (location.pathname !== path) history.pushState(null, "", path);
}

async function viewHome() {
  setRoute("/");
  app.classList.remove("run-executed");
  app.innerHTML = '<p class="muted">読み込み中…</p>';
  lastView = { type: "home" };
  const runs = await api("GET", "/api/runs");
  const capOf = (r, s) => (r.status === "executed" ? (r.actual_kb ?? s.savings_kb) : s.savings_kb);
  const rowHTML = (r) => {
    const s = r.summary ? JSON.parse(r.summary) : {};
    const cap = capOf(r, s);
    return `<tr>
      <td><a href="#" data-open="${r.id}">${esc(r.label)}</a></td>
      <td>${esc((r.created_at || "").replace("T", " ").slice(0, 16))}</td>
      <td>${s.photos ?? "-"}</td><td>${s.groups ?? "-"}</td>
      <td>${cap ? `${fmtKB(cap)} <span class="cap-tag">${r.status === "executed" ? "実績" : "見込み"}</span>` : "-"}</td>
      <td><span class="status" data-s="${esc(r.status)}">${esc(STATUS_JA[r.status] || r.status)}</span></td>
      <td><button class="del-record" data-del="${r.id}">記録を削除</button></td></tr>`;
  };
  const execRuns = runs.filter((r) => r.status === "executed");
  const totalFreed = execRuns.reduce((a, r) => a + (capOf(r, r.summary ? JSON.parse(r.summary) : {}) || 0), 0);
  const nextRun = runs.find((r) => r.status === "approved") || runs.find((r) => r.status === "reviewing");
  const nextStep = nextRun ? `
    <div class="next-step"><div class="next-step-text"><b>次にやること</b><span>${nextRun.status === "approved" ? `「${esc(nextRun.label)}」は承認済みです。AIアシスタントに削除の実行を依頼できます。` : `「${esc(nextRun.label)}」の確認が途中です。`}<span id="next-step-detail"></span></span></div><button class="primary" data-open="${nextRun.id}">内容を確認する</button></div>` : "";
  app.innerHTML = `
    ${nextStep}
    <h2>新しく解析する</h2>
    <div class="card" id="f-card"><div class="form-grid">
      <label>名前（あとで見分けるためのものです） <input id="f-label" placeholder="例: 2026年9月以降" style="width:220px"></label>
      <div class="muted">解析したい写真・動画のファイル（ZIP可）を、下のボタンから指定してください（複数選択できます）。ファイルをこの枠の中へドラッグ＆ドロップしても指定できます</div>
      <div class="input-row">
        <button id="f-pick-files" type="button">ファイル（ZIP可）を選択</button>
        <input id="f-files" type="file" multiple accept=".zip,image/*,video/*" hidden>
      </div>
      <div id="f-inputs"></div>
      <div class="muted">ファイルを選ぶと上にファイル名が並びます。各ファイルに「取得した時期・まとまり」（例: 「2026年12月」「結婚式アルバム」など）を入れておくと、撮影日時のない写真を削除するときの手がかりになります（任意）</div>
      <div>
        対象の期間（任意）:
        <select id="f-year"><option value="">年で選ぶ</option></select>
        <div class="muted">年を選ぶと、その1年分だけが対象になります。選ばなければ全て対象です</div>
        <details><summary>日付で細かく指定する</summary>
          <input type="date" id="f-from"> 〜 <input type="date" id="f-to">
          <div class="muted">入力したファイルの中から、撮影日がこの期間に入る写真だけを対象にします</div>
        </details>
      </div>
      <details><summary>詳しい設定（通常は変更不要です）</summary>
        <div class="muted">候補の拾い方を調整したいときだけ変更してください。空欄の場合は既定値を使います</div>
        <div class="form-grid">
          <label>同時刻とみなす時間差（秒） <input id="t-smsec" type="number" placeholder="既定 120" style="width:110px">
            <div class="muted">別のカメラで撮った写真を「同じ場面」とみなす撮影時刻の差。広げるほど提案が増えるが、無関係な写真も混ざりやすい</div></label>
          <label>同時刻の類似度の下限 <input id="t-smclip" type="number" step="0.01" placeholder="既定 0.72" style="width:110px">
            <div class="muted">見た目の似ている度合い（最大1）。上げるほど厳しく、下げるほど多く拾う</div></label>
          <label>グループの最大枚数 <input id="t-maxg" type="number" placeholder="既定 9" style="width:110px">
            <div class="muted">似た写真の連鎖でグループが膨らみすぎるのを防ぐ上限。これを超えるグループは候補外になる</div></label>
          <label>グループを分ける時間間隔（秒） <input id="t-gap" type="number" placeholder="既定 300" style="width:110px">
            <div class="muted">グループ内で撮影時刻がこの間隔以上空いたら、別のグループに分ける</div></label>
        </div>
      </details>
      <div><button class="primary" id="f-create">解析を開始</button> <span id="f-msg"></span></div>
    </div></div>
    <h2>解析の履歴</h2>
    <p class="muted">1回の解析ごとに、ここに履歴が増えます。各行の「記録を削除」は作業データだけが対象で、Googleフォトの写真は削除されません</p>
    ${execRuns.length ? `<p class="total-freed">これまでに空けた容量の合計: <b>${fmtKB(totalFreed)}</b>（削除実行済み ${execRuns.length} 件）</p>` : ""}
    <div class="hist-filter"><label>状態で絞り込む <select id="h-filter"><option value="">全て</option><option value="reviewing">レビュー中</option><option value="approved">承認済み</option><option value="executed">削除実行済み</option><option value="running">解析中</option><option value="error">エラー</option></select></label></div>
    <table><thead><tr><th>名前</th><th>作成日時</th><th>写真の数</th><th>グループの数</th><th>空く容量</th><th>状態</th><th></th></tr></thead><tbody id="h-rows"></tbody></table>
`;
  if (nextRun && nextRun.status === "reviewing") {
    api("GET", `/api/runs/${nextRun.id}`).then((d) => {
      const el = document.getElementById("next-step-detail");
      if (!el || !d.state) return;
      const total = d.state.groups.length;
      const rev = d.state.groups.filter((g) => g.reviewed).length;
      el.textContent = `確認済みは ${rev}/${total} グループで、未確認は ${total - rev} グループです。`;
    }).catch(() => {});
  }
  const inputs = [];
  const renderInputs = () => {
    document.getElementById("f-inputs").innerHTML = inputs.map((p, i) => `<div class="input-row"><input value="${esc(p.path)}" readonly><input data-batch="${i}" placeholder="取得した時期・まとまり（任意）: 2026-12" value="${esc(p.batch || "")}" style="width:200px"><button data-rm="${i}">削除</button></div>`).join("");
    app.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => { inputs.splice(+b.dataset.rm, 1); renderInputs(); }));
    app.querySelectorAll("[data-batch]").forEach((b) => (b.onchange = () => {
      const nb = normBatch(b.value);
      inputs[+b.dataset.batch].batch = nb || b.value.trim();
      if (nb) b.value = nb;
      suggestLabel(nb || b.value.trim());
    }));
  };
  const addPath = (p) => { if (p && !inputs.some((x) => x.path === p)) { inputs.push({ path: p, batch: "" }); renderInputs(); } };
  const normBatch = (v) => {
    // 日付らしい書き方は形式をそろえる（「2026年12月」→「2026-12」、「2026年」→「2026」）。
    // それ以外（アルバム名など）は自由な文字列としてそのまま使うため null を返す
    const s = String(v || "").trim();
    const m = s.match(/(20\d{2})[-/年](0?[1-9]|1[0-2])月?(?!\d)/);
    if (m) return `${m[1]}-${m[2].padStart(2, "0")}`;
    const y = s.match(/^(20\d{2})年?$/);
    return y ? y[1] : null;
  };
  const suggestLabel = (name) => {
    const el = document.getElementById("f-label");
    if (!el || el.value.trim() || !name) return;
    const mm = String(name).match(/(20\d{2})[-_年](0?[1-9]|1[0-2])月?(?!\d)/);
    if (mm) { el.value = `${mm[1]}年${+mm[2]}月`; return; }
    const ym = String(name).match(/(20\d{2})/);
    if (ym) el.value = `${ym[1]}年`;
  };
  const uploadPicked = async (fileList) => {
    const files = [...fileList];
    if (!files.length) return;
    const msg = document.getElementById("f-msg");
    const uid = "u" + Date.now().toString(36) + Math.floor(Math.random() * 1e6).toString(36);
    const totalMB = files.reduce((a, f) => a + f.size, 0) / 1048576;
    const paths = [];
    try {
      for (let i = 0; i < files.length; i++) {
        const f = files[i];
        msg.textContent = `送信中 ${i + 1}/${files.length} ファイル（合計 ${totalMB.toFixed(0)} MB）… このままお待ちください`;
        const res = await fetch("/api/upload", {
          method: "POST",
          headers: {
            "X-Upload-Id": uid,
            "X-Filename": encodeURIComponent(f.name),
            "X-Relpath": encodeURIComponent(f.webkitRelativePath || f.name),
          },
          body: f,
        }).then((r) => r.json());
        if (res.error) throw new Error(res.error);
        paths.push(res.stored_path);
        suggestLabel(f.name);
      }
      paths.forEach((p) => addPath(p));
      msg.textContent = "";
    } catch (e) {
      msg.innerHTML = `<span class="err">${esc(e.message)}</span>`;
    }
  };
  document.getElementById("f-pick-files").onclick = () => document.getElementById("f-files").click();
  document.getElementById("f-files").onchange = (ev) => { uploadPicked(ev.target.files); ev.target.value = ""; };
  const fCard = document.getElementById("f-card");
  ["dragenter", "dragover"].forEach((ev) => fCard.addEventListener(ev, (e) => { e.preventDefault(); fCard.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((ev) => fCard.addEventListener(ev, (e) => { e.preventDefault(); fCard.classList.remove("dragover"); }));
  fCard.addEventListener("drop", (e) => { uploadPicked(e.dataTransfer.files); });
  // 対象期間: 「年で選ぶ」で1年分を自動入力（カレンダーで微調整も可）
  const thisYear = new Date().getFullYear();
  const yearSel = document.getElementById("f-year");
  for (let y = thisYear + 1; y >= 2015; y--) yearSel.insertAdjacentHTML("beforeend", `<option value="${y}">${y}年</option>`);
  yearSel.onchange = () => {
    if (!yearSel.value) return;
    document.getElementById("f-from").value = `${yearSel.value}-01-01`;
    document.getElementById("f-to").value = `${yearSel.value}-12-31`;
    const el = document.getElementById("f-label");
    if (el && !el.value.trim()) el.value = `${yearSel.value}年`;
  };
  const periodFrom = () => document.getElementById("f-from").value || null;
  const periodTo = () => document.getElementById("f-to").value || null;
  document.getElementById("f-create").onclick = async () => {
    const msg = document.getElementById("f-msg");
    if (!inputs.length) { msg.innerHTML = '<span class="err">まず「ファイル（ZIP可）を選択」から、写真のファイルを選んでください</span>'; return; }
    const num = (id) => { const v = document.getElementById(id).value; return v === "" ? null : Number(v); };
    // 取得した時期・まとまりは、入力欄の現在値をそのまま取り込む（change イベントの発火タイミングに依存しない）
    app.querySelectorAll("[data-batch]").forEach((b) => { inputs[+b.dataset.batch].batch = normBatch(b.value) || b.value.trim(); });
    const badBatch = inputs.find((p) => p.batch && p.batch.length > 100);
    if (badBatch) { msg.innerHTML = `<span class="err">取得した時期・まとまりは100文字以内で入力してください: ${esc(badBatch.batch)}</span>`; return; }
    try {
      const r = await api("POST", "/api/runs", {
        label: document.getElementById("f-label").value.trim(),
        inputs: inputs.map((p) => ({ path: p.path, batch: p.batch || undefined })),
        options: {
          date_from: periodFrom(),
          date_to: periodTo(),
          thresholds: { same_moment_sec: num("t-smsec"), same_moment_clip: num("t-smclip"), max_group_size: num("t-maxg"), group_gap_sec: num("t-gap") },
        },
      });
      viewRun(r.run_id);
    } catch (e) { msg.innerHTML = `<span class="err">${esc(e.message)}（直らないときは AIアシスタント（Muse 推奨）に相談してください）</span>`; }
  };
  const bindRowEvents = () => {
    app.querySelectorAll("[data-open]").forEach((a) => (a.onclick = (ev) => { ev.preventDefault(); viewRun(a.dataset.open); }));
    app.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      if (!confirm("この解析の記録と作業データを削除しますか？（Googleフォトの写真は削除されません）")) return;
      await api("DELETE", `/api/runs/${b.dataset.del}`);
      viewHome();
    }));
  };
  const renderRows = () => {
    const f = (document.getElementById("h-filter") || {}).value || "";
    const list = runs.filter((r) => !f || r.status === f);
    document.getElementById("h-rows").innerHTML = list.length ? list.map(rowHTML).join("")
      : `<tr><td colspan="7" class="muted">${runs.length ? "該当する解析がありません" : "まだ解析がありません。上の「新しく解析する」から始められます"}</td></tr>`;
    bindRowEvents();
  };
  document.getElementById("h-filter").onchange = renderRows;
  renderRows();
}

/* ---------------- 使い方ページ ---------------- */
function viewHelp() {
  setRoute("/help");
  app.classList.remove("run-executed");
  clearInterval(pollTimer);
  app.innerHTML = `
    <p><button id="help-back">← 戻る</button></p>
    <h2>使い方</h2>
    <div class="card">
      <div class="guide-steps">
        <div class="step"><span class="step-no">1</span><div><b>解析する</b><span class="step-text">GoogleフォトからダウンロードしたZIP（写真をまとめたファイル）などのファイルを指定すると、似た写真を自動でグループにまとめます。写真の取り出し方が分からないときは、AIアシスタント（Muse 推奨）に頼んでください</span></div></div>
        <div class="step"><span class="step-no">2</span><div><b>残す写真を選ぶ</b><span class="step-text">グループごとに「残す／削除」を選びます。「おすすめ」の表示と「おすすめに戻す」が目安になります。「確認済みにする」を押したグループは、確認を取り消すまで変更できなくなります</span></div></div>
        <div class="step"><span class="step-no">3</span><div><b>承認して削除</b><span class="step-text">削除リストを作成して承認したら、画面に出る「AIへの依頼文をコピー」を押して、お使いのAIアシスタントのチャットに貼り付けて送ってください。AIがGoogleフォトで削除を実行します</span></div></div>
      </div>
    </div>
    <div class="card help-sec" id="help-safety">
      <h3>安全について</h3>
      <ul class="help-list">
        <li><b>解析と選択の段階では、元の写真は変更されません。</b>削除されるのは、承認したあとにAIが実行するときだけです</li>
        <li><b>削除はGoogleフォトのゴミ箱への移動です。</b>ゴミ箱の中で30日間は復元できます（30日を過ぎると自動で完全に削除されます）</li>
        <li><b>共有写真（他の人が所有する写真）は対象になりません。</b>実行時に共有写真と分かったものは、消さずに報告されます</li>
      </ul>
    </div>
    <div class="card help-sec" id="help-screen">
      <h3>画面の見方</h3>
      <div class="defs">
        <span class="badge">重複（同じ写真）</span><p>同じ写真が2回アップロードされたもの。再圧縮や形式が違っても中身は同じ写真です</p>
        <span class="badge">ほぼ同じ写真</span><p>別々に撮られた写真ですが、見た目がほぼ同じもの（連写の近いコマなど）</p>
        <span class="badge">似ている写真</span><p>同じ場面の撮り直しや連写など、構図が似ているもの</p>
      </div>
      <p>「おすすめ」は、そのグループで容量が一番小さい写真につきます。「確認済みにする」は、そのグループを見終わった印です。操作バーの「確認済み n/N」で進み具合が分かります。</p>
      <p>「同じ場面の写真」「同時刻・別カメラの提案」は参考表示です。削除したいものが含まれていたら「候補グループにする」で候補に移せます。</p>
      <p>動画は重複・類似の判定対象ではありません。入力に含まれていても、候補にはなりません。</p>
    </div>
    <div class="card help-sec" id="help-trouble">
      <h3>困ったとき</h3>
      <ul class="help-list">
        <li><b>画面が表示されない・真っ白なとき:</b> ツールのフォルダにある起動用のファイル（Mac は start.command、Windows は start.bat）をダブルクリックして起動し直してから、ページを再読み込みしてください。それでも直らないときは AIアシスタント（Muse 推奨）に相談してください</li>
        <li><b>解析をやり直したいとき:</b> ホームの「新しく解析する」から同じ入力でもう一度作成できます（以前の解析は残ります。選択は解析ごとに別です）</li>
      </ul>
    </div>
    <p><button id="help-back2">← 戻る</button></p>`;
  const back = () => {
    if (lastView.type === "run") viewRun(lastView.id);
    else viewHome();
  };
  document.getElementById("help-back").onclick = back;
  document.getElementById("help-back2").onclick = back;
}

/* ---------------- 実行ビュー ---------------- */
let cur = null; // {run, candidates, state}
let lastView = { type: "home" };
let pollTimer = null;
let itemById = new Map();
let sharpPct = new Map(); // item_id -> 下位パーセンタイル(0-100, 小さいほどブレ)
let compareSet = [];
let fltQ = "";
let fltUnrev = false;
let fltSort = "savings";

async function viewRun(runId) {
  setRoute("/runs/" + runId);
  lastView = { type: "run", id: runId };
  clearInterval(pollTimer);
  compareSet = [];
  fltQ = "";
  fltUnrev = false;
  app.innerHTML = '<p class="muted">読み込み中…</p>';
  const data = await api("GET", `/api/runs/${runId}`);
  cur = data;
  if (data.run.status === "running") {
    app.innerHTML = runHeadHTML(data.run) + `<div class="card"><p style="margin:0"><b>解析しています。</b>写真の枚数によっては数十分かかることがあります。この画面を開いたままお待ちください（自動で更新されます）。終わると、写真を選ぶ画面に切り替わります。</p><p class="muted" id="run-progress" style="margin:10px 0 0"></p></div><details><summary>詳しい記録を見る</summary><pre class="log" id="log"></pre></details>`;
    bindBack();
    const tick = async () => {
      const l = await api("GET", `/api/runs/${runId}/log`).catch(() => null);
      const el = document.getElementById("log");
      if (l && el) el.textContent = l.log;
      const prog = document.getElementById("run-progress");
      if (prog) {
        const started = new Date(data.run.created_at).getTime();
        const sec = Math.max(0, Math.floor((Date.now() - started) / 1000));
        let txt = `経過時間: ${Math.floor(sec / 60)}分${sec % 60}秒`;
        if (l && l.log) {
          const frac = [...l.log.trim().split("\n")].reverse().map((x) => x.match(/\d+\s*\/\s*\d+/)).find(Boolean);
          if (frac) txt += `　処理状況: ${frac[0]}`;
        }
        prog.textContent = txt;
      }
      const d2 = await api("GET", `/api/runs/${runId}`).catch(() => null);
      if (d2 && d2.run.status !== "running") { clearInterval(pollTimer); viewRun(runId); }
    };
    tick();
    pollTimer = setInterval(tick, 2000);
    return;
  }
  if (!data.candidates) {
    app.innerHTML = runHeadHTML(data.run) + `<p class="err">解析に失敗しました。</p><p>もう一度試しても直らないときは、AIアシスタント（Muse 推奨）に相談してください。詳しい記録は下にあります。</p><pre class="log" id="log"></pre>`;
    bindBack();
    const l = await api("GET", `/api/runs/${runId}/log`).catch(() => null);
    if (l) document.getElementById("log").textContent = l.log;
    return;
  }
  itemById = new Map(cur.candidates.items.map((i) => [i.item_id, i]));
  const sharps = cur.candidates.items.filter((i) => i.sharpness != null).map((i) => i.sharpness).sort((a, b) => a - b);
  const upperBound = (v) => { let lo = 0, hi = sharps.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (sharps[mid] <= v) lo = mid + 1; else hi = mid; } return lo; };
  sharpPct = new Map(cur.candidates.items.filter((i) => i.sharpness != null).map((i) => [i.item_id, Math.round(100 * upperBound(i.sharpness) / Math.max(sharps.length, 1))]));
  renderReview();
}

function groupState(gid) { return cur.state.groups.find((g) => g.group_id === gid); }

function displayGroups() {
  const out = cur.candidates.groups.map((g) => ({ ...g, kind: "cand" }));
  for (const mo of cur.state.moments || []) {
    const cl = cur.candidates.same_moment_groups[mo.cluster_idx];
    out.push({
      group_id: mo.group_id, kind: "moment", cluster_idx: mo.cluster_idx,
      members: cl.members, keep_item_id: mo.keep_item_id, savings_kb: mo.savings_kb,
      date: (cl.members[0].datetime || "").slice(0, 10), tier: 2,
      duplicate_upload: false, sequence_run: false, people_warning: false,
    });
  }
  for (const cx of cur.state.contexts || []) {
    const cl = cur.candidates.context_groups[cx.cluster_idx];
    const sizes = cl.members.map((m) => m.size_kb);
    out.push({
      group_id: cx.group_id, kind: "context", cluster_idx: cx.cluster_idx,
      members: cl.members, keep_item_id: null,
      savings_kb: Math.round((sizes.reduce((a, b) => a + b, 0) - Math.min(...sizes)) * 10) / 10,
      date: cl.date || (cl.members[0].datetime || "").slice(0, 10), tier: 2,
      duplicate_upload: false, sequence_run: true, people_warning: false,
    });
  }
  return out;
}

function reasonOf(g) {
  if (g.kind === "moment") return "same_moment_extra";
  if (g.kind === "context") return "manual_scene";
  return g.duplicate_upload ? "duplicate" : g.sequence_run ? "sequence_extra" : "similar_burst";
}

function blurSectionItems() {
  const inGroup = new Set(cur.candidates.groups.flatMap((g) => g.members.map((m) => m.item_id)));
  return cur.candidates.blurry.filter((b) => !inGroup.has(b.item_id));
}

const reasonName = { duplicate: "重複", similar_burst: "類似", sequence_extra: "一続きの撮影の余分", same_moment_extra: "同時刻の別カメラ", blurry: "不鮮明", manual_scene: "同じ場面（手動で候補化）" };

function summaryCalc() {
  let del = 0, kb = 0; const byReason = {};
  const seen = new Set();
  for (const g of displayGroups()) {
    const st = groupState(g.group_id);
    const reason = reasonOf(g);
    for (const m of g.members) {
      if (st.actions[m.item_id].action === "delete" && !seen.has(m.item_id)) {
        seen.add(m.item_id); del++; kb += m.size_kb; byReason[reason] = (byReason[reason] || 0) + 1;
      }
    }
  }
  for (const b of blurSectionItems()) {
    if ((cur.state.blur[b.item_id] || "keep") === "delete" && !seen.has(b.item_id)) {
      seen.add(b.item_id); del++; kb += b.size_kb; byReason.blurry = (byReason.blurry || 0) + 1;
    }
  }
  const reviewed = cur.state.groups.filter((g) => g.reviewed).length;
  return { del, kb, byReason, reviewed, totalGroups: cur.state.groups.length };
}

function stateNote() {
  const run = cur.run;
  if (run.status === "approved") return "承認済みです。内容は固定され、ボタンは押せなくなっています。上の「AIへの依頼文をコピー」を押して、チャットに貼り付けて送ると、AIが削除を実行します。修正したい場合は「承認を取り消して修正する」を押してください（再度「削除リストを作成して承認する」が必要です）";
  if (run.status === "executed") return "削除は実行済みです。削除した写真はGoogleフォトのゴミ箱にあり、30日以内であれば戻せます。この画面では選択を変更できません";
  const s = summaryCalc();
  if (s.totalGroups > 0 && s.reviewed >= s.totalGroups) return "全てのグループを確認しました。「削除リストを作成して承認する」を押してください（この時点ではまだ写真は消えません）";
  if (run.exported_at) return "選択を変更したため、以前の削除リストは無効になりました。もう一度「削除リストを作成して承認する」を押してください";
  return "選び終わったら「削除リストを作成して承認する」を押してください（この時点ではまだ写真は消えません）";
}

function reviewedText(s) {
  if (!s.totalGroups) return "確認済み 0/0 グループ";
  if (s.reviewed >= s.totalGroups) return `確認済み ${s.reviewed}/${s.totalGroups} グループ（全て確認済みです）`;
  return `確認済み ${s.reviewed}/${s.totalGroups} グループ（あと ${s.totalGroups - s.reviewed} グループ）`;
}

function refreshSummary() {
  const s = summaryCalc();
  const set = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
  set("sum-del", `${s.del}件`);
  set("sum-kb", fmtKB(s.kb));
  set("sum-byreason", Object.entries(s.byReason).map(([k, v]) => `${reasonName[k] || k}: ${v}`).join("、"));
  set("sum-reviewed", reviewedText(s));
  set("bb-del", `${s.del}件`);
  set("bb-kb", fmtKB(s.kb));
  set("bb-reviewed", reviewedText(s));
  set("state-note", stateNote());
  const allRev = s.totalGroups > 0 && s.reviewed >= s.totalGroups;
  for (const id of ["btn-export", "bb-export"]) {
    const b = document.getElementById(id);
    if (b) b.classList.toggle("ready", allRev);
  }
  const prog = document.getElementById("sum-prog-i");
  if (prog) prog.style.width = `${s.totalGroups ? Math.round(100 * s.reviewed / s.totalGroups) : 0}%`;
}

function refreshGroupCard(gid) {
  const old = document.querySelector(`[data-gid="${CSS.escape(gid)}"]`);
  if (!old) { renderGroups(); return; }
  if (fltUnrev && groupState(gid).reviewed) { old.remove(); return; }
  const g = displayGroups().find((x) => x.group_id === gid);
  if (!g) { old.remove(); return; }
  const oldStrip = old.querySelector(".photos.strip");
  const sl = oldStrip ? oldStrip.scrollLeft : null;
  const tmp = document.createElement("div");
  tmp.innerHTML = groupCardHTML(g);
  const neu = tmp.firstElementChild;
  old.replaceWith(neu);
  if (sl != null) {
    const ns = neu.querySelector(".photos.strip");
    if (ns) ns.scrollLeft = sl;
  }
  bindGroupEvents(neu);
}

let toastTimer = null;
function hideToast() {
  const t = document.getElementById("toast");
  if (t) { t.classList.add("hidden"); t.innerHTML = ""; }
}
function showToast(msg, onUndo, durationMs) {
  const t = document.getElementById("toast");
  if (!t) return;
  t.innerHTML = `<span>${esc(msg)}</span>${onUndo ? '<button id="toast-undo">元に戻す</button>' : ""}`;
  t.classList.remove("hidden");
  if (onUndo) document.getElementById("toast-undo").onclick = async () => { hideToast(); await onUndo(); };
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, durationMs || 8000);
}

function renderReview() {
  const run = cur.run, cand = cur.candidates;
  const s = summaryCalc();
  app.innerHTML = `
    ${runHeadHTML(run)}
    <div id="summarybar">
      <div class="sum-stats">
        <span class="sum-main">削除対象 <b id="sum-del">${s.del}件</b> / <b id="sum-kb">${fmtKB(s.kb)}</b></span>
        <span class="muted" id="sum-byreason">${Object.entries(s.byReason).map(([k, v]) => `${reasonName[k] || k}: ${v}`).join("、")}</span>
        <span id="sum-reviewed">${reviewedText(s)}</span>
        <span class="sum-prog"><i id="sum-prog-i" style="width:${s.totalGroups ? Math.round(100 * s.reviewed / s.totalGroups) : 0}%"></i></span>
        <span id="sum-msg"></span>
      </div>
      <div class="sum-actions">
        <input type="search" id="flt-q" placeholder="ファイル名・日付で検索" value="${esc(fltQ)}">
        <label><input type="checkbox" id="flt-unrev" ${fltUnrev ? "checked" : ""}> 未確認のみ</label>
        <select id="sort"><option value="savings" ${fltSort === "savings" ? "selected" : ""}>容量順</option><option value="date" ${fltSort === "date" ? "selected" : ""}>日時順</option></select>
        <span class="sp"></span>
        ${run.status === "executed" ? "" : run.status === "approved" ? '<button class="primary" id="btn-copy-req">AIへの依頼文をコピー</button>' : '<button class="primary" id="btn-export" title="削除対象の一覧ファイルを作り、その内容で承認します。承認すると、AIが削除を実行できる状態になります（この時点ではまだ写真は消えません）">削除リストを作成して承認する</button>'}
        ${run.status === "approved" ? '<button id="btn-unapprove" title="承認を取り消して、選択を修正できる状態に戻します。削除リストは削除されるので、修正後に再度「削除リストを作成して承認する」が必要です">承認を取り消して修正する</button>' : ""}
      </div>
    </div>
    <p class="state-note" id="state-note">${stateNote()}</p>
    <div class="legend"><span>写真をクリックすると大きく見られます</span><span>写真の左上の「＋」を押すと、比べる候補に入ります</span><span><i class="dot-inline"></i>青い点は「おすすめと違う選択にした」印です</span></div>
    <div id="groups"></div>
    <div id="sections"></div>
    ${run.status === "executed" ? "" : `<div id="bottombar"><span class="bb-stats">削除対象 <b id="bb-del">${s.del}件</b> / <b id="bb-kb">${fmtKB(s.kb)}</b>　<span id="bb-reviewed">${reviewedText(s)}</span></span><span class="sp"></span>${run.status === "approved" ? '<button class="primary" id="bb-copy">AIへの依頼文をコピー</button>' : '<button class="primary" id="bb-export">削除リストを作成して承認する</button>'}</div>`}
    <div id="cmpbar" class="hidden"></div>
    <div id="toast" class="hidden"></div>`;
  bindBack();
  document.getElementById("flt-unrev").onchange = (e) => { fltUnrev = e.target.checked; renderGroups(); };
  document.getElementById("sort").onchange = (e) => { fltSort = e.target.value; renderGroups(); };
  document.getElementById("flt-q").oninput = (e) => { fltQ = e.target.value; renderGroups(); };
  const eb = document.getElementById("btn-export");
  if (eb) eb.onclick = doExport;
  const bb = document.getElementById("bb-export");
  if (bb) bb.onclick = doExport;
  const cb = document.getElementById("btn-copy-req");
  if (cb) cb.onclick = copyDeleteRequest;
  const bc = document.getElementById("bb-copy");
  if (bc) bc.onclick = copyDeleteRequest;
  const ub = document.getElementById("btn-unapprove");
  if (ub) ub.onclick = doUnapprove;
  renderGroups();
  renderSections();
  renderCmpBar();
  refreshSummary();
  if (run.status === "executed") app.classList.add("run-executed"); else app.classList.remove("run-executed");
  if (run.status === "approved" || run.status === "executed") {
    document.querySelectorAll("[data-set], [data-bulk], [data-blurset], [data-unctx], [data-adopt], [data-ctxadopt]").forEach((b) => { b.disabled = true; });
    const ex = document.getElementById("btn-export");
    if (ex) ex.disabled = true;
  }
}

function photoHTML(g, m, st) {
  const a = st.actions[m.item_id];
  const pct = sharpPct.get(m.item_id);
  const blurNote = pct != null && pct <= 10 ? `<div class="meta err">ぼやけている可能性があります</div>` : "";
  const dtMain = m.datetime
    ? esc(m.datetime.replace("T", " ")) + (m.datetime_source === "filename" ? "（ファイル名から推定）" : "")
    : "日付なし";
  const dtSub = !m.datetime && m.batch ? `（${esc(m.batch)} 分として取得）` : "";
  const inCmp = compareSet.includes(m.item_id);
  return `<div class="photo ${a.action === "delete" ? "del" : "keep"}">
    <img loading="lazy" src="${thumbURL(m)}" data-lb="${m.item_id}" alt="">
    <button class="cmpcheck ${inCmp ? "on" : ""}" data-cmp="${m.item_id}" title="比較に追加（複数選択できます・最大8枚）" aria-pressed="${inCmp}">${inCmp ? "✓" : "＋"}</button>${a.source === "user" ? '<span class="dot" title="推奨とは違う選択になっています（自分で変更した写真です）"></span>' : ""}
    <div class="meta main"><span class="nw">${dtMain}</span>${dtSub} <span class="nw">/ ${fmtKB(m.size_kb)}</span>${m.item_id === g.keep_item_id ? ' <span class="rec">おすすめ（容量が最小）</span>' : ""}</div>
    <div class="fn" title="${esc(m.filename)}">${esc(m.filename)}</div>${blurNote}
    <div class="row tglset"><button class="tgl keep ${a.action === "keep" ? "on" : ""}" data-set="${g.group_id}:${m.item_id}:keep">残す</button><button class="tgl delete ${a.action === "delete" ? "on" : ""}" data-set="${g.group_id}:${m.item_id}:delete">削除</button></div>
  </div>`;
}

function badgesHTML(g, st) {
  const delCount = g.members.filter((m) => st.actions[m.item_id].action === "delete").length;
  return [
    g.kind === "moment" ? '<span class="badge dup">同時刻（採用済み）</span>' : g.kind === "context" ? '<span class="badge dup" title="同じ場面から手動で候補にしたグループです。推奨は全て残すで、削除は選んだものだけです">同じ場面（候補化済み）</span>' : g.duplicate_upload ? '<span class="badge dup" title="同じ写真が2回アップロードされたもの。再圧縮・リサイズ・形式が違っても、中身は同じ写真です">重複（同じ写真）</span>' : `<span class="badge" title="${g.tier === 1 ? "別々に撮られた写真ですが、見た目がほぼ同じもの（連写の近いコマなど）" : "同じ場面の撮り直しや連写など、構図が似ているもの。「ほぼ同じ写真」ほど確実ではありません"}">${g.tier === 1 ? "ほぼ同じ写真" : "似ている写真"}</span>`,
    g.sequence_run && g.kind !== "context" ? '<span class="badge seq" title="連写が続いていて自動では選びきれないため、推奨は全て残すです">一続きの撮影（推奨は全て残す）</span>' : "",
    g.people_warning ? '<span class="badge warn">人物が異なる可能性（既定は全て残す）</span>' : "",
    delCount === g.members.length ? '<span class="badge alldel">全て削除</span>' : "",
    st.reviewed ? '<span class="badge rev">確認済み</span>' : "",
  ].join(" ");
}

function groupCardHTML(g) {
  const st = groupState(g.group_id);
  const delCount = g.members.filter((m) => st.actions[m.item_id].action === "delete").length;
  const defaultAllKeep = g.people_warning || g.sequence_run;
  return `<div class="card ${st.reviewed ? "reviewed" : ""}" data-gid="${esc(g.group_id)}">
    <div class="card-head"><span class="gdate">${esc(g.date || "日付なし")}</span><span class="g-badges">${badgesHTML(g, st)}</span>
      <span class="muted g-delcount">節約 ${fmtKB(g.savings_kb)} / 削除 ${delCount}件</span>
      <span style="flex:1"></span>
      <button class="bulk b-reset" data-bulk="reset:${g.group_id}" title="おすすめの選択に戻します">${defaultAllKeep ? "おすすめに戻す（全て残す）" : "おすすめに戻す"}</button>
      <button class="bulk b-keep" data-bulk="allkeep:${g.group_id}" title="このグループの写真を全て残します">全て残す</button>
      <button class="bulk b-del" data-bulk="alldel:${g.group_id}" title="このグループの写真を全て削除対象にします">全て削除</button>
      <button class="bulk b-review ${st.reviewed ? "on" : ""}" data-bulk="review:${g.group_id}" title="${st.reviewed ? "確認を取り消します" : "このグループの確認を終えた印を付けます"}">${st.reviewed ? "確認を取り消す" : "確認済みにする"}</button>
      ${st.reviewed ? `<button class="bulk b-expand" data-expand="${g.group_id}">写真を表示</button>` : ""}
      ${g.kind === "context" ? `<button data-unctx="${g.cluster_idx}">候補から外す</button>` : ""}
    </div>
    <div class="photos ${g.sequence_run ? "strip" : ""}">${g.members.map((m) => photoHTML(g, m, st)).join("")}</div>
  </div>`;
}

function renderGroups() {
  const wrap = document.getElementById("groups");
  if (!wrap) return;
  const unrevOnly = fltUnrev;
  const sort = fltSort;
  let groups = displayGroups();
  if (fltQ.trim()) {
    const q = fltQ.trim().toLowerCase();
    groups = groups.filter((g) => (g.date || "").includes(q) || g.members.some((m) => m.filename.toLowerCase().includes(q) || (m.datetime || "").replace("T", " ").toLowerCase().includes(q)));
  }
  if (sort === "savings") groups.sort((a, b) => b.savings_kb - a.savings_kb);
  else groups.sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const html = groups.map((g) => {
    if (unrevOnly && groupState(g.group_id).reviewed) return "";
    return groupCardHTML(g);
  }).join("");
  wrap.innerHTML = (groups.length ? "" : '<p class="muted">該当するグループはありません</p>') + html;
  bindGroupEvents(wrap);
}

function bindGroupEvents(root) {
  root.querySelectorAll("[data-expand]").forEach((b) => (b.onclick = () => {
    const card = b.closest(".card");
    const open = card.classList.toggle("expanded");
    b.textContent = open ? "写真を隠す" : "写真を表示";
  }));
  root.querySelectorAll("[data-unctx]").forEach((b) => (b.onclick = () => unadoptContext(+b.dataset.unctx)));
  root.querySelectorAll("[data-set]").forEach((b) => (b.onclick = () => setPhotoAction(b.dataset.set)));
  root.querySelectorAll("[data-bulk]").forEach((b) => (b.onclick = () => bulkAction(b.dataset.bulk)));
  root.querySelectorAll("[data-lb]").forEach((img) => (img.onclick = () => openLightbox(+img.dataset.lb, img)));
  root.querySelectorAll("[data-cmp]").forEach((b) => (b.onclick = () => toggleCompare(+b.dataset.cmp)));
  // 確認済みのグループは、確認を取り消すまで選択を変更できない（サーバー側でも拒否する）
  const lockCard = (card) => {
    card.querySelectorAll('[data-set], [data-bulk^="reset:"], [data-bulk^="allkeep:"], [data-bulk^="alldel:"], [data-unctx]').forEach((b) => { b.disabled = true; });
  };
  if (root.classList && root.classList.contains("card") && root.classList.contains("reviewed")) lockCard(root);
  root.querySelectorAll(".card.reviewed").forEach(lockCard);
}

function renderSections() {
  const sec = document.getElementById("sections");
  const cand = cur.candidates;
  let html = "";

  // 不鮮明（グループ未所属のみ）
  const blurs = blurSectionItems();
  if (blurs.length) {
    html += `<h2>不鮮明な写真（${blurs.length}件）</h2><div class="muted" style="margin-bottom:8px">この実行の写真の中で、特にはっきりしていないものを集めました。既定では残す設定です</div><div class="card"><div class="photos">` + blurs.map((b) => {
      const act = cur.state.blur[b.item_id] || "keep";
      const pct = sharpPct.get(b.item_id);
      return `<div class="photo ${act === "delete" ? "del" : "keep"}">
        <button class="cmpcheck ${compareSet.includes(b.item_id) ? "on" : ""}" data-cmp="${b.item_id}" title="比較に追加（複数選択できます・最大8枚）" aria-pressed="${compareSet.includes(b.item_id)}">${compareSet.includes(b.item_id) ? "✓" : "＋"}</button>
        <img loading="lazy" src="${thumbURL(b)}" data-lb="${b.item_id}" alt="">
        <div class="meta main"><span class="nw">${esc((b.datetime || "日付なし").replace("T", " "))}</span> <span class="nw">/ ${fmtKB(b.size_kb)}</span></div>
        <div class="fn" title="${esc(b.filename)}">${esc(b.filename)}</div>
        <div class="meta err">ぼやけている可能性があります</div>
        <div class="row tglset"><button class="tgl keep ${act === "keep" ? "on" : ""}" data-blurset="${b.item_id}:keep">残す</button><button class="tgl delete ${act === "delete" ? "on" : ""}" data-blurset="${b.item_id}:delete">削除</button>
        </div></div>`;
    }).join("") + `</div></div>`;
  }

  // 同時刻（未採用クラスタ）
  const adoptedIdx = new Set((cur.state.moments || []).map((m) => m.cluster_idx));
  const clusters = (cand.same_moment_groups || []).map((cl, idx) => ({ cl, idx })).filter(({ idx }) => !adoptedIdx.has(idx));
  if (clusters.length) {
    html += `<h2>同時刻・別カメラの提案（${clusters.length}件）</h2>` + clusters.map(({ cl, idx }) => {
      const overlap = cl.members.some((m) => m.in_candidate_group);
      return `<div class="card"><div class="card-head"><span class="gid">提案 ${idx + 1}</span><span>${esc((cl.members[0].datetime || "").slice(0, 10))}</span>
        ${overlap ? '<span class="badge">候補グループと重複あり</span>' : ""}
        <span style="flex:1"></span><button class="primary" data-adopt="${idx}">候補グループにする</button></div>
        <div class="photos strip">${cl.members.map((m) => stripPhotoHTML(m, `<div class="meta">${fmtKB(m.size_kb)} / ${esc((m.datetime || "").replace("T", " "))}</div>`)).join("")}</div></div>`;
    }).join("");
  }

  // 候補外（10件以上）
  const excl = cand.excluded_groups || [];
  if (excl.length) {
    html += `<details><summary>候補外の大きなグループ（${excl.length}組・参考表示）</summary>` + excl.map((g) => `
      <div class="card"><div class="card-head"><span>${esc(g.date || (g.members[0] && g.members[0].datetime || "").slice(0, 10))}</span><span>${g.members.length}件</span></div>
      <div class="photos strip">${g.members.map((m) => stripPhotoHTML(m)).join("")}</div></div>`).join("") + `</details>`;
  }

  // 文脈層（クラスタ単位: {date, members}）。候補化済みはグループ側に出るので除外
  const ctxAdopted = new Set((cur.state.contexts || []).map((c) => c.cluster_idx));
  const ctx = (cand.context_groups || []).map((c, idx) => ({ c, idx })).filter(({ idx }) => !ctxAdopted.has(idx));
  if (ctx.length) {
    const ctxTotal = ctx.reduce((n, { c }) => n + (c.members || []).length, 0);
    html += `<details><summary>同じ場面の写真（${ctxTotal}件・参考表示）</summary><p class="muted" style="padding:0 4px">削除したいものが含まれていたら「候補グループにする」で上の候補に移せます（移した直後は全て「残す」で、削除は自分で選んだものだけです）</p>` + ctx.map(({ c, idx }) => `
      <div class="card"><div class="card-head"><span>${esc(c.date || "")}</span><span class="muted">${(c.members || []).length}件</span><span style="flex:1"></span><button class="primary" data-ctxadopt="${idx}">候補グループにする</button></div>
      <div class="photos strip">${(c.members || []).map((m) => stripPhotoHTML(m, `<div class="meta">${esc((m.datetime || "").replace("T", " "))}</div>`)).join("")}</div></div>`).join("") + `</details>`;
  }

  // 人物警告ペア（両方のサムネイル付き。タップで拡大）
  const warns = cand.people_warnings || cand.excluded_people || [];
  if (warns.length) {
    html += `<details><summary>人物が異なる可能性のあるペア（${warns.length}件・参考表示）</summary><div class="card">` +
      warns.map((w) => {
        const a = itemById.get(w.a.item_id), b = itemById.get(w.b.item_id);
        const kind = w.kind === "same_moment" ? "同時刻" : "連写";
        if (!a || !b) return `<div class="pw-row"><span>${esc(w.a.filename)} × ${esc(w.b.filename)}（${kind}）</span></div>`;
        return `<div class="pw-row"><img loading="lazy" src="${thumbURL(a)}" data-lb="${a.item_id}" alt=""><span>${esc(a.filename)}</span><span class="muted">×</span><img loading="lazy" src="${thumbURL(b)}" data-lb="${b.item_id}" alt=""><span>${esc(b.filename)}</span><span class="muted">${kind}</span></div>`;
      }).join("") + `</div></details>`;
  }

  sec.innerHTML = html;
  sec.querySelectorAll("[data-blurset]").forEach((b) => (b.onclick = () => { const [iid, act] = b.dataset.blurset.split(":"); setBlurAction(+iid, act); }));
  sec.querySelectorAll("[data-adopt]").forEach((b) => (b.onclick = () => adoptMoment(+b.dataset.adopt)));
  sec.querySelectorAll("[data-ctxadopt]").forEach((b) => (b.onclick = () => adoptContext(+b.dataset.ctxadopt)));
  sec.querySelectorAll("[data-lb]").forEach((img) => (img.onclick = () => openLightbox(+img.dataset.lb, img)));
  sec.querySelectorAll("[data-cmp]").forEach((b) => (b.onclick = () => toggleCompare(+b.dataset.cmp)));
}

async function setBlurAction(itemId, next) {
  if ((cur.state.blur[itemId] || "keep") === next) return;
  await api("PUT", `/api/runs/${cur.run.id}/blur`, { item_id: itemId, action: next });
  cur.state.blur[itemId] = next;
  const btn = document.querySelector(`[data-blurset="${itemId}:keep"]`);
  if (btn) {
    const card = btn.closest(".photo");
    if (card) {
      card.classList.toggle("del", next === "delete");
      card.classList.toggle("keep", next === "keep");
      card.querySelectorAll("[data-blurset]").forEach((b) => {
        b.classList.toggle("on", b.dataset.blurset.split(":")[1] === next);
      });
    }
  }
  refreshSummary();
}

async function setAdoption(kind, idx, adopted) {
  await api("PUT", `/api/runs/${cur.run.id}/${kind}`, { cluster_idx: idx, adopted });
  cur = await api("GET", `/api/runs/${cur.run.id}`);
  renderReview();
}
const adoptMoment = (idx) => setAdoption("moments", idx, true);
const adoptContext = (idx) => setAdoption("contexts", idx, true);
const unadoptContext = (idx) => setAdoption("contexts", idx, false);

function defaultActionOf(g, m) {
  return (g.people_warning || g.sequence_run || m.item_id === g.keep_item_id) ? "keep" : "delete";
}

async function setPhotoAction(spec) {
  const [gid, iid, next] = spec.split(":");
  const st = groupState(gid);
  if (st.actions[iid].action === next) return;
  await api("PUT", `/api/runs/${cur.run.id}/selections`, { group_id: gid, item_id: +iid, action: next });
  const g0 = displayGroups().find((x) => x.group_id === gid);
  const m0 = g0 ? g0.members.find((x) => x.item_id === +iid) : null;
  st.actions[iid] = { action: next, source: m0 && next !== defaultActionOf(g0, m0) ? "user" : "default" };
  updatePhotoTile(gid, +iid);
  updateGroupHead(gid);
  refreshSummary();
}

function updatePhotoTile(gid, iid) {
  const btn = document.querySelector(`[data-set="${gid}:${iid}:keep"]`);
  if (!btn) { refreshGroupCard(gid); return; }
  const tile = btn.closest(".photo");
  const a = groupState(gid).actions[iid];
  tile.classList.toggle("del", a.action === "delete");
  tile.classList.toggle("keep", a.action === "keep");
  tile.querySelectorAll("[data-set]").forEach((b) => {
    b.classList.toggle("on", b.dataset.set.split(":")[2] === a.action);
  });
  let dot = tile.querySelector(".dot");
  if (a.source === "user" && !dot) {
    tile.querySelector(".cmpcheck").insertAdjacentHTML("afterend", '<span class="dot" title="推奨とは違う選択になっています（自分で変更した写真です）"></span>');
  } else if (a.source !== "user" && dot) {
    dot.remove();
  }
}

function updateGroupHead(gid) {
  const card = document.querySelector(`[data-gid="${CSS.escape(gid)}"]`);
  if (!card) return;
  const g = displayGroups().find((x) => x.group_id === gid);
  if (!g) return;
  const st = groupState(gid);
  const delCount = g.members.filter((m) => st.actions[m.item_id].action === "delete").length;
  const dc = card.querySelector(".g-delcount");
  if (dc) dc.textContent = `節約 ${fmtKB(g.savings_kb)} / 削除 ${delCount}件`;
  const bg = card.querySelector(".g-badges");
  if (bg) bg.innerHTML = badgesHTML(g, st);
}

async function bulkAction(spec) {
  const [kind, gid] = spec.split(":");
  const g = displayGroups().find((x) => x.group_id === gid);
  const st = groupState(gid);
  if (kind === "review") {
    await api("PUT", `/api/runs/${cur.run.id}/reviews`, { group_id: gid, reviewed: !st.reviewed });
    st.reviewed = !st.reviewed;
    refreshGroupCard(gid);
    refreshSummary();
    return;
  }
  const snapshot = {};
  for (const m of g.members) snapshot[m.item_id] = { ...st.actions[m.item_id] };
  const defaultAllKeep = g.people_warning || g.sequence_run;
  for (const m of g.members) {
    let target;
    if (kind === "allkeep") target = "keep";
    else if (kind === "alldel") target = "delete";
    else target = defaultAllKeep || m.item_id === g.keep_item_id ? "keep" : "delete";
    if (st.actions[m.item_id].action !== target || st.actions[m.item_id].source !== "user") {
      await api("PUT", `/api/runs/${cur.run.id}/selections`, { group_id: gid, item_id: m.item_id, action: target });
    }
    st.actions[m.item_id] = { action: target, source: target !== defaultActionOf(g, m) ? "user" : "default" };
  }
  refreshGroupCard(gid);
  refreshSummary();
  const label = { allkeep: "全て残す", alldel: "全て削除", reset: "おすすめに戻す" }[kind] || kind;
  showToast(`「${label}」を実行しました`, async () => {
    for (const m of g.members) {
      const prev = snapshot[m.item_id];
      if (st.actions[m.item_id].action !== prev.action) {
        await api("PUT", `/api/runs/${cur.run.id}/selections`, { group_id: gid, item_id: m.item_id, action: prev.action });
        st.actions[m.item_id] = { action: prev.action, source: prev.action !== defaultActionOf(g, m) ? "user" : "default" };
      }
    }
    refreshGroupCard(gid);
    refreshSummary();
  }, 20000);
}

async function doExport() {
  const s = summaryCalc();
  const unrev = s.totalGroups - s.reviewed;
  const warn = unrev > 0 ? `\n未確認のグループが ${unrev} 組あります。` : "";
  if (!confirm(`削除対象は ${s.del}件（${fmtKB(s.kb)}）です。この内容で削除リストを作成して承認しますか？${warn}\n承認すると、AIが削除を実行できる状態になります（この時点ではまだ写真は消えません。共有写真は実行時に対象外になります）`)) return;
  try {
    const r = await api("POST", `/api/runs/${cur.run.id}/export`);
    cur.run.status = "approved"; cur.run.export_id = r.export_id;
    renderReview();
    document.getElementById("sum-msg").innerHTML = `<span class="ok">削除リストを作成して承認しました（${r.summary.items}件 / ${fmtKB(r.summary.total_size_kb)}）。上の「AIへの依頼文をコピー」を押して、チャットで依頼してください</span>`;
  } catch (e) { document.getElementById("sum-msg").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
}

async function doUnapprove() {
  if (!confirm("承認を取り消しますか？\n削除リストは削除されます。修正した後、再度「削除リストを作成して承認する」が必要です。")) return;
  try {
    await api("POST", `/api/runs/${cur.run.id}/unapprove`);
    cur = await api("GET", `/api/runs/${cur.run.id}`);
    renderReview();
    document.getElementById("sum-msg").innerHTML = `<span class="ok">承認を取り消しました。修正が終わったら、再度「削除リストを作成して承認する」を押してください</span>`;
  } catch (e) { document.getElementById("sum-msg").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
}

async function copyDeleteRequest() {
  const text = `Googleフォト整理ツール（https://github.com/nskydiving/google-photos-cleanup-tool）で、削除リストを承認しました。
ツールのフォルダにある AGENTS.md の第1部と delete-execution.md を読んで、その手順と安全ルールに従って、この削除を実行してください。
対象は「${cur.run.label}」（実行ID: ${cur.run.id}）です。
削除はゴミ箱への移動のみで、ゴミ箱は空にしないでください。特定できない写真と共有写真は消さずに報告してください。`;
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  showToast("依頼文をコピーしました。AIアシスタントのチャットに貼り付けて送ってください");
}

/* ---------------- 比較・ライトボックス ---------------- */
function syncCompareChecks() {
  document.querySelectorAll("[data-cmp]").forEach((b) => {
    const on = compareSet.includes(+b.dataset.cmp);
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", on);
    b.textContent = on ? "✓" : "＋";
  });
}

function toggleCompare(itemId) {
  if (compareSet.includes(itemId)) compareSet = compareSet.filter((x) => x !== itemId);
  else if (compareSet.length >= 8) {
    showToast("比較は最大8枚までです。先にどれかのチェックを外してください");
  } else compareSet.push(itemId);
  syncCompareChecks();
  renderCmpBar();
}

function renderCmpBar() {
  const bar = document.getElementById("cmpbar");
  if (!bar) return;
  if (!compareSet.length) { bar.classList.add("hidden"); bar.innerHTML = ""; return; }
  bar.classList.remove("hidden");
  bar.innerHTML = `<span>比較: ${compareSet.map((id) => esc(itemById.get(id)?.filename || id)).join(" × ")}</span>
    ${compareSet.length >= 2 ? '<button class="primary" id="cmp-open">並べて表示</button>' : '<span class="muted">もう1枚選んでください（最大8枚）</span>'}
    <button id="cmp-clear">クリア</button>`;
  const open = document.getElementById("cmp-open");
  if (open) open.onclick = openCompare;
  document.getElementById("cmp-clear").onclick = () => {
    compareSet = [];
    syncCompareChecks();
    renderCmpBar();
  };
}

function openCompare() {
  let ov = document.getElementById("compare");
  if (!ov) {
    ov = document.createElement("div");
    ov.id = "compare";
    document.body.appendChild(ov);
    ov.onclick = () => ov.classList.add("hidden");
  }
  ov.classList.toggle("many", compareSet.length > 2);
  ov.classList.toggle("grid", compareSet.length > 4);
  ov.innerHTML = compareSet.map((id) => {
    const it = itemById.get(id);
    return `<figure><img src="/runs/${cur.run.id}/original/${id}" onerror="this.src='${thumbURL(it || {})}'">
      <figcaption>${esc(it?.filename || "")} / ${it ? fmtKB(it.size_kb) : ""}</figcaption></figure>`;
  }).join("");
  ov.classList.remove("hidden");
}

const lb = document.getElementById("lightbox");
let lbList = []; // 表示中グループ（またはセクション）の item_id 列
let lbIdx = 0;

function openLightbox(itemId, el) {
  // クリックした写真が属する .photos 内の並び順を移動対象にする
  lbList = [itemId];
  if (el) {
    const box = el.closest(".photos");
    if (box) {
      const ids = [...box.querySelectorAll("[data-lb]")].map((n) => +n.dataset.lb);
      if (ids.length) lbList = ids;
    }
  }
  lbIdx = Math.max(lbList.indexOf(itemId), 0);
  showLb();
  lb.classList.remove("hidden");
}

function showLb() {
  const itemId = lbList[lbIdx];
  const item = itemById.get(itemId);
  const img = document.getElementById("lightbox-img");
  img.src = `/runs/${cur.run.id}/original/${itemId}`;
  img.onerror = () => { if (item) img.src = thumbURL(item); };
  document.getElementById("lightbox-cap").textContent =
    (item ? `${item.filename} / ${fmtKB(item.size_kb)}` : "") + (lbList.length > 1 ? `　（${lbIdx + 1} / ${lbList.length}）` : "");
  document.getElementById("lb-prev").style.visibility = lbIdx > 0 ? "visible" : "hidden";
  document.getElementById("lb-next").style.visibility = lbIdx < lbList.length - 1 ? "visible" : "hidden";
}

function lbMove(d) {
  const n = lbIdx + d;
  if (n < 0 || n >= lbList.length) return;
  lbIdx = n;
  showLb();
}
document.getElementById("lb-prev").onclick = (e) => { e.stopPropagation(); lbMove(-1); };
document.getElementById("lb-next").onclick = (e) => { e.stopPropagation(); lbMove(1); };
document.addEventListener("keydown", (e) => {
  if (lb.classList.contains("hidden")) return;
  if (e.key === "ArrowLeft") lbMove(-1);
  else if (e.key === "ArrowRight") lbMove(1);
  else if (e.key === "Escape") lb.classList.add("hidden");
});
lb.onclick = () => lb.classList.add("hidden");
document.getElementById("lightbox-img").onclick = (e) => e.stopPropagation();

document.getElementById("btn-help").onclick = () => viewHelp();
document.querySelectorAll(".go-home").forEach((el) => { el.onclick = () => viewHome(); });

function showFatal(e) { app.innerHTML = `<p class="err">${esc(e.message)}</p>`; }

async function routeFromPath() {
  const p = location.pathname;
  if (p.startsWith("/runs/")) return viewRun(p.slice(6));
  if (p === "/help") return viewHelp();
  return viewHome();
}

window.addEventListener("popstate", () => { routeFromPath().catch(showFatal); });
routeFromPath().catch(showFatal);
