'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const view = $('#view');

/* 图标：16 格、1.4 线宽，颜色跟随文字 */
const svg = (d, cls = '') => `<svg viewBox="0 0 16 16" class="${cls}" aria-hidden="true">${d}</svg>`;
const I = {
  x: svg('<path d="M4 4l8 8M12 4l-8 8"/>'),
  up: svg('<path d="M8 11V2.5M4.5 6L8 2.5 11.5 6M2.5 10.5v3h11v-3"/>', 'ic'),
  prev: svg('<path d="M12 3.5L6 8l6 4.5zM4 3.5v9"/>'),
  next: svg('<path d="M4 3.5L10 8l-6 4.5zM12 3.5v9"/>'),
  play: svg('<path d="M4.5 2.8L13 8l-8.5 5.2z"/>', 'fill'),
  pause: svg('<path d="M4.5 3h2.5v10H4.5zM9 3h2.5v10H9z"/>', 'fill'),
  folder: svg('<path d="M1.8 3.5h4.4l1.4 1.6h6.6v7.4H1.8z"/>'),
  pen: svg('<path d="M10.5 2.5l3 3-8 8H2.5v-3z"/>'),
  trash: svg('<path d="M2.5 4.5h11M6 4.5V2.8h4v1.7M4 4.5l.7 8.7h6.6l.7-8.7"/>'),
  find: svg('<circle cx="7" cy="7" r="4.2"/><path d="M10.2 10.2L14 14"/>'),
  down: svg('<path d="M8 2.5V11M4.5 7.5L8 11l3.5-3.5M2.5 13.5h11"/>'),
  lock: svg('<rect x="3" y="7" width="10" height="6.5"/><path d="M5.2 7V5a2.8 2.8 0 015.6 0v2"/>'),
  undo: svg('<path d="M5.5 3L2.5 6l3 3M2.5 6h7a4 4 0 010 8H6"/>'),
  ear: svg('<path d="M4.5 6.5a3.5 3.5 0 017 0c0 2.2-2.2 2.8-2.2 4.8a2 2 0 01-3.8.8M6.8 6.6a1.3 1.3 0 012.4.6"/>'),
  merge: svg('<path d="M2.5 3v3.5a1.5 1.5 0 001.5 1.5h8a1.5 1.5 0 011.5 1.5V13M2.5 13V9.5M13.5 3v3.5"/>'),
  split: svg('<path d="M8 2v12M3 5L1.5 8 3 11M13 5l1.5 3L13 11M1.5 8H6M10 8h4.5"/>'),
  tr: svg('<path d="M1.8 3.2h6.4M5 2v1.2M3.2 3.2c.5 2.2 1.8 3.7 3.8 4.6M6.8 3.2C6.3 5.6 4.6 7.2 2.2 8.2M8.6 14l2.6-6.4 2.6 6.4M9.6 11.8h3.2"/>'),
};

const S = { rl: { range: null, n: 1, model: '', pad: null, models: null, poll: null }, cfg: null, terms: '', tf: { topic: '', field: '', people: '', files: true }, files: [], lang: 'mix', mode: 'accurate', opt: true, compare: true, dia: false, formats: ['SRT', 'ASS'], status: null, job: null, sel: 1, flt: 'all', pollT: null, hq: '' };
const api = () => window.pywebview.api;
const FORMATS = ['SRT', 'ASS', 'VTT', 'TXT'];
const LINE_KINDS = { wide: '横屏 · 每条≤18字（日语27字）', tall: '竖屏 · 每条≤12字（日语18字）', full: '不限字数', custom: '自定义字数' };
/* 自定义时中文、日语每条最多几个字：任务里的，没有就用设置里上次的 */
const lineNums = (j) => [j.line_zh || (S.cfg && S.cfg.line_zh) || 16, j.line_ja || (S.cfg && S.cfg.line_ja) || 24];
const LANGS = { zh: '中文', ja: '日语', mix: '中文 + 日语' };

function hms(t, ms) {
  // 先换成整数毫秒再拆，避免 5.09 这种浮点数显示成 5,089
  const n = Math.round(Math.max(0, t || 0) * 1000);
  const s = ms ? Math.floor(n / 1000) : Math.floor(Math.max(0, t || 0));
  const p = (x, w = 2) => String(Math.floor(x)).padStart(w, '0');
  const base = `${p(s / 3600)}:${p((s / 60) % 60)}:${p(s % 60)}`;
  return ms ? `${base},${p(n % 1000, 3)}` : base;
}
const bytes = (n) => (n > 1e9 ? (n / 1e9).toFixed(1) + ' GB' : Math.max(1, Math.round(n / 1e6)) + ' MB');
const langAttr = (l) => (l === 'ja' ? 'ja' : 'zh-CN');
const when = (t) => { const d = new Date(t * 1000); const p = (x) => String(x).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; };
const fileName = (p) => String(p).split(/[\\/]/).pop();
const agentMode = () => S.cfg && S.cfg.proof_mode === 'agent';
/* 当前校对用的服务商名称（走 Agent 时是"你的 Agent"） */
function proofName() {
  if (!S.cfg) return '校对 AI';
  if (agentMode()) return '你的 Agent';
  const p = (S.cfg.choices || []).find((x) => x.id === S.cfg.proof_engine);
  return p ? p.label.replace(/（.*）$/, '') : '校对 AI';
}

/* 复制到剪贴板；WebView 不给用剪贴板接口时退回到选中再复制 */
async function copyText(text, area) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* 退回下面的办法 */ }
  if (area) { area.focus(); area.select(); }
  try { return document.execCommand('copy'); } catch (e) { return false; }
}

let toastT;
/* action 可选：{ label, fn }，在提示里放一个按钮（比如撤销） */
function toast(msg, action) {
  const t = $('#toast');
  t.textContent = msg;
  if (action) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tact';
    b.textContent = action.label;
    b.onclick = () => { t.hidden = true; action.fn(); };
    t.append(b);
  }
  t.hidden = true;
  void t.offsetWidth;  // 重新触发出现动画
  t.hidden = false;
  clearTimeout(toastT);
  toastT = setTimeout(() => { t.hidden = true; }, action ? 8000 : 4200);
}

/* 导出菜单：选格式，写到源文件旁边。校对页和历史页共用 */
/* 有译文时导出菜单里多出的选项：导出原文、双语还是只要译文，译文在上还是在下，ASS 里译文的字号和颜色 */
function exportTr(jid) {
  const j = S.job;
  if (!j || j.id !== jid || !hasTr()) return '';
  const c = j.tr_export || 'both';
  const C = { orig: '原文', both: '双语', tr: '只要译文' };
  return `<div class="xtr">
      <div class="seg small" role="group" aria-label="导出的内容">${Object.entries(C).map(([k, l]) => `<button type="button" class="${c === k ? 'on' : ''}" aria-pressed="${c === k}" data-xc="${k}">${l}</button>`).join('')}</div>
      <div class="xopt" ${c === 'both' ? '' : 'hidden'}>
        <label class="check"><input type="checkbox" data-xtop ${(j.tr_top || 'orig') === 'tr' ? 'checked' : ''}><span>译文在上</span></label>
        <span class="xass" title="ASS 里译文的字号（原文是 60）和颜色"><span>ASS 译文</span><input class="field mono" type="number" min="16" max="120" step="2" data-xsize value="${j.tr_size || 46}" aria-label="ASS 译文字号"><input type="color" data-xcolor value="${esc(j.tr_color || '#FFE9A8')}" aria-label="ASS 译文颜色"></span>
      </div>
      <p>${c === 'both' ? '双语存成「文件名.双语」，SRT 和 VTT 每条写两行。' : c === 'tr' ? `只要译文存成「文件名.${TR_LANG[trLang()] || '译文'}」。` : '只导出原文，和没翻译时一样。'}</p>
    </div>`;
}

function exportMenu(jid, small = true) {
  const f = S.expFormats || S.formats;
  return `<details class="menu" data-exp="${jid}">
    <summary class="btn ${small ? 'sm' : ''} solid">${I.down}导出字幕</summary>
    <div class="menu-pop">
      ${exportTr(jid)}
      <div class="xopts">${exportOpts(jid)}</div>
      <div class="fmts">${FORMATS.map((x) => `<button type="button" class="fmt mono${f.includes(x) ? ' on' : ''}" data-xf="${x}" aria-pressed="${f.includes(x)}">${x}</button>`).join('')}</div>
      <p>写在源文件所在的文件夹（写不进去时存到"文档\字幕对照组"），再次导出会覆盖上次导出的文件。</p>
      <button class="btn sm solid" type="button" data-xgo>导出</button>
      <details class="howto"><summary>怎么导入剪辑软件</summary>
        <p>都用 SRT，菜单名称以你的软件版本为准：</p>
        <ul>
          <li>剪映专业版：在「文本」面板（有的版本在「字幕」或「AI 字幕」）里点「导入本地字幕」，再拖到轨道上</li>
          <li>Premiere：文件 → 导入，再把 SRT 从项目面板拖到时间线上</li>
          <li>达芬奇：剪辑页 文件 → 导入 → 字幕，再从媒体池拖到时间线上</li>
          <li>Final Cut（10.4.1 以上）：先打开项目，文件 → 导入 → 字幕</li>
        </ul>
      </details>
    </div>
  </details>`;
}

/* 导出菜单里的两个导出选项（只影响导出的文件，不改校对页里的文字）：去掉标点、字幕带说话人（有说话人时才有） */
function exportInfo(jid) {
  if (S.job && S.job.id === jid) return { no_punct: S.job.no_punct, speaker_tags: S.job.speaker_tags, spk: hasSpeakers(), j: S.job };
  const h = (S.history || []).find((x) => x.id === jid);
  return h ? { no_punct: h.no_punct, speaker_tags: h.speaker_tags, spk: h.speakers > 0, j: h } : null;
}
function exportOpts(jid) {
  const x = exportInfo(jid);
  if (!x) return '';
  return `<label class="check" title="导出的字幕去掉全部句号，逗号和日语顿号改成空格；校对页里的文字不变"><input type="checkbox" data-xnp ${x.no_punct ? 'checked' : ''}><span>导出时去掉标点</span></label>`
    + (x.spk ? `<label class="check" title="每条字幕前面加上说话人的名字，例如「说话人1：」"><input type="checkbox" data-xsp ${x.speaker_tags ? 'checked' : ''}><span>字幕前面带说话人</span></label>` : '');
}
function bindExportOpts(m) {
  const jid = m.dataset.exp, x = exportInfo(jid);
  const box = $('.xopts', m);
  if (!box || !x) return;
  box.innerHTML = exportOpts(jid);  // 打开时重画：校对页第一次标了说话人以后才有「带说话人」
  const np = $('[data-xnp]', box), sp = $('[data-xsp]', box);
  if (np) np.onchange = async () => { x.j.no_punct = np.checked; await api().set_no_punct(jid, np.checked); };
  if (sp) sp.onchange = async () => { x.j.speaker_tags = sp.checked; await api().set_speaker_tags(jid, sp.checked); };
}

function bindExport(root = document) {
  $$('[data-exp]', root).forEach((m) => {
    m.ontoggle = () => {
      if (!m.open) return;
      $$('[data-exp]').forEach((o) => { if (o !== m) o.open = false; });
      // 菜单是打开校对页时画的，翻译完以后要按现在的任务重画双语选项
      const old = $('.xtr', m), pop = $('.menu-pop', m);
      if (old) old.remove();
      pop.insertAdjacentHTML('afterbegin', exportTr(m.dataset.exp));
      bindExportTr(m);
      bindExportOpts(m);
    };
    $$('[data-xf]', m).forEach((b) => {
      b.onclick = () => {
        const f = S.expFormats || [...S.formats];
        S.expFormats = f.includes(b.dataset.xf) ? f.filter((x) => x !== b.dataset.xf) : [...f, b.dataset.xf];
        $$('[data-xf]').forEach((o) => { const on = S.expFormats.includes(o.dataset.xf); o.classList.toggle('on', on); o.setAttribute('aria-pressed', on); });
      };
    });
    bindExportTr(m);
    $('[data-xgo]', m).onclick = async (e) => {
      const f = FORMATS.filter((x) => (S.expFormats || S.formats).includes(x));
      if (!f.length) return toast('请至少选一种格式');
      e.target.classList.add('busy');
      const mine = S.job && S.job.id === m.dataset.exp && hasTr();
      const out = await api().export(m.dataset.exp, f, mine ? (S.job.tr_export || 'both') : null);
      e.target.classList.remove('busy');
      if (out.error) return toast(out.error);
      m.open = false;
      if (f.join() !== S.formats.join()) { S.formats = f; api().save_config({ formats: f }); }  // 新建页没有格式选项，下次转写完沿用这次的格式
      const dir = out[0].replace(/[\\/][^\\/]*$/, '');
      toast(`已导出到 ${dir}：` + out.map(fileName).join('、'), { label: '打开文件夹', fn: () => api().reveal(out[0]) });
    };
  });
}
function bindExportTr(m) {
  const box = $('.xtr', m);
  if (!box) return;
  const j = S.job;
  const set = (changes) => { Object.assign(j, changes); return api().set_tr_options(j.id, changes); };
  $$('[data-xc]', box).forEach((b) => {
    b.onclick = async (e) => {
      e.stopPropagation();  // 重画菜单内容时，别让“点在菜单外”把菜单收起
      await set({ tr_export: b.dataset.xc });
      box.outerHTML = exportTr(j.id);
      bindExportTr(m);
    };
  });
  $('[data-xtop]', box).onchange = async (e) => { await set({ tr_top: e.target.checked ? 'tr' : 'orig' }); drawSub(); };
  $('[data-xsize]', box).onchange = (e) => set({ tr_size: Math.min(120, Math.max(16, +e.target.value || 46)) });
  $('[data-xcolor]', box).onchange = (e) => set({ tr_color: e.target.value });
}

document.addEventListener('click', (e) => {  // 点菜单外面就收起
  $$('details.menu[open]').forEach((m) => { if (!m.contains(e.target)) m.open = false; });
});

/* 只显示一次的提示：关掉后记在本机，存储用不了时每次都显示 */
const tipSeen = (k) => { try { return localStorage.getItem('tip_' + k) === '1'; } catch { return false; } };
const tipHide = (k) => { try { localStorage.setItem('tip_' + k, '1'); } catch { /* 存不了就下次再显示 */ } };

/* ---------- 新建 ---------- */
/* 四种模式：轻量用小模型；快速只用主模型；精准多模型对照 + AI 校对；自定义自己选（S.opt / S.compare 是自定义时的勾选） */
const MODES = {
  light: ['轻量', '小模型，内存或显存不够的电脑用，错字多一些。'],
  fast: ['快速', '只用主模型，最快出字幕。'],
  accurate: ['精准', '几个模型对照，AI 逐句校对，拿不准的标出来。'],
  custom: ['自定义', '自己选多模型对照和 AI 校对。'],
};
const modeFlags = (m) => (m === 'fast' || m === 'light' ? { opt: false, compare: false } : m === 'accurate' ? { opt: true, compare: true } : { opt: S.opt, compare: S.compare });

/* 按以往的速度估算这次要多久（不含等你粘贴 Agent 回复的时间）；没有记录或没加文件时返回空 */
function estimate(m) {
  const sp = (S.cfg && S.cfg.speed) || {};
  const total = S.files.reduce((a, f) => a + (f.duration || 0), 0);
  if (!total || !sp.qwen || m === 'light') return '';  // 轻量模式的速度单独记，还没有可参考的
  const { opt, compare } = modeFlags(m);
  let r = (sp.extract || 0) + (sp.vad || 0) + sp.qwen + (S.dia ? sp.moss || 0 : 0);
  if (compare) {
    const keys = new Set([['zh'], ['ja']].filter(([k]) => S.lang === k || S.lang === 'mix').flatMap(([k]) => ((S.cfg.backups_keys || {})[k] || [])));
    for (const k of keys) r += sp[k] || 0;
  }
  if (opt) r += (sp.qwen2 || 0) + (agentMode() ? 0 : sp.deepseek || 0);
  const sec = total * r;
  return sec < 60 ? '预计不到 1 分钟' : `预计约 ${Math.round(sec / 60)} 分钟`;
}
/* 这次会跑的备用模型：[[语言名, [模型名...]], ...]，按设置里的勾选和已安装的模型 */
function activeBackups() {
  const on = (S.cfg && S.cfg.backups_active) || {};
  return [['zh', '中文'], ['ja', '日语']].filter(([k]) => S.lang === k || S.lang === 'mix').map(([k, l]) => [l, on[k] || []]);
}

function renderNew() {
  const backups = activeBackups();
  const anyBackup = backups.some(([, ms]) => ms.length);
  const compareText = backups.map(([l, ms]) => (ms.length ? `${l}句加跑 ${ms.join('、')}` : `${l}没有可用的备用模型`)).join('，');
  const running = S.status && S.status.running;
  const total = S.files.reduce((a, f) => a + (f.duration || 0), 0);
  const seg = Object.entries(LANGS).map(([id, l]) => `<button type="button" class="${S.lang === id ? 'on' : ''}" aria-pressed="${S.lang === id}" data-lang="${id}">${l}</button>`).join('');
  const queue = S.files.map((f, i) => `<div class="q-row"><span class="q-name" title="${esc(f.path)}">${esc(f.name)}</span><span class="q-meta mono">${hms(f.duration)}</span><span class="q-meta mono faint">${bytes(f.size)}</span><button class="x" type="button" aria-label="从队列移除 ${esc(f.name)}" data-rm="${i}">${I.x}</button></div>`).join('');
  // 处理流程：亮的是这次会跑的步骤
  const md = (name, on) => `<span class="md${on ? '' : ' off'}"><i></i>${esc(name)}</span>`;
  const uses = {};
  for (const [l, ms] of backups) for (const m of ms) (uses[m] = uses[m] || []).push(l);
  const flow = modeFlags(S.mode);  // 底部处理流程按当前模式实际会跑的步骤显示
  view.innerHTML = `
  <main class="m-grid">
    <section class="m-left" aria-label="文件">
      <div class="drop${S.files.length ? ' has' : ''}" id="drop">
        ${I.up}
        <div><h1>${S.files.length ? '继续添加文件' : '拖入视频或音频'}</h1><p class="hint mono">MP4 MKV MOV WEBM · WAV MP3 FLAC M4A</p></div>
        <button class="btn" type="button" id="pick">选择文件</button>
      </div>
      ${S.files.length ? `<div class="queue">${queue}</div><div class="q-sum"><span>${S.files.length} 个文件，按顺序转写</span><span class="mono">共 ${hms(total)}</span></div>` : ''}
    </section>
    <section class="m-right" aria-label="转写设置">
      <div class="m-form">
        ${S.firstRun ? `<div class="tip"><span>模型装好了。先拖一个短视频进来，用<b>快速</b>模式试一下；想要更准，在设置里配置校对 AI 后换成<b>精准</b>模式。</span><button class="x" type="button" id="tipnew" aria-label="关掉提示">${I.x}</button></div>` : ''}
        <div class="m-sec"><span class="lbl">识别语言</span><div class="seg" role="group" aria-label="识别语言">${seg}</div></div>
        <div class="m-sec"><span class="lbl">模式</span>
          <div class="modes" role="radiogroup" aria-label="模式">${Object.entries(MODES).map(([id, [name, desc]]) => `<button type="button" class="mode${S.mode === id ? ' on' : ''}" role="radio" aria-checked="${S.mode === id}" data-mode="${id}"><b>${name}</b><span>${desc}</span>${estimate(id) ? `<em class="mono">${estimate(id)}</em>` : ''}</button>`).join('')}</div>
          ${modeWarn()}
          ${S.mode === 'custom' ? `<div>
            <label class="opt check"><input type="checkbox" id="compare" ${S.compare ? 'checked' : ''}><b>多模型对照</b>
              <p>${compareText}。校对页逐句列出各模型的写法，可以一键采用。</p>
              ${S.compare && !anyBackup ? '<span class="warn">没有可用的备用模型，到设置里下载并勾选。</span>' : ''}</label>
            <label class="opt check"><input type="checkbox" id="opt" ${S.opt ? 'checked' : ''}><b>AI 精度优化</b>
              <p>${esc(proofName())} 写全文大纲找出专有名词，Qwen 带着这些词再听一遍，最后对照各份结果逐句校对。只发送文字。${agentMode() ? '跑到这一步时会暂停，在进度页复制提示词给 Agent，再把回复粘贴回来。' : ''}</p>
              ${S.opt && S.cfg && !agentMode() && !S.cfg.has_key ? `<span class="warn">还没有保存 ${esc(proofName())} 的密钥，到设置里填写，或者改用复制给 Agent 的方式。<button class="gd-help" type="button" data-guide="proof:${proofProv()}">怎么获取密钥？</button></span>` : ''}</label>
          </div>` : ''}
          <label class="opt check"${S.mode === 'light' ? ' hidden' : ''}><input type="checkbox" id="dia" ${S.dia ? 'checked' : ''}><b>区分说话人</b>
            <p>分出是谁在说话，标到每条字幕上，适合访谈、对谈和会议。MOSS 还会多给一份参考字幕，校对时可以对照，但转写会慢一些。</p></label>
        </div>
        <div class="m-sec"><label class="lbl" for="terms">词库导入</label>
          <textarea class="field terms" id="terms" rows="4" placeholder="每行一个词：人名、团体、作品名、梗……&#10;只对这次转写生效，设置里的术语表照常使用。">${esc(S.terms)}</textarea>
          <div class="t-bar"><button class="btn" type="button" id="tgen">AI 生成词库</button><button class="btn" type="button" id="timp">导入词库</button><button class="btn" type="button" id="tsave">保存词库</button><span class="faint small" id="tcount">${termCount()}</span></div>
        </div>
      </div>
      <div class="m-go">
        ${running
    ? '<a class="btn solid" href="#progress">有任务正在转写，查看进度</a><span class="faint">当前任务结束后才能开始新的转写。</span>'
    : `<button class="btn solid" type="button" id="go" ${S.files.length ? '' : 'disabled'}>开始转写</button><span class="faint">${!S.files.length ? '先添加要转写的文件。' : `${S.files.length} 个文件，共 ${hms(total)}。`}</span>`}
      </div>
    </section>
  </main>
  <section class="flow" aria-label="处理流程">
    <div class="fs"><span class="t">提取音频</span><span class="d">FFmpeg 转成 16 kHz 单声道</span></div>
    <div class="fs wide"><span class="t">识别</span>${md('Qwen3-ASR 主识别，逐字对时、断句', true)}${md('MOSS 区分说话人', S.dia)}</div>
    <div class="fs${flow.compare ? '' : ' off'}"><span class="t">多模型对照</span>${Object.keys(uses).length ? Object.entries(uses).map(([m, ls]) => md(`${m}（${ls.join('、')}）`, flow.compare)).join('') : '<span class="d">没有可用的备用模型</span>'}</div>
    <div class="fs wide${flow.opt ? '' : ' off'}"><span class="t">AI 精度优化</span><span class="d">${flow.opt ? `${esc(proofName())}：大纲 → Qwen 复核 → 逐句校对` : '不运行'}</span></div>
    <div class="fs"><span class="t">生成字幕</span><span class="d" title="写在源文件所在的文件夹；格式沿用上次导出时选的，校对完可以在导出菜单里换"><span class="mono">${S.formats.join(' ')}</span>（同上次导出）</span></div>
  </section>`;
  $$('[data-lang]').forEach((b) => { b.onclick = () => { S.lang = b.dataset.lang; renderNew(); }; });
  if ($('#tipnew')) $('#tipnew').onclick = () => { S.firstRun = false; renderNew(); };
  $$('[data-mode]').forEach((b) => { b.onclick = () => { S.mode = b.dataset.mode; renderNew(); }; });
  if ($('#opt')) $('#opt').onchange = (e) => { S.opt = e.target.checked; renderNew(); };
  if ($('#compare')) $('#compare').onchange = (e) => { S.compare = e.target.checked; renderNew(); };
  $('#dia').onchange = (e) => { S.dia = e.target.checked; renderNew(); };
  $$('[data-rm]').forEach((b) => { b.onclick = () => { S.files.splice(+b.dataset.rm, 1); renderNew(); }; });
  $('#pick').onclick = async () => { addFiles(await api().pick_files()); };
  if ($('#go')) $('#go').onclick = start;
  bindTerms();
  const drop = $('#drop');
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); };  // 文件路径由 Python 那边收到后推给 poll
}

