'use strict';
/* 实时转写页（#live）：选音源和语言，开始后左边滚动显示文字稿，右边控制悬浮窗。
   和 app.js 共用 $、S、api、toast、esc 等；后端在 core/live.py。 */

const LV = { devs: null, items: [], since: 0, phase: 'idle', timer: null, terms: '', overlay: false, style: null, follow: true,
  ai: null, aiState: null, summary: null, srev: null, sumView: 'list', sumBig: false, mm: null, mmObs: null, mmMd: null };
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
          <label class="lv-range"><span>译文</span><input type="range" id="lvtrs" min="0.5" max="1" step="0.05" value="${LV.style.tr_scale || 0.8}"><b class="mono" id="lvtrsv">${Math.round((LV.style.tr_scale || 0.8) * 100)}%</b></label>
          <div class="lv-range"><span>行数</span><div class="seg" role="group" aria-label="悬浮窗显示几行">${[1, 2, 3].map((n) => `<button type="button" class="${(LV.style.lines || 2) === n ? 'on' : ''}" aria-pressed="${(LV.style.lines || 2) === n}" data-lvlines="${n}">${n}</button>`).join('')}</div></div>
          <span class="faint small">译文字号按原文的百分比。拖字幕移动，拖右下角改大小，位置和大小下次照旧；字放不下时先收起旧的几行，还放不下会自动拉高。</span>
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
  $('#lvtrs').oninput = () => { $('#lvtrsv').textContent = Math.round($('#lvtrs').value * 100) + '%'; };
  $('#lvtrs').onchange = () => style('tr_scale', Number($('#lvtrs').value));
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
    if (['lvov', 'lvsize', 'lvop', 'lvovtr', 'lvtrs'].includes(el.id) || el.dataset.lvlines || el.closest('#lvai')) return;  // 悬浮窗和 AI 随时可以调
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
    d.querySelector('.x').textContent = st.draft.text;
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

/* ---------- AI：修正、摘要、翻译（core/live_ai.py） ----------
   每项功能各自选「用哪个服务」，一行一项；下面只列选中的服务要的密钥和提醒，一条一行。
   配置里 tr_ai / sum_engine 为空表示跟 engine（修正用的），界面上一律按实际用的显示，改的时候写成明确的值。 */
