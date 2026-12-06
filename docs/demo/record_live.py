"""录 README 的实时转写演示：模拟的 VTuber 直播 → 实时转写、悬浮字幕和中文译文 → 纪要要点和思维导图。

和 record.py 一样逐帧截图（共用它的 Shoot），直播进行到第几秒由脚本控制（server.py 的 demo_live），
中间一段快进时画面右上角标「快进」。台词、译文、纪要和导图在 live_script.py。

用法：先开着 PY docs/demo/server.py，再跑 PY docs/demo/record_live.py，输出 docs/images/demo-live.webp。
可选参数和 record.py 一样：--out、--width、--keep。
"""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import live_script
from record import FPS, Shoot

HERE = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8766/demo/frame.html?live"
OV = [40, 520]  # 悬浮窗在舞台上的位置（左上角）


class Live(Shoot):
    t = 0.0  # 直播进行到第几秒
    running = False  # 开始以后每一帧直播都往前走（光标移动时也是），speed 是倍速
    speed = 1.0

    def snap(self):
        if self.running:
            self.t += self.speed / FPS
            self.js("async (t) => { await api().demo_live(t); await pollLive(); }", self.t)
        self.page.evaluate("(t) => demo.stream(t)", self.t)
        super().snap()

    def live(self, sec, speed=1.0, step=None):
        """往前走 sec 秒（视频时间），这期间直播按 speed 倍速；step 每帧额外做的事（拖悬浮窗之类）。"""
        n = round(sec * FPS)
        self.speed = speed
        for i in range(n):
            if step:
                step(i, n)
            self.snap()
        self.speed = 1.0

    def stage_click(self, x, y, sec=0.6):
        """点舞台上的位置（窗口标题栏），只放波纹，换前后由 demo.front 做。"""
        self.move((x, y), sec)
        self.ring()


def ease(k):
    return k * k * (3 - 2 * k)


def run(out, width, keep):
    frames = Path(tempfile.mkdtemp(prefix="cj-live-"))
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        page = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page.request.post("http://127.0.0.1:8766/rpc/demo_reset", data="[]")  # 演示服务回到初始状态
        page.goto(URL)
        s = Live(page, frames)
        s.f.wait_for_selector("#lvgo1")
        page.evaluate("([l, c]) => demo.setLive(l, c)", [[x[:2] for x in live_script.LINES], live_script.CHAT])
        s.js("async (terms) => { LV.terms = terms; await renderLive(); document.querySelector('#toast').hidden = true; }", "\n".join(live_script.TERMS))
        s.f.wait_for_selector("#lvgo1")
        page.evaluate("demo.front('app')")

        # 1. 实时页：音源换成系统声音、识别语言选日语，往下打开 AI：翻译成简体中文（即时译文 DeepSeek、定稿 GPT-6 Luna）、修正字幕、纪要
        s.x, s.y = 1200, 700
        s.hold(0.6)
        s.move("#lvloop", 0.8)
        s.click("#lvloop")
        s.hold(0.3)
        s.move("#lvmic", 0.5)
        s.click("#lvmic")
        s.hold(0.4)
        s.move("[data-llang='ja']", 0.6)
        s.click("[data-llang='ja']")
        s.hold(0.5)
        form = ".m-right .m-form"
        top = s.js(f"() => {{ const f = document.querySelector('{form}'), a = document.querySelector('#lvai'); return a.offsetTop - f.offsetTop - 40; }}")
        s.move((s.x - 40, s.y + 200), 0.3)
        n = round(0.9 * FPS)
        for i in range(1, n + 1):
            s.js(f"(y) => {{ document.querySelector('{form}').scrollTop = y; }}", top * ease(i / n))
            s.snap()
        s.move("#lvaitr", 0.6)
        s.page.evaluate("([x, y]) => demo.ring(x, y, 0)", [s.x, s.y])
        s.js("() => { const e = document.querySelector('#lvaitr'); e.value = 'zh'; e.dispatchEvent(new Event('change')); }")
        s.ring()
        s.hold(0.5)
        s.move("#lvaifast", 0.6)
        s.hold(0.5)
        s.move("#lvaiacc", 0.5)
        s.hold(0.5)
        s.move("#lvaifix", 0.5)
        s.click("#lvaifix")
        s.hold(0.4)
        s.move("#lvaisum", 0.6)
        s.click("#lvaisum")
        s.hold(0.7)
        s.move("#lvgo1", 0.7)
        s.click("#lvgo1")
        s.running = True
        s.hold(0.3)
        s.move("#lvov", 0.6)  # 打开悬浮字幕
        s.click("#lvov")
        page.evaluate(f"demo.overlay(true, {OV[0]}, {OV[1]})")
        s.hold(0.3)

        # 2. 切到直播：悬浮窗里出日语原文、中文译文，正在说的那句是灰色草稿
        s.stage_click(640, 88)
        page.evaluate("demo.front('stream')")
        s.move((1080, 820), 0.6)
        s.live(13.0)

        # 3. 快进到纪要出来（右上角标「快进」）
        page.evaluate("demo.badge('快进 ×8')")
        s.live(3.8, speed=8)
        page.evaluate("demo.badge(null)")

        # 4. 把悬浮窗拖到下面，切回字幕对照组看文字稿和纪要
        ox, oy = OV
        s.move((ox + 450, oy + 125), 0.6)
        page.evaluate("([x, y]) => demo.ring(x, y, 0)", [s.x, s.y])
        x0, y0, nx, ny = s.x, s.y, 510, 830

        def drag(i, n):
            k = ease((i + 1) / n)
            s.x, s.y = x0 + (nx + 450 - x0) * k, y0 + (ny + 125 - y0) * k
            page.evaluate("([x, y]) => demo.overlay(true, x, y)", [nx * k + ox * (1 - k), ny * k + oy * (1 - k)])

        s.live(0.9, step=drag)
        s.stage_click(900, 42)
        page.evaluate("demo.front('app')")
        s.hold(0.5)
        sx, sy = s.at("#lvsum")
        s.move((sx, sy - 120), 0.9, (1.3, sx - 120, sy - 40))
        s.live(2.6)
        s.move("[data-lvsv='map']", 0.6)
        s.click("[data-lvsv='map']")
        s.live(2.6)
        s.move("#lvsumbig", 0.6, (1.0, 960, 540))
        s.click("#lvsumbig")
        s.live(3.2)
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
    ap.add_argument("--out", type=Path, default=HERE.parent / "images" / "demo-live.webp")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    run(a.out, a.width, a.keep)
