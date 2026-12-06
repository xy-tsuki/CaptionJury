"""录 README 的演示动画（文件转写，校对 AI 用填好的接口）：拖入视频、选精准模式 → 转写跑完 → 校对页采用一个写法 → 中日互译 → 导出双语字幕。不到 20 秒。

逐帧截图而不是录屏：每帧耗时不一样也不影响成片的节奏，光标和镜头运动都是匀的，换台电脑录出来一样。
界面是真的（server.py 提供，任务和转写进度是演的），桌面、窗口外框和光标是 frame.html 画的。
Shoot 是三份录制脚本共用的（record_agent.py 复制给 Agent、record_live.py 实时转写）。

用法（先装 playwright：PY -m pip install playwright，用本机的 Edge，不用另外下浏览器）：
    PY docs/demo/server.py            # 另开一个终端，一直开着
    PY docs/demo/record.py            # 输出 docs/images/demo.webp
可选参数：--out 路径、--width 输出宽度（默认 1920）、--keep 保留逐帧截图。
"""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FPS = 12
BASE = "http://127.0.0.1:8766"


def ease(t):
    return t * t * (3 - 2 * t)


class Shoot:
    def __init__(self, page, frames):
        self.page, self.dir, self.n = page, frames, 0
        self.app = page.frame_locator("#app")
        self.f = page.frame(url=lambda u: u.split("#")[0].endswith("/t/"))  # 主界面（不是悬浮窗 /t/overlay）
        self.x, self.y = 960.0, 560.0  # 光标（舞台坐标）
        self.zoom = [1.0, 960.0, 540.0]  # 镜头：倍数、焦点
        self.ghost = False
        self.rk = 5  # 点击波纹几帧
        self.pace = 1.0  # 光标移动和停顿的时长都乘上它（整份调快调慢用）

    def snap(self):
        self.page.evaluate("([x, y]) => demo.cursor(x, y)", [self.x, self.y])
        if self.ghost:
            self.page.evaluate("([x, y]) => demo.ghost(true, x, y)", [self.x, self.y])
        self.page.screenshot(path=str(self.dir / f"{self.n:05d}.png"))
        self.n += 1

    def hold(self, sec):
        for _ in range(round(sec * self.pace * FPS)):
            self.snap()

    def at(self, sel):
        """界面里某个元素中心的舞台坐标。"""
        self.f.wait_for_selector(sel, state="attached")
        ox, oy = self.page.evaluate("demo.origin()")
        x, y = self.f.evaluate("(sel) => { const r = document.querySelector(sel).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }", sel)
        return ox + x, oy + y

    def move(self, to, sec=0.7, cam=None):
        """光标移到 to（舞台坐标或界面选择器）；cam=(倍数, fx, fy) 时镜头同时推拉。"""
        tx, ty = self.at(to) if isinstance(to, str) else to
        x0, y0, z0 = self.x, self.y, list(self.zoom)
        n = max(1, round(sec * self.pace * FPS))
        for i in range(1, n + 1):
            k = ease(i / n)
            self.x, self.y = x0 + (tx - x0) * k, y0 + (ty - y0) * k
            if cam:
                self.zoom = [a + (b - a) * k for a, b in zip(z0, cam)]
                self.page.evaluate("([s, x, y]) => demo.cam(s, x, y)", self.zoom)
            self.snap()

    def camera(self, cam, sec=0.6):
        self.move((self.x, self.y), sec, cam)

    def ring(self):
        for i in range(self.rk):
            self.page.evaluate("([x, y, k]) => demo.ring(x, y, k)", [self.x, self.y, i / (self.rk - 1)])
            self.snap()

    def click(self, sel, late=False):
        """点界面里的元素：先放波纹再在 iframe 里触发点击（不经过镜头的坐标换算）。
        late：波纹放完才点（会换页的点击，免得波纹的几帧里露出还没画好的新页面）。"""
        self.page.evaluate("([x, y]) => demo.ring(x, y, 0)", [self.x, self.y])
        if not late:
            self.f.evaluate("(sel) => document.querySelector(sel).click()", sel)
        self.ring()
        if late:
            self.f.evaluate("(sel) => document.querySelector(sel).click()", sel)

    def js(self, code, arg=None):
        return self.f.evaluate(code, arg)

    def choose(self, sel, value):
        """在下拉框里选一项。原生下拉菜单截图截不到，所以在界面里画一个模样相近的选项列表：
        点开 → 光标移到要选的那项（高亮）→ 点下去，列表收起，再真的改值、触发 change。"""
        self.move(sel, 0.5)
        self.page.evaluate("([x, y]) => demo.ring(x, y, 0)", [self.x, self.y])
        self.js("""(sel) => {
          const el = document.querySelector(sel), r = el.getBoundingClientRect();
          const box = document.createElement('div');
          box.id = 'fakedd';
          const h = 30, n = el.options.length, below = r.bottom + n * h + 8 < innerHeight;
          box.style.cssText = `position:fixed;z-index:9999;left:${r.left}px;width:${r.width}px;${below ? 'top:' + (r.bottom + 2) : 'top:' + (r.top - n * h - 8)}px;` +
            'background:#fff;border:1px solid #c8ccd2;border-radius:6px;box-shadow:0 8px 24px rgba(0,0,0,.18);padding:3px 0;font:13px "Microsoft YaHei UI",sans-serif;color:#1f2328';
          [...el.options].forEach((o, i) => {
            const d = document.createElement('div');
            d.id = 'fakedd' + i; d.dataset.v = o.value; d.textContent = o.textContent;
            d.style.cssText = `height:${h}px;line-height:${h}px;padding:0 12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;` +
              (o.selected ? 'background:#e8eaed;' : '') + (o.disabled ? 'color:#a0a4aa;' : '');
            box.append(d);
          });
          document.body.append(box);
        }""", sel)
        self.ring()
        self.hold(0.35)
        i = self.js("([sel, v]) => [...document.querySelector(sel).options].findIndex((o) => o.value === v)", [sel, value])
        self.move(f"#fakedd{i}", 0.5)
        self.js("(i) => { const d = document.querySelector('#fakedd' + i); d.style.background = '#0067c0'; d.style.color = '#fff'; }", i)
        self.hold(0.25)
        self.page.evaluate("([x, y]) => demo.ring(x, y, 0)", [self.x, self.y])
        self.js("([sel, v]) => { document.querySelector('#fakedd').remove(); const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('change')); }", [sel, value])
        self.ring()

    def stage_click(self, sel, sec=0.6):
        """点模拟桌面上的东西（任务栏、Gemini 窗口里的按钮）：只放波纹，效果由 demo.* 做。"""
        self.move(tuple(self.page.evaluate("(sel) => demo.rect(sel)", sel)), sec)
        self.ring()

    def progress(self, p0, p1, sec):
        """进度从 p0 走到 p1。"""
        n = max(1, round(sec * FPS))
        for i in range(1, n + 1):
            p_ = p0 + (p1 - p0) * i / n
            self.js("async (p) => { await api().demo_progress(p); S.status = await api().status(); renderProgress(); }", min(p_, 0.999))
            self.snap()

    def refresh(self):
        """按演的进度重画进度页。"""
        self.js("async () => { S.status = await api().status(); renderProgress(); }")

    def open(self, kind, url):
        """演示服务按这份演示重置，打开模拟桌面，等界面加载好。"""
        self.page.request.post(BASE + "/rpc/demo_reset", data=f'["{kind}"]')
        self.page.goto(BASE + url)
        self.page.frame_locator("#app").locator("#drop, #lvgo1").first.wait_for()
        self.f = self.page.frame(url=lambda u: u.split("#")[0].endswith("/t/"))
        self.js("() => { document.querySelector('#toast').hidden = true; }")

    def to_review(self):
        """进校对页，等列表、波形画好，视频停在开头那一帧（不然是黑的）。"""
        self.f.wait_for_selector("#list .row")
        self.js("() => new Promise((ok) => { const m = document.querySelector('#media'); if (!m) return ok(); m.currentTime = 0.6; m.onseeked = ok; setTimeout(ok, 1500); })")
        self.f.wait_for_timeout(300)

    def row(self, text):
        """校对页列表里含 text 的那一条的选择器。"""
        return self.js("(t) => { const r = [...document.querySelectorAll('#list .row')].find((x) => x.textContent.includes(t)); return '#list .row[data-id=\"' + r.dataset.id + '\"]'; }", text)


