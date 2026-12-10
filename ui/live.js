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
  if (LV.info == null) LV.info = saved.info || '';
  if (LV.dual == null) LV.dual = !!saved.dual;
  if (!LV.src) {
    const keep = (saved.sources || []).map(Number);
    const pick = (list) => (list.find((d) => keep.includes(d.index)) || list.find((d) => d.default) || list[0] || {}).index;
    LV.src = { mic: pick(LV.devs.mic), loop: pick(LV.devs.loop), useMic: !keep.length || LV.devs.mic.some((d) => keep.includes(d.index)), useLoop: LV.devs.loop.some((d) => keep.includes(d.index)) };
  }
  LV.ai = await api().live_ai_get();
  if (!LV.engine) LV.engine = LV.ai.engine || 'local';
  if (!LV.ai.asr.some((e) => e.id === LV.engine && e.ready)) LV.engine = 'local';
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
        <aside class="lv-sum" id="lvsum" aria-label="纪要" hidden></aside>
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
        <div class="m-sec"><span class="lbl">识别引擎</span><div class="seg" role="group" aria-label="识别引擎">${LV.ai.asr.map((e) => `<button type="button" class="${LV.engine === e.id ? 'on' : ''}" aria-pressed="${LV.engine === e.id}" data-leng="${e.id}" ${e.ready ? '' : 'data-nokey="1"'}>${esc(e.label)}</button>`).join('')}</div>
          <span class="faint small" id="lvengnote"></span>
          <label class="check" id="lvdualrow"><input type="checkbox" id="lvdual" ${LV.dual ? 'checked' : ''} ${LV.ai.qwen ? '' : 'disabled'}>同时用${esc(LV.ai.local || '本机 Qwen')}对照</label>
          <span class="faint small" id="lvdualnote"></span></div>
        <div class="m-sec"><label class="lbl" for="lvinfo">背景信息</label>
          <textarea class="field terms" id="lvinfo" rows="2" placeholder="谁的直播 / 会议、标题、会出现的人、想要的语气……&#10;交给实时 AI（译文、定稿、纪要）当前提：专有名词更准，译文按场合定语气（讲座严肃、直播贴合人设）。转写中也能改。">${esc(LV.info)}</textarea>
        </div>
        <div class="m-sec"><label class="lbl" for="lvterms">词库</label>
          <textarea class="field terms" id="lvterms" rows="3" placeholder="每行一个词：人名、项目名、术语……&#10;开始前定好，作为识别的提示（本机 Qwen 和云端都用；SenseVoice 不认提示）；设置里的术语表照常使用。">${esc(LV.terms)}</textarea>
          <div class="t-bar"><button class="btn sm" type="button" id="lvimp">导入词库</button><button class="btn sm" type="button" id="lvcopy">用新建页的词库</button><button class="btn sm" type="button" id="lvexpterms">导出词库</button><button class="btn sm" type="button" id="lvgen">按背景信息让 AI 生成</button></div>
        </div>
        <div class="m-sec" id="lvai"></div>
        <div class="m-sec"><span class="lbl">悬浮字幕</span>
          <label class="check"><input type="checkbox" id="lvov" ${LV.overlay ? 'checked' : ''}>显示置顶悬浮窗（可拖动）</label>
          <label class="lv-range"><span>字号</span><input type="range" id="lvsize" min="16" max="64" step="2" value="${LV.style.size}"><b class="mono" id="lvsizev">${LV.style.size}</b></label>
          <label class="lv-range"><span>背景不透明度</span><input type="range" id="lvop" min="0" max="1" step="0.05" value="${LV.style.opacity}"><b class="mono" id="lvopv">${Math.round(LV.style.opacity * 100)}%</b></label>
          <label class="check"><input type="checkbox" id="lvovtr" ${LV.style.tr !== false ? 'checked' : ''}>有译文时显示译文</label>
          <label class="lv-range"><span>译文</span><input type="range" id="lvtrs" min="0.5" max="1" step="0.05" value="${LV.style.tr_scale || 0.8}"><b class="mono" id="lvtrsv">${Math.round((LV.style.tr_scale || 0.8) * 100)}%</b></label>
          <span class="faint small">拖字幕移动，拖右下角改大小；窗口拉多高就显示几句，放不下时先收起最旧的。位置和大小下次照旧。译文字号是原文的百分比。</span>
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

