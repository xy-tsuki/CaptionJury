"""字幕对照组（CaptionJury）: desktop shell. The UI is served on localhost and shown in a WebView2 window."""
import http.server
import json
import mimetypes
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import webview
from webview.dom import DOMEventHandler

import queue

from core import bench, cloud_asr, deepseek, download, engines, lines, live, live_ai, live_cloud, models, pipeline, platform, relisten, runtime, store, subtitles, translate, usage, winpos, words
from core.version import VERSION

# 打包成 exe 后，界面文件在 PyInstaller 解出的目录（sys._MEIPASS）里
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
UI = ROOT / "ui"
TOKEN = secrets.token_urlsafe(16)
OVERLAY_MIN = (320, 70)  # 悬浮字幕窗最小的宽和高
MIN_LEN = 0.2  # 一条字幕最短 0.2 秒
def open_ok(url):
    """open_url 放不放行：https、有主机名、不含空白和控制字符。"""
    if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\x00-\x1f\x7f]", url):
        return False
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return u.scheme == "https" and bool(u.hostname) and not u.username


MEDIA_EXT = "*.mp4;*.mkv;*.mov;*.webm;*.avi;*.ts;*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus"


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send_file(self, path):
        size = path.stat().st_size
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if m:
            start = int(m.group(1))
            end = min(int(m.group(2) or end), end)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (ConnectionError, OSError):
                self.close_connection = True

    def do_GET(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        path = None
        if parts[0] == TOKEN and len(parts) == 2:
            path = UI / (parts[1] or "index.html")
        elif parts[0] == TOKEN and len(parts) == 1:
            path = UI / "index.html"
        elif parts[0] == TOKEN and len(parts) == 3 and parts[1] == "vendor" and re.fullmatch(r"[\w.-]+\.js", parts[2]):
            path = UI / "vendor" / parts[2]  # 前端第三方库（导图）
        elif parts[0] == TOKEN and len(parts) == 4 and parts[1] == "media" and re.fullmatch(r"[0-9a-f]{12}", parts[2]):
            if parts[3] == "audio":
                path = store.JOBS / parts[2] / "audio.wav"
            elif parts[3] == "source":
                path = Path(store.load_job(parts[2])["source"])
        if path is None or not path.is_file():
            self.send_error(404)
            return
        self._send_file(path)


TR_KEY = "baidutr"  # 百度翻译的 APP ID 和密钥，经 DPAPI 加密存在 keys\baidutr.key（两行：APP ID、密钥）


class _Stop(Exception):
    """用户取消了翻译。"""


def tr_eid(cfg, engine):
    """校对页翻译方式 -> engines 编号：proof 跟着校对 AI 走；旧设置的 llm 是免费大模型。"""
    if engine == "proof":
        return cfg.get("proof_engine") or "agent"
    if engine == "llm":
        return "free:" + (cfg.get("tr_llm_provider") if cfg.get("tr_llm_provider") in translate.FREE_LLM else "siliconflow")
    return engine


def llm_cfg(cfg):
    """免费大模型翻译用的接口设置：把校对 AI 的服务商、地址和模型换成设置里选的免费大模型。"""
    p = cfg.get("tr_llm_provider") if cfg.get("tr_llm_provider") in translate.FREE_LLM else "siliconflow"
    return dict(cfg, proof_mode="api", proof_provider=p, proof_url=deepseek.PROVIDERS[p][1],
                proof_model=cfg.get("tr_llm_model") or translate.FREE_LLM[p])


class Translator:
    """校对页的「翻译」：在后台线程里翻一个任务，进度页一样轮询 state。

    走 Agent 时停下来等用户粘贴（state["agent"] 里有 k，提示词在 prompt）。翻译用的是任务的一份副本，
    翻完再读一遍最新的任务，只把原文没变的句子的译文写进去，翻译期间用户在校对页的修改不会被盖掉。
    """
    batch, attempts, name = None, 1, "Agent"  # 当 Agent 用时（和 deepseek.Chat 的用法一样）

    def __init__(self):
        self.state = {"running": False}
        self.prompt = None
        self.box = queue.Queue()
        self.cancel = False

    # Agent：把提示词交给用户，等粘贴回来
    def ask(self, system, payload, history=()):
        while not self.box.empty():
            self.box.get_nowait()
        self.prompt = deepseek.prompt_text(system, payload)
        self.state["agent"] = {"k": secrets.token_hex(4)}
        try:
            while True:
                self.check()
                try:
                    got = self.box.get(timeout=0.3)
                except queue.Empty:
                    continue
                self.check()
                if got is None:
                    raise _Stop()
                return got
        finally:
            self.state.pop("agent", None)
            self.prompt = None

    def check(self):
        if self.cancel:
            raise _Stop()

    def submit(self, text):
        if not self.state.get("agent"):
            return "现在没有在等翻译结果"
        try:
            reply = deepseek.parse_reply(text)
        except ValueError as e:
            return str(e)
        why = translate.check_shape(reply)
        if why:
            return why
        self.box.put((reply, text))
        return None

    def stop(self):
        self.cancel = True
        self.box.put(None)

    def start(self, jid, target, only, ids, engine):
        if self.state.get("running"):
            return "正在翻译，结束后再试"
        cfg = store.load_config()
        engine = engine or cfg.get("tr_engine", "proof")
        eid = tr_eid(cfg, engine)
        if not (eid == "agent" or eid in engines.MT or engines.find(cfg, eid)):
            return "选的翻译方式不存在了，请重新选一个"
        if eid != "agent" and not engines.has_key(cfg, eid):
            return f"还没有保存 {engines.label(cfg, eid)} 的密钥，请先在设置里填写，或者换一个翻译方式"
        job = store.load_job(jid)
        todo = translate.pick(job["segments"], target, only, set(ids) if ids else None)
        if not todo:
            return "没有需要翻译的句子"
        self.cancel = False
        label = engines.label(cfg, eid)
        self.state = {"running": True, "jid": jid, "done": 0, "total": len(todo), "engine": label, "error": None, "result": None}
        threading.Thread(target=self._run, args=(jid, target, todo, engine, cfg, only == "all"), daemon=True).start()
        return None

    def _run(self, jid, target, todo, engine, cfg, fresh=False):
        job = store.load_job(jid)
        before = self._tr_fields(job)  # 开始时各句的译文，写回时用来认出这期间用户改过的
        cfg["glossary"] = "\n".join(dict.fromkeys(deepseek.glossary(cfg) + list(job.get("terms") or [])))  # 这次转写的词库
        d = store.JOBS / jid
        cache_file = d / "ai_translate.json"

        def read():  # 按句存的 AI 译文：同样的句子沿用上次翻好的，不再花钱、不用再粘贴；中途取消的也接着用
            try:
                saved = json.loads(cache_file.read_text(encoding="utf-8"))
                return saved if isinstance(saved.get("rows"), dict) else None  # 旧版按整次请求存的不认
            except (OSError, ValueError, AttributeError):
                return None

        def write(data):  # 先写临时文件再换名，存到一半被打断也不会留下坏文件
            tmp = cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, cache_file)

        def report(done, total):
            self.state.update(done=done, total=total)

        chat = None
        meter = usage.Meter(prices=cfg.get("prices"))
        try:
            eid = tr_eid(cfg, engine)
            if eid == "agent":
                chat = self
                stats = translate.run(job, cfg, target, "proof", todo, chat=chat, cache=(read, write), check=self.check,
                                      report=report, by="agent", fresh=fresh)
            elif eid in engines.MT:
                eng = engines.make_mt(eid, 30)
                with eng.client:
                    stats = translate.run(job, cfg, target, eng, todo, check=self.check, report=report)
            else:  # 服务商接口或免费大模型：同一套提示词；免费模型每批少一点
                free = engines.find(cfg, eid)["free"]
                chat = usage.attach(engines.make_chat(cfg, eid, 900), meter, "translate")
                stats = translate.run(job, engines.chat_cfg(cfg, eid), target, "proof", todo, chat=chat, cache=(read, write),
                                      check=self.check, report=report, by="llm" if free else "ai",
                                      batch=translate.LLM_BATCH if free else translate.AI_BATCH, fresh=fresh)
            self._merge(jid, job, target, meter.summary() if meter.rows else None, before)
            self.state["result"] = stats
        except _Stop:
            self.state["error"] = None
            self.state["result"] = {"stopped": True}
        except Exception as e:  # 进度条上显示
            self.state["error"] = str(e)[:300]
        finally:
            if chat is not None and chat is not self:
                chat.client.close()
            self.state["running"] = False

    TR_FIELDS = ("tr", "tr_by", "tr_st", "tr_src", "tr_why", "tr_whole")

    @classmethod
    def _tr_fields(cls, job):
        """每句（几条的编号）→ 各条的译文字段。"""
        return {tuple(s["id"] for s in g): [{k: s[k] for k in cls.TR_FIELDS if k in s} for s in g]
                for g in translate.groups(job["segments"])}

    @classmethod
    def _merge(cls, jid, done, target, used=None, before=None):
        """把译文写进最新的任务：按句子（几条的编号和原文都一样）对上才写。
        before 是开始翻译时的译文：翻译期间用户在校对页改过译文的句子不写，免得盖掉手改的。"""
        fields = cls.TR_FIELDS
        got = {}
        for g in translate.groups(done["segments"]):
            if translate.has_tr(g):
                got[tuple(s["id"] for s in g)] = (translate.fp(translate.full_text(g)), [{k: s[k] for k in fields if k in s} for s in g])
        job = store.load_job(jid)
        now = cls._tr_fields(job)
        for g in translate.groups(job["segments"]):
            key = tuple(s["id"] for s in g)
            hit = got.get(key)
            if before is not None and now.get(key) != before.get(key):
                continue
            if hit and hit[0] == translate.fp(translate.full_text(g)):
                for s, f in zip(g, hit[1]):
                    for k in fields:
                        s.pop(k, None)
                    s.update(f)
        job["tr_lang"] = target
        if used:  # 这次翻译的 AI 用量加进任务的合计
            job["usage"] = usage.merge(job.get("usage"), used)
        store.save_job(job)