function drawAi() {
  const box = $('#lvai');
  if (!box || !LV.ai) return;
  const c = LV.ai.conf, proof = LV.ai.proof;
  const free = LV.ai.free.find((f) => f.id === c.provider) || LV.ai.free[0];
  const opt = (pairs, cur) => pairs.map(([k, v, off]) => `<option value="${k}" ${cur === k ? 'selected' : ''} ${off ? 'disabled' : ''}>${esc(v)}</option>`).join('');
  const own = (e) => (e === 'llm' || e === 'proof' ? e : c.engine);  // 空的跟修正
  const fixE = c.engine, sumE = own(c.sum_engine), trAiE = own(c.tr_ai);
  const trE = c.tr_engine === 'ai' ? `ai-${trAiE}` : c.tr_engine;  // 翻译下拉把「AI + 哪个 AI」并成一项
  const proofName = proof.agent ? '校对 AI（Agent 方式，用不了）' : `校对 AI · ${proof.label}`;
  const freeName = `免费模型 · ${free.label}`;
  const aiOpts = (cur) => opt([['llm', freeName], ['proof', proofName, proof.agent && cur !== 'proof']], cur);
  const trOpts = opt([['google', '谷歌翻译（不用密钥）'], ['baidu', '百度翻译'], ['ai-proof', proofName, proof.agent && trE !== 'ai-proof'], ['ai-llm', freeName]], trE);
  const row = (id, label, on, sel, aria) => `<div class="lv-airow ${on ? '' : 'off'}">${label}<select class="field" id="${id}" aria-label="${aria}" ${on ? '' : 'disabled'}>${sel}</select></div>`;
  // 正在用的服务
  const uses = new Set();
  if (c.tr) uses.add(c.tr_engine === 'ai' ? trAiE : c.tr_engine);
  if (c.fix) uses.add(fixE);
  if (c.summary) uses.add(sumE);
  const notes = [];
  if (uses.has('proof')) {
    notes.push(proof.agent ? '<p class="warn">校对 AI 现在是「复制给 Agent」方式，等不及实时：在上面改用别的，或去设置里把校对 AI 换成接口方式。</p>'
      : proof.key ? `<p class="faint small">校对 AI 用设置里的 ${esc(proof.label)}。带思考过程的模型很慢，实时建议选不带思考的（比如 DeepSeek 的 deepseek-chat）。</p>`
        : `<p class="warn">校对 AI（${esc(proof.label)}）还没有保存密钥，去设置里填。</p>`);
  }
  if (uses.has('llm')) {
    notes.push(`<div class="lv-aikey"><span class="small">免费大模型</span><select class="field" id="lvaiprov" aria-label="免费大模型服务商">${LV.ai.free.map((f) => `<option value="${f.id}" ${f.id === free.id ? 'selected' : ''}>${esc(f.label)} · ${esc(f.model)}</option>`).join('')}</select></div>`
      + (free.key ? `<p class="faint small">已保存${esc(free.label)}的密钥。免费小模型不认识游戏名、店名这些专有名词，翻译和修正建议用校对 AI。</p>`
        : `<div class="lv-key"><input class="field" type="password" id="lvaikey" placeholder="粘贴${esc(free.label)}的 API 密钥" autocomplete="off"><button class="btn sm" type="button" id="lvaikeysave">保存</button></div>
           <p class="faint small">在${esc(free.label)}官网注册后免费创建，加密保存在本机。</p>`));
  }
  if (uses.has('baidu')) {
    notes.push(LV.ai.baidu ? '<p class="faint small">已保存百度翻译的 APP ID 和密钥。一秒最多请求一次。</p>'
      : `<div class="lv-key lv-key2"><input class="field" id="lvbdid" placeholder="APP ID" autocomplete="off"><input class="field" type="password" id="lvbdkey" placeholder="密钥" autocomplete="off"><button class="btn sm" type="button" id="lvbdsave">保存</button></div>
         <p class="faint small">在百度翻译开放平台（fanyi-api.baidu.com）开通通用文本翻译后拿到，每月有免费额度。</p>`);
  }
  if (uses.has('google')) notes.push('<p class="faint small">谷歌翻译不是官方接口，请求多了会被限流（自动歇一会儿再试）；中国大陆要能访问谷歌。</p>');
  box.innerHTML = `<span class="lbl">AI 和翻译（需要联网）</span>
    <div class="lv-ai">
      <div class="lv-airow"><label for="lvaitr">翻译成</label><select class="field" id="lvaitr">${opt([['', '不翻译']].concat(Object.entries(LV.ai.langs)), c.tr)}</select></div>
      ${row('lvaitre', '<span class="lv-sub">翻译用</span>', !!c.tr, trOpts, '翻译用什么')}
      ${row('lvaifixe', `<label class="check"><input type="checkbox" id="lvaifix" ${c.fix ? 'checked' : ''}>修正字幕</label>`, c.fix, aiOpts(fixE), '修正用哪个 AI')}
      ${row('lvaisume', `<label class="check"><input type="checkbox" id="lvaisum" ${c.summary ? 'checked' : ''}>会议纪要</label>`, c.summary, aiOpts(sumE), '纪要用哪个 AI')}
    </div>
    <p class="faint small">修正改同音字和专有名词；纪要写要点和导图，大约每两分钟按整段重写一次。</p>
    ${notes.join('')}
    <p class="faint small">${AI_ON(c) ? '开着的这几项会把识别出的文字发给所选服务。转写中也能开关。' : '都不开就只在本机识别，不联网。'}</p>
    <p class="small" id="lvaistate"></p>`;
  const set = async (changes) => {
    // 先把跟着修正的两项写成明确的值，改修正用的 AI 时它们不跟着变
    LV.ai = await api().live_ai_set(Object.assign({ tr_ai: trAiE, sum_engine: sumE }, changes));
    if (S.cfg) S.cfg.live = Object.assign({}, S.cfg.live, { ai: LV.ai.conf });
    drawAi(); drawGo(); drawSum();
  };
  $('#lvaifix').onchange = () => set({ fix: $('#lvaifix').checked });
  $('#lvaisum').onchange = () => set({ summary: $('#lvaisum').checked });
  $('#lvaifixe').onchange = () => set({ engine: $('#lvaifixe').value });
  $('#lvaisume').onchange = () => set({ sum_engine: $('#lvaisume').value });
  $('#lvaitr').onchange = () => set({ tr: $('#lvaitr').value });
  $('#lvaitre').onchange = () => {
    const v = $('#lvaitre').value;
    set(v.startsWith('ai-') ? { tr_engine: 'ai', tr_ai: v.slice(3) } : { tr_engine: v });
  };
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

/* 纪要是 AI 写的多层级 Markdown 大纲（core/live_ai.py 的 SUM_SYS）：# 标题、## 话题 [分:秒]、- 要点（可再缩进）。
   这里只认这几种写法，解析成树：要点视图画成嵌套列表，导图交给 markmap（ui/vendor，MIT）。 */
function tsSec(s) {
  const p = s.split(':').map(Number);
  return p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p[0] * 60 + p[1];
}

function mdInline(text) {
  // 先转义再加标记：内容来自 AI，不能当 HTML 直接用
  return esc(text)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/[\[［【]((?:\d{1,2}:)?\d{1,2}:\d{2})[\]］】]/g, (_, t) => `<span class="lv-ts" data-t="${tsSec(t)}">${t}</span>`);
}