/* 选了的模式缺东西时，开始转写前就说清楚 */
function modeWarn() {
  const { opt, compare } = modeFlags(S.mode);
  const out = [];
  if (S.mode === 'light' && S.cfg && !S.cfg.light_ok) out.push('轻量模式要用 Qwen3-ASR 0.6B（631 MB，有显卡时用）或 SenseVoiceSmall（240 MB，没有显卡时用，纯 CPU 也很快），<a href="#settings">到设置的「本地模型」里</a>下载。');
  if (S.mode === 'light') out.push('轻量模式不区分说话人。' + (S.formats.every((f) => f === 'TXT') ? '这次只生成 TXT，不做逐字对齐，更快。' : ''));
  if (opt && S.cfg && !agentMode() && !S.cfg.has_key) out.push(`AI 校对需要先设置：<a href="#settings">到设置里</a>填 ${esc(proofName())} 的 API 密钥，或者改用“复制给 Agent”（用你订阅的 AI，不需要密钥）。<button class="gd-help" type="button" data-guide="proof:${proofProv()}">怎么获取密钥？</button>`);
  if (compare && !activeBackups().some(([, ms]) => ms.length)) out.push('没有可用的备用模型，只会用主模型识别。<a href="#settings">到设置里</a>下载并勾选。');
  if (opt && agentMode() && S.mode !== 'custom') out.push('跑到 AI 校对时会暂停，在进度页把提示词复制给你的 Agent，再把回复粘贴回来。');
  return out.map((x) => `<span class="warn">${x}</span>`).join('');
}

function addFiles(list) {
  const have = new Set(S.files.map((f) => f.path));
  S.files.push(...list.filter((f) => !have.has(f.path)));
  if (location.hash === '#new' || !location.hash) renderNew();
}

async function start() {
  if (!S.files.length) return toast('请先添加文件');
  const { opt, compare } = modeFlags(S.mode);
  const r = await api().start(S.files.map((f) => f.path), S.lang, opt, S.formats, S.mode === 'light' ? false : S.dia, compare, S.terms, S.mode);
  if (r.error) return toast(r.error);
  S.files = [];
  location.hash = '#progress';
}

/* ---------- 词库 ---------- */
const termLines = (t) => String(t || '').split('\n').map((x) => x.trim()).filter(Boolean);
const termCount = () => {
  const n = new Set(termLines(S.terms)).size;
  if (!n) return '可以留空';
  return n > 40 ? `${n} 个词。识别时只把前 40 个告诉 Qwen，全部交给 AI 校对；常用的词放前面` : `${n} 个词`;
};

/* 往词库框后面接上新的词，重复的不再加 */
function addTerms(text) {
  const have = termLines(S.terms);
  const add = termLines(text).filter((t) => !have.includes(t));
  S.terms = [...have, ...add].join('\n');
  return add.length;
}

function bindTerms() {
  const box = $('#terms');
  box.oninput = () => { S.terms = box.value; $('#tcount').textContent = termCount(); };
  $('#tgen').onclick = () => { location.hash = '#terms'; };
  $('#timp').onclick = async () => {
    const r = await api().import_terms();
    if (!r) return;
    if (r.error) return toast(r.error);
    const n = addTerms(r.text);
    renderNew();
    toast(`导入了 ${r.files.length} 个文件，新增 ${n} 个词`);
  };
  $('#tsave').onclick = async () => {
    if (!termLines(S.terms).length) return toast('词库是空的');
    const r = await api().save_terms(S.terms);
    if (r) toast('词库已保存：' + r.path);
  };
}

/* AI 生成词库：二级页面，从新建页进入 */
function termInfo() {
  return { topic: S.tf.topic, field: S.tf.field, people: S.tf.people, lang: S.lang, files: S.tf.files ? S.files.map((f) => f.name) : [] };
}

function renderTerms() {
  const f = S.tf;
  const hasKey = S.cfg && S.cfg.has_key;
  const names = S.files.map((x) => x.name);
  view.innerHTML = `
  <main class="t-page">
    <div class="t-head"><a class="btn ghost" href="#new">← 返回新建</a></div>
    <div class="t-main">
      <div><h1>AI 生成词库</h1><p class="desc">说说视频讲什么、有谁出场，AI 会列出可能说到的人名、团体、作品名和圈内用语，填进新建页的词库。写得越具体，词越准；拿不准的地方留空就行。按新建页选的识别语言（${esc(LANGS[S.lang] || '')}）写。</p></div>
      <label class="lab"><span>视频主题和大致内容</span><textarea class="field" data-tf="topic" rows="4" placeholder="例如：游戏实况录播，边玩新出的恐怖游戏边和观众聊天">${esc(f.topic)}</textarea></label>
      <label class="lab"><span>涉及的领域</span><input class="field" data-tf="field" value="${esc(f.field)}" placeholder="例如：游戏实况、恐怖游戏"></label>
      <label class="lab"><span>涉及的人物和团体</span><textarea class="field" data-tf="people" rows="3" placeholder="例如：主播、嘉宾、提到的人；写上团体名时，AI 会列出全部成员">${esc(f.people)}</textarea></label>
      ${names.length ? `<label class="check"><input type="checkbox" id="tffiles" ${f.files ? 'checked' : ''}><span>附上新建页的文件名（${names.length} 个），文件名里常有主播名和作品名</span></label>` : ''}
      <div class="t-ways">
        <section class="t-way">
          <h3>${agentMode() ? '用服务商接口生成' : `用 ${esc(proofName())} 生成`}</h3>
          <p class="dim">生成完自动回到新建页，词接在词库框后面。只发送上面填的文字和文件名。</p>
          ${hasKey ? '' : '<p class="warn">还没有保存服务商的密钥。到设置里填写，或者用复制给 Agent 的方式。</p>'}
          <div class="ag-bar"><button class="btn solid" type="button" id="tfapi" ${hasKey ? '' : 'disabled'}>生成词库</button><span class="faint small" id="tfst"></span></div>
        </section>
        <section class="t-way">
          <h3>复制给 Agent</h3>
          <p class="dim">把提示词复制给你的 Agent（Claude、ChatGPT、Gemini 等）。它回复词表以后，复制回新建页的词库框，每行一个词。</p>
          <div class="ag-bar"><button class="btn" type="button" id="tfcopy">复制提示词</button><a class="btn ghost" href="#new">回新建页粘贴</a></div>
          <textarea class="field mono ag-prompt" id="tfprompt" readonly rows="6" aria-label="提示词" hidden></textarea>
        </section>
      </div>
    </div>
  </main>`;
  $$('[data-tf]').forEach((el) => { el.oninput = () => { S.tf[el.dataset.tf] = el.value; }; });
  if ($('#tffiles')) $('#tffiles').onchange = (e) => { S.tf.files = e.target.checked; };
  const empty = () => !(f.topic.trim() || f.field.trim() || f.people.trim() || (f.files && names.length));
  $('#tfcopy').onclick = async () => {
    if (empty()) return toast('先填一点视频的信息');
    const text = await api().terms_prompt(termInfo());
    const area = $('#tfprompt');
    area.hidden = false;
    area.value = text;
    toast(await copyText(text, area) ? '已复制提示词' : '复制失败，请在框里全选后手动复制');
  };
  $('#tfapi').onclick = async (e) => {
    if (empty()) return toast('先填一点视频的信息');
    const btn = e.currentTarget;
    btn.classList.add('busy');
    btn.disabled = true;
    $('#tfst').textContent = '正在生成，通常要十几秒…';
    const r = await api().make_terms(termInfo());
    btn.classList.remove('busy');
    btn.disabled = false;
    if (r.error) { $('#tfst').textContent = ''; return toast(r.error); }
    if (!r.terms.length) { $('#tfst').textContent = 'AI 没有给出词，换个说法再试试。'; return; }
    const n = addTerms(r.terms.join('\n'));
    if (location.hash === '#terms') location.hash = '#new';
    toast(`AI 生成了 ${r.terms.length} 个词，新增 ${n} 个，已填进词库`);
  };
}

/* ---------- 进度 ---------- */
const STEPS = { outline: ['第 1 步，共 2 步：写大纲', '它会读完全文，写出场景大纲和专有名词。'], proof: ['第 2 步，共 2 步：逐句校对', '它会对照几份识别结果，逐句改错和调整断句。'] };

function renderProgress() {
  const s = S.status || {};
  const c = s.current;
  if (!c) {
    const done = !s.error && s.finished;
    view.innerHTML = `<div class="empty">
      <h2>${s.error ? '转写出错' : done ? '转写完成' : '现在没有在跑的任务'}</h2>
      <p>${s.error ? esc(s.error) : done ? '字幕已经写到源文件旁边。可以去校对页逐句检查，以后也能在历史里找到它。' : '在新建页添加文件并开始转写，这里会显示每个模型的进度和预计剩余时间。'}</p>
      <div class="acts">${done ? '<a class="btn solid" href="#review">去校对</a>' : ''}<a class="btn" href="#new">新建转写</a><a class="btn ghost" href="#history">查看历史</a></div>
    </div>`;
    return;
  }
  const box = $('#agentbox');
  if (c.agent && box && box.dataset.k === c.agent.k) {  // 正在等粘贴：只刷新左栏和进度条，不动用户正在粘贴的内容
    $('.p-left').innerHTML = progressLeft(s, c);
    $('.lanes').innerHTML = progressLanes(s, c);
    bindProgress(s);
    return;
  }
  const stream = (c.stream || []).map((r) => `<div class="ln2"><span class="tc mono">${hms(r.t, true)}</span><span>${esc(r.text)}</span></div>`).join('');
  view.innerHTML = `
  <main class="p-grid">
    <section class="p-left" aria-label="总进度">${progressLeft(s, c)}</section>
    <section class="p-right" aria-label="各模型进度">
      <div class="lanes">${progressLanes(s, c)}</div>
      ${c.agent ? `<div class="agent" id="agentbox" data-k="${c.agent.k}" data-step="${c.agent.step}">
        <h3>${STEPS[c.agent.step][0]}</h3>
        <p class="dim">把提示词复制给你的 Agent（Claude、ChatGPT、Gemini 等），${STEPS[c.agent.step][1]}等它回复完，把回复整段粘贴到下面，前后多出来的文字没关系。</p>
        <div class="ag-bar"><button class="btn solid" type="button" id="agcopy">复制提示词</button><span class="faint small" id="agsize">正在准备提示词…</span></div>
        <textarea class="field mono ag-prompt" id="agprompt" readonly rows="5" aria-label="提示词"></textarea>
        <label class="lab"><span>Agent 的回复</span><textarea class="field ag-in" id="agentin" rows="7" placeholder="把 Agent 的回复粘贴到这里"></textarea></label>
        <p class="err" id="agerr" hidden></p>
        <div class="ag-bar"><button class="btn solid" type="button" id="agsend">提交结果</button><button class="btn ghost" type="button" id="agskip">${c.agent.step === 'outline' ? '跳过大纲，直接校对' : '跳过校对，保留识别结果'}</button></div>
      </div>` : `<div class="stream" aria-label="最新识别结果">
        ${stream ? `<h3>${esc(c.stream_name)} 最新几条</h3>${stream}` : '<p class="faint small">识别出的文字会在这里滚动显示。</p>'}
      </div>`}
    </section>
  </main>`;
  bindProgress(s);
  if (c.agent) bindAgent(c.agent);
}

function progressLeft(s, c) {
  const elapsed = c.elapsed || 0;
  const remain = c.remaining ?? null;
  const finished = !s.running;
  const on = (x) => (x ? '开启' : '关闭');
  return `
      <div><p class="where">${finished ? '已结束' : c.agent ? '等你粘贴 Agent 的结果' : s.paused ? '已暂停' : `正在转写第 ${(s.index || 0) + 1} 个，共 ${s.total || 1} 个`}</p><h1>${esc(c.name)}</h1></div>
      <div><div class="big">${Math.floor(c.pct)}<small>%</small></div></div>
      <div class="bar" aria-hidden="true"><i style="width:${Math.min(100, c.pct)}%"></i></div>
      <dl class="kv">
        ${finished ? '' : `<dt>已用时</dt><dd class="mono">${hms(elapsed)}</dd><dt>预计剩余</dt><dd class="mono">${c.agent ? '等你粘贴' : remain === null ? '估算中' : hms(remain)}</dd>${s.total > 1 ? `<dt>整个队列</dt><dd class="mono">${Math.floor(s.queue_pct || 0)}%</dd>` : ''}`}
        <dt>时长</dt><dd class="mono">${c.duration ? hms(c.duration) : '-'}</dd>
        <dt>语言</dt><dd>${LANGS[c.lang] || '-'}</dd>
        <dt>多模型对照</dt><dd>${on(c.compare)}</dd>
        <dt>AI 精度优化</dt><dd>${c.opt ? esc(proofName()) : '关闭'}</dd>
        <dt>区分说话人</dt><dd>${on(c.diarize)}</dd>
        ${c.device ? `<dt>运行设备</dt><dd>${esc(c.device)}</dd>` : ''}
        ${s.vram ? `<dt>显存</dt><dd class="mono">${s.vram}</dd>` : ''}
      </dl>
      ${s.error ? `<p class="err">${esc(s.error)}</p>` : ''}
      ${(c.warnings || []).map((w) => `<p class="warn">${esc(w)}</p>`).join('')}
      <div class="p-acts">
        ${finished
    ? (s.finished ? '<a class="btn solid" href="#review">进入校对</a>' : '<a class="btn" href="#new">返回新建</a>')
    : `<button class="btn" type="button" id="pause">${s.paused ? '继续' : '暂停'}</button><button class="btn ghost" type="button" id="cancel">取消</button>`}
      </div>`;
}

function progressLanes(s, c) {
  const N = 64;
  return c.lanes.map((l) => {
    const done = Math.floor(l.pct / 100 * N);
    let cells = '';
    for (let i = 0; i < N; i++) cells += `<span class="cell${i < done ? ' done' : (i === done && l.pct > 0 && l.pct < 100 && !s.paused && !c.agent ? ' now' : '')}"></span>`;
    return `<div class="lane${l.pct === 0 ? ' wait' : l.pct >= 100 ? ' fin' : ''}"><span>${esc(l.name)}</span><div class="cells" aria-hidden="true">${cells}</div><span class="s">${esc(l.state)}</span></div>`;
  }).join('');
}

function bindProgress(s) {
  const p = $('#pause');
  if (p) p.onclick = async () => { await api().pause(!s.paused); };
  const x = $('#cancel');
  if (x) x.onclick = async () => { await api().cancel(); };
}

async function bindAgent(a) {
  const r = await api().agent_prompt();
  const area = $('#agprompt');
  if (!r || !area || r.k !== a.k) return;
  area.value = r.prompt;
  $('#agsize').textContent = `约 ${r.prompt.length.toLocaleString()} 字。太长发不出去时，可以分两次发，或者换支持长文本的 Agent。`;
  $('#agcopy').onclick = async () => { toast(await copyText(r.prompt, area) ? '已复制提示词' : '复制失败，请在框里全选后手动复制'); };
  const err = $('#agerr');
  $('#agsend').onclick = async (e) => {
    const text = $('#agentin').value.trim();
    if (!text) { err.hidden = false; err.textContent = '先把 Agent 的回复粘贴进来'; return; }
    e.target.classList.add('busy');
    const res = await api().agent_submit(a.step, text);
    e.target.classList.remove('busy');
    if (res.error) { err.hidden = false; err.textContent = '没能识别：' + res.error; return; }
    err.hidden = true;
    toast(a.step === 'outline' ? '已收到大纲，Qwen 接着复听' : '已收到校对结果');
  };
  $('#agskip').onclick = async () => { await api().agent_skip(); };
}

/* ---------- 校对 ---------- */
const TAGS = { ok: '一致', keep: '已确认', fix: '已修正', ask: '存疑', raw: '初稿' };
const stc = (st) => 'st-' + (TAGS[st] ? st : 'raw');

/* 任务用 AI 的花费：历史页条目一栏；悬停看 token 数 */
const tok = (n) => (n >= 10000 ? (n / 10000).toFixed(1) + ' 万' : String(n));
function usageChip(u) {
  if (!u || !u.calls) return '';
  const money = u.unknown && !u.yuan ? '' : `约 ¥${u.yuan < 0.01 ? u.yuan.toFixed(3) : u.yuan.toFixed(2)}${u.unknown ? '+' : ''}`;
  const tip = `AI 请求 ${u.calls} 次：输入 ${tok(u.in)} token（${tok(u.hit)} 命中缓存）、输出 ${tok(u.out)} token${u.unknown ? '；有的模型不知道价格，没算进去' : ''}。按设置里的价格估算，以服务商账单为准。`;
  return `<span class="dim small" title="${esc(tip)}">AI ${money || `${u.calls} 次`}</span>`;
}