/* 下拉框的值换回设备原来的编号：Windows 是整数，Mac 是设备 UID（字符串） */
function devIndex(list, v) { const d = list.find((x) => String(x.index) === v); return d ? d.index : v; }

function liveSources() {
  const out = [];
  if ($('#lvmic').checked && $('#lvmicdev').value !== '') out.push(devIndex(LV.devs.mic, $('#lvmicdev').value));
  if ($('#lvloop').checked && $('#lvloopdev').value !== '') out.push(devIndex(LV.devs.loop, $('#lvloopdev').value));
  return out;
}

function engNote() {
  const e = LV.ai.asr.find((x) => x.id === LV.engine) || LV.ai.asr[0];
  const el = $('#lvengnote');
  if (el) el.textContent = e.id === 'local' ? (LV.ai.sv ? '本机 SenseVoice：免费、不联网，在 CPU 上跑，比云端错字多；和文件转写不能同时跑。' : '本机 Qwen：免费、不联网，占显卡，和文件转写不能同时跑。')
    : `${e.label}：${e.note}，录音会上传到服务商；${LV.dual ? '' : '不占显卡，'}延迟更低、更准${LV.dual ? '' : '，可以和文件转写同时跑'}。`;
  const row = $('#lvdualrow'), note = $('#lvdualnote');
  if (!row) return;
  row.hidden = note.hidden = e.id === 'local';
  note.textContent = !LV.ai.qwen ? '要先装好本机的 Qwen3-ASR 1.7B 模型。'
    : `云端每说完一句，${LV.ai.local || '本机 Qwen'}把同一段再识别一遍，两份写法一起交给定稿的 AI 对照，同音字、专有名词更准。要开「定稿」才有用；定稿的输入多大约一半，要占显卡（和文件转写不能同时跑）。`;
}

function bindLive() {
  engNote();
  $$('[data-leng]').forEach((b) => {
    b.onclick = () => {
      if (b.dataset.nokey) return toast(`还没填 ${b.textContent} 的密钥：设置 → API 接口 → 云端转写 里填好就能用`);
      LV.engine = b.dataset.leng;
      $$('[data-leng]').forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on); });
      engNote(); drawGo();
    };
  });
  $('#lvdual').onchange = () => { LV.dual = $('#lvdual').checked; engNote(); };
  $$('[data-llang]').forEach((b) => { b.onclick = () => { LV.lang = b.dataset.llang; $$('[data-llang]').forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on); }); }; });
  // 转写中也能改音源：改完马上切换；切换失败（比如两个都取消了）就把界面改回去
  const sync = () => {
    LV.src = { mic: devIndex(LV.devs.mic, $('#lvmicdev').value), loop: devIndex(LV.devs.loop, $('#lvloopdev').value), useMic: $('#lvmic').checked, useLoop: $('#lvloop').checked };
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
  let infoT = null;
  const NL = String.fromCharCode(10);
  $('#lvinfo').oninput = () => {
    LV.info = $('#lvinfo').value;
    clearTimeout(infoT); infoT = setTimeout(() => api().live_info(LV.info), 600);  // 停手再存，转写中下一次 AI 请求就用
  };
  $('#lvgen').onclick = async () => {
    const b = $('#lvgen');
    b.disabled = true; b.textContent = '正在生成…';
    try {
      const r = await api().live_make_terms(LV.info, LV.lang);
      if (r.error) return toast(r.error);
      const have = new Set(LV.terms.split(/\r?\n/).map((x) => x.trim()).filter(Boolean));
      const add = r.terms.filter((t) => !have.has(t));
      LV.terms = [LV.terms.trim(), ...add].filter(Boolean).join(NL);
      $('#lvterms').value = LV.terms;
      toast(add.length ? `加了 ${add.length} 个词，看一眼再开始` : '没有新的词');
    } finally { b.disabled = false; b.textContent = '按背景信息让 AI 生成'; }
  };
  $('#lvexpterms').onclick = async () => {
    if (!LV.terms.trim()) return toast('词库是空的');
    const r = await api().save_terms(LV.terms);
    if (r) toast('已保存：' + r.path);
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
  } else if (running && LV.engine === 'local') {
    setHtml(go, '<a class="btn solid" href="#progress">有任务正在转写，查看进度</a><span class="faint">文件转写结束后才能用本机模型实时转写（两边会抢显卡）；改用云端识别可以同时跑。</span>');
  } else {
    const n = liveSources().length;
    if (setHtml(go, `<button class="btn solid" type="button" id="lvgo1" ${n ? '' : 'disabled'}>开始实时转写</button><span class="faint">${!n ? '至少选一个音源。' : LV.engine !== 'local' ? '识别在云端，录音会上传。' : AI_ON(LV.ai && LV.ai.conf) ? '识别在本机；开着的 AI 功能会联网。' : '只在本机识别，不联网。'}</span>`)) {
      $('#lvgo1').onclick = startLive;
    }
  }
  $$('.m-form input, .m-form select, .m-form textarea, .m-form .seg button').forEach((el) => {
    if (['lvov', 'lvsize', 'lvop', 'lvovtr', 'lvtrs', 'lvinfo'].includes(el.id) || el.closest('#lvai')) return;  // 悬浮窗和 AI 随时可以调
    const src = ['lvmic', 'lvloop', 'lvmicdev', 'lvloopdev'].includes(el.id);  // 音源在转写中也能换，加载和保存时不行
    el.disabled = (src ? busy && LV.phase !== 'live' : busy) || (el.id === 'lvmic' && !LV.devs.mic.length) || (el.id === 'lvloop' && !LV.devs.loop.length);
  });
}

