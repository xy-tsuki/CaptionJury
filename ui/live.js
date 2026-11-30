'use strict';
/* 实时转写页（#live）：选音源和语言，开始后左边滚动显示文字稿，右边控制悬浮窗。
   和 app.js 共用 $、S、api、toast、esc 等；后端在 core/live.py。 */

const LV = { devs: null, items: [], since: 0, phase: 'idle', timer: null, terms: '', overlay: false, style: null, follow: true,
  ai: null, aiState: null, summary: null, srev: null, sumView: 'list' };
const LIVE_PHASE = { idle: '', loading: '正在加载模型…', live: '正在听', saving: '正在识别最后几句、保存…', done: '已结束', error: '出错了' };
const AI_ON = (c) => c && (c.fix || c.summary || !!c.tr);

async function renderLive() {
  clearTimeout(LV.timer);
  if (!LV.devs) LV.devs = await api().live_devices();
  const saved = (S.cfg && S.cfg.live) || {};
  if (!LV.style) LV.style = Object.assign({ size: 30, opacity: 0.6 }, saved.style || {});
  if (!LV.lang) LV.lang = saved.lang || S.lang || 'mix';
  if (!LV.src) {
    const keep = (saved.sources || []).map(Number);
    const pick = (list) => (list.find((d) => keep.includes(d.index)) || list.find((d) => d.default) || list[0] || {}).index;
    LV.src = { mic: pick(LV.devs.mic), loop: pick(LV.devs.loop), useMic: !keep.length || LV.devs.mic.some((d) => keep.includes(d.index)), useLoop: LV.devs.loop.some((d) => keep.includes(d.index)) };
  }
  LV.ai = await api().live_ai_get();
  const st = await api().live_status(0, null, null);
  LV.items = st.items; LV.since = st.total; LV.rev = st.rev; LV.phase = st.phase;
  LV.summary = st.summary; LV.srev = st.srev; LV.aiState = st.ai;
  const opts = (list, cur) => list.map((d) => `<option value="${d.index}" ${d.index === cur ? 'selected' : ''}>${esc(d.name)}${d.default ? '（默认）' : ''}</option>`).join('');
  const langs = Object.entries(LANGS).map(([id, l]) => `<button type="button" class="${LV.lang === id ? 'on' : ''}" aria-pressed="${LV.lang === id}" data-llang="${id}">${l}</button>`).join('');
  view.innerHTML = `
  <main class="m-grid">
    <section class="lv-left" aria-label="文字稿">
      <div class="lv-head"><h1>实时转写</h1><span class="lv-state" id="lvstate"></span><span class="faint small mono" id="lvmeta"></span></div>
      <div class="lv-body">
        <div class="lv-text" id="lvtext" aria-live="polite"></div>
        <aside class="lv-sum" id="lvsum" aria-label="会议摘要" hidden></aside>
      </div>
      <div class="lv-foot" id="lvfoot"></div>
    </section>
    <section class="m-right" aria-label="实时转写设置">
      <div class="m-form">
        ${LV.devs.error ? `<div class="warn">${esc(LV.devs.error)}</div>` : ''}
        <div class="m-sec"><span class="lbl">音源</span>
          <label class="check"><input type="checkbox" id="lvmic" ${LV.src.useMic ? 'checked' : ''} ${LV.devs.mic.length ? '' : 'disabled'}>麦克风</label>
          <select class="field" id="lvmicdev" aria-label="麦克风设备">${opts(LV.devs.mic, LV.src.mic)}</select>
          <label class="check"><input type="checkbox" id="lvloop" ${LV.src.useLoop ? 'checked' : ''} ${LV.devs.loop.length ? '' : 'disabled'}>系统声音（正在播放的声音）</label>
          <select class="field" id="lvloopdev" aria-label="系统声音设备">${opts(LV.devs.loop, LV.src.loop)}</select>
          <span class="faint small">组会用麦克风；看直播、网课选系统声音；线上会议两个一起选。转写中也可以换。</span>
        </div>
        <div class="m-sec"><span class="lbl">识别语言</span><div class="seg" role="group" aria-label="识别语言">${langs}</div></div>
        <div class="m-sec"><label class="lbl" for="lvterms">词库</label>
          <textarea class="field terms" id="lvterms" rows="3" placeholder="每行一个词：人名、项目名、术语……&#10;开始前定好，作为 Qwen 的提示；设置里的术语表照常使用。">${esc(LV.terms)}</textarea>
          <div class="t-bar"><button class="btn sm" type="button" id="lvimp">导入词库</button><button class="btn sm" type="button" id="lvcopy">用新建页的词库</button></div>
        </div>
        <div class="m-sec" id="lvai"></div>
        <div class="m-sec"><span class="lbl">悬浮字幕</span>
          <label class="check"><input type="checkbox" id="lvov" ${LV.overlay ? 'checked' : ''}>显示置顶悬浮窗（可拖动）</label>
          <label class="lv-range"><span>字号</span><input type="range" id="lvsize" min="16" max="64" step="2" value="${LV.style.size}"><b class="mono" id="lvsizev">${LV.style.size}</b></label>
          <label class="lv-range"><span>底色</span><input type="range" id="lvop" min="0" max="1" step="0.05" value="${LV.style.opacity}"><b class="mono" id="lvopv">${Math.round(LV.style.opacity * 100)}%</b></label>
          <label class="check"><input type="checkbox" id="lvovtr" ${LV.style.tr !== false ? 'checked' : ''}>有译文时显示译文</label>
          <div class="lv-range"><span>行数</span><div class="seg" role="group" aria-label="悬浮窗显示几行">${[1, 2, 3].map((n) => `<button type="button" class="${(LV.style.lines || 2) === n ? 'on' : ''}" aria-pressed="${(LV.style.lines || 2) === n}" data-lvlines="${n}">${n}</button>`).join('')}</div></div>
          <span class="faint small">拖字幕移动，拖右下角改大小，位置和大小下次照旧。</span>
        </div>
      </div>
      <div class="m-go" id="lvgo"></div>
    </section>
  </main>`;
  bindLive();
  drawAi();
  drawLive(st);
  pollLive();
}

