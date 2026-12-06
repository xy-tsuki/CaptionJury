"""录 README 的「复制给 Agent」演示：设置里把校对 AI 换成复制给 Agent → 进度页把逐句校对的提示词复制给（模拟的）Gemini，
回复粘贴回来 → 校对页的翻译同样复制粘贴。不到 10 秒。

字幕对照组的窗口在左边，右边并排模拟的 Gemini 对话页（frame_agent.js），不用来回切窗口。
提示词是程序真的生成的（server.py 用 deepseek.prompt_text 和 translate.SYSTEM），Gemini 的回复是 script.py 里编的，格式和程序要求的一样，粘贴回去能通过检查。
大纲那一轮和逐句校对一样复制粘贴，动画里跳过（右上角写明）。

用法：先开着 PY docs/demo/server.py，再跑 PY docs/demo/record_agent.py，输出 docs/images/demo-agent.webp。
可选参数和 record.py 一样：--out、--width、--keep。
"""
import json

import script
from record import FPS, Shoot, main
QWEN2_END = 20 / 22  # 和 server.py 一样：Qwen 复核跑完，等逐句校对

PROOF = ("校对好了，改了 2 处，依据写在 reason 里：", script.PROOF)


def tr_reply():
    """翻成中文时只有日语句子要翻（编号是在全部句子里的位置），译文用 script.py 里写好的。"""
    items = [{"id": i, "text": ln["tr"]} for i, ln in enumerate(script.LINES, 1) if ln["lang"] == "ja"]
    return "日语句子翻成中文了：", {"items": items}


class Agent(Shoot):
    def round(self, copy, prompt_box, reply, paste, send):
        """复制给 Agent 的一轮：复制提示词 → 粘贴到右边的 Gemini 发出去 → 回复写完点复制 → 粘贴回来提交。"""
        prompt = self.js(f"() => document.querySelector('{prompt_box}').value")
        self.move(copy, 0.3)
        self.click(copy)
        self.stage_click("#gin", 0.35)
        self.page.evaluate("(t) => demo.chat.send(t)", prompt)  # 粘贴、回车
        intro, data = reply
        code = json.dumps(data, ensure_ascii=False, indent=2)
        n = round(0.5 * FPS)
        for i in range(1, n + 1):
            self.page.evaluate("([a, c, k]) => demo.chat.reply(a, c, k)", [intro, code, i / n])
            self.snap()
        self.stage_click("#gcopy", 0.3)
        self.page.evaluate("([a, c]) => demo.chat.done(a, c, true)", [intro, code])
        self.move(paste, 0.35)
        self.click(paste)
        self.js("([sel, t]) => { document.querySelector(sel).value = t; }", [paste, intro + "\n```json\n" + code + "\n```"])
        self.move(send, 0.3)
        self.click(send)


def shoot(page, frames):
    s = Agent(page, frames)
    s.rk = 3
    s.open("agent", "/demo/frame.html?agent")

    # 1. 设置：文件转写的 AI 校对用 GPT-6 Luna，换成复制给 Agent（翻译跟着校对 AI，一起换了）
    s.js("() => { location.hash = '#settings'; }")
    s.f.wait_for_selector("#peng")
    s.js("() => { document.querySelector('#toast').hidden = true; document.querySelector('#peng').scrollIntoView({ block: 'center' }); }")
    s.x, s.y = 760, 640
    s.hold(0.15)
    s.move("#peng", 0.45)
    s.ring()
    s.js("() => { const e = document.querySelector('#peng'); e.value = 'agent'; e.dispatchEvent(new Event('change')); }")
    s.f.wait_for_function("() => document.querySelector('#peng') && document.querySelector('#peng').value === 'agent'")
    s.hold(0.45)

    # 2. 进度页：转写跑到逐句校对，停下等粘贴（大纲那一轮同样复制粘贴，跳过）
    s.js(f"async () => {{ await api().start([]); await api().demo_progress({QWEN2_END}); await api().demo_agent('proof'); S.status = await api().status(); }}")
    nav = "nav a[href='#progress']"
    s.move(nav, 0.4)
    s.click(nav, late=True)
    s.f.wait_for_function("() => document.querySelector('#agprompt') && document.querySelector('#agprompt').value.length > 0")
    s.js("() => { document.querySelector('#toast').hidden = true; }")
    page.evaluate("demo.badge('已快进到第 2 步：逐句校对（第 1 步大纲同样复制粘贴）')")
    s.round("#agcopy", "#agprompt", PROOF, "#agentin", "#agsend")
    s.f.wait_for_function("() => !document.querySelector('#agsend')")

    # 3. 校对页：点翻译（翻成中文），同样复制给 Agent
    s.progress(QWEN2_END, 0.999, 0.25)
    s.js("async () => { await api().demo_progress(1); }")
    s.f.wait_for_function("() => S.status && !S.status.running")  # 等轮询看到转写结束（它会清掉 S.job），再进校对页
    s.js("() => { location.hash = '#review'; }")
    s.f.wait_for_function("() => S.job && document.querySelector('#trbar')")
    s.to_review()
    page.evaluate("demo.badge('转写完成 → 校对页点「翻译」，同样复制粘贴')")
    s.js("async () => { await api().translate_start(S.job.id, 'zh', 'new', null, 'proof'); S.trStatus = (await api().status()).translate; S.trRunning = true; await drawTrBar(); }")
    s.f.wait_for_function("() => document.querySelector('#tragprompt') && document.querySelector('#tragprompt').value.length > 0")
    s.js("() => { document.querySelector('#toast').hidden = true; }")
    s.round("#tragcopy", "#tragprompt", tr_reply(), "#tragin", "#tragsend")
    s.js("async () => { const st = (await api().status()).translate; S.trStatus = st; S.trRunning = false; await drawTrBar(); await trFinished(st); }")
    s.f.wait_for_selector("#list .trl")
    s.js("() => { document.querySelector('#toast').hidden = true; }")
    page.evaluate("demo.badge(null)")
    lx, ly = s.at("#list")
    s.move((lx + 120, ly), 0.35)
    s.hold(0.55)
    return s.n


if __name__ == "__main__":
    main(shoot, "demo-agent.webp")