/* ---------- 译文 ---------- */
const TR_TAGS = { ok: '已翻译', ask: '译文存疑', user: '已修改', keep: '原样保留', stale: '需要重翻', none: '未翻译' };
const TR_LANG = { zh: '中文', ja: '日语' };
const TR_TARGET = { mutual: '中日互译', ...TR_LANG };  // mutual：日语句子翻成中文、中文句子翻成日语
const TR_VIEWS = { orig: '原文', both: '双语', tr: '译文' };
const hasTr = () => !!S.job && S.job.segments.some((s) => 'tr' in s);
const trState = (s) => (!('tr' in s) ? 'none' : s.tr_stale ? 'stale' : (s.tr_st || 'ok'));
const trLang = () => (S.job && (S.job.tr_lang || S.job.tr_target)) || 'mutual';
/* 译文是什么语言：中日互译时看这条原文，有假名（或识别成日语）就是翻成中文 */
const trAttr = (s) => (trLang() !== 'mutual' ? langAttr(trLang()) : (s && (/[\u3040-\u30ff]/.test(s.text || '') || s.lang === 'ja')) ? 'zh-CN' : 'ja');
/* 校对页看哪几行：原文 / 双语 / 译文。还没有译文时只有原文 */
function trView() {
  if (!hasTr()) return 'orig';
  if (!S.trView) { try { S.trView = localStorage.getItem('tr_view') || 'both'; } catch { S.trView = 'both'; } }
  return S.trView;
}
/* 整句译文挂在第一条上（分不开）时，这一句的第一条 */
function trHeadOf(s) {
  if (!s.tr_whole) return s;
  const segs = S.job.segments;
  let i = segs.indexOf(s);
  while (i > 0 && segs[i - 1].src === s.src && segs[i - 1].tr_whole) i--;
  return segs[i];
}
const trOf = (s) => (trHeadOf(s).tr || '');
/* 译文的状态标记 */
const trChip = (st) => `<span class="trc tr-${st}">${TR_TAGS[st]}</span>`;

