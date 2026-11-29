'use strict';
/* 实时转写页（#live）：选音源和语言，开始后左边滚动显示文字稿，右边控制悬浮窗。
   和 app.js 共用 $、S、api、toast、esc 等；后端在 core/live.py。 */

const LV = { devs: null, items: [], since: 0, phase: 'idle', timer: null, terms: '', overlay: false, style: null, follow: true };
const LIVE_PHASE = { idle: '', loading: '正在加载模型…', live: '正在听', saving: '正在识别最后几句、保存…', done: '已结束', error: '出错了' };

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
  const st = await api().live_status(0);
  LV.items = st.items; LV.since = st.total; LV.rev = st.rev; LV.phase = st.phase;
  const opts = (list, cur) => list.map((d) => `<option value="${d.index}" ${d.index === cur ? 'selected' : ''}>${esc(d.name)}${d.default ? '（默认）' : ''}</option>`).join('');
  const langs = Object.entries(LANGS).map(([id, l]) => `<button type="button" class="${LV.lang === id ? 'on' : ''}" aria-pressed="${LV.lang === id}" data-llang="${id}">${l}</button>`).join('');
  view.innerHTML = `
  <main class="m-grid">
    <section class="lv-left" aria-label="文字稿">
      <div class="lv-head"><h1>实时转写</h1><span class="lv-state" id="lvstate"></span><span class="faint small mono" id="lvmeta"></span></div>
      <div class="lv-text" id="lvtext" aria-live="polite"></div>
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
        <div class="m-sec"><span class="lbl">悬浮字幕</span>
          <label class="check"><input type="checkbox" id="lvov" ${LV.overlay ? 'checked' : ''}>显示置顶悬浮窗（可拖动）</label>
          <label class="lv-range"><span>字号</span><input type="range" id="lvsize" min="16" max="64" step="2" value="${LV.style.size}"><b class="mono" id="lvsizev">${LV.style.size}</b></label>
          <label class="lv-range"><span>底色</span><input type="range" id="lvop" min="0" max="1" step="0.05" value="${LV.style.opacity}"><b class="mono" id="lvopv">${Math.round(LV.style.opacity * 100)}%</b></label>
          <div class="lv-range"><span>行数</span><div class="seg" role="group" aria-label="悬浮窗显示几行">${[1, 2, 3].map((n) => `<button type="button" class="${(LV.style.lines || 2) === n ? 'on' : ''}" aria-pressed="${(LV.style.lines || 2) === n}" data-lvlines="${n}">${n}</button>`).join('')}</div></div>
          <span class="faint small">拖字幕移动，拖右下角改大小，位置和大小下次照旧。</span>
        </div>
      </div>
      <div class="m-go" id="lvgo"></div>
    </section>
  </main>`;
  bindLive();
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
    if (setHtml(go, `<button class="btn solid" type="button" id="lvgo1" ${n ? '' : 'disabled'}>开始实时转写</button><span class="faint">${n ? '只在本机识别，不联网。' : '至少选一个音源。'}</span>`)) {
      $('#lvgo1').onclick = startLive;
    }
  }
  $$('.m-form input, .m-form select, .m-form textarea, .m-form .seg button').forEach((el) => {
    if (['lvov', 'lvsize', 'lvop'].includes(el.id) || el.dataset.lvlines) return;  // 悬浮窗随时可以调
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
  return `<p class="lv-line ${it.st ? 'lv-' + it.st : ''}" lang="${langAttr(LV.lang === 'mix' ? (/[぀-ヿ]/.test(it.text) ? 'ja' : 'zh') : LV.lang)}"><span class="mono t">${hms(it.a)}</span><span class="x">${esc(it.text)}</span></p>`;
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
    const st = await api().live_status(LV.since, LV.rev);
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