/* 历史页「实时页查看」：后台把这次的文字稿和纪要放回实时页（Api.live_load），背景信息和词库填回输入框 */
async function liveView(jid) {
  const r = await api().live_load(jid);
  if (r.error) return toast(r.error);
  LV.info = r.info || '';
  LV.terms = (r.terms || []).join('\n');
  if (r.lang) LV.lang = r.lang;
  LV.items = []; LV.since = 0; LV.rev = null; LV.srev = null; LV.summary = null; LV.follow = false;
  if (location.hash === '#live') renderLive(); else location.hash = '#live';
}

async function startLive() {
  const r = await api().live_start(liveSources().map(String), LV.lang, LV.terms, LV.engine, LV.info, LV.engine !== 'local' && LV.dual);
  if (r.error) return toast(r.error);
  LV.items = []; LV.since = 0; LV.rev = null; LV.follow = true;
  LV.summary = null; LV.srev = null; drawSum();  // 新开一段：上一段的要点和导图马上清掉，不等新纪要来覆盖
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
    box.innerHTML = `<div class="lv-empty faint">${LV.phase === 'idle' ? (LV.engine !== 'local' ? '选好音源后点「开始实时转写」，说的话会出现在这里：正在说的这句先出灰色草稿，说完一句换成云端的定稿。' : '选好音源后点「开始实时转写」，说的话会出现在这里：正在说的这句先出灰色草稿，说完一句就定下来。') : LV.phase === 'live' ? '正在听……' : ''}</div>`;
    box.dataset.n = 0;
  } else $('.lv-empty', box)?.remove();
  if (LV.follow) box.scrollTop = box.scrollHeight;
  const state = $('#lvstate');
  state.textContent = (LV.phase === 'loading' && LV.engine !== 'local' ? '正在连接云端…' : LIVE_PHASE[LV.phase]) || '';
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
    if (!setHtml(foot, `<span>${st.view ? `正在看历史记录：${esc(st.view)}` : '已存成任务。'}</span><button class="btn solid sm" type="button" id="lvrev">去校对</button><button class="btn sm" type="button" id="lvfull">补跑完整流程</button>${warn}`)) return drawGo();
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
    else if (st.srev !== LV.srev && LV.srev != null) { LV.summary = null; LV.srev = st.srev; }  // 换了一段（看历史、新开）但这段没有纪要
    LV.viewName = st.view || '';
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

/* ---------- AI：即时译文、定稿（修正和准的译文）、纪要（core/live_ai.py） ----------
   每项各选用哪个服务（设置里加的接口、免费大模型、免费翻译接口，core/engines.py 的编号），一行一项；
   缺密钥时下面一行提示去设置里填。 */