function markDiff(a, b) {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  let j = 0;
  while (j < a.length - i && j < b.length - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  const mid = a.slice(i, a.length - j);
  return esc(a.slice(0, i)) + (mid ? `<mark>${esc(mid)}</mark>` : '') + esc(a.slice(a.length - j));
}

async function renderReview() {
  const jobs = await api().jobs();
  if (!S.job && jobs.length) await openJob((S.status && S.status.finished) || jobs[0].id);
  if (!S.job) {
    view.innerHTML = `<div class="empty"><h2>还没有转写结果</h2><p>转写完成后，这里左边是预览和各模型写法的对照，右边是字幕列表。改完可以直接导出。</p><div class="acts"><a class="btn solid" href="#new">新建转写</a></div></div>`;
    return;
  }
  const j = S.job;
  const isVideo = /\.(mp4|webm|m4v|mov)$/i.test(j.source);
  const base = `/${j.token}/media/${j.id}`;
  const options = jobs.map((x) => `<option value="${x.id}" ${x.id === j.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('');
  view.innerHTML = `
  <main class="e-grid">
    <section class="e-left${isVideo ? '' : ' audio'}" aria-label="预览与对照">
      <div class="video">
        ${isVideo ? `<video id="media" src="${base}/source" preload="metadata"></video>` : `<audio id="media" src="${base}/audio" preload="metadata"></audio>`}
        <p class="sub" id="sub"><span class="so" id="subo"></span><span class="st" id="subt"></span></p>
      </div>
      <div class="trans">
        <button class="ico" type="button" aria-label="上一条" title="上一条" id="prev">${I.prev}</button>
        <button class="ico play" type="button" aria-label="播放" id="play">${I.play}</button>
        <button class="ico" type="button" aria-label="下一条" title="下一条" id="next">${I.next}</button>
        <button class="btn sm ghost undo" type="button" id="undo" disabled title="没有可以撤销的修改">${I.undo}撤销</button>
        <span class="tc mono" id="clock">00:00:00,000</span><span class="of mono">/ ${hms(j.duration)}</span>
      </div>
      <div class="cmp" id="cmp"></div>
    </section>
    <section class="e-right" aria-label="字幕列表">
      <div class="e-bar">
        <select class="pick" id="jobsel" aria-label="切换转写结果">${options}</select>
        <div class="seg small" role="group" aria-label="筛选" id="flt"></div>
        <div class="seg small trv" role="group" aria-label="显示原文还是译文" id="trv"></div>
        <div class="sp">${trMenu(j)}<select class="pick" id="linemax" aria-label="导出时每条字幕的字数" title="导出时一句太长就拆成几条字幕，在标点或停顿处拆开；列表里的竖线就是拆开的位置">${Object.entries(LINE_KINDS).map(([k, l]) => `<option value="${k}" ${(j.line_max || 'wide') === k ? 'selected' : ''}>${l}</option>`).join('')}</select>${j.line_max === 'custom' ? `<span class="linenum" title="导出时每条字幕最多几个字，中文和日语（带假名的句子）分开算"><label>中文<input class="field" type="number" id="linezh" min="4" max="60" value="${lineNums(j)[0]}"></label><label>日语<input class="field" type="number" id="lineja" min="4" max="60" value="${lineNums(j)[1]}"></label></span>` : ''}<button class="btn sm" type="button" id="fr" aria-expanded="false">${I.find}查找替换</button>${exportMenu(j.id)}</div>
      </div>
      <div class="frbar" id="frbar" hidden>
        <input class="field" id="f1" placeholder="查找" aria-label="查找"><input class="field" id="f2" placeholder="替换为" aria-label="替换为"><button class="btn sm" type="button" id="frgo">全部替换</button>
      </div>
      <div class="trbar" id="trbar" hidden></div>
      ${tipSeen('review') ? '' : `<div class="tip"><span>${Object.entries(TAGS).map(([k, l]) => `<span class="stt ${stc(k)}"><i class="dot"></i>${l}</span>`).join('')}　点一条，在左边对照各模型的写法、一键采用；先看<b>存疑</b>的。</span><button class="x" type="button" id="tiprev" aria-label="关掉提示">${I.x}</button></div>`}
      <div class="list" id="list"></div>
    </section>
  </main>
  <section class="wave" aria-label="时间轴">
    <div class="ov" id="ov" title="整段录音：彩色是已修正和存疑的位置。点击或拖动跳到那里"></div>
    <div class="w-t mono" id="wt"></div>
    <canvas id="wc" height="52" aria-hidden="true"></canvas>
    <div class="w-s" id="ws"></div>
  </section>`;
  const m = $('#media');
  $('#prev').onclick = () => step(-1);
  $('#next').onclick = () => step(1);
  $('#play').onclick = () => { S.stopAt = null; m.paused ? m.play() : m.pause(); };
  const icon = () => { const b = $('#play'); b.innerHTML = m.paused ? I.play : I.pause; b.setAttribute('aria-label', m.paused ? '播放' : '暂停'); };
  m.onplay = icon; m.onpause = icon;
  m.ontimeupdate = () => {
    $('#clock').textContent = hms(m.currentTime, true);
    if (S.stopAt != null && m.currentTime >= S.stopAt) { m.pause(); S.stopAt = null; }  // 播放这一条：到出点停
    // 光标在输入框里时不跟着播放换句：换句会把输入框重画成下一句，正在改的字就写到下一句去了
    const seg = S.scrub ? null : S.job.segments.find((s) => m.currentTime >= s.a && m.currentTime < s.b);
    if (seg && seg.id !== S.sel && !m.paused && !editing()) select(seg.id, false);
    if (!S.scrub && follow(m.currentTime)) drawWave(); else moveHead();  // 拖动进度条、边缘时时间条不翻页
  };
  m.onclick = () => { S.stopAt = null; m.paused ? m.play() : m.pause(); };
  $('#undo').onclick = undo;
  drawUndo();
  $('#jobsel').onchange = async (e) => { await openJob(e.target.value); renderReview(); };
  if ($('#tiprev')) $('#tiprev').onclick = (e) => { tipHide('review'); e.currentTarget.parentElement.remove(); };
  const relimit = async (kind, zh, ja) => {
    // 换了每条字数：服务器按新字数重新拆，列表跟着变；选中的条目和播放位置尽量保持
    const m = $('#media'), pos = m ? m.currentTime : 0, at = current() ? current().a : 0;
    await api().set_line_max(j.id, kind, zh, ja);
    S.undo = [];  // 重新拆过、编号全变了，之前的修改没法再撤销
    if (kind === 'custom' && S.cfg) [S.cfg.line_zh, S.cfg.line_ja] = [zh ?? lineNums(j)[0], ja ?? lineNums(j)[1]];
    await openJob(j.id);
    const hit = S.job.segments.find((s) => s.b > at + 0.01) || S.job.segments[0];
    if (hit) S.sel = hit.id;
    await renderReview();
    if ($('#media')) $('#media').currentTime = pos;
  };
  $('#linemax').onchange = (e) => relimit(e.target.value, null, null);
  const nums = () => relimit('custom', Number($('#linezh').value) || null, Number($('#lineja').value) || null);
  if ($('#linezh')) { $('#linezh').onchange = nums; $('#lineja').onchange = nums; }
  $('#fr').onclick = () => { const b = $('#frbar'); b.hidden = !b.hidden; $('#fr').setAttribute('aria-expanded', !b.hidden); if (!b.hidden) $('#f1').focus(); };
  $('#frgo').onclick = async () => {
    const f = $('#f1').value;
    if (!f) return;
    const before = snap(S.job.segments.filter((s) => (s.text || '').includes(f)), ['text']);
    const n = await api().replace_all(j.id, f, $('#f2').value);
    if (n) pushUndo(`替换「${f}」${n} 处`, () => restore(before));
    await openJob(j.id);
    drawFilters(); drawList(); drawCmp(); drawWave(); drawTrMenu();
    toast(n ? `替换了 ${n} 处` : '没有找到');
  };
  scrubber($('#ov'), (x) => x * total());
  scrubber($('#wc'), (x) => windowStart() + x * SPAN, frameRange);
  window.onresize = () => { if ($('#wc')) drawWave(); };
  bindExport($('.e-bar'));
  bindTrMenu();
  drawFilters(); drawTrView(); drawList(); drawCmp(); drawWave(); drawTrBar();
}

/* ---------- 翻译：顶部的菜单、进度条和 Agent 粘贴 ---------- */
function trMenu() {
  return `<details class="menu trm" id="trm"><summary class="btn sm" id="trsum">${I.tr}翻译<b class="trn mono" id="trn" hidden></b></summary><div class="menu-pop trpop" id="trpop"></div></details>`;
}

/* 按句（同一句拆出来的几条 src 相同）分组 */
function trGroups() {
  const out = [];
  for (const s of S.job.segments) {
    const last = out[out.length - 1];
    if (last && s.src && last[last.length - 1].src === s.src) last.push(s); else out.push([s]);
  }
  return out;
}

/* 翻译方式：proof 跟着校对 AI；旧设置的 llm 是免费大模型；其余是 engines 的编号 */
function trEid(k) {
  if (!S.cfg) return k;
  if (k === 'proof') return S.cfg.proof_engine || 'agent';
  if (k === 'llm') return 'free:' + (S.cfg.tr_llm_provider || 'siliconflow');
  return k;
}

function trEngineName(k) {
  const id = trEid(k);
  const c = ((S.cfg && S.cfg.choices) || []).find((x) => x.id === id);
  const name = c ? c.label.replace(/（.*）$/, '') + (c.ok ? '' : '（还没填密钥）') : '（已删除的接口）';
  return k === 'proof' ? `跟着校对 AI · ${name}` : name;
}

function trDesc(k) {
  const id = trEid(k);
  if (id === 'agent') return '会给出提示词，复制给你的 Agent，再把回复粘贴回来。沿用这次转写的大纲、词库和文件名，人名和术语前后一致。';
  if (id === 'google') return '免费、不用密钥。不是官方接口，可能限流；在中国大陆一般要能访问谷歌。词库里的词原样保留，没保住的标成存疑。';
  if (id === 'microsoft') return '要在设置里填 Azure 翻译的密钥和区域，免费档每月 200 万字符。词库里的词原样保留，没保住的标成存疑。';
  if (id === 'baidu') return '要在设置里填百度翻译开放平台的 APP ID 和密钥，中国大陆能直接用，每月有免费额度。词库里的词原样保留，没保住的标成存疑。';
  if (id.startsWith('free:')) return '免费小模型：和校对 AI 用同一套提示词，沿用大纲和词库、按条分段，比谷歌、百度更懂上下文；不认识专有名词，偶尔漏句（漏掉的会再要一次）。';
  return `沿用这次转写的大纲、词库和文件名，人名和术语前后一致，并按拆好的条数分段。会把字幕文字发给 ${trEngineName(k)}。`;
}

const trSel = (k) => (k === 'llm' ? trEid(k) : k);  // 旧设置的 llm 在选择框里显示成对应的免费大模型

function trNeedsKey(k) {
  const c = ((S.cfg && S.cfg.choices) || []).find((x) => x.id === trEid(k));
  return !c || !c.ok;
}

function drawTrMenu() {
  const pop = $('#trpop');
  if (!pop || !S.job) return;
  const j = S.job;
  const target = S.trTarget || j.tr_lang || j.tr_target || 'mutual';
  const eng = S.trEngine || (S.cfg && S.cfg.tr_engine) || 'proof';
  const gs = trGroups();
  const stale = gs.filter((g) => g.some((s) => s.tr_stale)).length;
  const fresh = gs.filter((g) => !g.some((s) => 'tr' in s)).length;
  const switching = hasTr() && j.tr_lang && j.tr_lang !== target;  // 换了目标语言：全部重翻
  const n = $('#trn');
  n.hidden = !stale;
  n.textContent = stale;
  $('#trsum').title = stale ? `${stale} 句原文改过了，需要重翻` : '把字幕翻成中文或日语（或中日互译），校对页对照修改，导出双语字幕';
  const busy = S.trRunning ? 'disabled' : '';
  pop.innerHTML = `
    <div class="lab"><span>翻成</span><div class="seg small" role="group" aria-label="目标语言">${Object.entries(TR_TARGET).map(([k, l]) => `<button type="button" class="${target === k ? 'on' : ''}" aria-pressed="${target === k}" data-trt="${k}">${l}</button>`).join('')}</div></div>
    <label class="lab"><span>翻译方式</span><select class="field" id="treng">${['proof'].concat((S.cfg.choices || []).map((x) => x.id)).map((k) => `<option value="${k}" ${k === trSel(eng) ? 'selected' : ''}>${esc(trEngineName(k))}</option>`).join('')}</select></label>
    <p>${esc(trDesc(eng))}${trNeedsKey(eng) ? ' <a class="ilink" href="#settings">去设置</a>' : ''}</p>
    <p>${target === 'mutual' ? '日语的句子翻成中文，中文的句子翻成日语，每条都是双语。用复制给 Agent 时要分两次粘贴（先中文后日语）。' : `已经是${TR_LANG[target]}的句子原样保留，不送去翻译。`}</p>
    ${switching
    ? `<button class="btn sm solid" type="button" data-tro="all" ${busy}>${target === 'mutual' ? '全部改成中日互译' : `全部改翻成${TR_LANG[target]}`}</button>`
    : `<button class="btn sm solid" type="button" data-tro="new" ${busy || (hasTr() && !fresh && !stale) ? 'disabled' : ''}>${hasTr() ? (fresh + stale ? `翻译 ${fresh + stale} 句（没翻过的和需要重翻的）` : '都翻译过了') : `翻译全部 ${gs.length} 句`}</button>
      ${stale ? `<button class="btn sm" type="button" data-tro="stale" ${busy}>只重翻需要重翻的 ${stale} 句</button>` : ''}
      ${hasTr() ? `<button class="btn sm ghost" type="button" data-tro="all" ${busy}>全部重新翻译</button>` : ''}`}`;
  $$('[data-trt]', pop).forEach((b) => { b.onclick = (e) => { e.stopPropagation(); S.trTarget = b.dataset.trt; drawTrMenu(); }; });
  $('#treng').onchange = async (e) => { S.trEngine = e.target.value; S.cfg.tr_engine = e.target.value; await api().save_config({ tr_engine: e.target.value }); drawTrMenu(); };
  $$('[data-tro]', pop).forEach((b) => {
    b.onclick = () => {
      if (b.dataset.tro === 'all' && hasTr() && !confirm('已经翻好的和手动改过的译文都会重新翻译，确定吗？')) return;
      startTr({ only: b.dataset.tro });
    };
  });
}

function bindTrMenu() {
  const m = $('#trm');
  if (!m) return;
  m.ontoggle = () => { if (m.open) { $$('details.menu').forEach((o) => { if (o !== m) o.open = false; }); drawTrMenu(); } };
  drawTrMenu();
}

async function startTr({ only = 'new', ids = null } = {}) {
  const j = S.job;
  const target = S.trTarget || j.tr_lang || j.tr_target || 'mutual';
  const r = await api().translate_start(j.id, target, only, ids, S.trEngine || S.cfg.tr_engine || 'proof');
  if (r.error) return toast(r.error);
  if ($('#trm')) $('#trm').open = false;
  S.trRunning = true;
  S.trStatus = { running: true, jid: j.id, done: 0, total: 0, engine: trEngineName(S.trEngine || S.cfg.tr_engine || 'proof') };
  drawTrBar(); drawTrMenu(); drawCmpTr();
}

/* 翻译进度条；走 Agent 时是复制提示词和粘贴回复的面板。只在状态变了时重画，免得冲掉粘贴到一半的内容 */
async function drawTrBar() {
  const bar = $('#trbar');
  if (!bar || !S.job) return;
  const st = S.trStatus || {};
  const mine = st.running && st.jid === S.job.id;
  const mode = !mine ? '' : st.agent ? 'agent:' + st.agent.k : 'run';
  if (bar.dataset.mode !== mode) {
    bar.dataset.mode = mode;
    bar.hidden = !mine;
    if (!mine) { bar.innerHTML = ''; return; }
    if (st.agent) {
      bar.innerHTML = `<div class="trb-ag">
        <div class="trb-h"><b>翻译：等你粘贴 Agent 的回复</b><button class="btn sm ghost" type="button" data-trstop>取消翻译</button></div>
        <p>把提示词复制给你的 Agent，等它回复完，把回复整段粘贴到下面，程序会先检查格式。<span class="faint" id="tragsize"></span></p>
        <div class="ag-bar"><button class="btn sm solid" type="button" id="tragcopy">复制提示词</button><textarea class="field ag-prompt" id="tragprompt" rows="1" readonly aria-label="提示词"></textarea></div>
        <textarea class="field ag-in" id="tragin" placeholder="把 Agent 的回复粘贴到这里" aria-label="Agent 的回复"></textarea>
        <p class="err" id="tragerr" hidden></p>
        <div class="ag-bar"><button class="btn sm solid" type="button" id="tragsend">提交</button></div></div>`;
      const r = await api().translate_prompt();
      if (r && r.k === st.agent.k) {
        $('#tragprompt').value = r.prompt;
        $('#tragsize').textContent = `提示词约 ${r.prompt.length.toLocaleString()} 字。`;
        $('#tragcopy').onclick = async () => { toast(await copyText(r.prompt, $('#tragprompt')) ? '已复制提示词' : '复制失败，请在框里全选后手动复制'); };
      }
      $('#tragsend').onclick = async (e) => {
        const text = $('#tragin').value.trim(), err = $('#tragerr');
        if (!text) { err.hidden = false; err.textContent = '先把 Agent 的回复粘贴进来'; return; }
        e.target.classList.add('busy');
        const res = await api().translate_submit(text);
        e.target.classList.remove('busy');
        if (res.error) { err.hidden = false; err.textContent = '没能识别：' + res.error; return; }
        toast('已收到译文');
      };
    } else {
      bar.innerHTML = `<div class="trb-run"><span class="trb-t" id="trbt"></span><div class="bar" aria-hidden="true"><i id="trbi"></i></div><button class="btn sm ghost" type="button" data-trstop>取消</button></div>`;
    }
    const stop = $('[data-trstop]', bar);
    if (stop) stop.onclick = async () => { await api().translate_cancel(); };
  }
  if (mode === 'run') {
    const pct = st.total ? st.done / st.total * 100 : 0;
    $('#trbt').textContent = `正在用 ${st.engine || ''} 翻译` + (st.total ? ` · ${st.done} / ${st.total} 句` : '');
    $('#trbi').style.width = Math.max(3, pct) + '%';
  }
}

/* 翻译结束：重新读任务，告诉用户结果 */
async function trFinished(st) {
  const here = location.hash === '#review' && S.job && S.job.id === st.jid;
  if (st.error) toast('翻译出错：' + st.error);
  else if (st.result && st.result.stopped) toast('翻译已取消');
  else if (st.result) {
    const r = st.result;
    const parts = [`翻好了 ${r.done + r.ask} 句`];
    if (r.keep) parts.push(`${r.keep} 句已经是目标语言，原样保留`);
    if (r.ask) parts.push(`${r.ask} 句存疑`);
    if (r.failed) parts.push(`${r.failed} 句没拿到译文`);
    toast(parts.join('，'), here || location.hash === '#review' ? null : { label: '去校对', fn: () => { location.hash = '#review'; } });
  }
  if (here) {
    const keep = S.sel;
    await openJob(S.job.id);
    S.sel = S.job.segments.some((s) => s.id === keep) ? keep : S.sel;
    drawFilters(); drawTrView(); drawList(); drawCmp(); drawTrMenu(); drawTrBar();
  }
}

async function openJob(id) {
  if (!S.job || S.job.id !== id) { S.undo = []; S.w0 = null; S.rl.range = null; }  // 撤销只在同一个任务里有效
  S.job = await api().job(id);
  if (!S.job.segments.some((s) => s.id === S.sel)) S.sel = S.job.segments[0]?.id ?? 1;
}

const hasSpeakers = () => Object.keys(S.job.speakers || {}).length > 0 || S.job.segments.some((s) => s.speaker);
const speakerName = (s) => (S.job.speakers || {})[s.speaker] || '';
const total = () => S.job.duration || (S.job.segments.length ? S.job.segments[S.job.segments.length - 1].b : 1);

function drawFilters() {
  const segs = S.job.segments;
  const n = (st) => segs.filter((s) => s.status === st).length;
  const items = [['all', '全部', segs.length]];
  if (n('ask')) items.push(['ask', '存疑', n('ask')]);
  if (n('fix')) items.push(['fix', '已修正', n('fix')]);
  const nt = (st) => segs.filter((s) => trState(s) === st && trHeadOf(s) === s).length;
  if (hasTr() && nt('stale')) items.push(['tr-stale', '需要重翻', nt('stale')]);
  if (hasTr() && nt('ask')) items.push(['tr-ask', '译文存疑', nt('ask')]);
  if (!items.some(([id]) => id === S.flt)) S.flt = 'all';
  $('#flt').innerHTML = items.map(([id, l, c]) => `<button type="button" class="${S.flt === id ? 'on' : ''}" aria-pressed="${S.flt === id}" data-f="${id}">${l}<span class="n mono">${c}</span></button>`).join('');
  $$('[data-f]').forEach((b) => { b.onclick = () => { S.flt = b.dataset.f; drawFilters(); drawList(); }; });
}

/* 原文 / 双语 / 译文 切换，有译文时才显示 */
function drawTrView() {
  const box = $('#trv');
  if (!box) return;
  box.hidden = !hasTr();
  if (!hasTr()) return;
  const v = trView();
  box.innerHTML = Object.entries(TR_VIEWS).map(([k, l]) => `<button type="button" class="${v === k ? 'on' : ''}" aria-pressed="${v === k}" data-trv="${k}">${l}</button>`).join('');
  $$('[data-trv]').forEach((b) => {
    b.onclick = () => {
      S.trView = b.dataset.trv;
      try { localStorage.setItem('tr_view', S.trView); } catch { /* 存不了就只在这次有效 */ }
      drawTrView(); drawList(); drawSub();
    };
  });
}

/* 句子文字，导出时拆开的地方插一条竖线 */
function cutText(s) {
  const at = s.cut || [];
  if (!at.length) return esc(s.text);
  let out = '', p = 0;
  at.forEach((x) => { out += esc(s.text.slice(p, x)) + '<i class="cut" title="导出时在这里拆成两条字幕"></i>'; p = x; });
  return out + esc(s.text.slice(p));
}

async function refreshCuts() {
  const m = await api().cuts(S.job.id);
  const stale = new Set(m.stale);
  S.job.segments.forEach((s) => { s.cut = m.cuts[s.id] || []; s.tr_stale = stale.has(s.id); });
  drawFilters(); drawList();
  if (hasTr()) { drawCmpTr(); drawTrMenu(); }
}

const fltHit = (s) => S.flt === 'all' || s.status === S.flt || (S.flt.startsWith('tr-') && trState(trHeadOf(s)) === S.flt.slice(3));

/* 列表里每条原文下面的译文行：和原文一样只显示，点这一条在左边改 */
function trLine(s) {
  const st = trState(s);
  const head = trHeadOf(s);
  if (head !== s) {  // 整句译文写在这句的第一条上
    return `<span class="trl tr-cont" lang="${trAttr(s)}"><span class="trx faint">↑ 和第 ${head.id} 条合用一句译文</span>${st === 'stale' ? trChip('stale') : ''}</span>`;
  }
  if (st === 'keep' && trView() === 'tr') return `<span class="trl tr-keep" lang="${langAttr(s.lang)}"><span class="trx">${esc(s.text)}</span>${trChip('keep')}</span>`;  // 只看译文时，原样保留的句子显示原文
  if (st === 'keep') return `<span class="trl tr-keep"><span class="trx faint">已经是${TR_LANG[trLang()]}，不用翻译，原样保留</span></span>`;
  const empty = st === 'none' ? '还没有翻译' : '';
  const ph = empty ? ` data-ph="${empty}"` : '';
  return `<span class="trl tr-${st}" lang="${trAttr(s)}"><span class="trx"${ph}>${esc(s.tr || '')}</span>${st === 'ok' ? '' : trChip(st)}</span>`;
}

function rowHtml(s) {
  const v = trView();
  const orig = `<span class="ot">${hasSpeakers() ? `<small class="spk">${esc(speakerName(s) || '未标注')}</small>` : ''}${cutText(s)}</span>`;
  return `<div role="button" tabindex="0" class="row ${stc(s.status)}${s.id === S.sel ? ' sel' : ''}${s.tr_stale ? ' stale' : ''}" data-id="${s.id}">
      <span class="ix mono">${s.id}</span>
      <span class="tc mono">${hms(s.a, true)}<br>${hms(s.b, true)}</span>
      <span class="tx v-${v}" lang="${langAttr(s.lang)}">${v === 'tr' ? '' : orig}${v === 'orig' ? '' : trLine(s)}</span>
      <span class="stt"><i class="dot"></i>${TAGS[s.status] || '初稿'}</span></div>`;
}

function drawList() {
  const rows = S.job.segments.filter(fltHit);
  $('#list').innerHTML = rows.map(rowHtml).join('') || '<p class="none-hit">这一类已经清空了。</p>';
  $$('.row').forEach((r) => {
    r.onclick = () => select(+r.dataset.id, true);
    r.onkeydown = (e) => { if (e.target === r && e.key === 'Enter') { e.preventDefault(); select(+r.dataset.id, true); } };  // 空格键是播放 / 暂停
  });
}

async function saveTr(id, text) {
  // 改之前记下同一句各条的译文字段（整句译文挂在第一条上时，一改会动好几条）
  const me = S.job.segments.find((x) => x.id === id);
  const before = snap(S.job.segments.filter((x) => x === me || (me && me.src && x.src === me.src)), TR_KEYS);
  const out = await api().set_translation(S.job.id, id, text);
  pushUndo(`第 ${id} 条的译文`, () => restore(before), id);
  for (const f of out) {
    const s = S.job.segments.find((x) => x.id === f.id);
    if (s) { Object.assign(s, f); s.tr_stale = false; }
  }
  // 只换掉这几条的译文行，别处的光标不受影响
  for (const f of out) {
    const s = S.job.segments.find((x) => x.id === f.id);
    const el = s && $(`.row[data-id="${s.id}"] .trl`);
    if (el) el.outerHTML = trLine(s);
  }
  $$('.row').forEach((r) => r.classList.toggle('stale', !!(S.job.segments.find((x) => x.id === +r.dataset.id) || {}).tr_stale));
  drawFilters(); drawCmpTr(); drawSub(); drawTrMenu();
}

function current() { return S.job.segments.find((s) => s.id === S.sel) || S.job.segments[0]; }

/* 光标在输入框里（最终字幕、译文、说话人名、查找替换、字数……）：播放时不换句，空格键、Ctrl+Z 交给输入框 */
function editing() {
  const a = document.activeElement;
  return !!(a && a.matches && (a.matches('input:not([type=checkbox]):not([type=radio]):not([type=button]), textarea, select') || a.isContentEditable));
}

/* 空格键：光标不在输入框里时，在校对页播放 / 暂停（按钮、列表条目获得焦点时也是，不触发它们的点击） */
window.addEventListener('keydown', (e) => {
  if (e.code !== 'Space' || e.ctrlKey || e.altKey || e.metaKey || e.repeat || editing()) return;
  const m = $('#media');
  if (!m || !$('#play')) return;
  e.preventDefault();
  S.stopAt = null;
  m.paused ? m.play() : m.pause();
}, true);

/* ---------- 撤销 ----------
   每次修改前记下这几条原来的字段，撤销时让服务器改回去，再重新读任务。最多记 UNDO_MAX 步，换任务清空。
   合并、拆分会重新编号，撤销时连编号一起换回去，所以栈里更早的几步（按编号记的）照样对得上。 */
const UNDO_MAX = 100;
const TR_KEYS = ['tr', 'tr_by', 'tr_st', 'tr_why', 'tr_whole', 'tr_src'];
const snap = (segs, keys) => segs.map((s) => Object.fromEntries([['id', s.id], ...keys.map((k) => [k, s[k] ?? null])]));
const restore = (items, speakers) => api().restore_fields(S.job.id, items, speakers ?? null);
function pushUndo(label, fn, sel) {
  S.undo = S.undo || [];
  S.undo.push({ label, fn, sel });
  if (S.undo.length > UNDO_MAX) S.undo.shift();
  drawUndo();
}
function drawUndo() {
  const b = $('#undo');
  if (!b) return;
  const u = S.undo || [];
  const top = u[u.length - 1];
  b.disabled = !top;
  b.title = top ? `撤销：${top.label}（Ctrl+Z）` : '没有可以撤销的修改';
}
async function undo() {
  if (S.undoing) return;
  const u = (S.undo || []).pop();
  drawUndo();
  if (!u) return;
  S.undoing = true;
  try {
    await u.fn();
    await openJob(S.job.id);
    if (u.sel != null && S.job.segments.some((s) => s.id === u.sel)) S.sel = u.sel;
    drawFilters(); drawList(); drawCmp(); drawWave(); drawTrMenu();
    const r = $(`.row[data-id="${S.sel}"]`);
    if (r) r.scrollIntoView({ block: 'nearest' });
    toast(`已撤销：${u.label}`);
  } finally { S.undoing = false; }
}
/* 校对页里光标不在输入框时，Ctrl+Z 撤销上一步修改；在输入框里交给输入框自己的撤销 */
window.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'z' || !$('#undo')) return;
  if (editing()) return;
  e.preventDefault();
  undo();
});

function drawCmp() {
  const s = current();
  if (!s) { $('#cmp').innerHTML = '<p class="faint small">这份结果没有字幕条目。</p>'; return; }
  drawSub();
  const cands = [];
  const first = S.job.segments[0] === s, last = S.job.segments[S.job.segments.length - 1] === s;
  const missed = !s.qwen;  // Qwen 没识别出、由其他模型补上的一条
  const backups = ((S.cfg && S.cfg.backup_names) || [['mimo', 'MiMo'], ['whisper', 'Whisper'], ['parakeet', 'Parakeet']]).filter(([k]) => s[k]);
  if (s.alt) backups.push(['alt', s.alt_name]);  // 支持多个备用模型之前的旧任务
  const alts = s.alts || [];  // 切块交界处时间对不齐、又听写了一遍的文字，常带着前后句的一部分
  if (backups.length || s.qwen2 || s.moss || missed || alts.length) {
    const base = missed ? s.text : s.qwen;  // 和 Qwen 比；Qwen 没有结果时和默认采用的写法比
    cands.push(['Qwen3-ASR', s.qwen, backups.length ? s[backups[0][0]] : s.qwen2 || s.moss || '']);
    if (s.qwen2) cands.push(['Qwen 复核', s.qwen2, base]);
    for (const [k, name] of backups) cands.push([name, s[k], base]);
    if (s.moss) cands.push(['MOSS', s.moss, base]);
    const names = { qwen2: 'Qwen 复核', moss: 'MOSS', mimo: 'MiMo', whisper: 'Whisper', parakeet: 'Parakeet' };
    for (const a of alts) cands.push([`${names[a.field] || a.field} 另一遍`, a.text, base, true]);
  }
  const rows = cands.map(([who, t, other, alt]) => {
    if (!t) return `<div class="cd"><span class="who">${esc(who)}</span><span class="txt faint">没有结果</span></div>`;
    const ad = t === s.text;
    return `<div class="cd${ad ? ' ad' : ''}${alt ? ' alt' : ''}"><span class="who"${alt ? ' title="切块交界处时间没对齐，这个模型把这一段又听写了一遍，常带着前后句的一部分"' : ''}>${esc(who)}</span><span class="txt" lang="${langAttr(s.lang)}">${markDiff(t, other)}</span><button class="btn sm${ad ? ' ghost' : ''}" type="button" data-adopt="${esc(t)}" ${ad ? 'disabled' : ''}>${ad ? '已采用' : '采用'}</button></div>`;
  }).join('');
  $('#cmp').innerHTML = `
    <div class="cmp-h"><h2>第 ${s.id} 条<span class="stt ${stc(s.status)}"><i class="dot"></i>${TAGS[s.status] || '初稿'}</span></h2>${speakerBar(s)}</div>
    ${s.why ? `<p class="why${s.status === 'fix' ? ' fix' : ''}">${esc(s.why)}</p>` : ''}
    ${rows ? `<div class="cands">${rows}</div>` : ''}
    <div class="final"><div class="final-h"><span>最终字幕</span><span class="fh-r"><span id="trupd"></span><button class="btn sm ghost" type="button" id="cutseg" title="在光标处把这一条拆成两条（这句话在这里断开）">${I.split}在光标处拆开</button></span></div><textarea class="field" id="final" rows="2" lang="${langAttr(s.lang)}" aria-label="最终字幕">${esc(s.text)}</textarea></div>
    <div id="cmptr"></div>
    <div class="tim-acts"><span class="dur mono" title="出入点在底部时间条上拖方块的左右边缘来改">${hms(s.a, true)} → ${hms(s.b, true)} · ${(s.b - s.a).toFixed(2)} 秒</span><button class="btn sm" type="button" id="playseg">${I.play}播放这一条</button>${s.status !== 'keep' ? '<button class="btn sm" type="button" id="ok" title="文字没问题，不用改">标为已确认</button>' : ''}</div>
    <div class="tim-acts edit-acts"><button class="btn sm ghost" type="button" id="joinprev" ${first ? 'disabled' : ''} title="和上一条合成一条">${I.merge}并入上一条</button><button class="btn sm ghost" type="button" id="joinnext" ${last ? 'disabled' : ''} title="和下一条合成一条">${I.merge}和下一条合并</button><button class="btn sm ghost danger" type="button" id="del">${I.trash}删除这条</button></div>
    <div class="rl" id="rl"></div>`;
  drawRl(s);
  // 处理函数都用画面上的这一条 s，不用 current()：播放、点别的条目以后，保存时选中的可能已经换了
  $$('[data-adopt]').forEach((b) => { b.onclick = () => setText(b.dataset.adopt, s); });
  const fin = $('#final');
  fin.onchange = () => { S.saving = setText(fin.value, s); };
  const caret = () => { S.caret = { id: s.id, pos: fin.selectionStart, val: fin.value }; };
  fin.onkeyup = caret; fin.onmouseup = caret; fin.onblur = caret; fin.onselect = caret;
  $('#cutseg').onclick = () => splitSeg(s);
  $('#joinprev').onclick = () => { const i = S.job.segments.indexOf(s); if (i > 0) mergeSeg(S.job.segments[i - 1], s); };
  $('#joinnext').onclick = () => mergeSeg(s, null);
  drawCmpTr();
  const m = $('#media');
  $('#playseg').onclick = () => { m.currentTime = s.a; S.stopAt = s.b; m.play(); };
  $('#del').onclick = () => deleteSeg(s);
  if ($('#ok')) $('#ok').onclick = () => confirmSeg(s);
  $('#spk').onchange = async (e) => {
    const before = snap([s], ['speaker']), names = { ...(S.job.speakers || {}) };
    await api().set_speaker(S.job.id, s.id, e.target.value);
    pushUndo(`第 ${s.id} 条的说话人`, () => restore(before, names), s.id);
    await reloadSpeakers();
    if (e.target.value === '+' && $('#spkname')) { $('#spkname').focus(); $('#spkname').select(); }  // 新说话人：接着就能改名
  };
  const name = $('#spkname');
  if (name) name.onchange = async (e) => {
    const before = snap(S.job.segments.filter((x) => x.speaker === s.speaker), ['speaker']), names = { ...(S.job.speakers || {}) };
    await api().rename_speaker(S.job.id, s.speaker, e.target.value);
    pushUndo(`说话人改名「${names[s.speaker] || ''}」`, () => restore(before, names), s.id);
    await reloadSpeakers();
  };
}

/* ---------- 局部重听（issue #24）：选中几条相邻字幕或波形上框选一段时间，换个模型再听一遍，结果作为候选比对 ---------- */
const RL_COVER = 0.5;  // 和 core/relisten.py 的 COVER 一样：和范围重叠超过自己一半的字幕算选中
const RL_STATE = { new: '待定', applied: '已采用', kept: '保留原稿' };
function rlCovered(a, b) {
  return S.job.segments.filter((x) => { const lap = Math.min(b, x.b) - Math.max(a, x.a); return lap > 0 && lap >= RL_COVER * Math.max(x.b - x.a, 0.01); });
}
/* 现在要重听的范围：波形上框选的时间，或者从这一条起的 n 条 */
function rlPick(s) {
  if (S.rl.range) return { a: S.rl.range.a, b: S.rl.range.b, segs: rlCovered(S.rl.range.a, S.rl.range.b) };
  const segs = S.job.segments, i = segs.indexOf(s);
  const g = segs.slice(i, i + Math.max(1, S.rl.n));
  return { ids: g.map((x) => x.id), a: g[0].a, b: g[g.length - 1].b, segs: g };
}
async function rlModels() {
  if (!S.rl.models) {
    const r = await api().relisten_models();
    S.rl.models = r.models;
    if (S.rl.pad == null) S.rl.pad = r.pad;
    if (!S.rl.models.some((m) => m.key === S.rl.model)) S.rl.model = (S.rl.models[0] || {}).key || '';
  }
  return S.rl.models;
}
function drawRl(s) {
  const box = $('#rl');
  if (!box || !s) return;
  if (!S.rl.models) { rlModels().then(() => { if (current() === s) drawRl(s); }); return; }
  const p = rlPick(s), st = S.rlState || {};
  const busy = st.running && st.jid === S.job.id;
  const ms = S.rl.models, m = ms.find((x) => x.key === S.rl.model);
  const where = S.rl.range
    ? `框选 ${hms(p.a, true)} → ${hms(p.b, true)}（${(p.b - p.a).toFixed(1)} 秒，${p.segs.length ? `第 ${p.segs[0].id}–${p.segs[p.segs.length - 1].id} 条` : '这段还没有字幕'}）<button class="ilink" type="button" id="rlclr">清除框选</button>`
    : `<select class="pick" id="rln" aria-label="重听哪几条">${[1, 2, 3, 4, 5, 6].map((n) => `<option value="${n}" ${S.rl.n === n ? 'selected' : ''}>${n === 1 ? '只这一条' : `这一条和后面 ${n - 1} 条`}</option>`).join('')}</select><span class="faint small">也可以在下面的波形上按住 Shift 拖动框选</span>`;
  // 只列和这一条（或框选范围）有重叠的候选，新的在前
  const a0 = S.rl.range ? p.a : s.a, b0 = S.rl.range ? p.b : s.b;
  const cands = (S.job.relisten || []).filter((c) => c.a < b0 && c.b > a0).slice().reverse();
  const cards = cands.map((c) => {
    const now = rlCovered(c.a, c.b).map((x) => x.text).join('');
    return `<div class="rlc rl-${c.state}">
      <div class="rlc-h"><b>${esc(c.label)}</b><span class="mono">${hms(c.a, true)} → ${hms(c.b, true)}</span>${c.pad ? `<span class="faint">前后各多听 ${c.pad} 秒</span>` : ''}<span class="chip">${RL_STATE[c.state] || ''}</span></div>
      <div class="rlc-t"><span class="who">原稿</span><span class="txt" lang="${langAttr(s.lang)}">${now ? markDiff(now, c.text) : '<span class="faint">（这段没有字幕）</span>'}</span></div>
      <div class="rlc-t"><span class="who">重听</span><span class="txt" lang="${langAttr(c.lang || s.lang)}">${c.text ? markDiff(c.text, now) : '<span class="faint">没有听到文字</span>'}</span></div>
      <div class="rlc-a"><button class="btn sm" type="button" data-rlplay="${c.id}">${I.play}回听</button>${c.text && c.state !== 'applied' ? `<button class="btn sm solid" type="button" data-rlapply="${c.id}" title="只改这段时间里的字幕文字，出入点不动">采用</button>` : ''}${c.state === 'new' ? `<button class="btn sm" type="button" data-rlkeep="${c.id}">保留原稿</button>` : ''}<button class="btn sm ghost danger" type="button" data-rldel="${c.id}" aria-label="删除这条重听结果" title="删除这条重听结果">${I.trash}</button></div>
    </div>`;
  }).join('');
  box.innerHTML = `<div class="rl-h"><span>${I.ear}局部重听</span><span class="rl-w">${where}</span></div>
    ${ms.length ? `<div class="rl-row"><label>模型<select class="pick" id="rlm">${ms.map((x) => `<option value="${x.key}" ${x.key === S.rl.model ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select></label>
      <label title="多听一点前后文，识别更准；识别完只留选中范围里的字。只有能给出逐字时间的模型（Qwen、SenseVoice）用得上">前后多听<input class="field" type="number" id="rlpad" min="0" max="5" step="0.5" value="${S.rl.pad}" ${m && m.timed ? '' : 'disabled'}>秒</label>
      ${busy ? `<span class="rl-run">正在用 ${esc(st.label)} 重听…</span><button class="btn sm" type="button" id="rlstop">取消</button>` : `<button class="btn sm solid" type="button" id="rlgo" ${p.b - p.a < 0.2 ? 'disabled' : ''}>${I.ear}重听</button>`}</div>`
    : '<p class="faint small">没有能用的识别模型：先在设置里下载本机模型，或者填好云端转写的密钥。</p>'}
    ${st.error && st.jid === S.job.id ? `<p class="why">重听失败：${esc(st.error)}（原稿没有改动）</p>` : ''}
    ${cards ? `<div class="rl-list">${cards}</div>` : ''}`;
  if ($('#rln')) $('#rln').onchange = (e) => { S.rl.n = +e.target.value; drawRl(s); };
  if ($('#rlclr')) $('#rlclr').onclick = () => { S.rl.range = null; drawRl(s); drawWave(); };
  if ($('#rlm')) $('#rlm').onchange = (e) => { S.rl.model = e.target.value; drawRl(s); };
  if ($('#rlpad')) $('#rlpad').onchange = (e) => { S.rl.pad = Math.min(5, Math.max(0, +e.target.value || 0)); };
  if ($('#rlgo')) $('#rlgo').onclick = () => rlStart(s);
  if ($('#rlstop')) $('#rlstop').onclick = () => api().relisten_cancel();
  $$('[data-rlplay]', box).forEach((b) => { b.onclick = () => { const c = rlFind(b.dataset.rlplay), md = $('#media'); md.currentTime = c.a; S.stopAt = c.b; md.play(); }; });
  $$('[data-rlapply]', box).forEach((b) => { b.onclick = () => rlApply(b.dataset.rlapply); });
  $$('[data-rlkeep]', box).forEach((b) => { b.onclick = () => rlDiscard(b.dataset.rlkeep, false); });
  $$('[data-rldel]', box).forEach((b) => { b.onclick = () => rlDiscard(b.dataset.rldel, true); });
}
const rlFind = (id) => (S.job.relisten || []).find((c) => c.id === id);
async function rlStart(s) {
  await S.saving;
  const p = rlPick(s);
  const r = await api().relisten_start(S.job.id, p.ids || null, p.ids ? null : p.a, p.ids ? null : p.b, S.rl.model, S.rl.pad);
  if (r.error) { toast(r.error); return; }
  S.rlState = { running: true, jid: S.job.id, label: (S.rl.models.find((x) => x.key === S.rl.model) || {}).label };
  drawRl(s);
  clearInterval(S.rl.poll);
  S.rl.poll = setInterval(async () => {
    const st = await api().relisten_status();
    S.rlState = st;
    if (st.running) return;
    clearInterval(S.rl.poll);
    if (!S.job || st.jid !== S.job.id) return;
    if (st.cand) {
      const now = await api().job(S.job.id);  // 只换候选列表，不动别的（用户这期间可能在改）
      S.job.relisten = now.relisten;
      toast(st.cand.text ? `${st.label} 重听完了，在左边比对后决定要不要采用` : `${st.label} 这段没有听到文字`);
    } else if (st.cancelled) toast('已取消重听');
    if (current()) drawRl(current());
  }, 500);
}
async function rlApply(id) {
  await S.saving;
  const jid = S.job.id;
  const r = await api().relisten_apply(jid, id);
  if (r.error) { toast(r.error); return; }
  const c = rlFind(id);
  pushUndo(`采用 ${c ? c.label : ''} 的重听结果`, async () => {
    await api().replace_segments(jid, r.index, r.count, r.old, r.ids);
    await api().relisten_reopen(jid, id);
  }, r.sel);
  S.caret = null;
  await openJob(jid);
  if (r.sel != null) S.sel = r.sel;
  drawFilters(); drawList(); drawCmp(); drawWave(); drawTrMenu();
  await refreshCuts();
  const now = current();
  if (now && now.tr_stale && !S.trRunning) toast('原文改了，译文需要更新', { label: '更新译文', fn: () => startTr({ ids: [now.id] }) });
}
async function rlDiscard(id, del) {
  const r = await api().relisten_discard(S.job.id, id, del);
  if (r.error) { toast(r.error); return; }
  if (del) S.job.relisten = (S.job.relisten || []).filter((c) => c.id !== id);
  else { const c = rlFind(id); if (c) c.state = 'kept'; }
  drawRl(current());
}
/* 波形上按住 Shift 拖动：框选一段时间来重听 */
function frameRange(e, el) {
  e.preventDefault();
  const r = el.getBoundingClientRect();
  const at = (ev) => windowStart() + Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)) * SPAN;
  const t0 = at(e);
  el.setPointerCapture(e.pointerId);
  const set = (ev) => { const t = at(ev); S.rl.range = { a: Math.min(t0, t), b: Math.max(t0, t) }; drawWave(); };
  set(e);
  el.onpointermove = set;
  el.onpointerup = el.onpointercancel = (ev) => {
    el.onpointermove = el.onpointerup = el.onpointercancel = null;
    set(ev);
    if (S.rl.range.b - S.rl.range.a < 0.2) S.rl.range = null;
    drawWave();
    if (current()) drawRl(current());
  };
}

/* 视频上的字幕层：按切换显示原文、译文或两行（顺序跟导出的「译文在上」一致） */
function drawSub() {
  const s = current(), box = $('#sub');
  if (!box) return;
  const v = trView();
  const o = $('#subo'), t = $('#subt');
  o.textContent = s ? s.text : '';
  o.lang = s ? langAttr(s.lang) : '';
  const tr = s && v !== 'orig' && s.tr_st !== 'keep' ? trOf(s) : '';
  t.textContent = tr;
  t.lang = trAttr(s);
  o.hidden = v === 'tr' && !!tr;
  t.hidden = !tr;
  box.classList.toggle('tr-top', (S.job.tr_top || 'orig') === 'tr');
}

/* 左边的译文编辑：状态、原因、重翻这一句 */
/* 「最终字幕」旁边的按钮：原文改过、译文跟不上时一键更新这一句的译文（还没翻的就是翻译这一句） */
function drawTrUpd() {
  const box = $('#trupd');
  if (!box) return;
  const s = current();
  const st = s && hasTr() ? trState(trHeadOf(s)) : '';
  if (st !== 'stale' && st !== 'none') { box.innerHTML = ''; return; }
  box.innerHTML = `<button class="btn sm trupd${st === 'stale' ? ' stale' : ''}" type="button" ${S.trRunning ? 'disabled' : ''} title="用「${esc(trEngineName(S.trEngine || S.cfg.tr_engine || 'proof'))}」重新翻译这一句">${I.tr}${st === 'stale' ? '原文改了 · 更新译文' : '翻译这一句'}</button>`;
  $('button', box).onclick = () => startTr({ ids: [s.id] });
}

function drawCmpTr() {
  drawTrUpd();
  const box = $('#cmptr');
  if (!box) return;
  const s = current();
  if (!s || !hasTr()) { box.innerHTML = ''; return; }
  const head = trHeadOf(s), st = trState(head === s ? s : head);
  const label = `译文（${TR_TARGET[trLang()]}）`;
  if (head !== s) {
    box.innerHTML = `<div class="ctr"><div class="ctr-h"><span>${label}</span>${trChip(st)}</div><p class="ctr-note">这句译文没能按条分开，整句写在 <button class="ilink" type="button" id="trgo">第 ${head.id} 条</button>，导出时这句的每条都带上整句译文。</p></div>`;
    $('#trgo').onclick = () => select(head.id, true);
    return;
  }
  const by = { ai: 'AI', agent: 'Agent', google: '谷歌翻译', baidu: '百度翻译', llm: '免费大模型', user: '手动', keep: '' }[s.tr_by] || '';
  const why = st === 'stale' ? '原文改过了，译文可能对不上，可以重翻这一句或者手动改。' : s.tr_why;
  box.innerHTML = `<div class="ctr tr-${st}"><div class="ctr-h"><span>${label}</span>${trChip(st)}${by && st !== 'none' ? `<span class="faint small">${esc(by)}</span>` : ''}<button class="btn sm ghost" type="button" id="trone" ${S.trRunning ? 'disabled' : ''}>${st === 'none' ? '翻译这一句' : '重翻这一句'}</button></div>
    ${why ? `<p class="why tr">${esc(why)}</p>` : ''}
    ${st === 'keep' ? `<p class="ctr-note">这句已经是${TR_LANG[trLang()]}，导出双语时只出一行。要改成别的写法，直接在下面填。</p>` : ''}
    <textarea class="field trf" id="trfinal" rows="2" lang="${trAttr(s)}" placeholder="还没有翻译，可以直接填写">${esc(st === 'keep' ? '' : s.tr || '')}</textarea></div>`;
  $('#trfinal').onchange = (e) => saveTr(s.id, e.target.value.trim());
  $('#trone').onclick = () => startTr({ ids: [s.id] });
}

function speakerBar(s) {
  const opts = Object.entries(S.job.speakers || {}).map(([id, n]) => `<option value="${esc(id)}" ${id === s.speaker ? 'selected' : ''}>${esc(n)}</option>`).join('');
  return `<div class="spkbar"><select class="pick" id="spk" aria-label="这一条的说话人"><option value="" ${s.speaker ? '' : 'selected'}>未标注</option>${opts}<option value="+">新说话人</option></select>${s.speaker ? `<input class="field spkn" id="spkname" value="${esc(speakerName(s))}" aria-label="给这位说话人改名" title="改成已有的名字会把两人合并">` : ''}</div>`;
}

async function reloadSpeakers() {
  await openJob(S.job.id);
  drawList(); drawCmp();
}

/* 改入点或出点；服务器会把时间夹在前后两条之间，以返回的为准。quiet：拖动时由调用的地方统一记撤销、统一重画 */
async function setTimes(k, t, s = current(), quiet = false) {
  const want = k === 'a' ? [t, s.b] : [s.a, t];
  const before = snap([s], ['a', 'b']);
  const got = await api().set_times(S.job.id, s.id, want[0], want[1]);
  if (Math.abs(got[k] - t) > 0.0005) toast(k === 'a' ? '入点不能早于上一条的出点，也不能晚于出点' : '出点不能晚于下一条的入点，也不能早于入点');
  if (!quiet && (got.a !== s.a || got.b !== s.b)) pushUndo(`第 ${s.id} 条的时间`, () => restore(before), s.id);
  s.a = got.a; s.b = got.b;
  if (quiet) return;
  const m = $('#media');
  if (m && k === 'a' && m.paused) m.currentTime = s.a;
  drawList(); drawCmp(); drawWave();
}

async function deleteSeg(s = current()) {
  const segs = S.job.segments;
  const i = segs.indexOf(s);
  if (i < 0) return;
  const r = await api().delete_segment(S.job.id, s.id);
  segs.splice(i, 1);
  S.sel = (segs[i] || segs[i - 1] || {}).id;
  drawFilters(); drawList(); drawCmp(); drawWave();
  pushUndo(`删除第 ${r.seg.id} 条`, () => api().restore_segment(S.job.id, r.seg, r.index), r.seg.id);
  toast(`已删除第 ${r.seg.id} 条`, { label: '撤销', fn: undo });
}

/* 把 a 和它的下一条合成一条（b 给了时是确认过的下一条，中途换过就不做） */
async function mergeSeg(a, b) {
  await S.saving;  // 先等正在保存的文字存完
  const segs = S.job.segments, i = segs.indexOf(a);
  if (i < 0 || i + 1 >= segs.length || (b && segs[i + 1] !== b)) return;
  const r = await api().merge_segments(S.job.id, a.id);
  await regrouped(r, `合并第 ${a.id}、${segs[i + 1].id} 条`, a.id);
}

/* 在最终字幕框的光标处把 s 拆成两条 */
async function splitSeg(s) {
  await S.saving;
  const c = S.caret;
  if (!c || c.id !== s.id) { toast('先在「最终字幕」里把光标放到要拆开的地方'); $('#final').focus(); return; }
  if (c.val !== s.text) { toast('文字还没保存，点一下框外面再拆'); return; }
  const r = await api().split_segment(S.job.id, s.id, c.pos);
  await regrouped(r, `拆开第 ${s.id} 条`, s.id);
}

/* 合并、拆开以后：记撤销（连编号一起换回去），重新读任务 */
async function regrouped(r, label, sel) {
  if (r.error) { toast(r.error); return; }
  pushUndo(label, () => api().replace_segments(S.job.id, r.index, r.count, r.old, r.ids), sel);
  S.caret = null;
  await openJob(S.job.id);
  S.sel = r.sel;
  drawFilters(); drawList(); drawCmp(); drawWave(); drawTrMenu();
  const row = $(`.row[data-id="${S.sel}"]`);
  if (row) row.scrollIntoView({ block: 'nearest' });
}

async function setText(t, s = current()) {
  if (t === s.text) return;
  const before = snap([s], ['text', 'status']);
  pushUndo(`第 ${s.id} 条的文字`, () => restore(before), s.id);
  s.text = t;
  const st = await api().update_text(S.job.id, s.id, t);
  if (st) s.status = st;  // 改过以后变成已确认
  drawFilters(); drawList(); drawCmp(); drawWave();
  await refreshCuts();
  const now = current();
  if (now && now.id === s.id && now.tr_stale && !S.trRunning) {  // 改了已经翻过的原文：提醒一下，可以直接更新
    toast(`第 ${s.id} 条的原文改了，译文需要更新`, { label: '更新译文', fn: () => startTr({ ids: [s.id] }) });
  }
}

async function confirmSeg(s = current()) {
  const before = snap([s], ['status']);
  pushUndo(`第 ${s.id} 条标为已确认`, () => restore(before), s.id);
  await api().confirm_segment(S.job.id, s.id);
  s.status = 'keep';
  drawFilters(); drawList(); drawCmp(); drawWave();
}

/* 切换选中的条目。列表只挪高亮、不重画：长视频有上千条，每条带一个可编辑的译文框，
   整张重画一次要几百毫秒，播放时每换一条就重画，会把整台电脑拖卡（输入法、辅助功能服务跟着处理上千个输入框）。
   内容变了的地方（改文字、改时间、删除、筛选）各自调 drawList。 */
function select(id, seek) {
  S.sel = id;
  const s = current();
  const m = $('#media');
  if (seek && m) m.currentTime = s.a;
  if (s && (s.a < windowStart() || s.b > windowStart() + SPAN)) S.w0 = Math.max(0, s.a - 8);  // 选中的条目不在时间条里才挪
  $$('#list .row.sel').forEach((r) => r.classList.remove('sel'));
  const now = $(`.row[data-id="${id}"]`);
  if (now) now.classList.add('sel');
  drawCmp(); drawWave();
  const r = $(`.row[data-id="${id}"]`);
  if (r) r.scrollIntoView({ block: 'nearest' });
}

function step(d) {
  const segs = S.job.segments;
  const i = segs.findIndex((s) => s.id === S.sel);
  const n = segs[Math.min(segs.length - 1, Math.max(0, i + d))];
  if (n) select(n.id, true);
}

/* 底部时间条显示 SPAN 秒。起点 S.w0 只在选中的条目或播放位置跑出去时才挪（以前跟着选中的条目走，
   拖完一个边缘、点一下方块整条就跳，播放时光标不换句又会跑出时间条） */
const SPAN = 32;
function windowStart() {
  if (S.w0 == null) { const s = current(); S.w0 = Math.max(0, (s ? s.a : 0) - 8); }
  return S.w0;
}
/* 播放位置跑出时间条时翻一页（左边留 back 秒），返回挪没挪 */
function follow(t, back = 2) {
  const w0 = windowStart();
  if (t >= w0 && t <= w0 + SPAN - 1) return false;
  S.w0 = Math.max(0, t - back);
  return true;
}

/* 进度条：在 el 上点击或拖动跳到那个时间（at 把 0–1 的横向位置换成秒）。拖动时只跳播放位置，松手选中那里的条目 */
function scrubber(el, at, onShift) {
  el.onpointerdown = (e) => {
    if (e.button !== 0) return;
    if (e.shiftKey && onShift) { onShift(e, el); return; }
    e.preventDefault();
    const m = $('#media');
    if (!m) return;
    const r = el.getBoundingClientRect();
    const seek = (ev) => {
      const t = Math.min(total(), Math.max(0, at(Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)))));
      m.currentTime = t;
      $('#clock').textContent = hms(t, true);
      moveHead(t);
      return t;
    };
    S.scrub = true;
    el.setPointerCapture(e.pointerId);
    let t = seek(e);
    el.onpointermove = (ev) => { t = seek(ev); };
    el.onpointerup = el.onpointercancel = () => {
      el.onpointermove = el.onpointerup = el.onpointercancel = null;
      S.scrub = false;
      // 选中那里的条目；落在两条之间的空隙时选最近的一条，免得左边和视频上还是很远的那条
      const gap = (x) => (t < x.a ? x.a - t : t >= x.b ? t - x.b : 0);
      const hit = S.job.segments.reduce((a, x) => (!a || gap(x) < gap(a) ? x : a), null);
      follow(t, 8);
      if (hit && hit.id !== S.sel && !editing()) select(hit.id, false);
      drawWave();
    };
  };
}