def encode(frames, out, width):
    out.parent.mkdir(parents=True, exist_ok=True)
    ff = shutil.which("ffmpeg") or "ffmpeg"
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(frames / "%05d.png"),
                    "-vf", f"scale={width}:-1:flags=lanczos", "-c:v", "libwebp_anim", "-lossless", "0",
                    "-quality", "72", "-compression_level", "6", "-loop", "0", str(out)], check=True)


def main(shoot, default_out):
    """三份录制脚本共用的入口：shoot(page, frames) 录完返回帧数，再拼成 WebP。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parent / "images" / default_out)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    frames = Path(tempfile.mkdtemp(prefix="cj-demo-"))
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        ctx = b.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        n = shoot(ctx.new_page(), frames)
        b.close()
    encode(frames, a.out, a.width)
    print(f"{n} 帧，{n / FPS:.1f} 秒 → {a.out}（{a.out.stat().st_size / 1e6:.1f} MB）")
    if a.keep:
        print("逐帧截图：", frames)
    else:
        shutil.rmtree(frames, ignore_errors=True)


def shoot(page, frames):
    s = Shoot(page, frames)
    s.pace = 0.72
    s.open("api", "/demo/frame.html")

    # 1. 新建页：把桌面上的视频拖进窗口
    s.x, s.y = 1000, 700
    s.hold(0.4)
    fx, fy = page.evaluate("demo.rect('#file')")
    s.move((fx, fy), 0.6)
    page.evaluate("demo.icon('picked', true)")
    s.hold(0.2)
    s.ghost = True
    page.evaluate("demo.icon('gone', true)")
    dx, dy = s.at("#drop")
    s.move((dx * 0.55 + fx * 0.45, dy - 40), 0.4)
    s.js("() => document.querySelector('#drop').classList.add('over')")
    s.move((dx, dy), 0.5)
    s.ghost = False
    page.evaluate("demo.ghost(false, 0, 0); demo.icon('gone', false); demo.icon('picked', false)")
    s.js("async (name) => { const r = await api().probe(['C:/Videos/' + name]); document.querySelector('#drop').classList.remove('over'); addFiles(r); }", "京都咖啡馆探店.mp4")
    s.hold(0.5)

    # 选精准模式（事先是快速：多模型对照 + AI 校对用 GPT-6 Luna），开始
    s.move(".mode[data-mode='accurate']", 0.5)
    s.click(".mode[data-mode='accurate']")
    s.hold(0.6)
    s.move("#go", 0.5)
    s.click("#go", late=True)
    s.f.wait_for_selector(".lanes")

    # 2. 进度页：几个模型、Qwen 复核和 AI 校对一口气跑完（右上角标快进）
    s.move((s.x - 120, s.y - 160), 0.3)
    page.evaluate("demo.badge('快进')")
    s.progress(0, 0.999, 2.6)
    page.evaluate("demo.badge(null)")
    s.js("async () => { await api().demo_progress(1); S.status = await api().status(); renderProgress(); }")
    s.f.wait_for_selector(".empty a[href='#review']")
    s.hold(0.3)
    s.move(".empty a[href='#review']", 0.45)
    s.click(".empty a[href='#review']", late=True)
    s.to_review()
    s.hold(0.4)

    # 3. 校对页：点开一条存疑，几份写法摆在一起，采用 Whisper 的
    row = s.row("バタートースト")
    s.move(row, 0.6)
    s.click(row)
    btn = s.js("() => { const r = [...document.querySelectorAll('.cd')].find((x) => x.querySelector('.who').textContent === 'Whisper'); r.querySelector('button').id = 'pickw'; return '#pickw'; }")
    bx, by = s.at(btn)
    s.move(btn, 0.6, (1.3, bx - 220, by))
    s.hold(0.6)  # 看清几份写法的差别
    s.click(btn)
    s.hold(0.5)

    # 4. 翻译：点成中日互译（事先是只翻成中文），跟着校对 AI 翻
    s.move("#trsum", 0.6, (1.0, 960, 540))
    s.click("#trsum")
    s.move("#trpop [data-trt='mutual']", 0.4)
    s.click("#trpop [data-trt='mutual']")
    s.hold(0.5)  # 看清翻译方式
    s.move("#trpop [data-tro='new']", 0.4)
    s.click("#trpop [data-tro='new']")
    s.js("() => { document.querySelector('#trm').open = false; }")
    n = round(0.9 * FPS)
    for i in range(n):
        s.js("async (p) => { await api().demo_tr_progress(p); S.trStatus = (await api().status()).translate; drawTrBar(); }", i / n)
        s.snap()
    s.js("async () => { await api().demo_tr_progress(1); const st = (await api().status()).translate; S.trStatus = st; S.trRunning = false; await trFinished(st); }")
    s.f.wait_for_selector("#list .trl")
    s.js("() => { document.querySelector('#trm').open = false; document.querySelector('#toast').hidden = true; }")
    lx, ly = s.at("#list")
    s.move((lx + 160, ly - 40), 0.6, (1.3, lx + 120, ly - 60))  # 推近看双语字幕
    s.hold(1.2)

    # 5. 导出双语字幕（事先是只导出原文）
    s.move("details[data-exp] summary", 0.6, (1.0, 960, 540))
    s.click("details[data-exp] summary")
    s.move("details[data-exp] [data-xc='both']", 0.4)
    s.click("details[data-exp] [data-xc='both']")
    s.hold(0.4)
    s.move("details[data-exp] [data-xgo]", 0.4)
    s.click("details[data-exp] [data-xgo]")
    s.hold(1.4)
    return s.n


if __name__ == "__main__":
    main(shoot, "demo.webp")
