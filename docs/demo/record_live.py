"""录 README 的实时转写演示：模拟的 VTuber 直播 → 悬浮字幕里的日语原文和中文译文 → 文字稿、纪要要点和思维导图。不到 10 秒。

和 record.py 一样逐帧截图（共用它的 Shoot），直播进行到第几秒由脚本控制（server.py 的 demo_live），
中间一段快进时画面右上角标「快进」。台词、译文、纪要和导图在 live_script.py。
实时页事先设好（系统声音、日语、翻成简体中文、修正字幕和纪要，server.py 的 init_config("live")），录制时只点开始；
悬浮窗是开始时程序自己打开的（实时页的「显示置顶悬浮窗」不用点）。

用法：先开着 PY docs/demo/server.py，再跑 PY docs/demo/record_live.py，输出 docs/images/demo-live.webp。
可选参数和 record.py 一样：--out、--width、--keep。
"""
import live_script
from record import FPS, Shoot, main

OV = [60, 650]  # 悬浮窗在舞台上的位置（左上角）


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


def shoot(page, frames):
    s = Live(page, frames)
    s.open("live", "/demo/frame.html?live")
    page.evaluate("([l, c]) => demo.setLive(l, c)", [[x[:2] for x in live_script.LINES], live_script.CHAT])
    s.js("async (terms) => { LV.terms = terms; await renderLive(); document.querySelector('#toast').hidden = true; }", "\n".join(live_script.TERMS))
    s.f.wait_for_selector("#lvgo1")
    page.evaluate("demo.front('app')")

    # 1. 实时页已经设好，点开始；程序自己打开悬浮字幕
    s.x, s.y = 1250, 700
    s.hold(0.2)
    s.move("#lvgo1", 0.5)
    s.click("#lvgo1")
    s.running = True
    page.evaluate(f"demo.overlay(true, {OV[0]}, {OV[1]})")

    # 2. 切到直播：悬浮窗里出日语原文、中文译文，正在说的那句是灰色草稿
    s.stage_click(640, 88, 0.4)
    page.evaluate("demo.front('stream')")
    s.move((1100, 860), 0.3)
    s.live(2.6, speed=2.4)

    # 3. 快进到纪要出来（右上角标「快进」）
    page.evaluate("demo.badge('快进 ×20')")
    s.live(1.35, speed=20)
    page.evaluate("demo.badge(null)")

    # 4. 切回字幕对照组：文字稿（AI 改过的字带下划线）、纪要要点，再推近看思维导图
    s.stage_click(900, 42, 0.4)
    page.evaluate("demo.front('app')")
    sx, sy = s.at("#lvsum")
    s.move((sx, sy - 120), 0.4)
    s.live(0.6)
    s.move("[data-lvsv='map']", 0.35)
    s.click("[data-lvsv='map']")
    mx, my = s.at("#lvsum")
    s.move((mx + 200, my + 170), 0.5, (1.7, mx, my - 60))
    s.live(0.5)
    return s.n


if __name__ == "__main__":
    main(shoot, "demo-live.webp")
