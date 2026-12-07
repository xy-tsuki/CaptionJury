"""拍 README 里的三张静态截图（新建页、校对页、点开一条对照），用演示服务的假任务，不用真的直播录像。

用法：先开着 PY docs/demo/server.py，再跑 PY docs/demo/shots.py，输出到 docs/images/：
    new.webp             新建页：拖入示例视频、选精准模式，底部列出这次会跑的步骤
    review.webp          校对页：中日互译完，列表里是双语字幕，选中一条存疑的
    review-compare.webp  点开那条存疑：AI 的理由和各模型的写法
窗口按 1440×900 排版（和动画里差不多），1.5 倍像素截图。
"""
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from record import BASE, HERE

OUT = HERE.parent / "images"
W, H = 1440, 900


def save(png, name, quality=82):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(png), "-c:v", "libwebp", "-quality", str(quality), str(OUT / name)], check=True)
    print("→", OUT / name)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="cj-shots-"))
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        page = b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1.5).new_page()
        page.request.post(BASE + "/rpc/demo_reset", data='["api"]')
        page.goto(BASE + "/t/")
        page.wait_for_selector("#drop")
        js = page.evaluate
        hide = "() => { document.querySelector('#toast').hidden = true; }"

        # 新建页
        js("async (name) => { addFiles(await api().probe(['C:/Videos/' + name])); }", "京都咖啡馆探店.mp4")
        page.click(".mode[data-mode='accurate']")
        page.wait_for_timeout(400)
        js(hide)
        page.screenshot(path=str(tmp / "new.png"))
        save(tmp / "new.png", "new.webp")

        # 转写跑完 → 校对页
        page.click("#go")
        page.wait_for_selector(".lanes")
        js("async () => { await api().demo_progress(1); S.status = await api().status(); renderProgress(); }")
        page.wait_for_function("() => S.status && !S.status.running")
        js("() => { location.hash = '#review'; }")
        page.wait_for_function("() => S.job && document.querySelector('#trbar') && document.querySelector('#list .row')")

        # 中日互译（跟着校对 AI）
        page.click("#trsum")
        page.click("#trpop [data-trt='mutual']")
        page.click("#trpop [data-tro='new']")
        js("async () => { document.querySelector('#trm').open = false; await api().demo_tr_progress(1); const st = (await api().status()).translate; S.trStatus = st; S.trRunning = false; await trFinished(st); }")
        page.wait_for_selector("#list .trl")

        # 选中那条存疑的，视频停在这一条
        row = js("(t) => { const r = [...document.querySelectorAll('#list .row')].find((x) => x.textContent.includes(t)); return '#list .row[data-id=\"' + r.dataset.id + '\"]'; }", "バタートースト")
        page.click(row)
        js("() => new Promise((ok) => { const m = document.querySelector('#media'); if (!m) return ok(); m.currentTime = (S.job.segments.find((x) => x.id === S.sel) || {}).start + 0.3 || 0.6; m.onseeked = ok; setTimeout(ok, 1500); })")
        page.wait_for_timeout(500)
        js("() => { document.querySelector('#toast').hidden = true; document.querySelector('#trm').open = false; document.querySelector('.tip')?.remove(); }")
        page.screenshot(path=str(tmp / "review.png"))
        save(tmp / "review.png", "review.webp")

        # 只截对照那一块：标题、AI 理由、各模型写法、最终字幕（窗口拉高，免得对照栏要滚动）
        page.set_viewport_size({"width": W, "height": 1500})
        page.wait_for_timeout(400)
        box = js("""() => {
          const c = document.querySelector('#cmp').getBoundingClientRect();
          const cds = [...document.querySelectorAll('#cmp .cd')];
          const ta = document.querySelector('#cmp textarea');
          const bottom = Math.max(cds.at(-1).getBoundingClientRect().bottom, ta ? ta.getBoundingClientRect().bottom : 0);
          return { x: c.x, y: c.y, width: c.width, height: bottom - c.y + 6 };
        }""")
        page.screenshot(path=str(tmp / "cmp.png"), clip=box)
        save(tmp / "cmp.png", "review-compare.webp", 88)
        b.close()


if __name__ == "__main__":
    main()
