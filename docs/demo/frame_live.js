/* 实时转写演示（frame.html?live）：在模拟桌面上加一个浏览器窗口，播一场虚构的 VTuber 杂谈直播（角色、频道、弹幕都是编的，
   图形自己画），再把真的悬浮字幕窗（/t/overlay）用 iframe 叠在直播画面上。record_live.py 逐帧调 demo.stream(t) 让角色张嘴、眨眼、出弹幕。 */
(() => {
  if (!location.search.includes('live')) return;
  const stage = document.getElementById('stage');
  const app = document.getElementById('app');
  app.src = '/t/#live';
  document.querySelector('.win').style.zIndex = 2;
  document.querySelector('.bar').style.zIndex = 20;
  ['ghost', 'ring', 'cursor'].forEach((id) => { document.getElementById(id).style.zIndex = 30; });
  document.querySelectorAll('.bar .b')[2].classList.add('on');  // 任务栏上浏览器也是打开的

  const css = document.createElement('style');
  css.textContent = `
  .sw { position: absolute; left: 34px; top: 70px; width: 1150px; height: 742px; background: #f3f4f6; border-radius: 8px; overflow: hidden; z-index: 3;
        box-shadow: 0 18px 50px rgba(20, 40, 70, .3), 0 0 0 1px rgba(0,0,0,.14); font-family: "Yu Gothic UI", "Microsoft YaHei UI", sans-serif; }
  .sw .tabs { height: 34px; background: #dfe3e8; display: flex; align-items: flex-end; padding-left: 10px; gap: 4px; }
  .sw .tab { height: 28px; padding: 0 14px; background: #f3f4f6; border-radius: 8px 8px 0 0; display: flex; align-items: center; gap: 8px; font-size: 12px; color: #222; max-width: 300px; }
  .sw .tab i { width: 10px; height: 10px; border-radius: 50%; background: #e5484d; }
  .sw .tabs .ctl { margin-left: auto; display: flex; align-self: stretch; }
  .sw .tabs .ctl span { width: 46px; display: grid; place-items: center; }
  .sw .tabs .ctl svg { width: 10px; height: 10px; stroke: #333; fill: none; }
  .sw .addr { height: 38px; display: flex; align-items: center; gap: 10px; padding: 0 12px; border-bottom: 1px solid #e3e5e8; }
  .sw .addr .url { flex: 1; height: 26px; border-radius: 13px; background: #fff; border: 1px solid #dde0e4; font-size: 12px; color: #555; display: flex; align-items: center; padding: 0 12px; }
  .sw .addr .nav { color: #888; font-size: 16px; letter-spacing: 8px; }
  .sw .body { display: flex; gap: 14px; padding: 14px; }
  .sw .player { width: 800px; height: 450px; background: #111; border-radius: 6px; position: relative; overflow: hidden; }
  .sw .player svg { display: block; }
  .sw .live { position: absolute; left: 12px; top: 12px; background: #e5484d; color: #fff; font-size: 12px; font-weight: 700; padding: 2px 8px; border-radius: 3px; letter-spacing: 1px; }
  .sw .viewers { position: absolute; left: 70px; top: 12px; background: rgba(0,0,0,.55); color: #fff; font-size: 12px; padding: 2px 8px; border-radius: 3px; }
  .sw .meta { margin-top: 10px; width: 800px; }
  .sw .meta h2 { margin: 0; font-size: 18px; color: #111; font-weight: 700; }
  .sw .meta p { margin: 6px 0 0; font-size: 13px; color: #555; display: flex; align-items: center; gap: 8px; }
  .sw .meta p b { width: 28px; height: 28px; border-radius: 50%; background: linear-gradient(135deg, #f6b8c8, #a58ad8); display: inline-block; }
  .sw .chat { flex: 1; height: 600px; background: #fff; border-radius: 6px; border: 1px solid #e3e5e8; display: flex; flex-direction: column; overflow: hidden; }
  .sw .chat .h { padding: 10px 12px; font-size: 13px; font-weight: 700; color: #222; border-bottom: 1px solid #eee; }
  .sw .chat .list { flex: 1; display: flex; flex-direction: column; justify-content: flex-end; padding: 8px 12px; gap: 7px; overflow: hidden; }
  .sw .chat .m { font-size: 13px; color: #222; line-height: 1.45; }
  .sw .chat .m b { color: #7a5cc0; font-weight: 600; margin-right: 6px; }
  .sw .chat .in { margin: 8px; height: 30px; border-radius: 15px; background: #f1f2f4; font-size: 12px; color: #999; display: flex; align-items: center; padding: 0 12px; }
  #ov { position: absolute; left: 40px; top: 520px; width: 900px; height: 250px; border: 0; z-index: 25; background: transparent; }
  #ff { position: absolute; right: 40px; top: 30px; z-index: 25; background: rgba(20, 24, 30, .78); color: #fff; font-size: 22px; font-weight: 700;
        padding: 10px 18px; border-radius: 8px; display: none; letter-spacing: 2px; font-family: "Microsoft YaHei UI", sans-serif; }`;
  document.head.append(css);

  const sw = document.createElement('div');
  sw.className = 'sw';
  sw.innerHTML = `
    <div class="tabs"><span class="tab"><i></i>ひもりルカ ch. - 配信中</span>
      <span class="ctl"><span><svg viewBox="0 0 10 10"><path d="M0 5h10"/></svg></span><span><svg viewBox="0 0 10 10"><rect x=".5" y=".5" width="9" height="9"/></svg></span><span><svg viewBox="0 0 10 10"><path d="M0 0l10 10M10 0L0 10"/></svg></span></span></div>
    <div class="addr"><span class="nav">‹ › ⟳</span><span class="url">https://stream.example/himori-luka/live</span></div>
    <div class="body">
      <div>
        <div class="player">${avatar()}<span class="live">LIVE</span><span class="viewers">1,284 人が視聴中</span></div>
        <div class="meta"><h2>【雑談】新衣装と来週の予定、発表します！</h2><p><b></b>ひもりルカ ch. · 示例直播，角色和内容均为虚构</p></div>
      </div>
      <div class="chat"><div class="h">チャット</div><div class="list" id="chat"></div><div class="in">チャットを入力…</div></div>
    </div>`;
  stage.insertBefore(sw, document.querySelector('.bar'));

  const ov = document.createElement('iframe');
  ov.id = 'ov';
  ov.src = '/t/overlay';
  ov.setAttribute('allowtransparency', 'true');
  ov.style.display = 'none';
  stage.insertBefore(ov, document.querySelector('.bar'));

  const ff = document.createElement('div');
  ff.id = 'ff';
  stage.append(ff);

  function avatar() {
    // 原创的简单角色：粉色长发、紫色眼睛、星星发卡、深蓝卫衣；房间是夜晚的窗户、书架和台灯
    return `<svg viewBox="0 0 800 450" width="800" height="450">
      <defs><linearGradient id="rm" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3b3566"/><stop offset="1" stop-color="#5a4f86"/></linearGradient>
        <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1b2550"/><stop offset="1" stop-color="#3a4d8f"/></linearGradient></defs>
      <rect width="800" height="450" fill="url(#rm)"/>
      <rect x="70" y="60" width="170" height="200" rx="8" fill="url(#sky)" stroke="#c9b8ef" stroke-width="8"/>
      <path d="M155 60V260M70 160H240" stroke="#c9b8ef" stroke-width="6"/>
      <circle cx="205" cy="100" r="16" fill="#fff6d8"/><circle cx="110" cy="210" r="2" fill="#fff"/><circle cx="130" cy="95" r="2" fill="#fff"/><circle cx="190" cy="220" r="2" fill="#fff"/>
      <rect x="590" y="70" width="150" height="230" fill="#4a3f74"/>
      <g fill="#e8a0b4"><rect x="602" y="90" width="18" height="56"/><rect x="624" y="98" width="14" height="48"/></g>
      <g fill="#9fd3c7"><rect x="646" y="86" width="20" height="60"/><rect x="700" y="96" width="16" height="50"/></g>
      <rect x="590" y="146" width="150" height="8" fill="#2e2752"/>
      <g fill="#f3d38a"><rect x="604" y="170" width="22" height="52"/></g><g fill="#c9b8ef"><rect x="632" y="178" width="16" height="44"/><rect x="690" y="172" width="24" height="50"/></g>
      <rect x="590" y="222" width="150" height="8" fill="#2e2752"/>
      <path d="M560 450 L600 300 L660 300 L700 450Z" fill="#2e2752" opacity=".5"/>
      <g id="who">
        <path d="M290 175 Q 280 330 250 450 L550 450 Q 520 330 510 175 Q 400 60 290 175Z" fill="#f6b8c8"/>
        <path d="M300 450 Q 305 375 360 352 L440 352 Q 495 375 500 450Z" fill="#2f3a6b"/>
        <path d="M372 352 L400 392 L428 352" fill="#fff" opacity=".9"/>
        <rect x="384" y="300" width="32" height="56" rx="12" fill="#ffe1d3"/>
        <ellipse cx="400" cy="230" rx="86" ry="92" fill="#ffe8dc"/>
        <path d="M312 220 Q 318 128 400 122 Q 482 128 488 220 Q 470 168 440 160 Q 446 190 426 205 Q 420 170 400 166 Q 384 196 352 206 Q 362 180 360 162 Q 330 175 312 220Z" fill="#f6b8c8"/>
        <path d="M312 220 Q 300 280 318 330 Q 322 270 330 236Z M488 220 Q 500 280 482 330 Q 478 270 470 236Z" fill="#f2a6bb"/>
        <polygon points="462,150 468,163 482,164 471,173 475,187 462,179 449,187 453,173 442,164 456,163" fill="#ffd66b"/>
        <g id="eyes"><ellipse cx="366" cy="238" rx="13" ry="17" fill="#6b4fa0"/><ellipse cx="434" cy="238" rx="13" ry="17" fill="#6b4fa0"/>
          <circle cx="371" cy="232" r="5" fill="#fff"/><circle cx="439" cy="232" r="5" fill="#fff"/></g>
        <path id="lids" d="M352 238 Q 366 244 380 238 M420 238 Q 434 244 448 238" stroke="#5a3d6e" stroke-width="3" fill="none" stroke-linecap="round" style="display:none"/>
        <ellipse cx="346" cy="268" rx="15" ry="7" fill="#ff9fb2" opacity=".55"/><ellipse cx="454" cy="268" rx="15" ry="7" fill="#ff9fb2" opacity=".55"/>
        <path id="mshut" d="M388 282 Q 400 290 412 282" stroke="#b5485d" stroke-width="3" fill="none" stroke-linecap="round"/>
        <ellipse id="mopen" cx="400" cy="285" rx="11" ry="8" fill="#b5485d" style="display:none"/>
      </g>
    </svg>`;
  }

  const lines = [];  // 由 record_live.py 设：[[a, b], ...]，在说话的时间里张嘴
  const chat = [];
  Object.assign(window.demo, {
    setLive(ls, cs) { lines.splice(0, lines.length, ...ls); chat.splice(0, chat.length, ...cs); },
    // t 是直播进行到第几秒
    stream(t) {
      const talking = lines.some(([a, b]) => t >= a && t < b);
      const open = talking && Math.sin(t * 22) > -0.2;
      document.getElementById('mopen').style.display = open ? '' : 'none';
      document.getElementById('mshut').style.display = open ? 'none' : '';
      const blink = (t % 3.7) < 0.12;
      document.getElementById('eyes').style.display = blink ? 'none' : '';
      document.getElementById('lids').style.display = blink ? '' : 'none';
      document.getElementById('who').setAttribute('transform', `translate(0 ${talking ? Math.sin(t * 6) * 3 : Math.sin(t * 1.5) * 2})`);
      const shown = chat.filter((c) => c[0] <= t).slice(-16);
      const box = document.getElementById('chat');
      const html = shown.map((c) => `<div class="m"><b>${c[1]}</b>${c[2]}</div>`).join('');
      if (box.innerHTML !== html) box.innerHTML = html;
    },
    front(which) {  // 哪个窗口在前面：'app' 或 'stream'
      document.querySelector('.win').style.zIndex = which === 'app' ? 4 : 2;
      sw.style.zIndex = which === 'app' ? 2 : 4;
    },
    overlay(on, x, y) { ov.style.display = on ? '' : 'none'; if (x != null) { ov.style.left = x + 'px'; ov.style.top = y + 'px'; } },
    badge(text) { ff.style.display = text ? 'block' : 'none'; ff.textContent = text || ''; },
  });
})();
