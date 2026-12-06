"""录 README 的演示动画：按剧本逐帧摆好光标和镜头、截图，最后用 ffmpeg 拼成 animated WebP。

逐帧截图而不是录屏：每帧耗时不一样也不影响成片的节奏，光标和镜头运动都是匀的，换台电脑录出来一样。
界面是真的（server.py 提供，任务和转写进度是演的），桌面、窗口外框和光标是 frame.html 画的。

用法（先装 playwright：PY -m pip install playwright，用本机的 Edge，不用另外下浏览器）：
    PY docs/demo/server.py            # 另开一个终端，一直开着
    PY docs/demo/record.py            # 输出 docs/images/demo.webp
可选参数：--out 路径、--width 输出宽度（默认 1920）、--keep 保留逐帧截图。
"""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import script

HERE = Path(__file__).resolve().parent
FPS = 12
URL = "http://127.0.0.1:8766/demo/frame.html"
ASR_END, QWEN2_END = 15 / 22, 19 / 22  # 和 server.py 一样：进度到这里停下等 Agent 的大纲、校对
# 模拟的 Gemini 回复：说明 + JSON（粘贴回字幕对照组的就是这一整段）
REPLIES = {"outline": ("好的，我先通读了全文，下面是场景大纲和专有名词：", script.OUTLINE),
           "proof": ("校对好了，改了 2 处，依据写在 reason 里：", script.PROOF)}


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

    def snap(self):
        self.page.evaluate("([x, y]) => demo.cursor(x, y)", [self.x, self.y])
        if self.ghost:
            self.page.evaluate("([x, y]) => demo.ghost(true, x, y)", [self.x, self.y])
        self.page.screenshot(path=str(self.dir / f"{self.n:05d}.png"))
        self.n += 1

    def hold(self, sec):
        for _ in range(round(sec * FPS)):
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
        n = max(1, round(sec * FPS))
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
        for i in range(5):
            self.page.evaluate("([x, y, k]) => demo.ring(x, y, k)", [self.x, self.y, i / 4])
            self.snap()

    def click(self, sel):
        """点界面里的元素：先放波纹再在 iframe 里触发点击（不经过镜头的坐标换算）。"""
        self.page.evaluate("([x, y]) => demo.ring(x, y, 0)", [self.x, self.y])
        self.f.evaluate("(sel) => document.querySelector(sel).click()", sel)
        self.ring()

    def js(self, code, arg=None):
        return self.f.evaluate(code, arg)

    def stage_click(self, sel, sec=0.6):
        """点模拟桌面上的东西（任务栏、Gemini 窗口里的按钮）：只放波纹，效果由 demo.* 做。"""
        self.move(tuple(self.page.evaluate("(sel) => demo.rect(sel)", sel)), sec)
        self.ring()

    def progress(self, p0, p1, sec):
        """进度从 p0 走到 p1。"""
        n = max(1, round(sec * FPS))
        for i in range(1, n + 1):
            p_ = p0 + (p1 - p0) * (i / n) ** 1.1
            self.js("async (p) => { await api().demo_progress(p); S.status = await api().status(); renderProgress(); }", min(p_, 0.999))
            self.snap()

    def agent(self, step, quick=False):
        """复制给 Agent 的一轮：复制提示词 → 切到 Gemini 粘贴发送 → 回复写完点复制 → 切回来粘贴、提交。quick 时动作快一些。"""
        k = 0.6 if quick else 1.0
        self.js("async (st) => { await api().demo_agent(st); S.status = await api().status(); renderProgress(); }", step)
        self.f.wait_for_function("() => document.querySelector('#agprompt') && document.querySelector('#agprompt').value.length > 0")
        prompt = self.js("() => document.querySelector('#agprompt').value")
        self.js("() => { document.querySelector('#toast').hidden = true; }")
        self.hold(1.2 * k)
        self.move("#agcopy", 0.7 * k)
        self.click("#agcopy")
        self.hold(0.4 * k)
        self.stage_click("#tb-browser", 0.8 * k)
        self.page.evaluate("demo.front('chat')")
        self.hold(0.3 * k)
        self.stage_click("#gin", 0.6 * k)
        self.page.evaluate("(t) => demo.chat.input(t)", prompt[:300])
        self.hold(0.5 * k)
        self.stage_click("#gsend", 0.5 * k)
        self.page.evaluate("(t) => demo.chat.send(t)", prompt)
        intro, data = REPLIES[step]
        code = json.dumps(data, ensure_ascii=False, indent=2)
        self.hold(0.6 * k)
        n = round(2.4 * k * FPS)
        for i in range(1, n + 1):
            self.page.evaluate("([a, c, k]) => demo.chat.reply(a, c, k)", [intro, code, i / n])
            self.snap()
        self.hold(0.6 * k)
        self.stage_click("#gcopy", 0.6 * k)
        self.page.evaluate("([a, c]) => demo.chat.done(a, c, true)", [intro, code])
        self.hold(0.4 * k)
        self.stage_click("#tb-app", 0.8 * k)
        self.page.evaluate("demo.front('app')")
        self.move("#agentin", 0.6 * k)
        self.click("#agentin")
        self.js("(t) => { document.querySelector('#agentin').value = t; }", intro + "\n```json\n" + code + "\n```")
        self.hold(0.6 * k)
        self.move("#agsend", 0.5 * k)
        self.click("#agsend")
        self.f.wait_for_function("() => !document.querySelector('#agsend') || document.querySelector('#agerr').hidden")
        self.hold(0.5 * k)