function liveSources() {
  const out = [];
  if ($('#lvmic').checked && $('#lvmicdev').value !== '') out.push(Number($('#lvmicdev').value));
  if ($('#lvloop').checked && $('#lvloopdev').value !== '') out.push(Number($('#lvloopdev').value));
  return out;
}

function bindLive() {
  $$('[data-llang]').forEach((b) => { b.onclick = () => { LV.lang = b.dataset.llang; $$('[data-llang]').forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on); }); }; });
  // 转写中也能改音源：改完马上切换；切换失败（比如两个都取消了）就把界面改回去
  const sync = () => {
    LV.src = { mic: Number($('#lvmicdev').value), loop: Number($('#lvloopdev').value), useMic: $('#lvmic').checked, useLoop: $('#lvloop').checked };
  };
  const change = async (el) => {
    const prev = { ...LV.src };
    sync();
    if (LV.phase !== 'live') return drawGo();
    const r = await api().live_sources(liveSources().map(String));
    if (r.error) {
      toast(r.error);
      LV.src = prev;
      $('#lvmic').checked = prev.useMic; $('#lvloop').checked = prev.useLoop;
      $('#lvmicdev').value = String(prev.mic); $('#lvloopdev').value = String(prev.loop);
    }
  };
  ['#lvmic', '#lvloop', '#lvmicdev', '#lvloopdev'].forEach((id) => { $(id).onchange = () => change($(id)); });
  $('#lvterms').oninput = () => { LV.terms = $('#lvterms').value; };
  $('#lvimp').onclick = async () => {
    const r = await api().import_terms();
    if (!r) return;
    if (r.error) return toast(r.error);
    LV.terms = [LV.terms.trim(), r.text.trim()].filter(Boolean).join('\n');
    $('#lvterms').value = LV.terms;
  };
  $('#lvcopy').onclick = () => {
    if (!S.terms.trim()) return toast('新建页的词库是空的');
    LV.terms = S.terms; $('#lvterms').value = LV.terms;
  };
  $('#lvov').onchange = async () => { LV.overlay = await api().live_overlay($('#lvov').checked); $('#lvov').checked = LV.overlay; };
  const style = async (k, v) => { LV.style = await api().live_style({ [k]: v }); if (S.cfg) S.cfg.live = Object.assign({}, S.cfg.live, { style: LV.style }); };
  $('#lvsize').oninput = () => { $('#lvsizev').textContent = $('#lvsize').value; };
  $('#lvsize').onchange = () => style('size', Number($('#lvsize').value));
  $('#lvop').oninput = () => { $('#lvopv').textContent = Math.round($('#lvop').value * 100) + '%'; };
  $('#lvop').onchange = () => style('opacity', Number($('#lvop').value));
  $('#lvovtr').onchange = () => style('tr', $('#lvovtr').checked);
  $$('[data-lvlines]').forEach((b) => {
    b.onclick = () => {
      $$('[data-lvlines]').forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on); });
      style('lines', Number(b.dataset.lvlines));
    };
  });
  const box = $('#lvtext');
  box.onscroll = () => { LV.follow = box.scrollTop + box.clientHeight >= box.scrollHeight - 30; };
}

