"""字幕对照组（CaptionJury）的命令行（issue #22、#24）。

和桌面端共用数据目录（任务历史、设置、模型、密钥）、转写和导出的代码，以及显卡锁（同一时间只让一边用显卡）。
命令行提交的任务在历史页照样能打开、校对、导出。

所有命令都只往标准输出写一个 JSON 对象（UTF-8），ok 为 false 时 error 写原因。退出码见 EXIT。
用法：python cli.py <命令> -h；完整说明见 docs/cli.md。
"""
import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

from core import deepseek, engines, handoff, lines, models, pipeline, platform, relisten, sentences, store, subtitles, translate
from core.version import VERSION

# 退出码：脚本按它判断，不用解析文字
EXIT = {
    "ok": 0,        # 成功（等待的任务都做完了）
    "error": 1,     # 出错：找不到任务、参数不能用、校验没过、任务失败
    "usage": 2,     # 命令行写错（argparse）
    "waiting": 3,   # 有任务停在等 Agent 交回校对结果（proof-next / proof-submit）
    "running": 4,   # 等到超时，任务还在跑
    "stopped": 5,   # 任务被取消或中断
}
MODES = ("accurate", "fast", "light", "custom")
LAYOUTS = tuple(subtitles.LINE_MAX) + ("custom",)
FORMATS = tuple(subtitles.WRITERS) + tuple(subtitles.EXTRA_WRITERS)  # WORDS 是逐字时间码（JSON）
CANCEL = "cancel"  # 任务目录里有这个文件时，后台进程停掉这个任务
PROGRESS = "progress.json"  # 后台进程每秒写一次的进度
LOG = "cli.log"


class Fail(Exception):
    """命令做不了：写进 JSON 的 error，退出码 1。"""


def out(data, code=0):
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    sys.stdout.flush()
    return code