def run(out, width, keep):
    frames = Path(tempfile.mkdtemp(prefix="cj-demo-"))
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        ctx = b.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        page.request.post("http://127.0.0.1:8766/rpc/demo_reset", data="[]")  # 演示服务回到初始状态
        page.goto(URL)
        page.frame_locator("#app").locator("#drop").wait_for()
        s = Shoot(page, frames)
        s.js("() => { document.querySelector('#toast').hidden = true; }")

        # 1. 新建页：把桌面上的视频拖进窗口
        s.x, s.y = 1000, 700
        s.hold(0.8)
        fx, fy = page.evaluate("demo.rect('#file')")
        s.move((fx, fy), 0.8)
        page.evaluate("demo.icon('picked', true)")
        s.hold(0.25)
        s.ghost = True
        page.evaluate("demo.icon('gone', true)")
        dx, dy = s.at("#drop")
        s.move((dx * 0.55 + fx * 0.45, dy - 40), 0.5)
        s.js("() => document.querySelector('#drop').classList.add('over')")
        s.move((dx, dy), 0.6)
        s.hold(0.2)
        s.ghost = False
        page.evaluate("demo.ghost(false, 0, 0); demo.icon('gone', false); demo.icon('picked', false)")
        s.js("async (name) => { const r = await api().probe(['C:/Videos/' + name]); document.querySelector('#drop').classList.remove('over'); addFiles(r); }", "京都咖啡馆探店.mp4")
        s.hold(1.0)

        # 选精准模式（多模型对照 + AI 校对），开始
        s.move(".mode[data-mode='accurate']", 0.7)
        s.click(".mode[data-mode='accurate']")
        s.hold(1.0)  # 看清提示：跑到 AI 校对时会暂停，复制给 Agent
        s.move("#go", 0.7)
        s.click("#go")
        s.f.wait_for_selector(".lanes")

        # 2. 进度页：几个模型跑完，停下来等 Agent（模拟的 Gemini）写大纲；Qwen 复核后再等它逐句校对
        s.move((s.x - 120, s.y - 160), 0.5)
        s.progress(0, ASR_END, 3.6)
        s.agent("outline")
        s.progress(ASR_END, QWEN2_END, 1.6)
        page.evaluate("demo.badge('第 2 步：逐句校对，同样复制粘贴')")
        s.agent("proof", quick=True)
        page.evaluate("demo.badge(null)")
        s.progress(QWEN2_END, 1, 1.0)
        s.js("async () => { await api().demo_progress(1); S.status = await api().status(); renderProgress(); }")
        s.f.wait_for_selector(".empty a[href='#review']")
        s.hold(0.6)
        s.move(".empty a[href='#review']", 0.7)
        s.click(".empty a[href='#review']")
        s.f.wait_for_selector("#list .row")
        s.f.wait_for_timeout(400)  # 波形、字幕层画好
        s.hold(1.0)

        # 3. 校对页：点开一条存疑，采用 Whisper 的写法
        row = s.js("() => { const r = [...document.querySelectorAll('#list .row')].find((x) => x.textContent.includes('バタートースト')); return '#list .row[data-id=\"' + r.dataset.id + '\"]'; }")
        rx, ry = s.at(row)
        s.move(row, 0.9, (1.2, rx - 300, ry))
        s.click(row)
        s.hold(0.5)
        btn = s.js("() => { const r = [...document.querySelectorAll('.cd')].find((x) => x.querySelector('.who').textContent === 'Whisper'); r.querySelector('button').id = 'pickw'; return '#pickw'; }")
        bx, by = s.at(btn)
        s.move((bx - 260, by), 0.8, (1.35, bx - 80, by + 60))
        s.hold(1.4)  # 看清几份写法的差别
        s.move(btn, 0.6)
        s.click(btn)
        s.hold(1.4)

        # 4. 翻译：中日互译，跟着校对 AI 翻
        s.move("#trsum", 0.9, (1.0, 960, 540))
        s.click("#trsum")
        s.hold(0.8)
        s.move("#trpop [data-trt='mutual']", 0.6)
        s.click("#trpop [data-trt='mutual']")
        s.hold(1.2)  # 看清翻译方式（GPT-6 Luna）
        s.move("#trpop [data-tro='new']", 0.6)
        s.click("#trpop [data-tro='new']")
        s.js("() => { document.querySelector('#trm').open = false; }")
        s.move((s.x - 200, s.y + 260), 0.5)
        n = 3 * FPS
        for i in range(n):
            s.js("async (p) => { await api().demo_tr_progress(p); S.trStatus = (await api().status()).translate; drawTrBar(); }", i / n)
            s.snap()
        s.js("async () => { await api().demo_tr_progress(1); const st = (await api().status()).translate; S.trStatus = st; S.trRunning = false; await trFinished(st); }")
        s.f.wait_for_selector("#list .trl")
        s.js("() => { document.querySelector('#trm').open = false; }")
        s.hold(0.4)
        lx, ly = s.at("#list")
        s.move((lx + 200, ly), 0.9, (1.3, lx + 120, ly - 60))  # 推近看双语字幕
        s.hold(2.2)

        # 5. 导出双语字幕
        s.move("details[data-exp] summary", 0.9, (1.0, 960, 540))
        s.click("details[data-exp] summary")
        s.hold(0.4)
        s.move("details[data-exp] [data-xc='both']", 0.6)
        s.click("details[data-exp] [data-xc='both']")
        s.hold(0.9)
        s.move("details[data-exp] [data-xgo]", 0.6)
        s.click("details[data-exp] [data-xgo]")
        s.hold(2.6)
        b.close()

    out.parent.mkdir(parents=True, exist_ok=True)
    ff = shutil.which("ffmpeg") or "ffmpeg"
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(frames / "%05d.png"),
                    "-vf", f"scale={width}:-1:flags=lanczos", "-c:v", "libwebp_anim", "-lossless", "0",
                    "-quality", "72", "-compression_level", "6", "-loop", "0", str(out)], check=True)
    print(f"{s.n} 帧，{s.n / FPS:.1f} 秒 → {out}（{out.stat().st_size / 1e6:.1f} MB）")
    if keep:
        print("逐帧截图：", frames)
    else:
        shutil.rmtree(frames, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parent / "images" / "demo.webp")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    run(a.out, a.width, a.keep)