/* 内容变了才重画，轮询时不把用户正要点的按钮换掉 */
function setHtml(el, html) {
  if (el.dataset.html === html) return false;
  el.innerHTML = html;
  el.dataset.html = html;
  return true;
}

function drawGo() {
  const go = $('#lvgo');
  if (!go) return;
  const busy = ['loading', 'live', 'saving'].includes(LV.phase);
  const running = S.status && S.status.running;
  if (busy) {
    if (setHtml(go, `<button class="btn solid" type="button" id="lvstop" ${LV.phase === 'saving' ? 'disabled' : ''}>${LV.phase === 'loading' ? '取消' : '结束并保存'}</button><span class="faint">结束后存成任务，可以进校对页修改。</span>`)) {
      $('#lvstop').onclick = () => api().live_stop();
    }
  } else if (running) {
    setHtml(go, '<a class="btn solid" href="#progress">有任务正在转写，查看进度</a><span class="faint">文件转写结束后才能开始实时转写（两边会抢显卡）。</span>');
  } else {
    const n = liveSources().length;
    if (setHtml(go, `<button class="btn solid" type="button" id="lvgo1" ${n ? '' : 'disabled'}>开始实时转写</button><span class="faint">${!n ? '至少选一个音源。' : AI_ON(LV.ai && LV.ai.conf) ? '识别在本机；开着的 AI 功能会联网。' : '只在本机识别，不联网。'}</span>`)) {
      $('#lvgo1').onclick = startLive;
    }
  }
  $$('.m-form input, .m-form select, .m-form textarea, .m-form .seg button').forEach((el) => {
    if (['lvov', 'lvsize', 'lvop', 'lvovtr'].includes(el.id) || el.dataset.lvlines || el.closest('#lvai')) return;  // 悬浮窗和 AI 随时可以调
    const src = ['lvmic', 'lvloop', 'lvmicdev', 'lvloopdev'].includes(el.id);  // 音源在转写中也能换，加载和保存时不行
    el.disabled = (src ? busy && LV.phase !== 'live' : busy) || (el.id === 'lvmic' && !LV.devs.mic.length) || (el.id === 'lvloop' && !LV.devs.loop.length);
  });
}

async function startLive() {
  const r = await api().live_start(liveSources().map(String), LV.lang, LV.terms);
  if (r.error) return toast(r.error);
  LV.items = []; LV.since = 0; LV.rev = null; LV.follow = true;
  $('#lvtext').innerHTML = '';
  if (!LV.overlay) { LV.overlay = await api().live_overlay(true); $('#lvov').checked = LV.overlay; }
  pollLive();
}