function drawAi() {
  const box = $('#lvai');
  if (!box || !LV.ai) return;
  const c = LV.ai.conf, ch = LV.ai.choices;
  const find = (id) => ch.find((x) => x.id === id);
  const opt = (list, cur, empty) => (empty ? `<option value="" ${cur ? '' : 'selected'}>${esc(empty)}</option>` : '')
    + list.map((x) => `<option value="${x.id}" ${x.id === cur ? 'selected' : ''}>${esc(x.label)}${x.ok ? '' : '（还没填密钥）'}</option>`).join('');
  const ai = ch.filter((x) => x.kind !== 'mt');
  // 快的那层：免费的排前面（谷歌、微软、百度、免费大模型），付费接口放最后
  const fastList = ch.filter((x) => x.kind === 'mt').concat(ch.filter((x) => x.kind === 'free'), ch.filter((x) => x.kind === 'api'));
  const tr = !!c.tr, accOn = !!c.acc && (c.fix || tr);
  const row = (id, label, on, sel, aria) => `<div class="lv-airow ${on ? '' : 'off'}">${label}<select class="field" id="${id}" aria-label="${aria}" ${on ? '' : 'disabled'}>${sel}</select></div>`;
  const notes = [];
  const missing = [...new Set([tr && c.fast, accOn && c.acc, c.summary && (c.sum_eng || c.acc)].filter(Boolean))].map(find).filter((x) => x && !x.ok);
  if (missing.length) notes.push(`<p class="warn">${missing.map((x) => esc(x.label.replace(/（.*）$/, ''))).join('、')} 还没填密钥：<a href="#settings">去设置里填</a>。</p>`);
  if (tr && (find(c.fast) || {}).kind === 'api') notes.push('<p class="faint small">即时译文用的是付费接口：每说完一段就请求一次，比较花钱，正在说的那句也不翻。省钱可以改用谷歌、微软或免费大模型，准的译文交给下面的「定稿」。</p>');
  if (c.fast === 'google' && tr) notes.push('<p class="faint small">谷歌翻译不是官方接口，请求多了会被限流（自动歇一会儿再试）；中国大陆要能访问谷歌。</p>');
  box.innerHTML = `<span class="lbl">AI 和翻译（需要联网）</span>
    <div class="lv-ai">
      <div class="lv-airow"><label for="lvaitr">翻译成</label><select class="field" id="lvaitr">${opt(Object.entries(LV.ai.langs).map(([k, v]) => ({ id: k, label: v, ok: true })), c.tr, '不翻译')}</select></div>
      ${row('lvaitone', '<span class="lv-sub">译文语气</span>', tr, opt(Object.entries(LV.ai.tones || {}).map(([k, v]) => ({ id: k, label: v, ok: true })), c.tone || 'auto'), '译文用什么语气')}
      ${row('lvaifast', '<span class="lv-sub">即时译文</span>', tr, opt(fastList, c.fast), '即时译文用什么')}
      <div class="lv-airow"><span><label class="check"><input type="checkbox" id="lvaifix" ${c.fix ? 'checked' : ''}>修正字幕</label></span><span class="faint small">${c.fix ? '定稿时改同音字和专有名词' : '不修正'}</span></div>
      ${row('lvaiacc', '<span class="lv-sub">定稿用</span>', tr || c.fix, opt(ai, c.acc, tr ? '不做（只用即时译文）' : '不修正'), '定稿的修正和翻译用哪个 AI')}
      <div class="lv-airow lv-airow1"><label class="check"><input type="checkbox" id="lvaisum" ${c.summary ? 'checked' : ''}>纪要（要点和导图）</label></div>
      ${row('lvaisume', '<span class="lv-sub">纪要用</span>', c.summary, opt(ai, c.sum_eng, '和定稿一样'), '纪要用哪个 AI')}
    </div>
    <details class="lv-help" id="lvaihelp" ${LV.aiHelp ? 'open' : ''}><summary>这几项是什么、怎么选？</summary>
      <ul>
        <li><b>即时译文</b>：字幕一定下来就翻，给悬浮窗看，要快。用免费的翻译接口，或便宜快的 AI（DeepSeek Flash、qwen-flash）。</li>
        <li><b>定稿</b>：下一句出来时把上一句连同前文交给 AI，一次改正同音字、专有名词并重新翻译，换掉即时译文；后文说明了前面的意思时还会回头改。要准，用设置里加的接口：GPT-6.1 Terra 最准，GPT-6 Luna 便宜，中国大陆可以用 DeepSeek。</li>
        <li><b>纪要</b>：大约每分钟按整段重写一次要点和思维导图，不急，用便宜的 GPT-6 Luna 就够。</li>
        <li><b>译文语气</b>：直播选「可爱俏皮」或「自然口语」，讲座、会议选「严肃准确」；「自动」按背景信息判断。</li>
      </ul>
    </details>
    ${notes.join('')}
    <p class="faint small">${AI_ON(c) ? '开着的这几项会把识别出的文字发给所选服务。转写中也能改。' : '都不开就只在本机识别，不联网。'}</p>
    <p class="small" id="lvaistate"></p>`;
  $('#lvaihelp').ontoggle = (e) => { LV.aiHelp = e.target.open; };
  const set = async (changes) => {
    LV.ai = await api().live_ai_set(changes);
    if (S.cfg) S.cfg.live = Object.assign({}, S.cfg.live, { ai: LV.ai.conf });
    drawAi(); drawGo(); drawSum();
  };
  $('#lvaitr').onchange = () => set({ tr: $('#lvaitr').value });
  $('#lvaitone').onchange = () => set({ tone: $('#lvaitone').value });
  $('#lvaifast').onchange = () => set({ fast: $('#lvaifast').value });
  $('#lvaifix').onchange = () => set({ fix: $('#lvaifix').checked });
  $('#lvaiacc').onchange = () => set({ acc: $('#lvaiacc').value });
  $('#lvaisum').onchange = () => set({ summary: $('#lvaisum').checked });
  $('#lvaisume').onchange = () => set({ sum_eng: $('#lvaisume').value });
  drawAiState(LV.aiState);
}

