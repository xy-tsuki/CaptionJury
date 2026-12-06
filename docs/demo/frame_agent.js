/* 文件转写演示里的「复制给 Agent」：模拟桌面上加一个浏览器窗口，里面是模拟的 Gemini 对话页（图形自己画，回复是 script.py 里编的）。
   record.py 逐帧调 demo.chat.* 摆好输入框、提问气泡和逐渐写出来的回复，demo.front 切换哪个窗口在前面。 */
(() => {
  if (location.search.includes('live')) return;
  const stage = document.getElementById('stage');
  const win = document.querySelector('.win');
  win.style.zIndex = 4;
  document.querySelector('.bar').style.zIndex = 20;
  ['ghost', 'ring', 'cursor'].forEach((id) => { document.getElementById(id).style.zIndex = 30; });
  const tb = document.querySelectorAll('.bar .b');
  tb[2].id = 'tb-browser'; tb[2].classList.add('on');  // 任务栏上浏览器开着
  tb[4].id = 'tb-app';

  const css = document.createElement('style');
  css.textContent = `
  .gw { position: absolute; left: 110px; top: 58px; width: 1240px; height: 900px; background: #fff; border-radius: 8px; overflow: hidden; z-index: 2;
        box-shadow: 0 18px 50px rgba(20, 40, 70, .3), 0 0 0 1px rgba(0,0,0,.14); font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; color: #1f1f1f; }
  .gw .tabs { height: 34px; background: #dfe3e8; display: flex; align-items: flex-end; padding-left: 10px; }
  .gw .tab { height: 28px; padding: 0 14px; background: #fff; border-radius: 8px 8px 0 0; display: flex; align-items: center; gap: 8px; font-size: 12px; }
  .gw .tabs .ctl { margin-left: auto; display: flex; align-self: stretch; }
  .gw .tabs .ctl span { width: 46px; display: grid; place-items: center; }
  .gw .tabs .ctl svg { width: 10px; height: 10px; stroke: #333; fill: none; }
  .gw .addr { height: 38px; display: flex; align-items: center; gap: 10px; padding: 0 12px; border-bottom: 1px solid #e8eaed; }
  .gw .addr .url { flex: 1; height: 26px; border-radius: 13px; background: #f1f3f4; font-size: 12px; color: #444; display: flex; align-items: center; padding: 0 14px; }
  .gw .addr .nav { color: #888; font-size: 16px; letter-spacing: 8px; }
  .gw .top { height: 56px; display: flex; align-items: center; padding: 0 24px; font-size: 20px; gap: 10px; }
  .gw .top small { font-size: 13px; color: #5f6368; background: #f1f3f4; border-radius: 12px; padding: 3px 10px; }
  .gw .main { position: absolute; left: 0; right: 0; top: 128px; bottom: 120px; overflow: hidden; display: flex; justify-content: center; }
  .gw .col { width: 820px; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; gap: 22px; padding-bottom: 10px; box-sizing: border-box; }
  .gw .col.empty { justify-content: flex-start; }  /* 对话长了旧的从上面挤出去，最新的总在下面 */
  .gw .hello { margin-top: 170px; font-size: 34px; text-align: center; background: linear-gradient(90deg, #4f7cf5, #b56be0, #e8697e);
               -webkit-background-clip: text; color: transparent; font-weight: 600; }
  .gw .me { align-self: flex-end; max-width: 560px; background: #f0f4f9; border-radius: 18px 4px 18px 18px; padding: 12px 16px; font-size: 13px; line-height: 1.6; color: #333; }
  .gw .me .clip { max-height: 84px; overflow: hidden; white-space: pre-wrap; word-break: break-all;
                  -webkit-mask-image: linear-gradient(180deg, #000 55%, transparent); }
  .gw .me .n { margin-top: 6px; font-size: 12px; color: #5f6368; }
  .gw .ans { display: flex; gap: 14px; font-size: 15px; line-height: 1.7; }
  .gw .ans .sp { flex: none; width: 30px; height: 30px; }
  .gw .ans .body { flex: 1; min-width: 0; }
  .gw .code { margin-top: 10px; background: #f6f8fa; border: 1px solid #e3e6ea; border-radius: 12px; overflow: hidden; }
  .gw .code .h { display: flex; align-items: center; padding: 6px 12px; font-size: 12px; color: #5f6368; border-bottom: 1px solid #e3e6ea; }
  .gw .code .h button { margin-left: auto; border: 0; background: transparent; font: inherit; color: #3c4043; padding: 4px 10px; border-radius: 6px; }
  .gw .code .h button.ok { color: #188038; }
  .gw .code pre { margin: 0; padding: 12px 16px; font: 13px/1.6 Consolas, "Microsoft YaHei UI", monospace; white-space: pre-wrap; word-break: break-all;
                  color: #24292f; max-height: 470px; overflow: hidden; }
  .gw .code pre .k { color: #0550ae; } .gw .code pre .s { color: #116329; }
  .gw .dots { display: inline-flex; gap: 5px; } .gw .dots i { width: 7px; height: 7px; border-radius: 50%; background: #b56be0; opacity: .4; }
  .gw .input { position: absolute; left: 50%; bottom: 34px; transform: translateX(-50%); width: 820px; min-height: 58px; border-radius: 29px; background: #f0f4f9;
               display: flex; align-items: center; padding: 8px 10px 8px 24px; box-sizing: border-box; gap: 12px; }
  .gw .input .t { flex: 1; font-size: 14px; color: #5f6368; max-height: 66px; overflow: hidden; white-space: pre-wrap; word-break: break-all; line-height: 1.55; }
  .gw .input .t.full { color: #1f1f1f; }
  .gw .input .go { width: 40px; height: 40px; border-radius: 50%; display: grid; place-items: center; background: transparent; }
  .gw .input .go.on { background: #0b57d0; }
  .gw .input .go svg { width: 20px; height: 20px; }
  .gw .note { position: absolute; bottom: 10px; left: 0; right: 0; text-align: center; font-size: 11px; color: #80868b; }
  #ff { position: absolute; right: 40px; top: 30px; z-index: 25; background: rgba(20, 24, 30, .78); color: #fff; font-size: 22px; font-weight: 700;
        padding: 10px 18px; border-radius: 8px; display: none; letter-spacing: 2px; }`;
  document.head.append(css);

  // 四角星（示意图形，自己画的）
  const star = (id) => `<svg class="sp" viewBox="0 0 24 24"><defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4f7cf5"/><stop offset=".6" stop-color="#b56be0"/><stop offset="1" stop-color="#e8697e"/></linearGradient></defs><path d="M12 1 C13 8 16 11 23 12 C16 13 13 16 12 23 C11 16 8 13 1 12 C8 11 11 8 12 1Z" fill="url(#${id})"/></svg>`;
  const gw = document.createElement('div');
  gw.className = 'gw';
  gw.innerHTML = `
    <div class="tabs"><span class="tab">${star('g0').replace('class="sp"', 'width="14" height="14"')}Gemini</span>
      <span class="ctl"><span><svg viewBox="0 0 10 10"><path d="M0 5h10"/></svg></span><span><svg viewBox="0 0 10 10"><rect x=".5" y=".5" width="9" height="9"/></svg></span><span><svg viewBox="0 0 10 10"><path d="M0 0l10 10M10 0L0 10"/></svg></span></span></div>
    <div class="addr"><span class="nav">‹ › ⟳</span><span class="url">gemini.google.com/app</span></div>
    <div class="top">Gemini <small>示意画面</small></div>
    <div class="main"><div class="col" id="gcol"></div></div>
    <div class="input"><span class="t" id="gin">问问 Gemini</span><span class="go" id="gsend"><svg viewBox="0 0 24 24"><path d="M4 12l16-8-6 16-2-7z" fill="#fff"/></svg></span></div>
    <div class="note">示意：回复内容为演示编写</div>`;
  stage.insertBefore(gw, document.querySelector('.bar'));
  const ff = document.createElement('div');
  ff.id = 'ff';
  stage.append(ff);

  const esc = (s) => s.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const json = (s) => esc(s).replace(/("(?:[^"\\]|\\.)*")(\s*:)?/g, (m, str, colon) => (colon ? `<span class="k">${str}</span>${colon}` : `<span class="s">${str}</span>`));
  const col = document.getElementById('gcol');
  const input = document.getElementById('gin');
  let thread = '';

  window.demo.chat = {
    reset() { thread = ''; col.classList.add('empty'); col.innerHTML = '<div class="hello">你好，今天想做点什么？</div>'; this.input(''); },
    input(text) {  // 输入框里的文字（粘贴的提示词只显示开头几行）
      input.textContent = text || '问问 Gemini';
      input.classList.toggle('full', !!text);
      document.getElementById('gsend').classList.toggle('on', !!text);
    },
    send(prompt) {
      const n = prompt.length.toLocaleString();
      col.classList.remove('empty');
      thread += `<div class="me"><div class="clip">${esc(prompt.slice(0, 400))}</div><div class="n">已粘贴 · 约 ${n} 字</div></div>`;
      col.innerHTML = thread + `<div class="ans">${star('g1')}<div class="body"><span class="dots"><i></i><i></i><i></i></span></div></div>`;
      this.input('');
    },
    // 回复写出来：k 从 0 到 1 是写出了多少
    reply(intro, code, k, copied) {
      const a = Math.round(intro.length * Math.min(1, k * 4)), c = Math.round(code.length * Math.max(0, (k - 0.25) / 0.75));
      const body = esc(intro.slice(0, a)) + (k > 0.25 ? `<div class="code"><div class="h">JSON<button id="gcopy" class="${copied ? 'ok' : ''}">${copied ? '✓ 已复制' : '⧉ 复制'}</button></div><pre>${json(code.slice(0, c))}</pre></div>` : '');
      col.innerHTML = thread + `<div class="ans">${star('g1')}<div class="body">${body}</div></div>`;
    },
    done(intro, code, copied) {  // 这一轮写完，留在对话里
      this.reply(intro, code, 1, copied);
      if (copied) thread = col.innerHTML;
    },
  };
  Object.assign(window.demo, {
    front(which) {  // 'app' 或 'chat'
      win.style.zIndex = which === 'app' ? 4 : 2;
      gw.style.zIndex = which === 'app' ? 2 : 4;
    },
    badge(text) { ff.style.display = text ? 'block' : 'none'; ff.textContent = text || ''; },
  });
  window.demo.chat.reset();
})();