function lineHtml(it) {
  // 类名加 lv- 前缀：app.css 里校对页已经有 .final（下面的 span 一律 12px），不加会把定稿的字变小
  const fix = it.ai === 'fix' ? ` lv-fix" title="${esc(`AI 修正，原来是：${it.asr}${it.why ? '（' + it.why + '）' : ''}`)}` : '';
  const tr = it.tr ? `<span class="tr">${esc(it.tr)}</span>` : '';
  return `<p class="lv-line ${it.st ? 'lv-' + it.st : ''}" data-a="${it.a}" lang="${langAttr(LV.lang === 'mix' ? (/[぀-ヿ]/.test(it.text) ? 'ja' : 'zh') : LV.lang)}"><span class="mono t">${hms(it.a)}</span><span class="x${fix}">${esc(it.text)}${tr}</span></p>`;
}

function drawLive(st) {
  const box = $('#lvtext');
  if (!box) return;
  if (!box.dataset.n || Number(box.dataset.n) > LV.items.length) { box.innerHTML = LV.items.map(lineHtml).join(''); }
  else box.insertAdjacentHTML('beforeend', LV.items.slice(Number(box.dataset.n)).map(lineHtml).join(''));
  box.dataset.n = LV.items.length;
  let d = $('#lvdraft');
  if (st.draft) {
    if (!d) { box.insertAdjacentHTML('beforeend', '<p class="lv-line draft" id="lvdraft"><span class="mono t"></span><span class="x"></span></p>'); d = $('#lvdraft'); }
    box.append(d);
    d.querySelector('.t').textContent = hms(st.draft.a);
    d.querySelector('.x').innerHTML = esc(st.draft.text) + (st.draft.tr ? `<span class="tr">${esc(st.draft.tr)}</span>` : '');
  } else if (d) d.remove();
  if (!LV.items.length && !st.draft) {
    box.innerHTML = `<div class="lv-empty faint">${LV.phase === 'idle' ? '选好音源后点「开始实时转写」，说的话会一段段出现在这里。先显示的是浅色的暂定结果，攒够十几秒或停下来时，会把这段整段再识别一遍，换成更准的定稿。' : LV.phase === 'live' ? '正在听……' : ''}</div>`;
    box.dataset.n = 0;
  } else $('.lv-empty', box)?.remove();
  if (LV.follow) box.scrollTop = box.scrollHeight;
  const state = $('#lvstate');
  state.textContent = LIVE_PHASE[LV.phase] || '';
  state.className = `lv-state ${LV.phase}`;
  const meta = [];
  if (st.device) meta.push(st.device);
  if (['live', 'saving', 'done'].includes(LV.phase)) meta.push(hms(st.elapsed));
  if (st.lag != null && LV.phase === 'live') meta.push(`延迟 ${st.lag.toFixed(1)} 秒`);
  $('#lvmeta').textContent = meta.join(' · ');
  const foot = $('#lvfoot');
  const warn = (st.warnings || []).length ? `<span class="warn">${esc(st.warnings[st.warnings.length - 1])}</span>` : '';
  drawAiState(st.ai);
  drawSum();
  if (LV.phase === 'live') {
    setHtml(foot, `<span class="lv-meter"><i id="lvlevel"></i></span><span class="faint small">音量</span>${warn}`);
    $('#lvlevel').style.width = Math.min(100, st.level * 2) + '%';
  } else if (LV.phase === 'error') setHtml(foot, `<span class="warn">${esc(st.error)}</span>`);
  else if (LV.phase === 'done' && st.job) {
    if (!setHtml(foot, `<span>已存成任务。</span><button class="btn solid sm" type="button" id="lvrev">去校对</button><button class="btn sm" type="button" id="lvfull">补跑完整流程</button>${warn}`)) return drawGo();
    $('#lvrev').onclick = async () => { await openJob(st.job); S.flt = 'all'; location.hash = '#review'; };
    $('#lvfull').onclick = async () => {
      const j = await api().job(st.job);
      addFiles(await api().probe([j.source]));
      location.hash = '#new';
    };
  } else if (LV.phase === 'done') setHtml(foot, '<span class="faint">没有听到能识别的话，没有保存。</span>');
  else setHtml(foot, warn);
  drawGo();
}