def _ids(text):
    """「3」「3-5」「3,4,7」这样的编号写法 → 编号列表。"""
    got = []
    for part in str(text or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
            else:
                a = b = int(part)
        except ValueError:
            raise Fail(f"编号写法不对：{part}（应该像 3、3-5、3,4,7）") from None
        if a > b:
            raise Fail(f"编号范围写反了：{part}，应该写成 {b}-{a}")
        got += list(range(a, b + 1))
    return got


def _job(jid):
    if not jid or not all(c in "0123456789abcdef" for c in jid) or not (store.JOBS / jid / "job.json").is_file():
        raise Fail(f"找不到任务：{jid}")
    return store.load_job(jid)


def _dir(jid):
    return store.JOBS / jid


def _beat(jid, **extra):
    """写进度文件：带进程号和时间。status 靠它判断后台进程还在不在（store.job_state）。"""
    try:
        (_dir(jid) / PROGRESS).write_text(json.dumps({"pid": os.getpid(), "updated": time.time(), "pct": 0, **extra},
                                                     ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _queue_job(j):
    """把任务记成排队，等后台进程来跑。queued_at：后台进程一直没起来时，store.job_state 过一会儿算它中断。"""
    j.update(state="queued", error="", queued_at=time.time())
    store.save_job(j)


def _progress(jid):
    try:
        return json.loads((_dir(jid) / PROGRESS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _state(job):
    """任务现在的状态（store.job_state）：后台进程不在了的 queued / running 算 stopped。"""
    return store.job_state(job)


def _counts(segs):
    out = {}
    for s in segs:
        out[s.get("status", "raw")] = out.get(s.get("status", "raw"), 0) + 1
    return out


def summary(job):
    """status 输出的一个任务。"""
    st = _state(job)
    d = {"id": job["id"], "name": job.get("name"), "source": job.get("source"), "state": st,
         "error": job.get("error") or None, "lang": job.get("lang"), "duration": round(job.get("duration") or 0, 2),
         "params": job.get("params"), "warnings": job.get("warnings") or [], "written": job.get("written") or [],
         "segments": len(job.get("segments") or []), "status_counts": _counts(job.get("segments") or []),
         "device": job.get("device"), "usage": (job.get("usage") or {}).get("total")}
    if st in ("queued", "running"):
        p = _progress(job["id"])
        d["progress"] = {k: p.get(k) for k in ("pct", "remaining", "elapsed", "lanes", "updated")} if p else None
    if st == "waiting":
        todo = handoff.pending(_dir(job["id"]))
        d["agent"] = {"pending": len(todo), "step": todo[0]["step"] if todo else None,
                      "next": f"python cli.py proof-next {job['id']}"}
    if job.get("relisten"):
        d["relisten"] = len(job["relisten"])
    return d


# ---------- 提交和后台进程 ----------
def _self_cmd(*args):
    """在后台再起一个自己。打包版是 CaptionJury-cli.exe 本身，开发版是 python cli.py。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


def _spawn(ids):
    """起后台进程跑这几个任务。它一开始就写 progress.json（带进程号），status 靠它判断后台进程还在不在。"""
    return platform.spawn_detached(_self_cmd("_worker", *ids), store.HOME / LOG)


def _flags(a, cfg):
    """按模式算出 opt（AI 精度优化）、compare（多模型对照）、light，和新建页一样。"""
    mode = a.mode
    if mode == "light":
        return False, False, True
    if mode == "fast":
        return False, False, False
    if mode == "accurate":
        return True, True, False
    return bool(a.opt), bool(a.compare), False


def _terms(a):
    parts = []
    for t in a.terms or []:
        if t.startswith("@"):
            p = Path(t[1:])
            if not p.is_file():
                raise Fail(f"找不到词库文件：{p}")
            raw = p.read_bytes()
            for enc in ("utf-8-sig", "gbk"):
                try:
                    parts.append(raw.decode(enc))
                    break
                except UnicodeDecodeError:
                    continue
        else:
            parts.append(t)
    return deepseek.clean_terms("\n".join(parts))


def _layout_opts(a, cfg):
    o = {}
    if getattr(a, "layout", None):
        o["line_max"] = a.layout
        if a.layout == "custom":
            zh, ja = subtitles.custom_limits({"line_zh": a.line_zh or cfg.get("line_zh"), "line_ja": a.line_ja or cfg.get("line_ja")})
            o["line_zh"], o["line_ja"] = zh, ja
    return o


def _proof_check(cfg, proof, opt):
    """AI 精度优化要能用的校对方式：agent，或者有密钥的接口。返回实际用的校对方式编号。"""
    eid = proof or cfg.get("proof_engine") or ""
    if not opt:
        return proof
    if eid == "agent":
        return "agent"
    f = engines.find(cfg, eid)
    if f is None:
        raise Fail(f"没有这个校对方式：{eid}。可以用 --proof agent（交给你的 Agent），或者 `cli.py engines` 里列出的接口")
    if not store.has_key(f["key"]):
        raise Fail(f"AI 精度优化需要 {engines.label(cfg, eid)} 的密钥：先在桌面端设置里保存，或者用 --proof agent")
    return proof


def _backups(cfg, text):
    """--backups：逗号分开的对照模型编号（`models` 列出的 backups），空字符串表示这次不跑对照。"""
    names = [x.strip().lower() for x in text.split(",") if x.strip()]
    bad = [x for x in names if x not in models.BACKUPS]
    if bad:
        raise Fail(f"没有这个对照模型：{'、'.join(bad)}，可以用 {'、'.join(models.BACKUPS)}")
    missing = [x for x in names if not models.installed(cfg, x)]
    if missing:
        what = "、".join(models.MODELS[x]["short"] if "short" in models.MODELS[x] else x for x in missing)
        raise Fail(f"{what} 还不能用：本机模型先在桌面端设置里下载，云端模型先在设置里填密钥")
    if "sensevoice" in names and models.sensevoice_main(cfg):
        raise Fail("SenseVoice 已经是主识别模型，不能再当对照模型")
    return names


def cmd_submit(a):
    cfg = store.load_config()
    files = []
    for f in a.files:
        p = Path(f).resolve()
        if not p.is_file():
            raise Fail(f"找不到文件：{f}")
        files.append(p)
    formats = [x.strip().upper() for x in a.formats.split(",") if x.strip()]
    bad = [x for x in formats if x not in FORMATS]
    if bad or not formats:
        raise Fail(f"不支持的格式：{'、'.join(bad) or '（空）'}，可以用 {'、'.join(FORMATS)}")
    opt, compare, light = _flags(a, cfg)
    if light:
        if not models.light_model(cfg, True):
            raise Fail("轻量模式要用 Qwen3-ASR 0.6B 或 SenseVoiceSmall，请先在桌面端设置的「本地模型」里下载")
        a.diarize = False
    elif not models.installed(cfg, "qwen") and not models.sensevoice_main(cfg):
        raise Fail("主识别模型没有装好，请先打开桌面端按引导下载")
    if a.diarize and not models.installed(cfg, "moss"):
        raise Fail("区分说话人要用 MOSS 模型，请先在桌面端设置里下载")
    proof = _proof_check(cfg, a.proof, opt)
    opts = {"cli": True, **_layout_opts(a, cfg)}
    if a.out:
        opts["out_dir"] = str(Path(a.out).resolve())
    if proof:
        opts["proof"] = proof
    if a.batch is not None:
        opts["proof_batch"] = max(0, a.batch)
    if a.backups is not None:
        opts["backups"] = _backups(cfg, a.backups)
        compare = bool(opts["backups"]) and not light
    terms = _terms(a)
    jobs = []
    for p in files:
        jid, _ = store.new_job_dir()
        job = {"id": jid, "source": str(p), "name": p.name, "created": time.time(), "state": "queued", "queued_at": time.time(), "cli": True,
               "lang": a.lang, "opt": opt, "compare": compare, "duration": 0, "segments": [], "warnings": [], "speakers": {},
               "params": {"lang": a.lang, "opt": opt, "formats": formats, "diarize": bool(a.diarize), "compare": compare,
                          "terms": terms, "rest": [], "light": light, "opts": opts}}
        store.save_job(job)
        jobs.append(jid)
    if a.wait:  # 前台跑：跑完（或停在等 Agent）才返回
        _work(jobs, quiet=False)
        return _report(jobs)
    pid = _spawn(jobs)
    return out({"ok": True, "jobs": [{"id": j, "source": str(p)} for j, p in zip(jobs, files)], "worker": pid,
                "gpu_busy": store.GPU.other(),  # 别的程序正在用显卡时，后台进程先排队等
                "next": f"python cli.py wait {' '.join(jobs)}"})


def _run_one(jid, quiet=True, beat=lambda: None):
    """在本进程里跑一个任务（沿用任务目录里跑完的步骤），一直到做完、出错、取消或停在等 Agent。

    beat 每秒调一次：给排在后面的任务刷新进度文件，好让它们不被当成中断。"""
    job = store.load_job(jid)
    p = job["params"]
    q = pipeline.Queue()
    q.handoff, q.owner = True, "命令行转写"
    d = _dir(jid)
    (d / CANCEL).unlink(missing_ok=True)
    if not Path(job["source"]).is_file():
        job.update(state="failed", error=f"找不到源文件：{job['source']}")
        store.save_job(job)
        return
    try:
        q.start([job["source"]], p["lang"], p["opt"], p["formats"], p["diarize"], p["compare"], p["terms"], resume=jid,
                light=p.get("light", False), opts=p.get("opts"))
    except RuntimeError as e:
        job.update(state="failed", error=str(e)[:300])
        store.save_job(job)
        return
    while q.thread.is_alive():
        if (d / CANCEL).exists():
            q.stop()
        cur = q.state.get("current") or {}
        data = {"pid": os.getpid(), "updated": time.time(), "pct": round(cur.get("pct") or 0, 1),
                "remaining": cur.get("remaining"), "elapsed": cur.get("elapsed"), "device": cur.get("device"),
                "lanes": [{"key": x["key"], "name": x.get("name"), "pct": round(x.get("pct", 0)), "state": x.get("state")}
                          for x in cur.get("lanes", [])]}
        try:
            (d / PROGRESS).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        if not quiet:
            sys.stderr.write(f"\r{job['name']}  {data['pct']:5.1f}%   ")
            sys.stderr.flush()
        beat()
        q.thread.join(1.0)
    if not quiet:
        sys.stderr.write("\n")
    (d / PROGRESS).unlink(missing_ok=True)
    (d / CANCEL).unlink(missing_ok=True)
    if q.state.get("error"):  # 流水线已经把 failed 写进任务；这里补上没来得及写的情况（比如任务开始前就出错）
        j = store.load_job(jid)
        if j.get("state") in ("queued", "running"):
            j.update(state="failed", error=q.state["error"][:300])
            store.save_job(j)


def _work(ids, quiet=True):
    """后台进程（或 --wait 时的前台）：按顺序跑这几个任务。先等显卡锁：桌面端或别的命令行在转写时排队等。"""
    def all_cancelled():
        return all((_dir(j) / CANCEL).exists() or store.load_job(j).get("state") not in ("queued", "running") for j in ids)

    def waiting_gpu():  # 等锁期间每秒刷新进度文件，status 能看出它还活着
        for jid in ids:
            _beat(jid, waiting_gpu=True)
        return all_cancelled()

    if not store.GPU.acquire("命令行转写", wait=True, stop=waiting_gpu):
        _cancel_queued(ids)
        return
    try:
        for n, jid in enumerate(ids):
            j = store.load_job(jid)
            if (_dir(jid) / CANCEL).exists() or j.get("state") not in ("queued", "running"):
                _cancel_queued([jid])
                continue
            later = ids[n + 1:]
            _run_one(jid, quiet, beat=lambda later=later: [_beat(x, waiting_job=jid) for x in later])
    finally:
        store.GPU.release()


def _cancel_queued(ids):
    for jid in ids:
        j = store.load_job(jid)
        if j.get("state") in ("queued", "running"):
            j.update(state="stopped", error="")
            store.save_job(j)
        (_dir(jid) / CANCEL).unlink(missing_ok=True)
        (_dir(jid) / PROGRESS).unlink(missing_ok=True)


def cmd_worker(a):
    _work(a.ids)
    return 0


def _report(ids):
    jobs = [summary(store.load_job(j)) for j in ids]
    states = {j["state"] for j in jobs}
    code = (EXIT["error"] if "failed" in states else EXIT["stopped"] if "stopped" in states else
            EXIT["waiting"] if "waiting" in states else EXIT["running"] if states & {"queued", "running"} else EXIT["ok"])
    return out({"ok": code not in (EXIT["error"], EXIT["stopped"]), "jobs": jobs}, code)


def cmd_status(a):
    if not a.ids:
        return cmd_list(a)
    for j in a.ids:
        _job(j)
    return _report(a.ids)


def cmd_list(a):
    rows = store.list_jobs()[:a.limit if getattr(a, "limit", None) else None]
    for r in rows:
        r.pop("params", None)
    return out({"ok": True, "jobs": rows})


def cmd_wait(a):
    for j in a.ids:
        _job(j)
    end = time.time() + a.timeout if a.timeout else None
    while True:
        states = {_state(store.load_job(j)) for j in a.ids}
        if not states & {"queued", "running"} or (end and time.time() >= end):
            return _report(a.ids)
        time.sleep(2)


def cmd_cancel(a):
    done, skipped = [], []
    for jid in a.ids:
        j = _job(jid)
        st = _state(j)
        if st in ("done", "failed", "stopped"):
            skipped.append({"id": jid, "state": st, "why": {"done": "已经做完", "failed": "已经出错停下",
                                                            "stopped": "已经停下，可以 resume"}[st]})
            continue
        if st == "queued":
            j.update(state="stopped", error="")
            store.save_job(j)
        elif st == "running" and j.get("cli"):
            (_dir(jid) / CANCEL).write_text("1", encoding="utf-8")
        elif st == "running":
            raise Fail(f"{jid} 是桌面端正在跑的任务，请在桌面端取消")
        elif st == "waiting":
            j.update(state="stopped", error="")
            store.save_job(j)
        done.append({"id": jid, "was": st})
    return out({"ok": True, "cancelled": done, "skipped": skipped})


def cmd_resume(a):
    """接着跑没做完的任务（取消、出错、中断、等 Agent 的都可以）：跑完的步骤沿用。"""
    todo = []
    for jid in a.ids:
        j = _job(jid)
        st = _state(j)
        if st in ("queued", "running"):
            raise Fail(f"{jid} 正在跑或排队，不用接着跑")
        if not j.get("params") or "written" in j:
            raise Fail(f"{jid} 已经做完或不能接着跑（旧版本建的），可以重新 submit")
        p = j["params"]
        cfg = store.load_config()
        _proof_check(cfg, (p.get("opts") or {}).get("proof"), p["opt"])
        if st == "waiting" and handoff.pending(_dir(jid)) and not a.force:
            raise Fail(f"{jid} 还有 {len(handoff.pending(_dir(jid)))} 批等 Agent 回答，先 proof-next / proof-submit（或加 --force 重新登记）")
        opts = dict(p.get("opts") or {})
        opts["cli"] = True
        p["opts"] = opts
        j["cli"] = True
        _queue_job(j)
        todo.append(jid)
    if a.wait:
        _work(todo, quiet=False)
        return _report(todo)
    pid = _spawn(todo)
    return out({"ok": True, "jobs": todo, "worker": pid, "next": f"python cli.py wait {' '.join(todo)}"})


# ---------- 读结果 ----------
SEG_FIELDS = ("id", "a", "b", "text", "status", "why", "lang", "speaker", "tr", "tr_st")


def seg_view(s, job, others=True):
    d = {k: s.get(k) for k in SEG_FIELDS if s.get(k) not in (None, "")}
    d["a"], d["b"] = round(s["a"], 3), round(s["b"], 3)
    if job.get("speakers") and s.get("speaker"):
        d["speaker_name"] = job["speakers"].get(s["speaker"])
    if others:  # 各模型的写法：qwen 主模型，qwen2 复核，moss，各备用模型；alts 是时间错位的另一遍
        cands = {"qwen": s.get("qwen", "")} | {f: s.get(f) for f in sentences.OTHERS}
        d["candidates"] = {k: v for k, v in cands.items() if v}
        if s.get("alts"):
            d["alts"] = [{"model": x["field"], "text": x["text"]} for x in s["alts"]]
    if s.get("tr_stale"):
        d["tr_stale"] = True
    return d


def cmd_segments(a):
    job = _job(a.id)
    if lines.ensure(job):
        store.save_job(job)
    translate.annotate(job["segments"])
    want = {x.strip() for x in (a.status or "").split(",") if x.strip()}
    ids = set(_ids(a.ids)) if a.ids else None
    rows = []
    for s in job["segments"]:
        if want and s.get("status") not in want:
            continue
        if ids is not None and s["id"] not in ids:
            continue
        if a.start is not None and s["b"] < a.start or a.end is not None and s["a"] > a.end:
            continue
        rows.append(seg_view(s, job, not a.brief))
    return out({"ok": True, "id": job["id"], "state": _state(job), "count": len(rows), "status_counts": _counts(job["segments"]),
                "warnings": job.get("warnings") or [], "error": job.get("error") or None, "segments": rows})


def cmd_export(a):
    job = _job(a.id)
    if _state(job) != "done" and not job.get("segments"):
        raise Fail("这个任务还没有字幕可以导出")
    cfg = store.load_config()
    formats = [x.strip().upper() for x in (a.formats or ",".join(job.get("params", {}).get("formats") or ["SRT"])).split(",") if x.strip()]
    bad = [x for x in formats if x not in FORMATS]
    if bad:
        raise Fail(f"不支持的格式：{'、'.join(bad)}")
    lay = _layout_opts(a, cfg)
    if lay:
        job.update(lay)
    if lines.ensure(job):  # 换了布局：按新的每条字数重新拆
        pass
    if a.content in ("both", "tr") and not subtitles.has_translation(job):
        raise Fail("这个任务还没有译文：先在桌面端校对页翻译，再导出双语或译文")
    for k, v in (("tr_top", a.tr_top), ("no_punct", a.no_punct), ("speaker_tags", a.speaker_tags)):
        if v is not None:
            job[k] = v
    try:
        written = subtitles.export(job, formats, a.content, out_dir=a.out)
    except OSError as e:
        raise Fail(f"字幕写不进去：{e.strerror or e}")
    store.save_job(job)
    return out({"ok": True, "id": job["id"], "written": written})


# ---------- Agent 校对交接 ----------
def cmd_proof_next(a):
    job = _job(a.id)
    st = _state(job)
    todo = handoff.pending(_dir(a.id))
    if st != "waiting" or not todo:
        return out({"ok": True, "id": a.id, "state": st, "pending": 0, "batches": [],
                    "note": "这个任务现在不等 Agent 的回答" if st != "waiting" else "材料都交齐了，用 resume 接着跑"})
    picked = todo if a.all else todo[:1]
    mats = [handoff.material(b, n + 1, len(todo)) for n, b in enumerate(picked)]
    if a.prompt_only:
        for m in mats:
            m.pop("system")
            m.pop("input")
    return out({"ok": True, "id": a.id, "state": st, "pending": len(todo), "batches": mats,
                "submit": f"python cli.py proof-submit {a.id} --batch {mats[0]['batch']} --file 回复.json"})


def cmd_proof_submit(a):
    job = _job(a.id)
    if _state(job) != "waiting":
        raise Fail("这个任务现在不等 Agent 的回答")
    if a.file and a.file != "-":
        try:
            text = Path(a.file).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            raise Fail(f"读不了回复文件 {a.file}：{getattr(e, 'strerror', None) or e}")
    else:
        text = sys.stdin.buffer.read().decode("utf-8-sig")
    d = _dir(a.id)
    b = next((x for x in handoff.pending(d) if not a.batch or x["key"] == a.batch), None)
    why, k = handoff.submit(d, a.batch, text)
    if why:
        return out({"ok": False, "id": a.id, "batch": k, "error": why}, EXIT["error"])
    notes = handoff.preview(b, deepseek.parse_reply(text)) if b else []
    left = handoff.pending(d)
    res = {"ok": True, "id": a.id, "batch": k, "pending": len(left),
           # 结构上套用不了的条目：接着跑时流水线会把这几条单独再要一次（proof-next 会给出新的一批）
           "will_retry": notes}
    if left or a.no_resume:
        res["next"] = f"python cli.py proof-next {a.id}" if left else f"python cli.py resume {a.id}"
        return out(res, EXIT["waiting"])
    # 都交齐了：接着跑（沿用已经跑完的识别，用交回的结果校对）
    _queue_job(store.load_job(a.id))
    if a.wait:
        _work([a.id], quiet=False)
        return _report([a.id])
    res["worker"] = _spawn([a.id])
    res["next"] = f"python cli.py wait {a.id}"
    return out(res)


# ---------- 局部重听 ----------
def cmd_relisten(a):
    job = _job(a.id)
    if _state(job) in ("queued", "running"):
        raise Fail("任务还在跑，跑完再重听")
    cfg = store.load_config()
    try:
        rng = relisten.plan(job, _ids(a.ids) if a.ids else None, a.start, a.end)
    except ValueError as e:
        raise Fail(str(e))
    name = a.model or "qwen"
    gpu = name in relisten.LOCAL and name != "sensevoice"  # 云端和 SenseVoice（纯 CPU）不占显卡，和桌面端一样
    if gpu and not store.GPU.acquire("命令行重听", wait=a.wait_gpu):
        raise Fail(f"{store.GPU.other() or '另一个程序'}正在用显卡，结束后再重听（加 --wait-gpu 排队等，或者用云端模型）")
    try:
        got = relisten.Runner().run(cfg, job, name, rng["a"], rng["b"], a.pad)
    except (ValueError, RuntimeError) as e:
        raise Fail(str(e))
    finally:
        if gpu:
            store.GPU.release()
    job = store.load_job(a.id)  # 识别期间桌面端可能改过
    cand = relisten.add(job, rng, name, got)
    res = {"ok": True, "id": a.id, "candidate": relisten.view(job, cand)}
    if a.apply:
        undo = relisten.apply(job, cand["id"])
        res["applied"] = {"index": undo["index"], "count": undo["count"]}
        res["candidate"] = relisten.view(job, cand)
    store.save_job(job)
    return out(res)


def cmd_candidates(a):
    job = _job(a.id)
    return out({"ok": True, "id": a.id, "candidates": [relisten.view(job, c) for c in job.get("relisten") or []]})


def cmd_apply(a):
    job = _job(a.id)
    try:
        undo = relisten.apply(job, a.cand)
    except ValueError as e:
        raise Fail(str(e))
    store.save_job(job)
    c = relisten.find(job, a.cand)
    rows = job["segments"][undo["index"]:undo["index"] + undo["count"]]
    return out({"ok": True, "id": a.id, "candidate": relisten.view(job, c), "segments": [seg_view(s, job, False) for s in rows]})


def cmd_discard(a):
    job = _job(a.id)
    try:
        (relisten.remove if a.delete else relisten.discard)(job, a.cand)
    except ValueError as e:
        raise Fail(str(e))
    store.save_job(job)
    return out({"ok": True, "id": a.id})


# ---------- 查询能用的 ----------
def cmd_models(a):
    cfg = store.load_config()
    return out({"ok": True, "version": VERSION, "data_dir": str(store.HOME),
                "relisten_models": relisten.choices(cfg),
                "backups": {lang: list(models.backups_for(cfg, lang)) for lang in ("zh", "ja")},  # 设置里按语言勾选的
                # submit --backups 能用的对照模型
                "backup_models": [{"key": k, "label": models.MODELS[k]["label"], "cloud": bool(models.MODELS[k].get("cloud")),
                                   "ready": models.installed(cfg, k)} for k in models.BACKUPS],
                "light_ok": bool(models.light_model(cfg, True)),
                "gpu_busy": store.GPU.other()})


def cmd_engines(a):
    cfg = store.load_config()
    rows = [{"id": c["id"], "label": c["label"], "has_key": engines.has_key(cfg, c["id"]) if c["id"] != "agent" else True}
            for c in engines.choices(cfg, agent=True) if c["id"] == "agent" or c["id"].startswith(("api:", "free:"))]
    return out({"ok": True, "proof_engine": cfg.get("proof_engine"), "engines": rows})


def parser():
    p = argparse.ArgumentParser(prog="cli.py", description="字幕对照组（CaptionJury）命令行：批量转写、查询、导出、Agent 校对交接、局部重听。"
                                "输出都是 JSON。详见 docs/cli.md")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="命令")

    s = sub.add_parser("submit", help="提交一批音视频文件，返回各自的任务 ID（默认在后台跑）")
    s.add_argument("files", nargs="+", help="音视频文件")
    s.add_argument("--lang", choices=("mix", "zh", "ja"), default="mix", help="语言：mix 中日混说（默认）、zh、ja")
    s.add_argument("--mode", choices=MODES, default="accurate",
                   help="accurate 精准（默认，多模型对照 + AI 精度优化）、fast 快速、light 轻量、custom 自己用 --opt/--compare 选")
    s.add_argument("--opt", action="store_true", help="custom 模式：AI 精度优化（大纲、Qwen 复核、AI 校对）")
    s.add_argument("--compare", action="store_true", help="custom 模式：多模型对照（跑设置里勾选的备用模型）")
    s.add_argument("--diarize", action="store_true", help="区分说话人（要装 MOSS）")
    s.add_argument("--backups", help="这次用哪些对照模型，逗号分开（`models` 列出的 backups，例如 grok,sensevoice）；"
                                     "给了就会跑多模型对照，不看设置里按语言的勾选；给空字符串表示不跑")
    s.add_argument("--layout", choices=LAYOUTS, help="字幕布局：wide 横屏、tall 竖屏、full 不限、custom 配合 --line-zh/--line-ja；不给时用设置")
    s.add_argument("--line-zh", type=int, help="custom 布局：中文每条最多几个字")
    s.add_argument("--line-ja", type=int, help="custom 布局：日语每条最多几个字")
    s.add_argument("--formats", default="SRT", help=f"输出格式，逗号分开：{','.join(FORMATS)}（默认 SRT）")
    s.add_argument("--out", help="字幕写到这个文件夹（默认写在源文件旁边）")
    s.add_argument("--terms", action="append", help="词库：直接写词（换行或逗号分开），或 @文件路径；可以给多次")
    s.add_argument("--proof", help="校对方式：agent（按批交给你的 Agent，见 proof-next）或 `engines` 列出的接口编号；不给时用设置")
    s.add_argument("--batch", type=int, help=f"交给 Agent 时每批几句（默认 {handoff.BATCH}，0 表示全文一次）")
    s.add_argument("--wait", action="store_true", help="在前台跑完才返回（进度写到标准错误）")
    s.set_defaults(fn=cmd_submit)

    s = sub.add_parser("status", help="任务状态、进度、警告和失败原因；不给 ID 时列出全部")
    s.add_argument("ids", nargs="*")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("list", help="历史任务列表（和桌面端历史页一样）")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("wait", help="等这几个任务跑完、停在等 Agent、或出错")
    s.add_argument("ids", nargs="+")
    s.add_argument("--timeout", type=float, help="最多等几秒，到时任务还在跑时退出码 4")
    s.set_defaults(fn=cmd_wait)

    s = sub.add_parser("cancel", help="取消排队或正在跑的任务（之后可以 resume 接着跑）")
    s.add_argument("ids", nargs="+")
    s.set_defaults(fn=cmd_cancel)

    s = sub.add_parser("resume", help="接着跑取消、出错、中断的任务，跑完的步骤沿用")
    s.add_argument("ids", nargs="+")
    s.add_argument("--wait", action="store_true")
    s.add_argument("--force", action="store_true", help="还有没交的 Agent 材料时也接着跑（会重新登记）")
    s.set_defaults(fn=cmd_resume)

    s = sub.add_parser("segments", help="读字幕：时间、状态、存疑原因和各模型的写法")
    s.add_argument("id")
    s.add_argument("--status", help="只要这些状态，逗号分开：ask 存疑、raw 初稿、fix 已修正、keep 已确认、ok 一致")
    s.add_argument("--ids", help="只要这几条，例如 3-5,9")
    s.add_argument("--from", dest="start", type=float, help="从第几秒起")
    s.add_argument("--to", dest="end", type=float, help="到第几秒")
    s.add_argument("--brief", action="store_true", help="不带各模型的写法")
    s.set_defaults(fn=cmd_segments)

    s = sub.add_parser("export", help="导出字幕（可以换格式、布局、文件夹，双语）")
    s.add_argument("id")
    s.add_argument("--formats", help="逗号分开，默认用提交时的")
    s.add_argument("--out", help="写到这个文件夹（默认源文件旁边）")
    s.add_argument("--content", choices=("orig", "both", "tr"), help="orig 原文、both 双语、tr 只要译文（要先在桌面端翻译）")
    s.add_argument("--layout", choices=LAYOUTS)
    s.add_argument("--line-zh", type=int)
    s.add_argument("--line-ja", type=int)
    s.add_argument("--tr-top", choices=("orig", "tr"), help="双语时哪一行在上")
    s.add_argument("--no-punct", action=argparse.BooleanOptionalAction, default=None, help="导出时去掉标点")
    s.add_argument("--speaker-tags", action=argparse.BooleanOptionalAction, default=None, help="字幕前面带说话人")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("proof-next", help="取下一批要 Agent 校对的材料（任务状态是 waiting 时）")
    s.add_argument("id")
    s.add_argument("--all", action="store_true", help="一次取出全部没交的批")
    s.add_argument("--prompt-only", action="store_true", help="只给完整提示词，不另附 system 和 input")
    s.set_defaults(fn=cmd_proof_next)

    s = sub.add_parser("proof-submit", help="交回一批校对结果（JSON），交齐后自动接着跑")
    s.add_argument("id")
    s.add_argument("--batch", help="交的是哪一批（proof-next 给的 batch），不给时是最靠前的那批")
    s.add_argument("--file", help="回复文件，不给或写 - 时从标准输入读")
    s.add_argument("--no-resume", action="store_true", help="交齐后不自动接着跑")
    s.add_argument("--wait", action="store_true", help="接着跑时在前台跑完才返回")
    s.set_defaults(fn=cmd_proof_submit)

    s = sub.add_parser("relisten", help="局部重听：用某个模型把几条字幕或一段时间重新识别，存成候选")
    s.add_argument("id")
    s.add_argument("--ids", help="相邻的几条字幕，例如 12-14")
    s.add_argument("--from", dest="start", type=float, help="按时间：起（秒）")
    s.add_argument("--to", dest="end", type=float, help="按时间：止（秒）")
    s.add_argument("--model", help="识别模型（`models` 列出的 relisten_models），默认 qwen")
    s.add_argument("--pad", type=float, default=relisten.PAD, help=f"前后各多听几秒当上下文（默认 {relisten.PAD}，只对有逐字时间的模型有效）")
    s.add_argument("--apply", action="store_true", help="识别完直接采用")
    s.add_argument("--wait-gpu", action="store_true", help="显卡被占用时排队等")
    s.set_defaults(fn=cmd_relisten)

    s = sub.add_parser("candidates", help="列出这个任务的重听候选")
    s.add_argument("id")
    s.set_defaults(fn=cmd_candidates)

    s = sub.add_parser("apply", help="采用一条重听候选（只改选中范围里的字幕）")
    s.add_argument("id")
    s.add_argument("cand")
    s.set_defaults(fn=cmd_apply)

    s = sub.add_parser("discard", help="保留原稿，不用这条重听候选")
    s.add_argument("id")
    s.add_argument("cand")
    s.add_argument("--delete", action="store_true", help="从列表里删掉")
    s.set_defaults(fn=cmd_discard)

    s = sub.add_parser("models", help="能用的识别模型、备用模型和显卡占用")
    s.set_defaults(fn=cmd_models)
    s = sub.add_parser("engines", help="能用的校对方式（--proof 的取值）")
    s.set_defaults(fn=cmd_engines)

    s = sub.add_parser("_worker", help=argparse.SUPPRESS)
    s.add_argument("ids", nargs="+")
    s.set_defaults(fn=cmd_worker)
    return p


def main(argv=None):
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    a = parser().parse_args(argv)
    try:
        return a.fn(a) or 0
    except Fail as e:
        return out({"ok": False, "error": str(e)}, EXIT["error"])
    except KeyboardInterrupt:
        return out({"ok": False, "error": "已中断"}, EXIT["stopped"])
    except Exception as e:  # 没预料到的错：照样只输出一个 JSON，详细的报错写到标准错误
        traceback.print_exc()
        return out({"ok": False, "error": f"程序出错：{type(e).__name__}: {e}"[:500]}, EXIT["error"])


if __name__ == "__main__":
    sys.exit(main())