function mdTree(md) {
  const root = { content: '纪要', children: [], depth: 0 };
  const heads = [root];  // heads[n] 是最近的 n 级标题
  let items = [];  // 当前标题下的列表：[{indent, node}]
  for (const raw of String(md || '').split('\n')) {
    if (!raw.trim()) continue;
    const h = raw.match(/^\s*(#{1,6})\s+(.*)$/);
    if (h) {
      const level = h[1].length, text = h[2].trim();
      if (level === 1) { root.content = mdInline(text); root.title = text; items = []; continue; }
      let parent = root;
      for (let l = level - 1; l >= 1; l--) if (heads[l]) { parent = heads[l]; break; }
      const t = text.match(/[\[［【]((?:\d{1,2}:)?\d{1,2}:\d{2})[\]］】]/);
      const node = { content: mdInline(text.replace(t ? t[0] : '', '').trim()), children: [], head: true, t: t ? tsSec(t[1]) : null, title: text };
      parent.children.push(node);
      heads[level] = node; heads.length = level + 1;
      items = [];
      continue;
    }
    const li = raw.match(/^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$/);
    const indent = li ? li[1].replace(/\t/g, '  ').length : 0;
    const text = li ? li[2] : raw.trim();
    const node = { content: mdInline(text), children: [] };
    while (items.length && items[items.length - 1].indent >= indent) items.pop();
    const parent = items.length ? items[items.length - 1].node : heads[heads.length - 1];
    parent.children.push(node);
    items.push({ indent, node });
  }
  return root;
}

function treeHtml(nodes) {
  return nodes.length ? `<ul>${nodes.map((n) => `<li>${n.content}${treeHtml(n.children)}</li>`).join('')}</ul>` : '';
}

function sumListHtml(tree) {
  const sec = (n) => {
    const kind = /^(决定|决策|Decisions?|決定)/i.test(n.title || '') ? 'lv-decisions' : /^(待办|待辦|To-?dos?|Action|宿題|ToDo)/i.test(n.title || '') ? 'lv-todos' : '';
    const title = n.t != null
      ? `<button type="button" class="lv-tt" data-t="${n.t}"><span class="mono">${hms(n.t)}</span>${n.content}</button>`
      : `<b class="lv-tt">${n.content}</b>`;
    const subs = n.children.filter((c) => c.head), pts = n.children.filter((c) => !c.head);
    return `<section class="lv-topic ${kind}">${title}${treeHtml(pts)}${subs.map(sec).join('')}</section>`;
  };
  const pts = tree.children.filter((c) => !c.head);
  return `<h3 class="lv-sumtitle">${tree.content}</h3>${treeHtml(pts)}${tree.children.filter((c) => c.head).map(sec).join('')}`;
}

function mmData(n) {
  // markmap 的节点：content 是 HTML（已转义），话题带上时间
  const time = n.t != null ? ` <span class="lv-ts" data-t="${n.t}">${hms(n.t)}</span>` : '';
  return { content: n.content + time, children: n.children.map(mmData) };
}

function drawSum() {
  const box = $('#lvsum');
  if (!box) return;
  const on = LV.ai && LV.ai.conf.summary;
  box.hidden = !on && !LV.summary;
  $('.lv-body')?.classList.toggle('two', !box.hidden);
  if (box.hidden) return;
  if (!$('#lvsumhead', box)) box.innerHTML = '<div id="lvsumhead"></div><div class="lv-sumbody" id="lvsumbody"></div>';
  box.classList.toggle('lv-big', !!LV.sumBig);
  const s = LV.summary && LV.summary.md ? LV.summary : null;  // 旧格式（按话题的 JSON）不再显示
  const busy = LV.aiState && (LV.aiState.busy || '').includes('摘要');
  const view = (k, label) => `<button type="button" data-lvsv="${k}" class="${LV.sumView === k ? 'on' : ''}" aria-pressed="${LV.sumView === k}">${label}</button>`;
  const head = $('#lvsumhead', box);
  if (setHtml(head, `<div class="lv-sumhead"><b>纪要</b>
    <div class="seg small" role="group" aria-label="纪要的显示方式">${view('list', '要点')}${view('map', '导图')}</div>
    <button class="btn sm" type="button" id="lvsumbig" aria-pressed="${!!LV.sumBig}">${LV.sumBig ? '收起' : '放大'}</button>
    <button class="btn sm" type="button" id="lvsumcopy" ${s ? '' : 'disabled'}>复制</button></div>
    <div class="faint small lv-sumnote">${busy ? '正在更新…' : s ? `写到 ${hms(s.upto)}，大约每两分钟按整段重写一次。` : '说满半分钟左右出第一版，之后大约每两分钟按整段重写一次。'}</div>`)) {
    $$('[data-lvsv]', head).forEach((b) => { b.onclick = () => { LV.sumView = b.dataset.lvsv; drawSum(); }; });
    $('#lvsumbig').onclick = () => { LV.sumBig = !LV.sumBig; drawSum(); };
    $('#lvsumcopy').onclick = async () => {
      const m = LV.sumView === 'map' && LV.summary.map;  // 看导图时复制导图
      if (await copyText(m || LV.summary.md)) toast(m ? '导图已复制（Markdown，可导入 XMind 等）' : '纪要已复制（Markdown）');
    };
  }
  const body = $('#lvsumbody', box);
  body.onclick = (e) => {
    const b = e.target.closest('[data-t]');
    if (b) { e.stopPropagation(); jumpTo(Number(b.dataset.t)); }
  };
  // 导图是 AI 另写的一份（按概念组织），不是把要点换个样子画；旧任务或这一版还没有导图时给句提示
  const map = !!s && LV.sumView === 'map' && !!s.map;
  body.classList.toggle('lv-mapbody', map);
  if (map) {
    // 导图的 svg 建好就一直留着，只换数据：整块重写会打断 markmap 的动画，d3 报错后整张图停在透明
    if (!$('#lvmm', body)) { dropMindmap(); setHtml(body, '<div class="lv-map"><svg id="lvmm" aria-label="思维导图"></svg></div>'); }
    drawMindmap(s.map);
  } else {
    dropMindmap();
    setHtml(body, !s ? '' : LV.sumView === 'map' ? '<p class="faint small">这一版纪要还没有导图，下次更新时再画。</p>' : sumListHtml(mdTree(s.md)));
  }
}

function dropMindmap() {
  if (LV.mmObs) LV.mmObs.disconnect();
  clearTimeout(LV.mmFit);
  if (LV.mm) {  // 先停掉还在跑的动画：svg 拿掉后 d3 再读它的尺寸会报错
    LV.mm.svg.interrupt();
    LV.mm.svg.selectAll('*').interrupt();
    LV.mm.destroy();
  }
  LV.mm = LV.mmObs = LV.mmMd = null;
}

function drawMindmap(md) {
  const svg = $('#lvmm');
  if (!svg || !window.markmap) return;
  if (!LV.mm) {
    // 节点都是关键词，默认展开四层，更深的点圆点展开；窄栏里缩得太小时可以滚轮缩放、拖动，或点「放大」
    LV.mm = window.markmap.Markmap.create(svg, { duration: 300, maxWidth: 200, spacingVertical: 8, paddingX: 10, autoFit: true, initialExpandLevel: 4 });
    // 栏宽变化（放大、收起、拖窗口）后重新铺满；刚建好时尺寸还没定，也靠它补一次
    LV.mmObs = new ResizeObserver(() => { clearTimeout(LV.mmFit); LV.mmFit = setTimeout(() => LV.mm && LV.mm.fit(), 120); });
    LV.mmObs.observe(svg);
  }
  if (LV.mmMd === md) return;
  LV.mmMd = md;
  LV.mm.setData(mmData(mdTree(md))).then(() => requestAnimationFrame(() => LV.mm && LV.mm.fit()));
}

document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && LV.sumBig) { LV.sumBig = false; drawSum(); } });

/* 点纪要里的话题或时间：文字稿滚到那个时间，闪一下 */
function jumpTo(t) {
  const box = $('#lvtext');
  const line = [...box.querySelectorAll('.lv-line[data-a]')].find((p) => Number(p.dataset.a) >= t - 1);
  if (!line) return;
  LV.follow = false;
  line.scrollIntoView({ block: 'center', behavior: 'smooth' });
  line.classList.remove('lv-flash'); void line.offsetWidth; line.classList.add('lv-flash');
}