function drawWave() {
  const c = $('#wc');
  if (!c) return;
  const w = c.clientWidth || 1000;
  c.width = w;
  const g = c.getContext('2d');
  const cs = getComputedStyle(document.documentElement);
  const t0 = windowStart();
  const s = current();
  const peaks = S.job.peaks || [];
  const H = 52;
  g.clearRect(0, 0, w, H);
  for (let x = 0; x < w; x += 3) {
    const t = t0 + x / w * SPAN;
    const p = peaks[Math.floor(t * 20)] || 0;
    const h = Math.max(1, p / 100 * (H - 4));
    g.fillStyle = s && t >= s.a && t <= s.b ? cs.getPropertyValue('--fg') : cs.getPropertyValue('--line2');
    g.fillRect(x, H / 2 - h / 2, 2, h);
  }
  const fr = S.rl.range;  // 局部重听在波形上框选的时间
  if (fr && fr.b > t0 && fr.a < t0 + SPAN) {
    g.fillStyle = cs.getPropertyValue('--acc');
    g.globalAlpha = 0.18;
    g.fillRect((fr.a - t0) / SPAN * w, 0, (fr.b - fr.a) / SPAN * w, H);
    g.globalAlpha = 1;
  }
  $('#wt').innerHTML = [0, 8, 16, 24, 32].map((d) => `<span>${hms(t0 + d)}</span>`).join('');
  const vis = S.job.segments.filter((x) => x.b > t0 && x.a < t0 + SPAN);
  $('#ws').innerHTML = vis.map((x) => `<button type="button" class="blk ${stc(x.status)}${x.id === S.sel ? ' sel' : ''}" style="left:${(x.a - t0) / SPAN * 100}%;width:${(x.b - x.a) / SPAN * 100}%" data-b="${x.id}" aria-label="跳到第 ${x.id} 条" title="${esc(x.text)}">${x.id}<i class="eg l" title="拖动改入点"></i><i class="eg r" title="拖动改出点"></i></button>`).join('') + '<span class="head" id="head"></span>';
  $$('[data-b]').forEach((b) => { b.onclick = () => select(+b.dataset.b, true); });
  $('#ws').onclick = (e) => {  // 点方块之间的空白：跳到那个时间
    if (e.target.id !== 'ws') return;
    const r = e.currentTarget.getBoundingClientRect(), m = $('#media');
    if (m) m.currentTime = windowStart() + (e.clientX - r.left) / r.width * SPAN;
    moveHead();
  };
  bindEdges();
  // 总览：整段录音里已修正和存疑的位置，加一个框标出下面波形显示的范围
  const T = total();
  $('#ov').innerHTML = S.job.segments.filter((x) => x.status === 'ask' || x.status === 'fix').map((x) => `<i class="${stc(x.status)}" style="left:${x.a / T * 100}%;width:${(x.b - x.a) / T * 100}%"></i>`).join('')
    + `<span class="vw" style="left:${t0 / T * 100}%;width:${Math.min(100, SPAN / T * 100)}%"></span><span class="ph" id="ovh"></span>`;
  moveHead();
}