async function pollLive() {
  clearTimeout(LV.timer);
  if (location.hash !== '#live') return;
  try {
    const st = await api().live_status(LV.since, LV.rev, LV.srev);
    if (st.summary) { LV.summary = st.summary; LV.srev = st.srev; }
    // reset：第二遍定稿替换了暂定段，或者新开了一次，整份重给，正文整页重画
    if (st.reset) { LV.items = st.items; const box = $('#lvtext'); if (box) box.dataset.n = ''; }
    else LV.items = LV.items.concat(st.items);
    LV.since = st.total; LV.rev = st.rev;
    const was = LV.phase;
    LV.phase = st.phase;
    drawLive(st);
    if (was !== 'done' && st.phase === 'done' && LV.overlay) { LV.overlay = await api().live_overlay(false); const ov = $('#lvov'); if (ov) ov.checked = false; }
  } finally {
    const busy = ['loading', 'live', 'saving'].includes(LV.phase);
    LV.timer = setTimeout(pollLive, busy ? 300 : 1500);
  }
}

/* ---------- AI：修正、摘要、翻译（core/live_ai.py） ---------- */
function drawAi() {
  const box = $('#lvai');
  if (!box || !LV.ai) return;
  const c = LV.ai.conf, free = LV.ai.free.find((f) => f.id === c.provider) || LV.ai.free[0], proof = LV.ai.proof;
  const opt = (pairs, cur) => pairs.map(([k, v]) => `<option value="${k}" ${cur === k ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const usesAi = c.fix || c.summary || (c.tr && c.tr_engine === 'ai');
  let trWho = '';
  if (c.tr && c.tr_engine === 'google') trWho = '<span class="faint small">不用密钥，最快（零点几秒），正在说的话也会翻；中国大陆要能访问谷歌。</span>';
  else if (c.tr && c.tr_engine === 'baidu') {
    trWho = LV.ai.baidu ? '<span class="faint small">已保存百度翻译的 APP ID 和密钥。中国大陆能直接用；一秒最多请求一次，所以只翻说完的句子。</span>'
      : `<div class="lv-key lv-key2"><input class="field" id="lvbdid" placeholder="APP ID" autocomplete="off"><input class="field" type="password" id="lvbdkey" placeholder="密钥" autocomplete="off"><button class="btn sm" type="button" id="lvbdsave">保存</button></div>
         <span class="faint small">在百度翻译开放平台（fanyi-api.baidu.com）注册、开通通用文本翻译后拿到，个人认证后每月有免费额度。</span>`;
  } else if (c.tr) trWho = '<span class="faint small">用下面选的 AI 翻译：术语更准，但一句要几秒到十几秒。</span>';
  const eng = [['llm', '免费大模型'], ['proof', '校对 AI']].map(([k, v]) => `<button type="button" class="${c.engine === k ? 'on' : ''}" aria-pressed="${c.engine === k}" data-lvaieng="${k}">${v}</button>`).join('');
  let who;
  if (c.engine === 'llm') {
    who = `<select class="field" id="lvaiprov" aria-label="免费大模型服务商">${LV.ai.free.map((f) => `<option value="${f.id}" ${f.id === free.id ? 'selected' : ''}>${esc(f.label)} · ${esc(f.model)}</option>`).join('')}</select>`
      + (free.key ? `<span class="faint small">已保存${esc(free.label)}的密钥。</span>`
        : `<div class="lv-key"><input class="field" type="password" id="lvaikey" placeholder="粘贴${esc(free.label)}的 API 密钥" autocomplete="off"><button class="btn sm" type="button" id="lvaikeysave">保存</button></div>
           <span class="faint small">在${esc(free.label)}官网注册后免费创建；加密保存在本机，翻译也用这一个。</span>`);
  } else {
    who = proof.agent ? '<span class="warn">校对 AI 现在是「复制给 Agent」方式，实时用不了：去设置里换成接口，或改用免费大模型。</span>'
      : proof.key ? `<span class="faint small">用设置里的校对 AI：${esc(proof.label)}。带思考过程的模型很慢，实时建议换不带思考的。</span>`
        : `<span class="warn">校对 AI（${esc(proof.label)}）还没有保存密钥，去设置里填。</span>`;
  }
  box.innerHTML = `<span class="lbl">翻译（需要联网）</span>
    <label class="lv-range lv-tr"><span>译成</span><select class="field" id="lvaitr" aria-label="翻译成">${opt([['', '不翻译']].concat(Object.entries(LV.ai.langs)), c.tr)}</select></label>
    ${c.tr ? `<label class="lv-range lv-tr"><span>用</span><select class="field" id="lvaitre" aria-label="翻译用什么">${opt(Object.entries(LV.ai.tr_engines), c.tr_engine)}</select></label>` : ''}
    ${trWho}
    <span class="lbl lv-lbl2">AI（需要联网）</span>
    <label class="check"><input type="checkbox" id="lvaifix" ${c.fix ? 'checked' : ''}>修正字幕（同音字、专有名词）</label>
    <label class="check"><input type="checkbox" id="lvaisum" ${c.summary ? 'checked' : ''}>会议摘要（分点、导图）</label>
    <div class="seg small" role="group" aria-label="用哪个 AI">${eng}</div>
    ${usesAi ? who : ''}
    <span class="faint small">${AI_ON(c) ? '开着的这几项会把识别出的文字发给所选服务商。转写中也能开关。' : '都不开就只在本机识别，不联网。'}</span>
    <span class="small" id="lvaistate"></span>`;
  const set = async (changes) => {
    LV.ai = await api().live_ai_set(changes);
    if (S.cfg) S.cfg.live = Object.assign({}, S.cfg.live, { ai: LV.ai.conf });
    drawAi(); drawGo(); drawSum();
  };
  $('#lvaifix').onchange = () => set({ fix: $('#lvaifix').checked });
  $('#lvaisum').onchange = () => set({ summary: $('#lvaisum').checked });
  $('#lvaitr').onchange = () => set({ tr: $('#lvaitr').value });
  if ($('#lvaitre')) $('#lvaitre').onchange = () => set({ tr_engine: $('#lvaitre').value });
  $$('[data-lvaieng]').forEach((b) => { b.onclick = () => set({ engine: b.dataset.lvaieng }); });
  if ($('#lvaiprov')) $('#lvaiprov').onchange = () => set({ provider: $('#lvaiprov').value, model: '' });
  const saveKey = async (provider, key) => {
    const r = await api().live_ai_key(provider, key);
    if (r.error) return toast(r.error);
    LV.ai = r; drawAi(); toast('已加密保存');
  };
  if ($('#lvaikeysave')) $('#lvaikeysave').onclick = () => saveKey(free.id, $('#lvaikey').value);
  if ($('#lvbdsave')) $('#lvbdsave').onclick = () => saveKey('baidu', `${$('#lvbdid').value}\n${$('#lvbdkey').value}`);
  drawAiState(LV.aiState);
}

function drawAiState(a) {
  LV.aiState = a;
  const el = $('#lvaistate');
  if (!el) return;
  const busy = ['loading', 'live', 'saving'].includes(LV.phase);
  if (!a || (!busy && !a.calls && !a.error)) { el.textContent = ''; el.className = 'small'; return; }
  const bits = [];
  if (a.busy) bits.push(`正在${a.busy}…`);
  const secs = Object.entries(a.secs || {}).map(([k, v]) => `${{ tr: '翻译', fix: '修正', sum: '摘要' }[k]} ${v} 秒`);
  if (secs.length) bits.push(`上次用时：${secs.join('、')}`);
  if (a.fixed) bits.push(`已修正 ${a.fixed} 句`);
  if (a.error) bits.push(`出错：${a.error}（过一会儿自动重试）`);
  el.textContent = bits.join(' · ');
  el.className = `small ${a.error ? 'lv-err' : 'faint'}`;
}

function sumMd(s) {
  const out = ['# 会议摘要', ''];
  (s.topics || []).forEach((t) => { out.push(`## ${t.title}（${hms(t.t)}）`); t.points.forEach((p) => out.push(`- ${p}`)); out.push(''); });
  [['决定', 'decisions'], ['待办', 'todos']].forEach(([n, k]) => { if ((s[k] || []).length) { out.push(`## ${n}`); s[k].forEach((p) => out.push(`- ${p}`)); out.push(''); } });
  return out.join('\n').trim() + '\n';
}

function drawSum() {
  const box = $('#lvsum');
  if (!box) return;
  const on = LV.ai && LV.ai.conf.summary;
  box.hidden = !on && !LV.summary;
  $('.lv-body')?.classList.toggle('two', !box.hidden);
  if (box.hidden) return;
  const s = LV.summary;
  const busy = LV.aiState && (LV.aiState.busy || '').includes('摘要');
  const view = (k, label) => `<button type="button" data-lvsv="${k}" class="${LV.sumView === k ? 'on' : ''}" aria-pressed="${LV.sumView === k}">${label}</button>`;
  const head = `<div class="lv-sumhead"><b>摘要</b>
    <div class="seg small" role="group" aria-label="摘要的显示方式">${view('list', '要点')}${view('map', '导图')}</div>
    <button class="btn sm" type="button" id="lvsumcopy" ${s ? '' : 'disabled'}>复制</button></div>
    <div class="faint small lv-sumnote">${busy ? '正在更新…' : s ? `更新到 ${hms(s.upto)}，大约每分钟更新一次。` : '说满二十秒左右出第一版，之后大约每分钟更新。'}</div>`;
  let body = '';
  if (s && LV.sumView === 'map') body = `<div class="lv-map">${mindSvg(s, box.clientWidth - 50)}</div>`;
  else if (s) {
    body = (s.topics || []).map((t) => `<section class="lv-topic"><button type="button" class="lv-tt" data-t="${t.t}"><span class="mono">${hms(t.t)}</span>${esc(t.title)}</button><ul>${t.points.map((p) => `<li>${esc(p)}</li>`).join('')}</ul></section>`).join('')
      + [['决定', 'decisions'], ['待办', 'todos']].filter(([, k]) => (s[k] || []).length)
        .map(([n, k]) => `<section class="lv-topic lv-${k}"><b>${n}</b><ul>${s[k].map((p) => `<li>${esc(p)}</li>`).join('')}</ul></section>`).join('');
  }
  if (!setHtml(box, head + `<div class="lv-sumbody">${body}</div>`)) return;
  $$('[data-lvsv]', box).forEach((b) => { b.onclick = () => { LV.sumView = b.dataset.lvsv; drawSum(); }; });
  $('#lvsumcopy').onclick = async () => { if (await copyText(sumMd(LV.summary))) toast('摘要已复制（Markdown）'); };
  $$('[data-t]', box).forEach((b) => {
    b.onclick = () => jumpTo(Number(b.dataset.t));
    b.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); jumpTo(Number(b.dataset.t)); } };
  });
}