class Api:
    def __init__(self):
        self._tr = Translator()
        self._queue = pipeline.Queue()
        self._bench = bench.Bench()
        self._dropped = []
        self._vram = (0.0, None)
        self._window = None
        self._downloads = download.Downloader(store.load_config, store.save_config)
        self._live = live.Session()
        self._rl = {"running": False}  # 局部重听的状态（relisten_status 轮询）
        self._rl_runner = None
        self._overlay = None
        self._ov_hwnd = None  # 悬浮窗的窗口句柄和物理像素矩形，关掉时矩形存进设置 live.overlay_rect
        self._ov_rect = None
        self._url = ""

    # ---------- files ----------
    def pick_files(self):
        res = self._window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=True, file_types=(f"音视频文件 ({MEDIA_EXT})", "所有文件 (*.*)")
        )
        return self.probe(list(res or []))

    def probe(self, paths):
        cfg = store.load_config()
        ffprobe = str(Path(cfg["ffmpeg"]).with_name("ffprobe"))
        out = []
        for p in paths:
            if not os.path.isfile(p):  # 源文件被移走或删掉了
                continue
            r = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                capture_output=True, **platform.SUBPROCESS_KW,
            )
            try:
                dur = float(r.stdout.decode().strip())
            except ValueError:
                dur = 0
            out.append({"path": p, "name": Path(p).name, "duration": dur, "size": os.path.getsize(p)})
        return out

    # ---------- queue ----------
    def start(self, paths, lang, opt, formats, diarize=False, compare=False, terms="", mode="custom"):
        cfg = store.load_config()
        if self._bench.state["running"]:
            return {"error": "正在测速，结束后再开始转写"}
        if self._live.gpu_busy():
            return {"error": "正在用本机模型实时转写，结束后再开始转写（两边会抢显卡）"}
        if opt and cfg.get("proof_mode") != "agent" and not store.has_key():
            return {"error": f"AI 精度优化需要 {deepseek.label(cfg)} 的密钥，请先在设置里保存，或者改用复制给 Agent 的方式"}
        light = mode == "light"
        if light:
            if not models.light_model(cfg, True):
                return {"error": "轻量模式要用 Qwen3-ASR 0.6B 或 SenseVoiceSmall（没有显卡时用），请先在设置的「本地模型」里下载"}
            opt = compare = diarize = False
        if diarize and not Path(store.load_config()["moss_model"]).exists():
            return {"error": "找不到 MOSS 模型，请在设置里检查路径"}
        store.save_config({"lang": lang, "opt": opt, "compare": compare, "formats": formats, "diarize": diarize, "mode": mode})
        try:
            self._queue.start(paths, lang, opt, formats, diarize, compare, deepseek.clean_terms(terms), light=light)
        except RuntimeError as e:
            return {"error": str(e)}
        return {}

    def resume_job(self, jid):
        """历史页的「继续转写」：沿用这个任务目录里跑完的步骤，从没跑完的那一步开始；后面排着的文件接着转。"""
        if self._queue.state["running"]:
            return {"error": "已有任务正在运行，结束后再继续"}
        if self._bench.state["running"]:
            return {"error": "正在测速，结束后再继续"}
        job = store.load_job(jid)
        p = job.get("params")
        if not p or "written" in job:
            return {"error": "这个任务不能接着跑（旧版本建的或已经做完），可以点「重新转写」"}
        if not Path(job["source"]).is_file():
            return {"error": f"找不到源文件：{job['source']}"}
        if job.get("cli") and store.job_state(job) in ("queued", "running"):
            return {"error": "命令行正在跑这个任务，先在命令行里 cancel"}
        # 命令行后台进程留下的进度文件：桌面端接着跑时不用它判断状态（见 store.job_state）
        (store.JOBS / jid / "progress.json").unlink(missing_ok=True)
        cfg = store.load_config()
        opts = p.get("opts") or {}  # 命令行提交时的选项：字幕布局、输出文件夹、校对方式
        if opts.get("proof"):
            cfg["proof_engine"] = opts["proof"]
            engines.apply_proof(cfg)
        key = store.has_key(cfg.get("proof_key") or cfg.get("proof_provider"))
        if p["opt"] and cfg.get("proof_mode") != "agent" and not key:
            return {"error": f"AI 精度优化需要 {deepseek.label(cfg)} 的密钥，请先在设置里保存"}
        files = [job["source"]] + [f for f in p.get("rest", []) if Path(f).is_file()]
        try:
            self._queue.start(files, p["lang"], p["opt"], p["formats"], p["diarize"], p["compare"], p["terms"], resume=jid,
                              light=p.get("light", False), opts=opts)
        except RuntimeError as e:
            return {"error": str(e)}
        return {}

    # ---------- 词库：导入、保存、AI 生成 ----------
    def import_terms(self):
        """选一个或多个词库文件，按选择顺序首尾相连，返回 {"text", "files"}；取消返回 None。"""
        res = self._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=True, file_types=("词库文件 (*.txt)", "所有文件 (*.*)"))
        if not res:
            return None
        parts = []
        for p in res:
            raw = Path(p).read_bytes()
            for enc in ("utf-8-sig", "gbk"):  # 记事本旧版存的可能是 GBK
                try:
                    parts.append("\n".join(raw.decode(enc).splitlines()).strip())  # 统一成 \n 换行
                    break
                except UnicodeDecodeError:
                    continue
            else:
                return {"error": f"{Path(p).name} 不是文本文件，或者编码认不出来"}
        return {"text": "\n".join(x for x in parts if x), "files": [Path(p).name for p in res]}

    def save_export(self, name, content, b64=False):
        """实时纪要的导出：弹保存框存成文件。content 是文字（Markdown），b64 时是图片的 data URL（png / jpg）。"""
        ext = Path(name).suffix.lower()
        kinds = {".md": "Markdown (*.md)", ".png": "PNG 图片 (*.png)", ".jpg": "JPG 图片 (*.jpg)"}
        if ext not in kinds:
            return {"error": "不支持的格式"}
        res = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=re.sub(r'[\\/:*?"<>|]', "_", name), file_types=(kinds[ext],))
        if not res:
            return None
        path = res if isinstance(res, str) else res[0]
        if not path.lower().endswith(ext):
            path += ext
        if b64:
            import base64
            Path(path).write_bytes(base64.b64decode(str(content).split(",", 1)[-1]))
        else:
            Path(path).write_text(str(content), encoding="utf-8")
        return {"path": path}

    def save_terms(self, text):
        """把词库存成 txt（UTF-8，每行一个词），返回保存的路径；取消返回 None。"""
        res = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename="词库.txt", file_types=("词库文件 (*.txt)",))
        if not res:
            return None
        path = res if isinstance(res, str) else res[0]
        if not path.lower().endswith(".txt"):
            path += ".txt"
        Path(path).write_text("\n".join(deepseek.clean_terms(text)) + "\n", encoding="utf-8")
        return {"path": path}

    # ---------- 生成词库 ----------
    def terms_prompt(self, info):
        """复制给订阅制 Agent 的生成词库提示词。"""
        return deepseek.terms_prompt(info, agent=True)

    def make_terms(self, info):
        """用设置里的校对接口生成词库。"""
        cfg = store.load_config()
        key = store.get_key()
        if not key:
            return {"error": f"还没有保存 {deepseek.PROVIDERS.get(cfg.get('proof_provider'), ('校对 AI',))[0]} 的密钥，请先在设置里填写，或者复制提示词给 Agent"}
        try:
            with deepseek.Chat(cfg, key, 180) as chat:
                return {"terms": deepseek.make_terms(chat, info)}
        except Exception as e:
            return {"error": str(e)[:200]}

    # ---------- 订阅制 Agent：复制提示词、粘贴回复 ----------
    def agent_prompt(self):
        """正在等用户粘贴时，交给 Agent 的提示词。"""
        cur = self._queue.state.get("current") or {}
        a = cur.get("agent")
        if not a or not self._queue.agent_prompt:
            return None
        return {"k": a["k"], "step": a["step"], "prompt": self._queue.agent_prompt}

    def agent_submit(self, step, text):
        why = self._queue.agent_reply(step, text)
        return {"error": why} if why else {}

    def agent_skip(self):
        self._queue.agent_skip()

    def pause(self, paused):
        self._queue.set_paused(paused)

    def cancel(self):
        self._queue.stop()

    def status(self):
        s = dict(self._queue.state)
        s["paused"] = self._queue.paused
        s["vram"] = self._gpu_memory() if s["running"] else None
        s["dropped"], self._dropped = self._dropped, []
        s["translate"] = self.translate_status()  # 校对页的翻译进度，换到别的页也能提醒
        d = self._downloads.state  # 导航上的下载进度
        cur = d["current"]
        s["download"] = {"active": bool(cur or self._downloads.queue), "paused": d["paused"],
                         "pct": cur["done"] / cur["total"] * 100 if cur and cur["total"] else 0}
        return s

    def _gpu_memory(self):
        if not platform.IS_WIN:  # 苹果芯片是统一内存，没有单独的显存可查
            return None
        t, value = self._vram
        if time.time() - t > 2:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, **platform.SUBPROCESS_KW,
            )
            try:
                used, total = (int(x) for x in r.stdout.decode().split(","))
                value = f"{used / 1024:.1f} / {total / 1024:.0f} GB"
            except ValueError:
                value = None
            self._vram = (time.time(), value)
        return value

    # ---------- review ----------
    def jobs(self):
        return store.list_jobs()

    def delete_job(self, jid):
        c = self._queue.state.get("current") or {}
        if self._queue.state["running"] and c.get("id") == jid:
            return {"error": "这个任务正在运行，结束后才能删除"}
        j = store.load_job(jid)
        if j.get("cli") and store.job_state(j) in ("queued", "running"):
            return {"error": "命令行正在跑这个任务，先在命令行里 cancel"}
        store.delete_job(jid)
        return {}

    def rename_job(self, jid, name):
        c = self._queue.state.get("current") or {}
        if self._queue.state["running"] and c.get("id") == jid:
            return {"error": "这个任务正在运行，结束后才能改名"}
        try:
            name = store.rename_job(jid, name)
        except (ValueError, OSError) as e:
            return {"error": str(e)}
        # 源文件是用户自己的视频或音频、名字和新名字不一样时，前端问要不要一起改
        dst = store.source_rename_target(store.load_job(jid))
        return {"name": name, "source": store.load_job(jid).get("source", ""), "src_to": str(dst) if dst else ""}

    def rename_source(self, jid):
        """把源文件也改成任务的新名字（用户在改名后的提示里点了同意）。"""
        cur = (self._queue.state.get("current") or {}).get("id")
        if self._queue.state["running"] and cur:
            try:
                busy = store.load_job(cur).get("source") == store.load_job(jid).get("source")
            except (OSError, ValueError, KeyError):
                busy = False
            if busy:
                return {"error": "正在转写这个文件，结束后才能改源文件名"}
        try:
            return {"source": store.rename_source(jid)}
        except (ValueError, OSError) as e:
            return {"error": str(e)}

    def job(self, jid):
        j = store.load_job(jid)
        if lines.ensure(j):  # 旧任务，或者改了每条字数：按现在的字数拆好再给校对页
            store.save_job(j)
        peaks = store.JOBS / jid / "peaks.json"
        j["peaks"] = json.loads(peaks.read_text(encoding="utf-8")) if peaks.exists() else []
        j["token"] = TOKEN
        n = subtitles.line_max(j)
        for s in j["segments"]:  # 早先的任务，理由里还是 primary、moss 这些字段名
            s["why"] = deepseek.readable(s.get("why") or "")
            s["cut"] = subtitles.breaks(s, n)  # 导出时的拆分位置，只给校对页看，不存
        translate.annotate(j["segments"])  # 原文改过、需要重翻的句子（只给校对页看，不存）
        j["tr_target"] = translate.default_target(j)
        return j

    def cuts(self, jid):
        """改了文字以后校对页要刷新的标记：每句导出时的拆分位置 {句子编号: [下标, ...]}，和需要重翻的条目编号。"""
        j = store.load_job(jid)
        n = subtitles.line_max(j)
        translate.annotate(j["segments"])
        return {"cuts": {s["id"]: subtitles.breaks(s, n) for s in j["segments"]},
                "stale": [s["id"] for s in j["segments"] if s.get("tr_stale")]}

    # ---------- 局部重听（core/relisten.py，issue #24） ----------
    def relisten_models(self):
        """能用来重听的模型（本机装好的、填了密钥的云端），和默认前后多听几秒。"""
        return {"models": relisten.choices(store.load_config()), "pad": relisten.PAD, "pad_max": relisten.PAD_MAX}

    def relisten_start(self, jid, ids=None, a=None, b=None, model="qwen", pad=relisten.PAD):
        """开始重听：ids 是相邻的几条字幕的编号，或者 a、b 是起止时间（秒）。在后台线程里跑，进度用 relisten_status 取。"""
        if self._rl.get("running"):
            return {"error": "正在重听，等这次结束再开始"}
        cur = (self._queue.state.get("current") or {}).get("id")
        if self._queue.state["running"] and cur == jid:
            return {"error": "这个任务还在转写，跑完再重听"}
        cfg = store.load_config()
        job = store.load_job(jid)
        try:
            rng = relisten.plan(job, ids, a, b)
        except ValueError as e:
            return {"error": str(e)}
        gpu = model in relisten.LOCAL and model != "sensevoice"  # 云端和 SenseVoice（纯 CPU）不占显卡
        if gpu:
            if self._queue.state["running"]:
                return {"error": "正在转写别的文件，结束后再用本机模型重听（两边会抢显卡）；也可以选云端模型"}
            if self._live.gpu_busy() or self._bench.state["running"]:
                return {"error": "正在实时转写或测速，结束后再用本机模型重听；也可以选云端模型"}
            if not store.GPU.acquire("桌面端重听"):
                return {"error": f"{store.GPU.other() or '另一个程序'}正在用显卡，结束后再重听；也可以选云端模型"}
        runner = self._rl_runner = relisten.Runner()
        self._rl = {"running": True, "jid": jid, "range": rng, "model": model, "label": relisten.label(model), "error": None,
                    "cand": None, "started": time.time()}

        def work():
            try:
                got = runner.run(cfg, job, model, rng["a"], rng["b"], pad)
                j = store.load_job(jid)  # 识别期间用户可能改过别的条目：读最新的再存
                cand = relisten.add(j, rng, model, got)
                store.save_job(j)
                self._rl["cand"] = relisten.view(j, cand)
            except relisten.Cancelled:
                self._rl["error"] = None
                self._rl["cancelled"] = True
            except Exception as e:  # 显示在校对页；原稿不受影响
                self._rl["error"] = str(e)[:300]
            finally:
                if gpu:
                    store.GPU.release()
                self._rl["running"] = False
        threading.Thread(target=work, daemon=True).start()
        return {"range": rng}

    def relisten_status(self):
        return dict(self._rl)

    def relisten_cancel(self):
        if self._rl_runner:
            self._rl_runner.cancel()

    def relisten_list(self, jid):
        j = store.load_job(jid)
        return [relisten.view(j, c) for c in j.get("relisten") or []]

    def relisten_apply(self, jid, cid):
        """采用一条重听结果：只改选中范围里的几条。返回值和 merge_segments 一样（撤销时 replace_segments 换回去）。"""
        if self._tr.state.get("running"):
            return {"error": "正在翻译，等翻完再采用"}
        j = store.load_job(jid)
        try:
            r = relisten.apply(j, cid)
        except ValueError as e:
            return {"error": str(e)}
        store.save_job(j)
        segs = j["segments"]
        return r | {"sel": segs[r["index"]]["id"] if r["index"] < len(segs) else None}

    def relisten_discard(self, jid, cid, delete=False):
        """保留原稿（这条候选标成不用）；delete 时从列表里删掉。"""
        j = store.load_job(jid)
        try:
            (relisten.remove if delete else relisten.discard)(j, cid)
        except ValueError as e:
            return {"error": str(e)}
        store.save_job(j)
        return {}

    def relisten_reopen(self, jid, cid):
        """撤销采用后，把候选的状态改回「新」，可以再采用一次。"""
        j = store.load_job(jid)
        try:
            c = relisten.find(j, cid)
        except ValueError:
            return {}
        c["state"] = "new"
        c.pop("applied", None)
        store.save_job(j)
        return {}

    # ---------- 翻译 ----------
    def translate_start(self, jid, target, only="new", ids=None, engine=None):
        """开始翻译。only：new 没翻过的和需要重翻的、stale 只要需要重翻的、all 全部重翻；ids 时只翻这几条所在的句子。"""
        if target not in translate.TARGETS:
            return {"error": "只能翻成中文、日语或中日互译"}
        why = self._tr.start(jid, target, only, ids, engine)
        return {"error": why} if why else {}

    def translate_status(self):
        s = dict(self._tr.state)
        if s.get("agent"):
            s["agent"] = dict(s["agent"])
        return s

    def translate_prompt(self):
        """走 Agent 时，交给 Agent 的翻译提示词。"""
        a = self._tr.state.get("agent")
        return {"k": a["k"], "prompt": self._tr.prompt} if a and self._tr.prompt else None

    def translate_submit(self, text):
        why = self._tr.submit(text)
        return {"error": why} if why else {}

    def translate_cancel(self):
        self._tr.stop()

    def set_translation(self, jid, seg_id, text):
        """用户改了一条的译文。返回这一句各条新的译文字段。"""
        j = store.load_job(jid)
        out = []
        for g in translate.groups(j["segments"]):
            if any(s["id"] == seg_id for s in g):
                translate.edit(g, seg_id, text.strip())
                out = [{k: s.get(k) for k in ("id", "tr", "tr_by", "tr_st", "tr_why", "tr_whole")} for s in g]
        store.save_job(j)
        return out

    def set_tr_options(self, jid, changes):
        """导出选项：tr_export（orig / both / tr）、tr_top（原文在上 orig / 译文在上 tr）、ASS 译文字号 tr_size 和颜色 tr_color。"""
        j = store.load_job(jid)
        ok = {"tr_export": ("orig", "both", "tr"), "tr_top": ("orig", "tr")}
        for k, v in changes.items():
            if k in ok and v in ok[k]:
                j[k] = v
            elif k == "tr_size":
                j[k] = min(120, max(16, int(v)))
            elif k == "tr_color" and re.fullmatch(r"#[0-9a-fA-F]{6}", str(v)):
                j[k] = v
        store.save_job(j)

    def set_tr_key(self, appid, secret):
        """保存百度翻译的 APP ID 和密钥（DPAPI 加密）。"""
        appid, secret = str(appid).strip(), str(secret).strip()
        if not appid or not secret:
            return {"error": "APP ID 和密钥都要填"}
        if not appid.isdigit():  # 常见的填错：把「API Key管理」里的 Key 当成了 APP ID
            return {"error": "APP ID 是一串数字（像 2015063000000001），在百度翻译开放平台「管理控制台 → 开发者信息」页，"
                             "和密钥在一起；「API Key管理」页的 Key 不是 APP ID"}
        store.set_key(appid + "\n" + secret, TR_KEY)
        return {}

    def set_llm_key(self, provider, key):
        """保存免费大模型服务商的 API 密钥（DPAPI 加密；和校对 AI 选同一家时共用一个）。"""
        if provider not in translate.FREE_LLM or not str(key).strip():
            return {"error": "请先粘贴 API 密钥"}
        store.set_key(str(key), provider)
        return {}

    def delete_llm_key(self, provider):
        if provider in translate.FREE_LLM:
            store.delete_key(provider)

    def llm_models(self):
        """免费大模型服务商能用的模型，给设置页挑。"""
        lc = llm_cfg(store.load_config())
        key = store.get_key(lc["proof_provider"])
        if not key:
            return {"error": "还没有保存密钥"}
        try:
            return {"models": deepseek.test(lc, key)}
        except Exception as e:
            return {"error": str(e)[:200]}

    def delete_tr_key(self):
        store.delete_key(TR_KEY)

    def update_text(self, jid, seg_id, text):
        """用户改了一条字幕的文字（手动填写或采用某个模型的写法）。不管原来是什么状态，改过就算用户确认过，返回新的状态。"""
        j = store.load_job(jid)
        status = None
        for s in j["segments"]:
            if s["id"] == seg_id:
                if s.get("text") != text:
                    s["status"] = "keep"
                s["text"] = text
                status = s.get("status")
        store.save_job(j)
        return status

    def confirm_segment(self, jid, seg_id):
        """文字不用改，用户直接确认（存疑、已修正、初稿、一致都可以）。"""
        j = store.load_job(jid)
        for s in j["segments"]:
            if s["id"] == seg_id:
                s["status"] = "keep"
        store.save_job(j)

    def set_times(self, jid, seg_id, a, b):
        """改一条字幕的入点和出点（秒）。夹在前后两条之间、至少 MIN_LEN 秒长，返回实际保存的时间。"""
        j = store.load_job(jid)
        segs = j["segments"]
        i = next(i for i, s in enumerate(segs) if s["id"] == seg_id)
        lo = segs[i - 1]["b"] if i else 0.0
        hi = segs[i + 1]["a"] if i + 1 < len(segs) else (j.get("duration") or 1e9)
        a = round(min(max(float(a), lo), hi - MIN_LEN), 3)
        b = round(min(max(float(b), a + MIN_LEN), hi), 3)
        segs[i]["a"], segs[i]["b"] = a, b
        store.save_job(j)
        return {"a": a, "b": b}

    def delete_segment(self, jid, seg_id):
        """删掉一条字幕，返回它和原来的位置，供撤销。"""
        j = store.load_job(jid)
        i = next(i for i, s in enumerate(j["segments"]) if s["id"] == seg_id)
        seg = j["segments"].pop(i)
        store.save_job(j)
        return {"seg": seg, "index": i}

    def restore_segment(self, jid, seg, index):
        """撤销删除：把字幕放回原来的位置。"""
        j = store.load_job(jid)
        if not any(s["id"] == seg["id"] for s in j["segments"]):
            j["segments"].insert(min(index, len(j["segments"])), seg)
            store.save_job(j)

    # 撤销时能改回去的字段（restore_fields）
    UNDO_FIELDS = ("text", "status", "a", "b", "speaker", "tr", "tr_by", "tr_st", "tr_why", "tr_whole", "tr_src")

    def restore_fields(self, jid, items, speakers=None):
        """撤销：把几条字幕的字段改回修改前的样子。items 是 [{id, 字段: 旧值}]，旧值 None 表示原来没有这个字段；
        speakers 给了时说话人名单也换回去（撤销改名、合并说话人）。"""
        j = store.load_job(jid)
        by = {s["id"]: s for s in j["segments"]}
        for it in items:
            s = by.get(it.get("id"))
            if not s:
                continue
            for k in self.UNDO_FIELDS:
                if k in it:
                    if it[k] is None:
                        s.pop(k, None)
                    else:
                        s[k] = it[k]
        if speakers is not None:
            j["speakers"] = dict(speakers)
        store.save_job(j)

    def merge_segments(self, jid, seg_id):
        """把这一条和下一条合成一条（两句并成一句）。返回撤销要用的 {index, count, old, ids}，出错时 {error}。"""
        return self._regroup(jid, seg_id, lambda segs, i: lines.join(segs, i))

    def split_segment(self, jid, seg_id, pos):
        """在这一条文字的第 pos 个字前面拆成两条（这句话在这里断成两句）。返回值和 merge_segments 一样。"""
        return self._regroup(jid, seg_id, lambda segs, i: lines.cut(segs, i, int(pos)))

    def _regroup(self, jid, seg_id, fn):
        if self._tr.state.get("running"):
            return {"error": "正在翻译，等翻完再改断句"}
        j = store.load_job(jid)
        segs = j["segments"]
        ids = [s["id"] for s in segs]
        i = next((i for i, s in enumerate(segs) if s["id"] == seg_id), None)
        if i is None:
            return {"error": "找不到这一条"}
        try:
            at, old, new = fn(segs, i)
        except ValueError as e:
            return {"error": str(e)}
        store.save_job(j)
        return {"index": at, "count": len(new), "old": old, "ids": ids, "sel": i + 1}  # 合并后的那条、拆开后的前一条（编号就是位置）

    def replace_segments(self, jid, index, count, segs, ids=None):
        """撤销合并、拆分：把 segments[index:index+count] 换回原来那几条；ids 给了且条数对得上时，整个任务的编号也换回去。"""
        j = store.load_job(jid)
        j["segments"][index:index + count] = [{k: v for k, v in s.items() if k not in ("cut", "tr_stale")} for s in segs]
        if ids and len(ids) == len(j["segments"]):
            for s, n in zip(j["segments"], ids):
                s["id"] = n
        store.save_job(j)

    def replace_all(self, jid, find, repl):
        j = store.load_job(jid)
        n = 0
        for s in j["segments"]:
            n += s["text"].count(find)
            s["text"] = s["text"].replace(find, repl)
        store.save_job(j)
        return n

    def set_speaker(self, jid, seg_id, speaker):
        """speaker is a known id, "" for nobody, or "+" for someone new."""
        j = store.load_job(jid)
        if speaker == "+":
            speaker = str(max(map(int, j["speakers"]), default=0) + 1)
            j["speakers"][speaker] = f"说话人{speaker}"
        for s in j["segments"]:
            if s["id"] == seg_id:
                s["speaker"] = speaker
        store.save_job(j)

    def rename_speaker(self, jid, speaker, name):
        """Giving someone a name already in use merges the two."""
        name = name.strip()
        j = store.load_job(jid)
        if not name or speaker not in j["speakers"]:
            return
        same = next((k for k, v in j["speakers"].items() if v == name and k != speaker), None)
        if same:
            del j["speakers"][speaker]
            for s in j["segments"]:
                if s.get("speaker") == speaker:
                    s["speaker"] = same
        else:
            j["speakers"][speaker] = name
        store.save_job(j)

    def set_speaker_tags(self, jid, on):
        j = store.load_job(jid)
        j["speaker_tags"] = on
        store.save_job(j)

    def set_no_punct(self, jid, on):
        j = store.load_job(jid)
        j["no_punct"] = bool(on)
        store.save_job(j)

    def set_line_max(self, jid, kind, zh=None, ja=None):
        """每条字幕的字数（wide 横屏 / tall 竖屏 / full 不限 / custom 自定义，这时 zh、ja 是中文和日语每条最多几个字）。

        校对页随后重新打开任务时按新字数重新拆。也记进设置，下次新建的任务沿用。
        """
        if kind not in subtitles.LINE_MAX and kind != "custom":
            return
        j = store.load_job(jid)
        j["line_max"] = kind
        change = {"line_max": kind}
        if kind == "custom":
            cfg = store.load_config()  # 没给数时沿用任务里的，任务里也没有就用设置里上次的
            base = subtitles.custom_limits({k: v if v is not None else (j.get(k) or cfg.get(k)) for k, v in (("line_zh", zh), ("line_ja", ja))})
            j["line_zh"], j["line_ja"] = change["line_zh"], change["line_ja"] = base
        store.save_job(j)
        store.save_config(change)

    def export(self, jid, formats, content=None):
        j = store.load_job(jid)
        try:
            written = subtitles.export(j, formats, content)
        except OSError as e:  # 源文件旁边和备用文件夹都写不进去
            return {"error": f"字幕写不进去：{e.strerror or e}"}
        store.save_job(j)
        return written

    def reveal(self, path):
        if not Path(path).exists():
            return {"error": "找不到这个文件，可能已经移走或删除"}
        platform.reveal(path)
        return {}

    def open_url(self, url):
        """用系统默认浏览器打开外部链接（教程里的官方页面）。只放行 https，防止页面里混进 file:、javascript: 之类的地址。"""
        url = str(url or "")
        if not open_ok(url):
            return {"error": "只能打开 https 开头的网址"}
        platform.open_url(url)
        return {}

    # ---------- settings ----------
    def config(self):
        cfg = store.load_config()
        cfg["has_key"] = store.has_key()
        cfg["providers"] = [{"key": k, "label": v[0], "url": v[1], "has_key": store.has_key(k)} for k, v in deepseek.PROVIDERS.items()]
        cfg["version"] = VERSION
        cfg["backups_active"] = {lang: [models.MODELS[k]["short"] for k in models.backups_for(cfg, lang)] for lang in ("zh", "ja")}
        cfg["backups_keys"] = {lang: list(models.backups_for(cfg, lang)) for lang in ("zh", "ja")}
        # 校对页逐句列出的备用模型：字段名和显示名（parakeet 是旧任务里才有的）
        cfg["backup_names"] = [[k, models.MODELS[k]["short"]] for k in models.BACKUPS] + [["parakeet", "Parakeet"]]  # 估算用时按这些键查速度
        cfg["light_ok"] = bool(models.light_model(cfg, True))
        cfg["has_tr_key"] = store.has_key(TR_KEY)
        cfg["tr_engines"] = translate.ENGINES
        cfg["free_llm"] = [{"key": k, "label": deepseek.PROVIDERS[k][0], "model": m, "has_key": store.has_key(k)}
                           for k, m in translate.FREE_LLM.items()]
        # 设置页「API 接口」的接口列表，以及各处选择框能选的（接口、免费大模型、免费翻译接口、Agent）
        # shared：和它共用同一个密钥文件的接口有几个（含自己），删密钥前提醒会一起失效
        names = [engines.key_name(a) for a in cfg["apis"]]
        cfg["apis"] = [dict(a, has_key=store.has_key(engines.key_name(a)), label=engines.api_label(a), default_model=engines.DEFAULT_MODEL.get(a.get("provider"), ""),
                            shared=names.count(engines.key_name(a))) for a in cfg["apis"]]
        cfg["choices"] = engines.choices(cfg, mt=True, agent=True)
        cfg["has_ms_key"] = store.has_key(engines.MS_KEY)
        return cfg

    # ---------- 校对 AI 的接口列表（core/engines.py） ----------
    def api_save(self, a):
        """新加或修改一个服务商接口。服务商没选时按地址认；地址没填时用服务商预置的。返回新的接口列表。"""
        cfg = store.load_config()
        apis = [dict(x) for x in cfg["apis"]]
        a = {k: str((a or {}).get(k) or "").strip() for k in ("id", "name", "provider", "url", "model", "think")}
        if a["think"] not in engines.THINK:
            a["think"] = ""
        if not a["provider"] or a["provider"] not in deepseek.PROVIDERS:
            a["provider"] = engines.guess_provider(a["url"])
        if not a["url"]:
            a["url"] = deepseek.PROVIDERS[a["provider"]][1]
        if not a["url"]:
            return {"error": "自定义接口要填接口地址"}
        old = next((x for x in apis if x["id"] == a["id"]), None)
        if old:
            old.update({k: v for k, v in a.items() if k != "id"})
        else:
            a["id"] = engines.new_id()
            apis.append(a)
        store.save_config({"apis": apis})
        return {"id": a["id"], "apis": self.config()["apis"]}

    def api_delete(self, aid):
        cfg = store.load_config()
        apis = [x for x in cfg["apis"] if x["id"] != aid]
        if not apis:
            return {"error": "至少留一个接口"}
        changes = {"apis": apis}
        if cfg.get("proof_engine") == "api:" + aid:  # 校对正用着它：换成剩下的第一个
            changes["proof_engine"] = "api:" + apis[0]["id"]
        store.save_config(changes)
        return {}

    def api_key(self, aid, key):
        """保存某个接口的密钥（同一家服务商的几个接口共用）。aid 是 free:<服务商> 时存免费大模型的。"""
        cfg = store.load_config()
        f = engines.find(cfg, aid if ":" in aid else "api:" + aid)
        if f is None:
            return {"error": "接口不存在"}
        if not str(key or "").strip():
            return {"error": "请先粘贴 API 密钥"}
        store.set_key(str(key), f["key"])
        return {}

    def api_key_delete(self, aid):
        cfg = store.load_config()
        f = engines.find(cfg, aid if ":" in aid else "api:" + aid)
        if f:
            store.delete_key(f["key"])

    def api_models(self, aid):
        """这个接口能用的模型列表。"""
        cfg = store.load_config()
        eid = aid if ":" in aid else "api:" + aid
        f = engines.find(cfg, eid)
        key = f and store.get_key(f["key"])
        if not key:
            return {"error": "还没有保存密钥"}
        try:
            return {"models": deepseek.test(engines.chat_cfg(cfg, eid), key)}
        except Exception as e:
            return {"error": str(e)[:200]}

    def set_ms_key(self, key, region):
        if not str(key or "").strip():
            return {"error": "请先粘贴密钥"}
        store.set_key(str(key).strip() + "\n" + str(region or "").strip(), engines.MS_KEY)
        return {}

    def delete_ms_key(self):
        store.delete_key(engines.MS_KEY)

    def save_config(self, changes):
        store.save_config(changes)

    def set_provider(self, provider):
        """换校对接口：接口地址换成预置的（自定义的保留原来填的），模型等拉到列表后再选。"""
        if provider not in deepseek.PROVIDERS:
            return {"error": "不认识这个接口"}
        url = deepseek.PROVIDERS[provider][1]
        changes = {"proof_provider": provider}
        if url:
            changes["proof_url"] = url
        elif store.load_config()["proof_provider"] != "custom":
            changes["proof_url"] = ""
        store.save_config(changes)
        return {}

    def set_key(self, key):
        store.set_key(key)

    def delete_key(self):
        store.delete_key()

    def list_models(self):
        """当前接口能用的模型，给设置页的下拉框。"""
        key = store.get_key()
        if not key:
            return {"error": "还没有保存密钥"}
        try:
            return {"models": deepseek.test(store.load_config(), key)}
        except Exception as e:
            return {"error": str(e)[:200]}

    test_key = list_models

    def models(self):
        """Every model, with its files and whether they are found, for the settings page."""
        cfg = store.load_config()
        picked = cfg.get("backups") or models.DEFAULT_BACKUPS
        return [{
            "name": name, "label": m["label"], "role": m["role"], "desc": m["desc"], "langs": list(m.get("langs", ())),
            "files": [{"key": k, "path": cfg[k], "ok": Path(cfg[k]).is_file()} for k in m["files"]],
            "installed": models.installed(cfg, name),
            "size": sum(f["size"] for k, f in m["files"].items() if not Path(cfg[k]).is_file()),
            "use": [lang for lang in m.get("langs", ()) if name in picked.get(lang, [])],
            "cloud": bool(m.get("cloud")),
            "backup": name in models.BACKUPS,  # 能按语言勾选当备用模型（SenseVoice 是轻量模型，也能当备用）
            "short": m.get("short", m["label"]),
            "provider": cloud_asr.SERVICES[m["cloud"]][0] if m.get("cloud") else "",  # 云端转写是哪家服务商，教程按它打开
        } for name, m in models.MODELS.items()]

    def cloud_key(self, name, key):
        """保存云端转写的密钥（和同一家服务商的校对接口共用一个密钥文件）。"""
        if name not in cloud_asr.SERVICES:
            return {"error": "没有这个云端模型"}
        if not str(key or "").strip():
            return {"error": "请先粘贴 API 密钥"}
        store.set_key(str(key).strip(), cloud_asr.SERVICES[name][0])
        return {}

    def cloud_key_delete(self, name):
        if name in cloud_asr.SERVICES:
            store.delete_key(cloud_asr.SERVICES[name][0])
        return {}

    def sources(self):
        return [{"key": k, "label": v} for k, v in models.SOURCES.items()]

    def runtime_sources(self):
        return [{"key": k, "label": v} for k, v in models.RUNTIME_SOURCES.items()]

    def download_model(self, name, source):
        """排队下载一个模型缺的文件。"""
        return self._downloads.add(name, source)

    def cancel_download(self, name=None):
        """name 为空时全部取消，否则只取消这一项。"""
        self._downloads.cancel(name)
        return self._downloads.status()

    def pause_download(self):
        self._downloads.pause()
        return self._downloads.status()

    def resume_download(self):
        self._downloads.resume()
        return self._downloads.status()

    def download_status(self):
        return self._downloads.status()

    def set_backup(self, name, lang, on):
        """Turns a backup model on or off for sentences in one language."""
        cfg = store.load_config()
        picked = {k: list(v) for k, v in (cfg.get("backups") or models.DEFAULT_BACKUPS).items()}
        now = [k for k in picked.get(lang, []) if k != name] + ([name] if on else [])
        picked[lang] = [k for k in models.BACKUPS if k in now]
        store.save_config({"backups": picked})
        return picked

    def check_models(self):
        cfg = store.load_config()
        rts = {k: runtime.installed(cfg, k) for k in models.RUNTIMES}
        want = cfg["gpu_backend"]
        return {name: models.installed(cfg, name) for name in models.MODELS} | {
            "runtime": any(rts.values()) if want == "auto" else rts.get(want, False), "runtimes": rts}

    def runtime_check(self):
        """设置页的「检测运行环境」：每个已安装的运行库能不能用、看到哪些显卡，以及自动模式会选哪个。"""
        cfg = store.load_config()
        rows = []
        for k, r in models.RUNTIMES.items():
            if not runtime.installed(cfg, k):
                rows.append({"key": k, "label": r["short"], "state": "没有安装"})
                continue
            got = runtime.check(cfg, k)
            devs = runtime.diagnose(runtime.exe(cfg, k))["devices"]
            rows.append({"key": k, "label": r["short"], "state": got["label"] if isinstance(got, dict) else got,
                         "ok": isinstance(got, dict),
                         "devices": [f"{i}：{d['desc']}（{d['total'] / 1024:.0f} GB）" for i, d in enumerate(devs)]})
        try:
            chosen = runtime.describe(runtime.pick(cfg))
        except RuntimeError as e:
            chosen = str(e)
        return {"rows": rows, "chosen": chosen}

    def bench_start(self, model="qwen"):
        """设置页的「测试并选择最快后端」。转写时不能测，两边会抢显卡。"""
        if self._queue.state["running"] or self._live.gpu_busy():
            return {"error": "有任务正在转写，结束后再测速"}
        return self._bench.start(model)

    def bench_status(self):
        s = self._bench.status()
        cfg = store.load_config()
        b = cfg.get("bench") or {}
        s["saved"] = b if b else None
        s["valid"] = bool(b) and bench.fastest(cfg, b.get("model", "qwen")) is not None
        return s

    # ---------- 实时转写（core/live.py） ----------
    def live_devices(self):
        if not platform.IS_WIN:
            return {"mic": [], "loop": [], "error": "Mac 版暂时还不支持实时转写"}
        try:
            return live.devices()
        except Exception as e:  # 没装录音库、或者音频服务出错
            return {"mic": [], "loop": [], "error": f"读不到录音设备：{e}"}

    def live_start(self, sources, lang, terms="", engine="local", info="", dual=False):
        """engine 是识别引擎：local（本机 Qwen，占显卡）或云端（live_cloud.ENGINES，不占显卡，可以和文件转写同时跑）。"""
        if not platform.IS_WIN:
            return {"error": "Mac 版暂时还不支持实时转写（录音和悬浮字幕在做），请先用文件转写"}
        gpu = engine == "local" or dual  # 云端加本机对照也要用显卡
        if gpu and self._queue.state["running"]:
            return {"error": "有任务正在转写，结束后再开始实时转写（两边会抢显卡）；也可以改用云端识别" + ("、关掉本机对照" if dual else "")}
        if gpu and self._bench.state["running"]:
            return {"error": "正在测速，结束后再开始实时转写"}
        store.save_config({"live": store.load_config().get("live", {}) | {"sources": sources, "lang": lang, "engine": engine, "info": info or "", "dual": bool(dual)}})
        try:
            self._live.start([int(x) for x in sources], lang, deepseek.clean_terms(terms), engine=engine, info=info or "", dual=bool(dual))
        except RuntimeError as e:
            return {"error": str(e)}
        return {}

    def live_stop(self):
        self._live.stop()

    def live_load(self, jid):
        """历史页「在实时页查看」：把这次实时转写的文字稿、纪要、导图、背景信息和词库放回实时页。"""
        try:
            return self._live.load(jid)
        except RuntimeError as e:
            return {"error": str(e)}

    def live_info(self, info):
        """改背景信息（谁的直播、标题、出场的人），转写中改了下一次请求就用。"""
        self._live.info = info or ""
        store.save_config({"live": store.load_config().get("live", {}) | {"info": info or ""}})
        return {"ok": True}

    def live_make_terms(self, info, lang):
        """按背景信息让 AI 生成词库：用实时的定稿 AI（没有就用纪要的、快的那层的 AI），都没选时用校对 AI。"""
        cfg = store.load_config()
        if not (info or "").strip():
            return {"error": "先在背景信息里写上是谁的直播、标题、会出现的人"}
        c = live_ai.conf(cfg)
        eid = c.get("acc") or c.get("sum_eng") or (c.get("fast") if c.get("fast") not in engines.MT else "") or cfg.get("proof_engine") or ""
        if not eid or eid == "agent":
            return {"error": "还没有能用的 AI：在右侧实时 AI 里选一个定稿用的 AI，或者在设置里加一个接口"}
        try:
            with engines.make_chat(cfg, eid, 180) as chat:
                return {"terms": deepseek.make_terms(chat, {"topic": info, "field": "", "people": "", "lang": lang, "files": []})}
        except Exception as e:
            return {"error": str(e)[:200]}

    def live_sources(self, sources):
        """转写中换音源（勾选麦克风 / 系统声音、换设备）。"""
        try:
            self._live.set_sources([int(x) for x in sources])
        except RuntimeError as e:
            return {"error": str(e)}
        store.save_config({"live": store.load_config().get("live", {}) | {"sources": sources}})
        return {"ok": True}

    def live_status(self, since=0, rev=None, srev=None):
        return self._live.status(since, rev, srev)

    def live_caption(self):
        """悬浮窗要显示的：定下来的句子（只追加，不再变）最近几条和译文（最多 3 条，显示几条看样式里的 lines）、
        还没定下来的那句加草稿（最下面一行灰色显示），以及样式。"""
        s, ai = self._live.state, self._live.ai
        tr_on = bool(ai and ai.conf.get("tr") in live_ai.TR_LANGS and ai.conf.get("fast"))
        # trp：译文还在路上，悬浮窗先留出译文那一行的位置，译文到了不会把整块往上顶
        return {"items": [{"text": x["text"], "tr": x.get("tr", "") if x.get("tr_src") == x["text"] else "",
                           "trp": tr_on and x.get("tr_src") != x["text"] and x.get("tr_try", 0) < 2}
                          for x in s.get("cap", [])[-8:]],  # 悬浮窗按自己的高度挑能放下的几句
                "open": self._live.open_text(), "phase": s["phase"], "style": live.style(store.load_config())}

    def live_ai_get(self):
        """实时 AI 的设置，以及能选哪些服务（设置里加的接口、免费大模型、免费翻译接口）、密钥齐不齐。"""
        cfg = store.load_config()
        asr = [{"id": "local", "label": "本机 Qwen", "note": "免费，不联网", "ready": True}] + [
            {"id": k, "label": e["short"], "note": "云端，" + e["price"], "ready": live_cloud.ready(k)}
            for k, e in live_cloud.ENGINES.items()]
        return {"conf": live_ai.conf(cfg), "choices": engines.choices(cfg, mt=True), "langs": live_ai.TR_LANGS,
                "asr": asr, "engine": (cfg.get("live") or {}).get("engine", "local"), "qwen": models.installed(cfg, "qwen"),
                "tones": {k: v[0] for k, v in live_ai.TONES.items()}}

    def live_ai_set(self, changes):
        cfg = store.load_config()
        c = live_ai.conf(cfg) | {k: v for k, v in (changes or {}).items() if k in live_ai.CONF}
        store.save_config({"live": cfg.get("live", {}) | {"ai": c}})
        self._live.set_ai(c)
        return self.live_ai_get()

    def live_style(self, changes):
        cfg = store.load_config()
        st = live.style(cfg) | {k: v for k, v in changes.items() if k in live.STYLE}
        store.save_config({"live": cfg.get("live", {}) | {"style": st}})
        return st

    def live_overlay(self, on):
        """打开或关掉置顶的字幕悬浮窗。"""
        if not on:
            if self._overlay:
                w, self._overlay = self._overlay, None
                self._overlay_track()
                self._save_geom()
                w.destroy()
            return False
        if self._overlay:
            return True
        if not platform.IS_WIN:  # 悬浮窗的摆放和拖动用的是 Win32 API（core/winpos.py），Mac 版还没做
            return False
        # 窗口一出现就按物理像素摆到该放的地方（core/winpos.py：混合缩放的多屏下 pywebview 的坐标换算会把窗口放到屏幕外）。
        # 不能用 hidden=True 建：pywebview 的透明窗口靠“先显示再隐藏、开始加载时再显示”这套流程，隐藏着建会丢掉透明，
        # 变成一整块灰底、圆角外露白边。
        # easy_drag 关掉：拖动和改大小都由页面在按下鼠标时调 live_overlay_grab，由 core/winpos.drag 跟着光标挪窗口
        self._ov_hwnd = None
        self._overlay = webview.create_window("实时字幕", self._url + "overlay.html", js_api=self, width=winpos.SIZE[0],
                                              height=winpos.SIZE[1], on_top=True, frameless=True, easy_drag=False,
                                              transparent=True, background_color="#000000", min_size=OVERLAY_MIN)
        ev = self._overlay.events
        ev.shown += self._overlay_loaded
        ev.loaded += self._overlay_loaded
        ev.moved += self._overlay_track
        ev.resized += self._overlay_track
        ev.closed += self._overlay_closed
        return True

    def _overlay_loaded(self):
        """窗口出现（shown）或页面加载完（loaded）时摆位置，哪个先到用哪个，只摆一次。"""
        w = self._overlay
        if not w or self._ov_hwnd or not w.native:
            return
        self._ov_hwnd = w.native.Handle.ToInt32()
        saved = (store.load_config().get("live") or {}).get("overlay_rect")
        self._ov_rect = winpos.place(saved, winpos.monitors())
        winpos.set_rect(self._ov_hwnd, self._ov_rect)

    def _overlay_track(self, *_):
        """移动或改大小后记下窗口的物理像素矩形，关掉时存进设置。"""
        if self._ov_hwnd:
            self._ov_rect = winpos.get_rect(self._ov_hwnd)

    def _save_geom(self):
        if self._ov_hwnd and self._ov_rect:
            store.save_config({"live": store.load_config().get("live", {}) | {"overlay_rect": list(self._ov_rect)}})

    def _overlay_closed(self):
        if self._overlay:  # 用户在悬浮窗上点了 ×
            self._overlay = None
            self._save_geom()

    _drag_user32 = None  # 检查脚本换成假的光标和按键

    def live_overlay_grab(self, kind="move"):
        """悬浮窗上按下鼠标时调（move：字幕区，size：右下角手柄）：由 winpos.drag 跟着鼠标挪或改大小，松手后才返回。
        改完大小重新变透明（winpos.reshow）。"""
        if not (self._overlay and self._ov_hwnd) or kind not in winpos.HT:
            return False
        moved, crossed = winpos.drag(self._ov_hwnd, kind, OVERLAY_MIN, user32=self._drag_user32)
        if moved and (kind == "size" or crossed):  # 改过大小、跨过显示器（缩放变了要重画）后透明窗口会变灰，重新显示一次
            winpos.reshow(self._ov_hwnd)
        self._overlay_track()
        return True

    def live_overlay_size(self, width, height):
        """悬浮窗右下角手柄拖动时调：按左上角不动改大小。"""
        if self._overlay:
            self._overlay.resize(max(OVERLAY_MIN[0], int(width)), max(OVERLAY_MIN[1], int(height)))

    def live_overlay_size_done(self):
        """悬浮窗改完大小（手柄松开、自动拉高之后）调：重新变透明（winpos.reshow）。"""
        if self._overlay and self._ov_hwnd:
            winpos.reshow(self._ov_hwnd)
            self._overlay_track()
        return True

    def setup_info(self):
        """首次运行引导页要的信息：显卡、各个运行库、必装模型是否就绪。"""
        cfg = store.load_config()
        gpu = runtime.nvidia()
        avx2 = runtime.has_avx2()
        if gpu:
            gpu["cuda13"] = runtime.driver_major(gpu) >= models.RUNTIMES["cuda"]["min_driver"]
            gpu["cuda12"] = runtime.driver_major(gpu) >= models.RUNTIMES["cuda12"]["min_driver"]
        runtimes = [{"key": k, "label": r["label"], "desc": r["desc"], "size": r["file"]["size"],
                     "installed": runtime.installed(cfg, k)} for k, r in models.RUNTIMES.items()]
        # 必装模型跟着本机主模型走：SenseVoice 只要它自己（运行库照样要，人声检测用它）
        main = cfg.get("asr_main", "qwen")
        need = ["sensevoice"] if main == "sensevoice" else [m for m in models.MODELS if models.MODELS[m]["role"] == "main"]
        return {"gpu": gpu, "avx2": avx2, "recommend": runtime.recommend(gpu, avx2), "backend": cfg["gpu_backend"],
                "runtimes": runtimes,
                # Mac 上让用户选本机主模型，按统一内存推荐（models.recommend_main）
                "is_mac": platform.IS_MAC, "mem_gb": platform.memory_gb(), "main": main,
                "recommend_main": models.recommend_main(), "main_min_gb": models.MAIN_MIN_GB,
                "data_dir": str(store.HOME), "ffmpeg_name": "ffmpeg.exe" if platform.IS_WIN else "ffmpeg",
                "models": [{"name": m, "label": models.MODELS[m]["label"], "size": models.size(m),
                            "installed": models.installed(cfg, m)} for m in need],
                "ffmpeg": bool(shutil.which(cfg["ffmpeg"]) or Path(cfg["ffmpeg"]).is_file())}


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        """跳过 HTTPServer 自带的 socket.getfqdn：它对 127.0.0.1 做反向域名查询，有的 Mac 上要等三十多秒。"""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main():
    api = Api()
    words.warm()  # 分词词典在后台先读好，打开任务按字数拆条时不用等
    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/{TOKEN}/"
    if "--serve-only" in sys.argv:  # used for browser testing without a window
        print(url, flush=True)
        threading.Event().wait()
    window = webview.create_window("字幕对照组", url, js_api=api, width=1440, height=900, min_size=(1100, 720), background_color="#E8E9EB")
    api._window = window
    api._url = url

    def on_closing():  # 关主窗口时停掉实时转写（常驻的识别进程）和悬浮窗
        api._live.stop(save=True, wait=True)
        api.live_overlay(False)

    window.events.closing += on_closing

    def on_drop(e):
        paths = [f.get("pywebviewFullPath") for f in e["dataTransfer"].get("files", [])]
        api._dropped += api.probe([p for p in paths if p])

    def bind(w):
        w.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
        w.dom.document.events.drop += DOMEventHandler(on_drop, True, True)

    webview.start(bind, window)


if __name__ == "__main__":
    main()