/* 拖时间条的左右边缘改入点、出点：拖动时只挪方块（暂停时视频跟着跳到那一帧），松手再保存。
   和相邻一条首尾相连时交界处一起移动，一次撤销两条一起改回去。 */
function bindEdges() {
  $$('#ws .eg').forEach((h) => {
    h.onclick = (e) => e.stopPropagation();  // 拖完松手不算点击方块
    h.onpointerdown = (e) => {
      e.preventDefault();
      e.stopPropagation();
      const blk = h.parentElement, k = h.classList.contains('l') ? 'a' : 'b';
      const segs = S.job.segments, i = segs.findIndex((x) => x.id === +blk.dataset.b), s = segs[i];
      const prev = segs[i - 1], next = segs[i + 1];
      // 和相邻一条首尾相连时，交界处一起移动
      const mate = k === 'a' ? (prev && s.a - prev.b < 0.02 ? prev : null) : (next && next.a - s.b < 0.02 ? next : null);
      const mk = k === 'a' ? 'b' : 'a';
      const lo = k === 'a' ? (mate ? mate.a + 0.2 : prev ? prev.b : 0) : s.a + 0.2;
      const hi = k === 'a' ? s.b - 0.2 : (mate ? mate.b - 0.2 : next ? next.a : total());
      const mblk = mate && $(`#ws [data-b="${mate.id}"]`);
      const box = $('#ws').getBoundingClientRect(), t0 = windowStart();
      const place = (el, a, b) => { el.style.left = (a - t0) / SPAN * 100 + '%'; el.style.width = (b - a) / SPAN * 100 + '%'; };
      const m = $('#media'), wasPaused = !m || m.paused;
      let t = s[k];
      h.setPointerCapture(e.pointerId);
      blk.classList.add('drag');
      S.scrub = true;
      h.onpointermove = (ev) => {
        t = Math.min(hi, Math.max(lo, t0 + (ev.clientX - box.left) / box.width * SPAN));
        place(blk, k === 'a' ? t : s.a, k === 'b' ? t : s.b);
        if (mblk) place(mblk, mk === 'a' ? t : mate.a, mk === 'b' ? t : mate.b);
        $('#clock').textContent = hms(t, true);
        if (m && wasPaused) { m.currentTime = t; moveHead(t); }
      };
      h.onpointerup = h.onpointercancel = async () => {
        h.onpointermove = h.onpointerup = h.onpointercancel = null;
        blk.classList.remove('drag');
        S.scrub = false;
        if (Math.abs(t - s[k]) < 0.005) { drawWave(); return; }
        t = Math.round(t * 1000) / 1000;
        const before = snap(mate ? [s, mate] : [s], ['a', 'b']);
        // 先改让出位置的那条，免得服务器按旧的相邻时间把另一条夹住：
        // 拖入点往右、拖出点往左是这条变短（先改这条），反过来是相邻那条变短（先改那条）
        const shrink = k === 'a' ? t > s.a : t < s.b;
        if (mate && !shrink) await setTimes(mk, t, mate, true);
        await setTimes(k, t, s, true);
        if (mate && shrink) await setTimes(mk, t, mate, true);
        pushUndo(`第 ${s.id} 条的${k === 'a' ? '入点' : '出点'}`, () => restore(before), s.id);
        if (S.sel !== s.id) select(s.id, false);
        drawList(); drawCmp(); drawWave();
      };
    };
  });
}

/* 播放位置：时间条上的红线和总览条上的红线（t 不给时用视频的当前时间） */
function moveHead(t) {
  const h = $('#head'), m = $('#media');
  if (!h || !m) return;
  if (t == null) t = m.currentTime;
  const p = (t - windowStart()) / SPAN * 100;
  h.style.left = p + '%';
  h.style.display = p < 0 || p > 100 ? 'none' : '';
  const o = $('#ovh');
  if (o) o.style.left = Math.min(100, t / total() * 100) + '%';
}

/* ---------- 历史 ---------- */
/* 历史页改了任务名以后，问要不要把源文件（用户自己的视频或音频）也改成这个名字 */
async function askRenameSource(j, r) {
  const from = fileName(r.source), to = fileName(r.src_to);
  const dir = r.source.replace(/[\\/][^\\/]*$/, '');
  if (!confirm(`任务已改名。要不要把源文件也改成同样的名字？\n\n${from}\n→ ${to}\n\n位置：${dir}\n剪辑软件里用到这个文件的工程会找不到它，要重新链接。`)) {
    toast('已改名，源文件名没有改；之后导出的字幕用新名字');
    return;
  }
  const out = await api().rename_source(j.id);
  if (out.error) { toast(out.error); return; }
  j.source = out.source;
  if (S.job && S.job.id === j.id) S.job.source = out.source;
  toast(`已改名，源文件也改成了「${to}」`);
}

async function renderHistory() {
  const jobs = S.history = await api().jobs();
  if (!jobs.length) {
    view.innerHTML = `<div class="empty"><h2>还没有识别记录</h2><p>每次转写的结果都会留在这里，可以随时重新打开校对，或者换一种格式再导出。</p><div class="acts"><a class="btn solid" href="#new">新建转写</a></div></div>`;
    return;
  }
  view.innerHTML = `
  <header class="pagehead"><h1>历史记录</h1><span class="faint small" id="hn"></span></header>
  <div class="h-tools">
    <input class="field" id="hq" type="search" placeholder="按文件名查找" aria-label="按文件名查找" value="${esc(S.hq)}">
    <span class="faint small">删除记录只删程序里保存的识别结果，不动源文件和已经导出的字幕。</span>
  </div>
  <div class="h-list" id="hlist"></div>`;
  $('#hq').oninput = (e) => { S.hq = e.target.value; drawHistory(); };
  drawHistory();
}

function drawHistory() {
  const q = S.hq.trim().toLowerCase();
  const rows = S.history.filter((j) => !q || j.name.toLowerCase().includes(q));
  $('#hn').textContent = q ? `${rows.length} / ${S.history.length} 个` : `${S.history.length} 个`;
  const live = S.status && S.status.running && S.status.current ? S.status.current.id : null;
  const chips = (j) => [LANGS[j.lang], j.compare && '对照', j.opt && 'AI 优化', j.speakers && '说话人', j.cli && '命令行'].filter(Boolean).map((t) => `<span class="chip">${t}</span>`).join('');
  // 操作区每行同样的四个格位（主操作 | 导出 | 重新转写、实时页查看上下叠放 | 文件夹、删除），缺的按钮留空位，
  // 不然各行按钮多少不同，整列对不齐（2026-12-03 用户反馈）
  const acts = (j) => {
    const icons = `<div class="h-a4"><button class="btn sm ghost" type="button" data-reveal="${esc(j.source)}" title="在资源管理器里显示源文件" aria-label="打开源文件所在文件夹">${I.folder}</button>
      <button class="btn sm ghost danger" type="button" data-del="${j.id}" title="删除这条记录" aria-label="删除这条记录">${I.trash}</button></div>`;
    if (j.id === live) return '<div class="h-a1"><span class="undone">正在转写</span></div><div></div><div></div><div></div>';
    // 命令行（cli.py）在后台进程里跑的任务：这里不能动，等它跑完或在命令行里 cancel
    if (j.cli && (j.state === 'running' || j.state === 'queued')) return `<div class="h-a1"><span class="undone" title="命令行提交的任务，用 python cli.py status ${j.id} 查看进度，cancel 取消">${j.state === 'running' ? '命令行正在转写' : '命令行排队中'}</span></div><div></div><div></div><div></div>`;
    const usable = j.done && j.count > 0 || !j.params && j.count > 0;  // 没做完、能接着跑的不打开校对，免得改了又被覆盖
    const resumable = !j.done && j.params;
    const tip = j.state === 'waiting' ? '在等 Agent 交回校对结果：点了在进度页复制提示词、粘贴回复；也可以在命令行用 proof-next / proof-submit' : '已经跑完的模型不重跑，从停下的那一步开始';
    return `<div class="h-a1">${resumable ? `<button class="btn sm solid" type="button" data-resume="${j.id}" title="${tip}">继续转写</button>` : usable ? `<button class="btn sm" type="button" data-open="${j.id}">打开校对</button>` : ''}</div>
      <div class="h-a2">${usable ? exportMenu(j.id) : ''}</div>
      <div class="h-a3"><button class="btn sm ghost" type="button" data-again="${j.id}" title="用同一个源文件重新转写，可以先改设置">重新转写</button>${j.live && j.done ? `<button class="btn sm ghost" type="button" data-liveview="${j.id}" title="回到实时页看这次的文字稿、纪要要点和导图，以及当时的背景信息和词库">实时页查看</button>` : ''}</div>
      ${icons}`;
  };
  $('#hlist').innerHTML = `<div class="h-row h-head"><span>文件</span><span class="h-when">识别时间</span><span class="h-dur">时长</span><span class="h-chips">处理</span><span class="h-count">条目</span><span></span></div>`
    + rows.map((j) => `<div class="h-row${S.job && S.job.id === j.id ? ' cur' : ''}">
      <div class="h-name"><div class="h-title"><b title="${esc(j.name)}">${esc(j.name)}</b>${j.id === live ? '' : `<button class="btn sm ghost h-ren" type="button" data-ren="${j.id}" title="改名（导出字幕的文件名也跟着变，实时转写的录音文件一起改名）" aria-label="改名">${I.pen}</button>`}</div><span title="${esc(j.source)}">${esc(j.source)}</span></div>
      <span class="h-when mono small dim">${when(j.created)}</span>
      <span class="h-dur mono small dim">${hms(j.duration)}</span>
      <div class="h-chips">${chips(j)}</div>
      <div class="h-count">${j.done || j.id === live ? `<span>${j.count} 条</span>` : `<span class="undone" title="${esc(j.error || '')}">${{ stopped: '已取消，没有做完', failed: '出错，没有做完', running: '中途被关掉，没有做完', queued: '排队中', waiting: '等 Agent 交回校对结果' }[j.state] || '没有做完'}</span>`}${j.ask ? `<span class="a st-ask"><i class="dot"></i>存疑 ${j.ask}</span>` : ''}${j.fix ? `<span class="f st-fix"><i class="dot"></i>已修正 ${j.fix}</span>` : ''}${usageChip(j.usage)}</div>
      <div class="h-acts">${acts(j)}</div>
    </div>`).join('')
    + (rows.length ? '' : '<p class="none-hit" style="padding:28px 32px">没有文件名包含这个词的记录。</p>');
  $$('[data-open]').forEach((b) => { b.onclick = async () => { await openJob(b.dataset.open); S.flt = 'all'; location.hash = '#review'; }; });
  $$('[data-liveview]').forEach((b) => { b.onclick = () => liveView(b.dataset.liveview); });
  $$('[data-reveal]').forEach((b) => { b.onclick = async () => { const r = await api().reveal(b.dataset.reveal); if (r && r.error) toast(r.error); }; });
  $$('[data-resume]').forEach((b) => {
    b.onclick = async () => {
      const r = await api().resume_job(b.dataset.resume);
      if (r.error) return toast(r.error);
      location.hash = '#progress';
    };
  });
  // 重新转写：把源文件放进新建页的队列，带上这个任务当时的设置，用户可以改了再开始
  $$('[data-again]').forEach((b) => {
    b.onclick = async () => {
      const j = S.history.find((x) => x.id === b.dataset.again);
      const got = await api().probe([j.source]);
      if (!got.length) return toast('找不到源文件：' + j.source);
      const p = j.params || { lang: j.lang, opt: j.opt, compare: j.compare, diarize: j.diarize };
      S.lang = p.lang || S.lang; S.opt = !!p.opt; S.compare = !!p.compare; S.dia = !!p.diarize;
      if (p.formats) S.formats = p.formats;
      S.mode = p.light ? 'light' : S.opt && S.compare ? 'accurate' : !S.opt && !S.compare ? 'fast' : 'custom';
      S.files = got;
      location.hash = '#new';
      toast('已放进新建页，确认设置后点开始');
    };
  });
  // 改名：名字变成输入框，回车或点别处保存，Esc 取消；扩展名不用改
  $$('[data-ren]').forEach((b) => {
    b.onclick = () => {
      const j = S.history.find((x) => x.id === b.dataset.ren);
      const box = b.closest('.h-title');
      const dot = j.name.lastIndexOf('.');
      const stem = dot > 0 ? j.name.slice(0, dot) : j.name;
      box.innerHTML = `<input class="field h-renin" value="${esc(stem)}" aria-label="新名字">`;
      const inp = box.querySelector('input');
      inp.focus();
      inp.select();
      let done = false;
      const finish = async (save) => {
        if (done) return;
        done = true;
        const v = inp.value.trim();
        if (save && v && v !== stem) {
          const r = await api().rename_job(j.id, v);
          if (r.error) toast(r.error);
          else {
            j.name = r.name;
            if (S.job && S.job.id === j.id) S.job.name = r.name;
            if (r.src_to) await askRenameSource(j, r);
            else toast('已改名，之后导出的字幕用新名字');
          }
        }
        drawHistory();
      };
      inp.onkeydown = (e) => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); };
      inp.onblur = () => finish(true);
    };
  });
  // 删除要点两次：第一次按钮变红提示，4 秒内再点才删
  $$('[data-del]').forEach((b) => {
    b.onclick = async () => {
      if (!b.classList.contains('armed')) {
        b.classList.add('armed');
        b.innerHTML = '确认删除';
        setTimeout(() => { if (b.isConnected) { b.classList.remove('armed'); b.innerHTML = I.trash; } }, 4000);
        return;
      }
      const id = b.dataset.del;
      const r = await api().delete_job(id);
      if (r.error) return toast(r.error);
      if (S.job && S.job.id === id) S.job = null;
      S.history = S.history.filter((j) => j.id !== id);
      toast('已删除这条记录');
      S.history.length ? drawHistory() : renderHistory();
    };
  });
  bindExport($('#hlist'));
}