const fmtTok = (n) => (n >= 10000 ? (n / 10000).toFixed(1) + ' 万 token' : n + ' token');

function drawAiState(a) {
  LV.aiState = a;
  const el = $('#lvaistate');
  if (!el) return;
  const busy = ['loading', 'live', 'saving'].includes(LV.phase);
  if (!a || (!busy && !a.calls && !a.error && !a.usage)) { el.textContent = ''; el.className = 'small'; return; }
  const bits = [];
  if (a.busy) bits.push(`正在${a.busy}…`);
  const secs = Object.entries(a.secs || {}).map(([k, v]) => `${{ tr: '即时译文', fix: '定稿', sum: '纪要' }[k]} ${v} 秒`);
  if (secs.length) bits.push(`上次用时：${secs.join('、')}`);
  const u = a.usage;
  if (u) bits.push(`已用 ${fmtTok(u.in)} 输入（${fmtTok(u.hit)} 命中缓存）、${fmtTok(u.out)} 输出${u.unknown ? '' : `，约 ¥${u.yuan.toFixed(2)}`}`);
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
  const busy = LV.aiState && (LV.aiState.busy || '').includes('纪要');
  const view = (k, label) => `<button type="button" data-lvsv="${k}" class="${LV.sumView === k ? 'on' : ''}" aria-pressed="${LV.sumView === k}">${label}</button>`;
  const head = $('#lvsumhead', box);
  if (setHtml(head, `<div class="lv-sumhead"><b>纪要</b>
    <div class="seg small" role="group" aria-label="纪要的显示方式">${view('list', '要点')}${view('map', '导图')}</div>
    <button class="btn sm" type="button" id="lvsumbig" aria-pressed="${!!LV.sumBig}">${LV.sumBig ? '收起' : '放大'}</button>
    <button class="btn sm" type="button" id="lvsumcopy" ${s ? '' : 'disabled'}>复制</button>
    <details class="lv-exp"><summary class="btn sm" ${s ? '' : 'aria-disabled="true"'}>导出</summary><div class="lv-menu" role="menu">
      <button type="button" data-lvexp="md">要点（Markdown）</button>
      <button type="button" data-lvexp="mapmd" ${s && s.map ? '' : 'disabled'}>导图（Markdown，可导入 XMind、幕布等）</button>
      <button type="button" data-lvexp="png" ${s && s.map ? '' : 'disabled'}>导图图片（PNG）</button>
      <button type="button" data-lvexp="jpg" ${s && s.map ? '' : 'disabled'}>导图图片（JPG）</button></div></details></div>
    <div class="faint small lv-sumnote">${busy ? '正在更新…' : s ? `写到 ${hms(s.upto)}，大约每分钟更新一次。` : '说满半分钟左右出第一版，之后大约每分钟更新一次。'}</div>`)) {
    $$('[data-lvsv]', head).forEach((b) => { b.onclick = () => { LV.sumView = b.dataset.lvsv; drawSum(); }; });
    $('#lvsumbig').onclick = () => { LV.sumBig = !LV.sumBig; drawSum(); };
    $('#lvsumcopy').onclick = async () => {
      const m = LV.sumView === 'map' && LV.summary.map;  // 看导图时复制导图
      if (await copyText(m || LV.summary.md)) toast(m ? '导图已复制（Markdown，可导入 XMind 等）' : '纪要已复制（Markdown）');
    };
    $('.lv-exp summary', head).onclick = (e) => { if (!LV.summary || !LV.summary.md) e.preventDefault(); };
    $$('[data-lvexp]', head).forEach((b) => { b.onclick = () => { b.closest('details').open = false; exportSum(b.dataset.lvexp); }; });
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

/* 导出纪要：要点和导图各一份 Markdown，导图也能存成图片 */
async function exportSum(kind) {
  const s = LV.summary;
  if (!s || !s.md) return;
  const base = (LV.viewName || '实时转写').replace(/\.[^.]+$/, '');
  let r;
  if (kind === 'md') r = await api().save_export(`${base} 纪要.md`, s.md);
  else if (kind === 'mapmd') r = await api().save_export(`${base} 导图.md`, s.map);
  else {
    let url;
    try { url = await mapImage(s.map, kind); } catch (e) { return toast('导图图片生成失败：' + e.message); }
    r = await api().save_export(`${base} 导图.${kind}`, url, true);
  }
  if (r && r.error) toast(r.error);
  else if (r) toast('已保存：' + r.path);
}

/* 导图画成图片：在屏幕外用 markmap 按完整大小再画一遍（全部展开），把颜色、字体写死进 svg，再画到 canvas 上。
   白底黑字（JPG 没有透明，PNG 也用白底，贴到文档里都好看） */
async function mapImage(md, kind) {
  const holder = document.createElement('div');
  holder.style.cssText = 'position:fixed;left:-10000px;top:0;width:2400px;height:1600px';
  holder.className = 'lv-map';
  holder.innerHTML = '<svg width="2400" height="1600"></svg>';
  document.body.appendChild(holder);
  try {
    const svg = holder.firstChild;
    const mm = window.markmap.Markmap.create(svg, { duration: 0, maxWidth: 260, spacingVertical: 10, paddingX: 12, autoFit: false, initialExpandLevel: -1 });
    await mm.setData(mmData(mdTree(md)));
    await new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok)));
    const box = svg.querySelector('g').getBBox();
    const pad = 32, scale = 2;
    const bg = '#ffffff', fg = '#1a1a1a';
    const clone = svg.cloneNode(true);
    clone.querySelector('g').removeAttribute('transform');
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    clone.setAttribute('viewBox', `${box.x - pad} ${box.y - pad} ${box.width + pad * 2} ${box.height + pad * 2}`);
    const W = Math.ceil((box.width + pad * 2) * scale), H = Math.ceil((box.height + pad * 2) * scale);
    clone.setAttribute('width', W);
    clone.setAttribute('height', H);
    clone.setAttribute('style', `--markmap-text-color:${fg};--markmap-circle-open-bg:${bg};--markmap-font:400 13px/18px "Microsoft YaHei UI","Noto Sans SC",sans-serif;color:${fg};background:${bg}`);
    mm.destroy();
    const img = new Image();
    const src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(clone));
    await new Promise((ok, bad) => { img.onload = ok; img.onerror = () => bad(new Error('画不出这张图')); img.src = src; });
    const cv = document.createElement('canvas');
    cv.width = W;
    cv.height = H;
    const ctx = cv.getContext('2d');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);
    ctx.drawImage(img, 0, 0, W, H);
    return cv.toDataURL(kind === 'jpg' ? 'image/jpeg' : 'image/png', 0.92);
  } finally {
    holder.remove();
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