/* 点摘要里的话题：文字稿滚到那个时间，闪一下 */
function jumpTo(t) {
  const box = $('#lvtext');
  const line = [...box.querySelectorAll('.lv-line[data-a]')].find((p) => Number(p.dataset.a) >= t - 1);
  if (!line) return;
  LV.follow = false;
  line.scrollIntoView({ block: 'center', behavior: 'smooth' });
  line.classList.remove('lv-flash'); void line.offsetWidth; line.classList.add('lv-flash');
}

/* 思维导图：横向树，根 → 话题 → 要点，另有决定、待办两枝。自己排版画 SVG，不依赖第三方库 */
function wrapText(text, max) {
  const out = [];
  let cur = '', w = 0;
  for (const ch of String(text)) {
    const cw = /[\x00-\xff]/.test(ch) ? 0.55 : 1;
    if (w + cw > max && cur) { out.push(cur); cur = ''; w = 0; }
    cur += ch; w += cw;
  }
  if (cur) out.push(cur);
  return out;
}

function mindSvg(s, width = 400) {
  const LH = 17, GAP = 8, F = 12, X1 = 44, X2 = 142, TW = 6;  // 话题列、要点列的起点；话题每行最多几个字宽
  const LW = Math.max(8, Math.floor((width - X2 - 16) / F));  // 要点按栏宽折行，窄栏不出横向滚动条
  const branches = (s.topics || []).map((t) => ({ title: t.title, t: t.t, leaves: t.points }))
    .concat([['决定', 'decisions'], ['待办', 'todos']].filter(([, k]) => (s[k] || []).length).map(([n, k]) => ({ title: n, leaves: s[k], kind: k })));
  let y = 10;
  const tops = [], leaves = [];
  branches.forEach((b) => {
    const start = y;
    const mine = (b.leaves.length ? b.leaves : ['']).map((p) => {
      const ls = wrapText(p, LW);
      const n = { x: X2, y, h: ls.length * LH, lines: ls };
      y += n.h + GAP;
      return n;
    });
    const tl = wrapText(b.title, TW);
    const th = tl.length * LH;
    const span = y - GAP - start;
    if (th > span) { const pad = (th - span) / 2; mine.forEach((n) => { n.y += pad; }); y += th - span; }
    const top = { x: X1, y: start + (Math.max(th, span) - th) / 2, h: th, lines: tl, branch: b };
    tops.push(top);
    mine.forEach((n) => { if (n.lines.length) leaves.push([top, n]); });
    y += 6;
  });
  const H = Math.max(y, 40), W = X2 + LW * F + 16;
  const root = { x: 4, y: H / 2 - LH / 2, h: LH, lines: ['摘要'] };
  const mid = (n) => n.y + n.h / 2;
  const curve = (x1, y1, x2, y2) => `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
  const text = (n, cls) => `<text class="${cls}" x="${n.x}" y="${n.y + 13}">${n.lines.map((l, i) => `<tspan x="${n.x}" dy="${i ? LH : 0}">${esc(l)}</tspan>`).join('')}</text>`;
  let svg = `<svg class="lv-mind" width="${W}" height="${H}" style="width:${W}px;height:${H}px" viewBox="0 0 ${W} ${H}" role="img" aria-label="摘要的思维导图">`;
  tops.forEach((n) => { svg += `<path class="ln" d="${curve(34, mid(root), n.x - 4, mid(n))}"/>`; });
  leaves.forEach(([a, b]) => { svg += `<path class="ln" d="${curve(X1 + TW * 13 + 6, mid(a), b.x - 4, mid(b))}"/>`; });
  svg += text(root, 'root');
  tops.forEach((n) => {
    const b = n.branch;
    const jump = b.t != null ? ` data-t="${b.t}" tabindex="0" role="button" aria-label="${esc(b.title)}，${hms(b.t)} 开始"` : '';
    svg += `<g class="br ${b.kind || ''}"${jump}>${text(n, 'tt')}${b.t != null ? `<title>${hms(b.t)} 开始，点一下跳到文字稿</title>` : ''}</g>`;
  });
  leaves.forEach(([, n]) => { svg += text(n, 'pt'); });
  return svg + '</svg>';
}