/* ---------- 设置 ---------- */
async function renderSettings() {
  const c = S.cfg = await api().config();
  const ok = await api().check_models();
  const ms = await api().models();
  const srcs = await api().sources();
  const fetchRow = (m) => m.installed ? '' : `<div class="mget" data-get="${m.name}"><select class="field" data-src="${m.name}" aria-label="${esc(m.label)} 下载来源">${srcs.map((s) => `<option value="${s.key}" ${s.key === (S.src || 'hf') ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select><button class="btn" type="button" data-dl="${m.name}" data-label="下载（${bytes(m.size)}）">下载（${bytes(m.size)}）</button><span class="dlst" data-dlst="${m.name}"></span></div>`;
  const LANG = { zh: '中文', ja: '日语' };
  const files = (m) => m.files.map((f) => `<div class="mrow"><span>${m.files.length > 1 ? esc(f.key.replace(/^\w+_/, '')) : '文件'}</span><input class="field mono" data-cfg="${f.key}" value="${esc(f.path)}" aria-label="${esc(m.label)} 路径"><span class="ok${f.ok ? '' : ' bad'}">${f.ok ? '就绪' : '找不到文件'}</span></div>`).join('');
  // 云端转写不用下载：显示密钥框（和同一家服务商的校对接口共用密钥）
  const cloudRow = (m) => `<div class="key"><input class="field mono" type="password" autocomplete="off" style="flex:1;min-width:220px" data-ckey="${m.name}" placeholder="${m.installed ? '已保存，粘贴新密钥可替换' : '粘贴 API 密钥'}" aria-label="${esc(m.label)} 的 API 密钥"><button class="btn" type="button" data-csave="${m.name}">保存</button>${m.installed ? `<button class="btn ghost danger" type="button" data-cdel="${m.name}">删除密钥</button>` : ''}</div>`;
  const card = (m) => `<div class="mcard"><div class="mhead"><b>${esc(m.label)}</b><span class="state${m.installed ? '' : ' no'}"><i></i>${m.cloud ? (m.installed ? '已填密钥' : '还没填密钥') : m.installed ? '已安装' : '未安装'}</span></div><p class="desc">${esc(m.desc)}</p>${m.cloud ? cloudRow(m) + `<p><button class="gd-help" type="button" data-guide="cloud:${m.provider}">怎么获取 ${esc(m.short)} 的密钥？</button></p>` : fetchRow(m)}${m.role === 'backup' ? `<div class="muse">${m.langs.map((l) => `<label class="check"><input type="checkbox" data-bk="${m.name}" data-lang="${l}" ${m.use.includes(l) ? 'checked' : ''}><span>用于${LANG[l]}</span></label>`).join('')}${m.installed ? '' : `<span class="faint">${m.cloud ? '没填密钥时不会使用' : '未安装时不会使用'}</span>`}</div>` : ''}${m.cloud ? '' : files(m)}</div>`;
  const group = (role) => ms.filter((m) => m.role === role).map(card).join('');
  view.innerHTML = `
  <main class="s-grid">
    <nav class="s-nav" aria-label="设置分类"><a href="#settings" data-j="api">API 接口</a><a href="#settings" data-j="trs">翻译</a><a href="#settings" data-j="models">本地模型</a><a href="#settings" data-j="runtime">运行环境</a><a href="#settings" data-j="terms">校对术语</a></nav>
    <div class="s-main" id="smain">
      <section class="sec" id="api">
        <div><h2>API 接口</h2><p class="desc">各家服务商的接口和密钥都存在这里：大模型接口和免费大模型用来做 AI 校对、翻译和实时的 AI（只发送文字），云端转写会上传音频。加过的接口在校对、实时页、校对页翻译的选择框里都能选：比如加一个便宜快的 DeepSeek 做日常校对和翻译，再加一个更强的 Gemini 留给要求高的地方。</p></div>
        <div class="stack">
          <label class="lab"><span>文件转写的 AI 校对用（开启 AI 精度优化时写大纲和逐句校对）</span><select class="field" id="peng">${engOpts(c.choices.filter((x) => x.kind !== 'mt'), c.proof_engine)}</select></label>
          ${agentMode() ? '<p class="desc">复制给 Agent：适合订阅了 Claude、ChatGPT、Gemini 等、但没有 API 密钥的情况。跑到 AI 精度优化时转写会暂停，进度页给出提示词：复制给 Agent，等它回复完，把回复整段粘贴回来。每个文件要复制粘贴两次（先写大纲，再逐句校对），也可以跳过其中一步。实时转写等不及粘贴，用不了这种方式。</p>' : ''}
          <div class="gd-h3"><h3>服务商接口</h3><button class="gd-help" type="button" data-guide="proof">怎么获取密钥？各地区推荐哪家</button></div>
          <div class="apis">${c.apis.map(apiCard).join('')}${S.apiDraft ? apiDraftCard() : ''}</div>
          <div><button class="btn" type="button" id="apiadd">＋ 添加接口</button> <span class="faint small">填接口地址会自动认出是哪家；同一家服务商的几个接口（比如两个模型）共用一个密钥。</span></div>
          <div class="gd-h3"><h3>免费大模型</h3><button class="gd-help" type="button" data-guide="free">怎么获取密钥？</button></div>
          <p class="desc">硅基流动、智谱都有免费的小模型，注册拿 API 密钥，中国大陆能直接用。不认识游戏名、店名这类专有名词，适合要求不高、量大的地方。</p>
          ${c.free_llm.map((f) => `<div class="lab"><span>${esc(f.label)} · ${esc(f.model)} <button class="gd-help" type="button" data-guide="free:${f.key}">怎么获取密钥？</button></span><div class="key">
            <input class="field mono" type="password" autocomplete="off" style="flex:1;min-width:220px" data-freekey="${f.key}" placeholder="${f.has_key ? '已保存，粘贴新密钥可替换' : '粘贴 API 密钥'}" aria-label="${esc(f.label)} 的 API 密钥">
            <button class="btn" type="button" data-freesave="${f.key}">保存</button>${f.has_key ? `<button class="btn ghost danger" type="button" data-freedel="${f.key}">删除</button>` : ''}</div></div>`).join('')}
          <div class="gd-h3" id="cloud"><h3>云端转写</h3><button class="gd-help" type="button" data-guide="cloud">怎么获取密钥？各地区推荐哪家</button></div><p class="desc">文件转写时当作备用模型用：开启多模型对照时，勾选的云端模型和本机模型一起识别，不占显卡。实时页也可以把它们选作识别引擎。音频会上传到对应的服务商，按音频时长或用量收费，花费记在历史页。和同一家服务商的接口共用一个密钥。</p>${ms.filter((m) => m.cloud).map(card).join('')}
          <p class="lock">${I.lock}<span>密钥都用 Windows DPAPI 加密保存，只有当前 Windows 账户能解开。</span></p>
        </div>
      </section>
      <section class="sec" id="trs">
        <div><h2>翻译</h2><p class="desc">在校对页把字幕翻成中文、日语，或中日互译（日语句子翻成中文、中文句子翻成日语，每条都有双语），对照修改后导出双语字幕。这里选默认的翻译方式，校对页也可以临时换。</p></div>
        <div class="stack">
          <label class="lab"><span>默认翻译方式</span><select class="field" id="treng">${engOpts([{ id: 'proof', label: `跟着校对 AI（现在是 ${proofName()}）`, ok: true }].concat(c.choices), c.tr_engine === 'llm' ? 'free:' + (c.tr_llm_provider || 'siliconflow') : (c.tr_engine || 'proof'))}</select></label>
          <p class="desc">AI（服务商接口、免费大模型、Agent）会沿用这次转写的大纲、词库和文件名，人名和术语前后一致，并按拆好的条数分段。谷歌、微软、百度不看上下文、不认词库：词库里的词会原样保留在译文里，没保住的标成存疑。</p>
          <div class="lab"><span class="lab-row">微软翻译（Azure AI Translator）的密钥和区域<button class="gd-help" type="button" data-guide="mt:microsoft">怎么获取密钥？</button></span>
            <div class="key">
              <input class="field mono" id="msid" type="password" autocomplete="off" style="flex:2;min-width:200px" placeholder="${c.has_ms_key ? '已保存，填新的可替换' : '密钥'}" aria-label="微软翻译密钥">
              <input class="field mono" id="msreg" autocomplete="off" style="flex:1;min-width:110px" placeholder="区域，如 eastasia" aria-label="区域">
              <button class="btn" type="button" id="mssave">保存</button>${c.has_ms_key ? '<button class="btn ghost danger" type="button" id="msdel">删除</button>' : ''}
            </div>
            <span class="faint small">免费档每月 200 万字符。密钥和区域都在 Azure 门户里翻译资源的「密钥和终结点」页。</span>
          </div>
          <div class="lab"><span class="lab-row">百度翻译开放平台的 APP ID 和密钥<button class="gd-help" type="button" data-guide="mt:baidu">怎么获取密钥？</button></span>
            <div class="key">
              <input class="field mono" id="trid" autocomplete="off" style="flex:1;min-width:160px" placeholder="${c.has_tr_key ? '已保存，填新的可替换' : 'APP ID'}" aria-label="APP ID">
              <input class="field mono" id="trsec" type="password" autocomplete="off" style="flex:1;min-width:160px" placeholder="密钥" aria-label="密钥">
              <button class="btn" type="button" id="trksave">保存</button>
              ${c.has_tr_key ? '<button class="btn ghost danger" type="button" id="trkdel">删除</button>' : ''}
            </div>
            <span class="faint small">APP ID 和密钥在「管理控制台 → 开发者信息」页（「API Key 管理」页的 Key 用不上），还要开通「通用文本翻译」。</span>
          </div>
        </div>
      </section>
      <section class="sec" id="models">
        <div><h2>本地模型</h2><p class="desc">Qwen 是主识别模型。开启多模型对照时，勾选的备用模型各识别一遍，校对页逐句列出；同时开启 AI 精度优化，校对 AI 会按多数一致来校对。备用模型越多越准，也越慢。改了路径后重新打开这一页检查。云端转写在「API 接口」里填密钥。</p></div>
        <div class="stack">
          <h3>必装</h3>${group('main')}
          <h3>区分说话人</h3>${group('diarize')}
          <h3>轻量模式</h3>${group('light')}
          <h3>备用模型</h3>${ms.filter((m) => m.role === 'backup' && !m.cloud).map(card).join('')}
        </div>
      </section>
      <section class="sec" id="runtime">
        <div><h2>运行环境</h2><p class="desc">「自动」按显卡在已安装的运行库里挑：NVIDIA 显卡先试 CUDA 13、CUDA 12.6，其次 Vulkan；AMD、Intel 显卡用 Vulkan；都用不了时用 CPU。用不上显卡、显存不足时自动换下一个。手动指定的运行库用不了时，任务会停下并说明原因。</p></div>
        <div class="stack">
          <div class="lab"><span>运行库</span><div class="seg" role="group" aria-label="运行库" style="align-self:flex-start;flex-wrap:wrap">
            ${['auto', ...RT_KEYS].map((k) => `<button type="button" class="${c.gpu_backend === k ? 'on' : ''}" data-back="${k}">${k === 'auto' ? '自动' : RT_SHORT[k]}</button>`).join('')}
          </div></div>
          ${(c.gpu_backend === 'auto' ? RT_KEYS.filter((k) => ok.runtimes[k]) : [c.gpu_backend]).map((k) => `<label class="lab"><span>${RT_SHORT[k]} 运行库目录${ok.runtimes[k] ? '' : '（找不到 crispasr.exe）'}</span><input class="field mono" data-cfg="runtime_${k}" value="${esc(c['runtime_' + k])}"></label>`).join('')}
          ${c.gpu_backend === 'auto' && !ok.runtime ? '<p class="err">一个运行库都没有安装。</p>' : ''}
          <label class="lab"><span>显卡编号（有多块显卡时）</span><input class="field mono" data-cfg="gpu_device" value="${esc(String(c.gpu_device ?? 'auto'))}" style="width:120px" title="auto 表示选显存最大的一块；也可以填检测结果里的编号"></label>
          <div style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn sm" type="button" id="rtcheck">检测运行环境</button><button class="btn sm" type="button" id="bench">测试并选择最快后端</button></div>
          <div id="rtres" class="small"></div>
          <div id="benchres" class="small"></div>
          <label class="lab"><span>FFmpeg</span><input class="field mono" data-cfg="ffmpeg" value="${esc(c.ffmpeg)}"></label>
          <div><a class="btn sm" href="#setup">打开安装引导，下载运行库</a></div>
          <p class="faint small">字幕对照组 ${esc(c.version)}</p>
        </div>
      </section>
      <section class="sec" id="terms">
        <div><h2>校对术语</h2><p class="desc">人名、地名等固定写法，每行一条。Qwen 识别时作为提示，AI 校对时也会参考。</p></div>
        <label class="lab"><span>术语表</span><textarea class="field" data-cfg="glossary" rows="6" placeholder="每行一个词">${esc(c.glossary)}</textarea></label>
      </section>
    </div>
  </main>`;
  $$('[data-j]').forEach((a) => { a.onclick = (e) => { e.preventDefault(); $('#' + a.dataset.j).scrollIntoView({ behavior: 'smooth' }); }; });
  // 左边分类跟着滚动位置高亮
  const spy = () => {
    const top = $('#smain').getBoundingClientRect().top + 40;
    let cur = 'api';
    for (const sec of $$('.sec')) if (sec.getBoundingClientRect().top <= top) cur = sec.id;
    $$('[data-j]').forEach((a) => a.classList.toggle('cur', a.dataset.j === cur));
  };
  $('#smain').onscroll = spy; spy();
  $$('[data-cfg]').forEach((i) => { i.onchange = async () => { await api().save_config({ [i.dataset.cfg]: i.value }); toast('已保存'); }; });
  $$('[data-src]').forEach((s) => { s.onchange = () => { S.src = s.value; }; });
  watchDownloads();
  $$('[data-csave]').forEach((b) => { b.onclick = async () => {
    const r = await api().cloud_key(b.dataset.csave, $(`[data-ckey="${b.dataset.csave}"]`).value.trim());
    if (r.error) return toast(r.error);
    toast('密钥已加密保存'); S.cfg = await api().config(); goto('cloud');
  }; });
  $$('[data-cdel]').forEach((b) => { b.onclick = async () => {
    if (!confirm('这个密钥和同一家服务商的校对接口共用，删掉后那边也会用不了；很多服务商的密钥只显示一次。确定删除吗？')) return;
    await api().cloud_key_delete(b.dataset.cdel); toast('已删除'); S.cfg = await api().config(); goto('cloud');
  }; });
  $$('[data-bk]').forEach((i) => { i.onchange = async () => { await api().set_backup(i.dataset.bk, i.dataset.lang, i.checked); S.cfg = await api().config(); }; });
  $('#bench').onclick = async () => {
    const r = await api().bench_start();
    if (r.error) return toast(r.error);
    watchBench();
  };
  watchBench();
  $('#rtcheck').onclick = async () => {
    const box = $('#rtres');
    box.textContent = '正在检测，每个运行库要几秒……';
    const r = await api().runtime_check();
    box.innerHTML = r.rows.map((x) => `<div><b>${esc(x.label)}</b>：${x.ok ? esc(x.state) : `<span class="faint">${esc(x.state)}</span>`}${x.devices && x.devices.length ? `<br><span class="faint mono">${x.devices.map(esc).join('<br>')}</span>` : ''}</div>`).join('')
      + `<p style="margin-top:8px">按现在的设置会用：<b>${esc(r.chosen)}</b></p>`;
  };
  $$('[data-back]').forEach((b) => { b.onclick = async () => { await api().save_config({ gpu_backend: b.dataset.back }); showSys(b.dataset.back); renderSettings(); }; });
  const goto = async (id) => { await renderSettings(); $('#' + id).scrollIntoView(); };
  $('#peng').onchange = async (e) => { await api().save_config({ proof_engine: e.target.value }); goto('api'); };
  $('#treng').onchange = async (e) => { await api().save_config({ tr_engine: e.target.value }); S.trEngine = null; goto('trs'); };
  // 添加接口：先出一张没选服务商的草稿卡片，选了服务商（或填了地址）才真正存下来。
  // 以前一点就存一条 DeepSeek：已有 DeepSeek 时多出一栏，容易误删共用的密钥。
  $('#apiadd').onclick = () => { S.apiDraft = true; S.apiOpen = null; goto('api'); };
  if ($('#apidraft')) {
    const card = $('#apidraft');
    const create = async (patch) => {
      const r = await api().api_save(Object.assign({ name: '', url: '', model: '' }, patch));
      if (r.error) return toast(r.error);
      S.apiDraft = false; S.apiOpen = r.id; goto('api');
    };
    $('[data-dprov]', card).onchange = (e) => { if (e.target.value) create({ provider: e.target.value }); };
    $('[data-durl]', card).onchange = (e) => { if (e.target.value.trim()) create({ provider: '', url: e.target.value.trim() }); };
    $('[data-dcancel]', card).onclick = () => { S.apiDraft = false; goto('api'); };
  }
  $$('[data-apiedit]').forEach((b) => { b.onclick = () => { S.apiOpen = S.apiOpen === b.dataset.apiedit ? null : b.dataset.apiedit; goto('api'); }; });
  $$('.apicard[data-aid]').forEach((card) => {
    const id = card.dataset.aid;
    const val = (k) => { const el = $(`[data-af="${k}"]`, card); return el ? el.value.trim() : ''; };
    const save = async (patch) => {
      const r = await api().api_save(Object.assign({ id, name: val('name'), provider: val('provider'), url: val('url'), model: val('model'), think: val('think') }, patch));
      if (r.error) return toast(r.error);
      toast('已保存');
      goto('api');
    };
    // 换服务商时地址换成它预置的；改地址时按地址重新认服务商
    $$('[data-af]', card).forEach((el) => {
      el.onchange = () => save(el.dataset.af === 'provider' ? { url: '' } : el.dataset.af === 'url' ? { provider: '' } : {});
    });
    const on = (sel, fn) => { const el = $(sel, card); if (el) el.onclick = fn; };
    on('[data-akey]', async () => {
      const r = await api().api_key(id, $('[data-akeyin]', card).value.trim());
      if (r.error) return toast(r.error);
      toast('密钥已加密保存'); goto('api');
    });
    on('[data-akeydel]', async () => {
      // 密钥按服务商存，同一家的几个接口共用；很多服务商的密钥只在创建时显示一次，删了要重新去申请
      const a = (S.cfg.apis || []).find((x) => x.id === id) || {};
      const prov = ((S.cfg.providers || []).find((p) => p.key === a.provider) || {}).label || '这家服务商';
      const msg = (a.shared > 1 ? `${prov} 的 ${a.shared} 个接口共用这一个密钥，删掉后它们都会用不了。\n` : '')
        + '很多服务商的密钥只在创建时显示一次，删掉后要重新去网站申请。确定删除密钥吗？';
      if (!confirm(msg)) return;
      await api().api_key_delete(id); toast('密钥已删除'); goto('api');
    });
    on('[data-adel]', async () => {
      const r = await api().api_delete(id);
      if (r.error) return toast(r.error);
      goto('api');
    });
    on('[data-alist]', async () => {
      const st = $('[data-ast]', card);
      st.textContent = '正在连接…';
      const r = await api().api_models(id);
      if (r.error) { st.textContent = '拿不到模型列表：' + r.error + '。可以直接手动填写模型名。'; return; }
      $('datalist', card).innerHTML = r.models.map((m) => `<option value="${esc(m)}">`).join('');
      st.textContent = `连接正常，共 ${r.models.length} 个模型，点模型框可以挑。`;
    });
  });
  $$('[data-freesave]').forEach((b) => {
    b.onclick = async () => {
      const r = await api().api_key('free:' + b.dataset.freesave, $(`[data-freekey="${b.dataset.freesave}"]`).value.trim());
      if (r.error) return toast(r.error);
      toast('密钥已加密保存'); goto('api');
    };
  });
  $$('[data-freedel]').forEach((b) => { b.onclick = async () => { await api().api_key_delete('free:' + b.dataset.freedel); toast('密钥已删除'); goto('api'); }; });
  $('#mssave').onclick = async () => {
    const r = await api().set_ms_key($('#msid').value, $('#msreg').value);
    if (r.error) return toast(r.error);
    toast('微软翻译的密钥已加密保存'); goto('trs');
  };
  if ($('#msdel')) $('#msdel').onclick = async () => { await api().delete_ms_key(); toast('已删除'); goto('trs'); };
  $('#trksave').onclick = async () => {
    const r = await api().set_tr_key($('#trid').value, $('#trsec').value);
    if (r.error) return toast(r.error);
    toast('APP ID 和密钥已加密保存'); goto('trs');
  };
  if ($('#trkdel')) $('#trkdel').onclick = async () => { await api().delete_tr_key(); toast('已删除'); goto('trs'); };
}

/* 选择框的选项：engines.choices 给的列表，密钥没填的标出来 */
function engOpts(list, cur) {
  return list.map((x) => `<option value="${x.id}" ${x.id === cur ? 'selected' : ''}>${esc(x.label)}${x.ok ? '' : '（还没填密钥）'}</option>`).join('');
}

/* 设置页的一个服务商接口：折叠时一行（名字、模型、密钥状态），点「修改」展开 */
const THINK_OPTS = { '': '自动（按用途）', off: '不思考', low: '少想（low）', medium: '中等（medium）', high: '多想（high）' };
function apiCard(a) {
  const c = S.cfg;
  const open = S.apiOpen === a.id;
  const used = c.proof_engine === 'api:' + a.id ? '<span class="chip">校对在用</span>' : '';
  const head = `<div class="apihead"><b>${esc(a.label)}</b>${used}<span class="state${a.has_key ? '' : ' no'}"><i></i>${a.has_key ? '已保存密钥' : '还没填密钥'}</span><button class="btn sm ghost" type="button" data-apiedit="${a.id}" aria-expanded="${open}">${open ? '收起' : '修改'}</button></div>`;
  if (!open) return `<div class="mcard apicard">${head}</div>`;
  return `<div class="mcard apicard" data-aid="${a.id}">${head}
    <div class="two">
      <label class="lab"><span>名字（选择框里显示，留空用服务商名）</span><input class="field" data-af="name" value="${esc(a.name || '')}" placeholder="比如：DeepSeek 便宜快"></label>
      <label class="lab"><span>服务商</span><select class="field" data-af="provider">${c.providers.map((p) => `<option value="${p.key}" ${p.key === a.provider ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select></label>
    </div>
    <label class="lab"><span>接口地址（OpenAI 兼容格式；改了会自动认出服务商）</span><input class="field mono" data-af="url" value="${esc(a.url || '')}" placeholder="https://…/v1"></label>
    <div class="lab"><span>模型</span><div class="key"><input class="field mono" data-af="model" list="ml-${a.id}" value="${esc(a.model || '')}" style="flex:1;min-width:220px" placeholder="${esc(a.default_model ? `留空用 ${a.default_model}` : '模型名')}"><datalist id="ml-${a.id}"></datalist><button class="btn" type="button" data-alist ${a.has_key ? '' : 'disabled'}>获取模型列表</button></div><span class="faint small" data-ast></span></div>
    <label class="lab"><span>思考</span><select class="field" data-af="think">${Object.entries(THINK_OPTS).map(([k, l]) => `<option value="${k}" ${k === (a.think || '') ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <span class="faint small">自动：实时译文和定稿不思考，文件校对、纪要少想（DeepSeek 一律不思考）。想让翻译和定稿用同一家的不同模型或档位，就再加一个这家的接口（密钥共用），在各处分别选。</span></label>
    <div class="lab"><span>API 密钥（同一家服务商的接口共用）${GUIDES[a.provider] ? ` <button class="gd-help" type="button" data-guide="proof:${a.provider}">怎么获取 ${esc(GUIDES[a.provider].name)} 的密钥？</button>` : ''}</span><div class="key">
      <input class="field mono" data-akeyin type="password" autocomplete="off" style="flex:1;min-width:220px" placeholder="${a.has_key ? '已保存，粘贴新密钥可替换' : '粘贴 API 密钥'}" aria-label="API 密钥">
      <button class="btn" type="button" data-akey>保存</button>${a.has_key ? '<button class="btn ghost danger" type="button" data-akeydel>删除密钥</button>' : ''}</div></div>
    <div><button class="btn ghost danger sm" type="button" data-adel>删除这个接口</button></div>
  </div>`;
}

/* 「添加接口」后的草稿卡片：服务商默认不选，选了或填了地址才存下来 */
function apiDraftCard() {
  const c = S.cfg;
  return `<div class="mcard apicard" id="apidraft">
    <div class="apihead"><b>新接口</b><span class="state no"><i></i>还没选服务商</span><button class="btn sm ghost" type="button" data-dcancel>取消</button></div>
    <div class="two">
      <label class="lab"><span>服务商</span><select class="field" data-dprov><option value="" selected disabled>请选择服务商…</option>${c.providers.map((p) => `<option value="${p.key}">${esc(p.label)}${p.has_key ? '（已有密钥）' : ''}</option>`).join('')}</select></label>
      <label class="lab"><span>或者直接填接口地址（会自动认出服务商）</span><input class="field mono" data-durl placeholder="https://…/v1"></label>
    </div>
    <p class="small"><button class="gd-help" type="button" data-guide="proof">还没有密钥？看看各地区推荐哪家、怎么申请</button></p>
  </div>`;
}

/* ---------- 首次运行引导：选运行库，下载运行库和必装模型 ---------- */
async function renderSetup() {
  const info = S.setup = await api().setup_info();
  const srcs = await api().sources();
  const rsrcs = await api().runtime_sources();
  if (!S.rsrc) S.rsrc = S.src === 'mirror' ? 'ghfast' : 'official';  // 模型选了国内镜像时，运行库也默认走国内镜像
  const g = info.gpu;
  if (!S.pick) S.pick = (info.runtimes.find((r) => r.installed && r.key === info.recommend) || info.runtimes.find((r) => r.installed) || { key: info.recommend }).key;
  const gpuText = (g
    ? `检测到 ${esc(g.name)}，驱动版本 ${esc(g.driver)}。` + (g.cuda13 ? '推荐 CUDA 13。' : g.cuda12 ? '驱动低于 580，用不了 CUDA 13，推荐 CUDA 12.6。' : '驱动太老，CUDA 用不了：推荐 Vulkan，或者先到 NVIDIA 官网更新驱动。')
    : '没有检测到 NVIDIA 显卡。AMD、Intel 显卡和核显用 Vulkan，没有显卡的电脑用 CPU' + (info.avx2 ? '' : '（这台电脑不支持 AVX2，用 CPU Legacy）') + '。')
    + '运行时会自动检查选中的运行库能不能用上显卡，用不了时自动换另一个已安装的运行库。';
  const rt = info.runtimes.map((r) => `<label class="rt check mcard"><input type="radio" name="rt" value="${r.key}" ${S.pick === r.key ? 'checked' : ''}><b>${esc(r.label)}${r.key === info.recommend ? '（推荐）' : ''}　<span class="faint mono small">${r.installed ? '已安装' : bytes(r.size)}</span></b><p>${esc(r.desc)}</p></label>`).join('');
  // Mac：本机主模型按统一内存推荐（小内存只跑 SenseVoice，对照交给云端模型）
  const MAINS = [
    ['sensevoice', 'SenseVoiceSmall', '约 240 MB，在 CPU 上跑，10 分钟视频十几秒，8 GB 内存也够用。日语字错率约 20%，比 Qwen 高；开「多模型对照」时同时跑一个云端模型（默认 Gemini），再交给 AI 校对补回来。'],
    ['qwen', 'Qwen3-ASR 1.7B + 对齐模型', `约 3.5 GB，用 GPU（Metal）跑，更准（日语字错率约 10%），带逐字时间。需要 ${info.main_min_gb} GB 以上统一内存，内存不够时会报显存不足。`],
  ];
  const mainSec = info.is_mac ? `
    <section class="sec">
      <div><h2>本机识别模型</h2><p class="desc">${info.mem_gb ? `这台 Mac 有 ${info.mem_gb} GB 统一内存，` : ''}推荐 ${info.recommend_main === 'sensevoice' ? 'SenseVoiceSmall' : 'Qwen3-ASR'}。以后可以回到这一页改。</p></div>
      <div class="stack">${MAINS.map(([k, label, desc]) => `<label class="rt check mcard"><input type="radio" name="main" value="${k}" ${info.main === k ? 'checked' : ''}><b>${esc(label)}${k === info.recommend_main ? '（推荐）' : ''}</b><p>${esc(desc)}</p></label>`).join('')}</div>
    </section>` : '';
  let no = 0;
  const num = () => `${++no}. `;
  const mods = info.models.map((m) => `<div class="mrow" style="grid-template-columns:minmax(0,1fr) 90px"><span>${esc(m.label)}</span><span class="faint mono small" style="text-align:right">${m.installed ? '已安装' : bytes(m.size)}</span></div>`).join('');
  view.innerHTML = `
  <header class="pagehead"><h1>第一次使用</h1><span class="faint small">识别在本机运行，需要先下载语音识别运行库和必装模型，文件放在 ${esc(info.data_dir)}。</span></header>
  <div class="s-main" style="flex:1">
    ${mainSec}
    <section class="sec">
      <div><h2>${num()}运行库</h2><p class="desc">${info.is_mac ? '苹果芯片用 Metal 版，在 GPU 上跑。' : gpuText}</p></div>
      <div class="stack">${rt}
        <label class="lab"><span>运行库下载来源（失败时自动换下一个；镜像下载的文件同样校验 SHA-256）</span><select class="field" id="rsrc" style="width:auto;min-width:260px">${rsrcs.map((s) => `<option value="${s.key}" ${s.key === S.rsrc ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
      </div>
    </section>
    <section class="sec">
      <div><h2>${num()}必装模型</h2><p class="desc">备用模型和说话人模型以后可以在设置里再下。</p></div>
      <div class="stack"><div>${mods}</div>
        <label class="lab"><span>模型下载来源（失败时自动换下一个）</span><select class="field" id="msrc" style="width:auto;min-width:260px">${srcs.map((s) => `<option value="${s.key}" ${s.key === (S.src || 'hf') ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
      </div>
    </section>
    ${info.ffmpeg ? '' : `<section class="sec"><div><h2>FFmpeg</h2></div><p class="err">找不到 FFmpeg。${info.is_mac ? '可以用 Homebrew 安装（brew install ffmpeg），' : '请安装 FFmpeg，'}或在设置里填写 ${esc(info.ffmpeg_name)} 的路径。</p></section>`}
    <section class="sec">
      <div><h2>${num()}下载</h2><p class="desc">中途关掉程序也没关系，下次再点下载会接着下。</p></div>
      <div class="stack">
        <div id="setst" class="setst"></div>
        <div style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn solid" type="button" id="setgo">开始下载</button><a class="btn ghost" href="#settings">跳过，在设置里自己填路径</a></div>
      </div>
    </section>
  </div>`;
  $$('[name="rt"]').forEach((r) => { r.onchange = () => { S.pick = r.value; renderSetup(); }; });
  $$('[name="main"]').forEach((r) => { r.onchange = async () => { await api().save_config({ asr_main: r.value }); S.cfg = await api().config(); renderSetup(); }; });
  $('#msrc').onchange = (e) => { S.src = e.target.value; };
  $('#rsrc').onchange = (e) => { S.rsrc = e.target.value; };
  $('#setgo').onclick = async () => {
    if (setupReady()) { S.firstRun = true; S.mode = 'fast'; location.hash = '#new'; return; }
    await api().save_config({ gpu_backend: 'auto' });  // 下载哪个由用户选，跑的时候自动在已安装的里挑
    showSys('auto');
    if (!pickedRuntime().installed) await api().download_model('runtime_' + S.pick, $('#rsrc').value);
    for (const m of S.setup.models) if (!m.installed) await api().download_model(m.name, $('#msrc').value);
    watchSetup();
  };
  watchSetup();
}

function pickedRuntime() { return S.setup.runtimes.find((r) => r.key === S.pick); }
function setupReady() { return pickedRuntime().installed && S.setup.models.every((m) => m.installed); }

/* 引导页的下载进度，每秒刷新；全部装好后按钮变成“开始使用” */
async function watchSetup() {
  clearTimeout(S.setT);
  if (location.hash !== '#setup' || !$('#setst')) return;
  const st = await api().download_status();
  const rt = pickedRuntime();
  const items = [{ name: 'runtime_' + S.pick, label: rt.label, installed: rt.installed }, ...S.setup.models];
  if (st.done.some((n) => items.find((i) => i.name === n && !i.installed))) return renderSetup();  // 有东西刚装好：重新检查
  const cur = st.current;
  const line = (i) => {
    let t;
    if (i.installed) t = '已就绪';
    else if (cur && cur.name === i.name) t = `${cur.total ? Math.floor(cur.done / cur.total * 100) : 0}%　${(cur.speed / 1e6).toFixed(1)} MB/s　${esc(cur.source)}${cur.note ? '。' + esc(cur.note) : ''}`;
    else if (st.queue.includes(i.name)) t = '排队中';
    else if (st.failed[i.name]) t = '<span class="err">' + esc(st.failed[i.name]) + '</span>';
    else t = '未下载';
    return `<div><span>${esc(i.label)}</span><span class="mono small">${t}</span></div>`;
  };
  $('#setst').innerHTML = items.map(line).join('');
  const busy = cur || st.queue.length;
  const go = $('#setgo');
  go.disabled = !!busy;
  go.textContent = setupReady() ? '开始使用' : busy ? '正在下载…' : Object.keys(st.failed).length ? '重试下载' : '开始下载';
  if (busy) S.setT = setTimeout(watchSetup, 1000);
}

/* ---------- 外壳 ---------- */
function route() {
  const v = (location.hash || '#new').slice(1);
  const nv = v === 'terms' ? 'new' : v;  // 生成词库页属于新建
  $$('.nav a').forEach((a) => { const on = a.dataset.v === nv; a.classList.toggle('cur', on); if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  if (v === 'progress') renderProgress();
  else if (v === 'review') renderReview();
  else if (v === 'history') renderHistory();
  else if (v === 'downloads') renderDownloads();
  else if (v === 'settings') renderSettings();
  else if (v === 'setup') renderSetup();
  else if (v === 'terms') renderTerms();
  else if (v === 'live') renderLive();  // 实时转写页在 live.js
  else renderNew();
}

/* 下载页：正在下的、暂停的、排队的和最近完成或失败的，每秒刷新 */
async function renderDownloads() {
  clearTimeout(S.dlpT);
  if (location.hash !== '#downloads') return;
  const st = await api().download_status();
  const cur = st.current;
  const L = (n) => esc(st.labels[n] || (cur && cur.name === n ? cur.label : n));
  const items = [];
  if (cur) {
    const pct = cur.total ? Math.min(100, cur.done / cur.total * 100) : 0;
    const state = st.paused ? '已暂停' : cur.note && cur.note.startsWith('正在') ? esc(cur.note) : `${(cur.speed / 1e6).toFixed(1)} MB/s`;
    items.push(`<div class="dl-item">
      <div class="top"><b>${esc(cur.label)}</b><span class="mono small">${Math.floor(pct)}%　${bytes(cur.done)} / ${bytes(cur.total)}</span>
        <span class="sp">${st.paused ? '<button class="btn sm solid" type="button" id="dlresume">继续</button>' : '<button class="btn sm" type="button" id="dlpause">暂停</button>'}<button class="btn sm ghost" type="button" data-dlcancel="${cur.name}">取消</button></span></div>
      <div class="bar" aria-hidden="true"><i style="width:${pct}%"></i></div>
      <div class="meta">${state}${cur.source ? '　来源：' + esc(cur.source) : ''}${cur.note && !cur.note.startsWith('正在') ? '<br>' + esc(cur.note) : ''}</div>
    </div>`);
  }
  const queued = st.queue.filter((n) => !cur || n !== cur.name);
  if (!cur && st.paused && queued.length) items.push(`<div class="top"><button class="btn sm solid" type="button" id="dlresume">继续下载</button></div>`);
  if (queued.length) {
    items.push(`<p class="dl-sec">排队中</p>` + queued.map((n) => `<div class="dl-item"><div class="top"><b>${L(n)}</b><span class="faint mono small">${bytes(st.sizes[n] || 0)}</span><span class="sp"><button class="btn sm ghost" type="button" data-dlcancel="${n}">取消</button></span></div></div>`).join(''));
  }
  const failed = Object.entries(st.failed);
  if (failed.length) {
    items.push(`<p class="dl-sec">没有完成</p>` + failed.map(([n, why]) => `<div class="dl-item"><div class="top"><b>${L(n)}</b><span class="sp"><button class="btn sm" type="button" data-dlretry="${n}">${why.includes('已取消') ? '重新下载' : '重试'}</button></span></div><div class="meta${why.includes('已取消') ? '' : ' err'}">${esc(why)}</div></div>`).join(''));
  }
  if (st.done.length) {
    items.push(`<p class="dl-sec">这次打开程序后下完的</p>` + [...st.done].reverse().map((n) => `<div class="dl-item"><div class="top"><b>${L(n)}</b><span class="faint small">已完成</span></div></div>`).join(''));
  }
  const busy = cur || st.queue.length;
  view.innerHTML = items.length ? `
  <header class="pagehead"><h1>下载</h1><span class="faint small">下载中途关掉程序也没关系，下次再下会从断点接着下。</span>
    ${busy ? '<span class="sp"><button class="btn sm ghost" type="button" id="dlall">全部取消</button></span>' : ''}</header>
  <div class="dl-list">${items.join('')}</div>`
    : `<div class="empty"><h2>没有正在下载的内容</h2><p>模型在设置的「本地模型」里下载，语音识别运行库在安装引导里下载。开始下载后可以在这里查看进度、暂停或取消。</p><div class="acts"><a class="btn solid" href="#settings">打开设置</a><a class="btn" href="#setup">打开安装引导</a></div></div>`;
  const again = () => { clearTimeout(S.dlpT); renderDownloads(); };
  if ($('#dlpause')) $('#dlpause').onclick = async () => { await api().pause_download(); again(); };
  if ($('#dlresume')) $('#dlresume').onclick = async () => { await api().resume_download(); again(); };
  if ($('#dlall')) $('#dlall').onclick = async () => { await api().cancel_download(); again(); };
  $$('[data-dlcancel]').forEach((b) => { b.onclick = async () => { await api().cancel_download(b.dataset.dlcancel); again(); }; });
  $$('[data-dlretry]').forEach((b) => {
    b.onclick = async () => {
      const n = b.dataset.dlretry;
      await api().download_model(n, n.startsWith('runtime_') ? (S.rsrc || 'official') : (S.src || 'hf'));
      again();
    };
  });
  S.dlpT = setTimeout(renderDownloads, busy && !st.paused ? 1000 : 3000);
}

/* 下载进度：设置页打开、并且有下载在进行时每秒刷新一次 */
async function watchDownloads() {
  clearTimeout(S.dlT);
  if (!$('[data-get]')) return;
  const st = await api().download_status();
  const cur = st.current;
  $$('[data-dlst]').forEach((el) => {
    const name = el.dataset.dlst;
    const btn = $(`[data-dl="${name}"]`);
    btn.textContent = btn.dataset.label;
    btn.onclick = async () => { await api().download_model(name, $(`[data-src="${name}"]`).value); watchDownloads(); };
    if (cur && cur.name === name) {
      const pct = cur.total ? Math.floor(cur.done / cur.total * 100) : 0;
      el.textContent = `${pct}%  ${(cur.speed / 1e6).toFixed(1)} MB/s  ${cur.source}${cur.note ? '。' + cur.note : ''}`;
      btn.textContent = '取消';
      btn.onclick = async () => { await api().cancel_download(); watchDownloads(); };
    } else if (st.queue.includes(name)) {
      el.textContent = '排队中';
    } else if (st.failed[name]) {
      el.textContent = st.failed[name];
    } else {
      el.textContent = '';
    }
  });
  if (st.done.some((n) => $(`[data-get="${n}"]`))) return renderSettings();  // 下好了：重新检查文件
  if (cur || st.queue.length) S.dlT = setTimeout(watchDownloads, 1000);
}

/* 设置页的测速结果：测速时每秒刷新 */
async function watchBench() {
  clearTimeout(S.benchT);
  const box = $('#benchres');
  if (!box) return;
  const st = await api().bench_status();
  const res = st.running || st.error ? st.results : (st.saved || {}).results || {};
  const best = st.running ? null : st.fastest || (st.saved || {}).fastest;
  const rows = Object.entries(res).map(([k, r]) => `<div>${k === best ? '<b>' : ''}${esc(RT_SHORT[k] || k)}：${r.error
    ? `<span class="faint">${esc(r.error)}</span>`
    : `常规 ${r.warm} 秒，第一次 ${r.first} 秒${k === best ? '（最快）' : ''}`}${k === best ? '</b>' : ''}</div>`).join('');
  let head = '';
  if (st.running) head = `<p>正在测速：${esc(st.note)}。用最近一个任务里的 30 秒音频，每个运行库跑 3 次。</p>`;
  else if (st.error) head = `<p class="err">${esc(st.error)}</p>`;
  else if (st.saved) head = st.valid
    ? '<p>上次测速结果（自动模式会优先用最快的那个）：</p>'
    : '<p class="faint">上次测速后显卡驱动、运行库或模型有变化，结果已作废，可以重新测一次：</p>';
  box.innerHTML = head + rows;
  const btn = $('#bench');
  if (btn) btn.disabled = !!st.running;
  if (st.running) S.benchT = setTimeout(watchBench, 1000);
}

const RT_KEYS = ['cuda', 'cuda12', 'vulkan', 'cpu', 'cpu_legacy'];
const RT_SHORT = { cuda: 'CUDA 13', cuda12: 'CUDA 12.6', vulkan: 'Vulkan', cpu: 'CPU', cpu_legacy: 'CPU Legacy' };
const RT_NAMES = { auto: '自动选择', cuda: 'GPU · CUDA 13', cuda12: 'GPU · CUDA 12.6', vulkan: 'GPU · Vulkan', cpu: 'CPU', cpu_legacy: 'CPU Legacy' };
function showSys(backend) {
  $('#sys').innerHTML = `运行库：${esc(RT_NAMES[backend] || backend)}<br>字幕对照组 ${esc(S.cfg.version)}`;
}

async function poll() {
  try {
    const s = await api().status();
    const wasRunning = S.status && S.status.running;
    S.status = s;
    if (s.dropped.length) addFiles(s.dropped);
    const badge = $('#navpct');  // 不在进度页时，导航上也能看到进度
    badge.hidden = !(s.running && s.current);
    if (s.running && s.current) badge.textContent = s.current.agent ? '待粘贴' : Math.floor(s.current.pct) + '%';
    const dl = $('#navdl');  // 有下载时导航上显示进度
    dl.hidden = !s.download.active;
    if (s.download.active) dl.textContent = s.download.paused ? '暂停' : Math.floor(s.download.pct) + '%';
    const waiting = s.current && s.current.agent ? s.current.agent.k : null;  // 不在进度页时提醒一次
    if (waiting && waiting !== S.agentSeen && location.hash !== '#progress') toast('需要把提示词复制给 Agent', { label: '去进度页', fn: () => { location.hash = '#progress'; } });
    S.agentSeen = waiting;
    if (location.hash === '#progress' && (s.running || wasRunning)) renderProgress();
    const tr = s.translate || {}, trWas = S.trStatus && S.trStatus.running;  // 校对页的翻译
    S.trStatus = tr; S.trRunning = !!tr.running;
    if (location.hash === '#review' && S.job && $('#trbar')) drawTrBar();
    const trWait = tr.agent ? tr.agent.k : null;
    if (trWait && trWait !== S.trAgentSeen && location.hash !== '#review') toast('翻译需要把提示词复制给 Agent', { label: '去校对页', fn: () => { location.hash = '#review'; } });
    S.trAgentSeen = trWait;
    if (trWas && !tr.running) trFinished(tr);
    if (wasRunning && !s.running) {
      if (s.finished) S.job = null;
      if (location.hash === '#new' || location.hash === '') renderNew();
      if (location.hash === '#history') renderHistory();
    }
  } finally {
    S.pollT = setTimeout(poll, 400);
  }
}

async function boot() {
  S.cfg = await api().config();
  S.lang = S.cfg.lang; S.mode = S.cfg.mode || 'accurate'; S.opt = S.cfg.opt; S.compare = S.cfg.compare; S.dia = S.cfg.diarize; S.formats = (S.cfg.formats || []).length ? S.cfg.formats : ['SRT', 'ASS'];
  showSys(S.cfg.gpu_backend);
  window.addEventListener('hashchange', route);
  const si = await api().setup_info();  // 运行库或必装模型缺了，先进引导页
  const rtOk = si.backend === 'auto' ? si.runtimes.some((r) => r.installed) : (si.runtimes.find((r) => r.key === si.backend) || {}).installed;
  if (!rtOk || !si.models.every((m) => m.installed)) location.hash = '#setup';
  window.addEventListener('resize', () => { if (location.hash === '#review' && S.job) drawWave(); });
  const left = (await api().jobs()).filter((j) => !j.done && j.params);  // 上次没转写完的，提醒一次
  if (left.length && location.hash !== '#setup') toast(`有 ${left.length} 个任务上次没有转写完，可以在历史里继续`, { label: '去历史', fn: () => { location.hash = '#history'; } });
  route();
  poll();
}
let booted = false;
function tryBoot() {
  if (booted || !window.pywebview || !window.pywebview.api || !window.pywebview.api.config) return;
  booted = true;
  boot();
}
window.addEventListener('pywebviewready', tryBoot);
tryBoot();
