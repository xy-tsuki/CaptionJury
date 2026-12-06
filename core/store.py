"""本机设置、经 DPAPI 加密的 API 密钥（每个校对接口一份）和任务文件。"""
import json
import os
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path

import win32crypt

from . import models

HOME = Path(os.environ.get("CAPTIONJURY_HOME") or Path(os.environ["LOCALAPPDATA"]) / "CaptionJury")
# 改名前的数据目录，启动时把里面的东西搬到 HOME（_migrate）
OLD_HOME = Path(os.environ["LOCALAPPDATA"]) / "Tingxie"
JOBS = HOME / "jobs"
REC_DIR = HOME / "recordings"  # 实时转写的录音
CONFIG = HOME / "config.json"
KEYFILE = HOME / "deepseek.key"  # DeepSeek 的密钥沿用原来的文件名，其他接口的放在 keys 目录
MODELS_DIR = HOME / "models"
RUNTIME_DIR = HOME / "runtime"
# 安装版自带的 ffmpeg，放在 exe 旁边的 ffmpeg 文件夹里；源码运行时用 PATH 里的 ffmpeg
BUNDLED_FFMPEG = Path(sys.executable).parent / "ffmpeg" / "ffmpeg.exe"

DEFAULTS = {
    # auto 按显卡自动挑（core/runtime.py），也可以是 models.RUNTIMES 里的某一个；gpu_device 是 auto 或显卡编号
    "gpu_backend": "auto",
    "gpu_device": "auto",
    **{"runtime_" + k: str(RUNTIME_DIR / r["dir"]) for k, r in models.RUNTIMES.items()},
    "ffmpeg": "ffmpeg",
    **models.default_paths(MODELS_DIR),
    "backups": models.DEFAULT_BACKUPS,
    # 校对：api 走服务商接口（OpenAI 兼容格式）；agent 把提示词交给用户，复制给订阅制 Agent 再粘贴回来
    "proof_mode": "api",
    "proof_provider": "deepseek",
    "proof_url": "https://api.deepseek.com",
    "proof_model": "deepseek-flash",
    "proof_key": "",  # 上面几项由 proof_engine 和 apis 推出来（engines.apply_proof），不要直接改
    # 设置页「API 接口」里加的服务商接口，可以好几个：[{id, name, provider, url, model}]；proof_engine 是校对用哪个
    # （api:<id>、free:<服务商>、agent），见 core/engines.py
    "apis": [],
    "proof_engine": "",
    "prices": [],  # 覆盖 core/usage.py 的价格表：[[服务商, 模型名里的字, [未命中, 命中, 输出]]]，元 / 百万 token
    "glossary": "",
    # 翻译方式：proof 沿用校对 AI（proof_mode 决定接口还是 Agent），google 谷歌翻译，baidu 百度翻译（密钥存在 keys\baidutr.key）
    "tr_engine": "proof",
    # tr_engine 是 llm（免费大模型）时用哪家、哪个模型（translate.FREE_LLM）；模型留空用默认的
    "tr_llm_provider": "siliconflow",
    "tr_llm_model": "",
    "lang": "mix",
    # 新建页的模式：fast 只用主模型；accurate 多模型对照 + AI 校对；custom 自己选 opt 和 compare
    "mode": "accurate",
    "opt": True,
    "compare": True,
    "diarize": False,
    "formats": ["SRT", "ASS"],
    "line_max": "wide",  # 导出时每条字幕的字数：wide 横屏、tall 竖屏、full 不限（subtitles.LINE_MAX）、custom 自定义
    "line_zh": 16,  # 自定义时中文、日语每条最多几个字
    "line_ja": 24,
    "live": {},  # 实时转写：上次选的音源 sources、语言 lang、悬浮窗样式 style（core/live.py）
    "speed": {},  # 各步骤的速度统计，旧版只有一份（都在 GPU 上跑）
    "speed_rt": {},
    "bench": {},  # 本机测速结果（core/bench.py），自动模式把实测最快的运行库排第一  # 按运行库分开的速度统计：运行库 -> 同 speed
}


def _fix_paths(o, old, new):
    """把设置里以旧数据目录开头的路径改到新目录（不分大小写）。"""
    if isinstance(o, dict):
        return {k: _fix_paths(v, old, new) for k, v in o.items()}
    if isinstance(o, list):
        return [_fix_paths(v, old, new) for v in o]
    if isinstance(o, str):
        low, base = o.lower(), str(old).lower()
        if low == base or low.startswith(base + "\\") or low.startswith(base + "/"):
            return str(new) + o[len(base):]
    return o


def migrate(old=None, new=None):
    """把改名前的数据目录里的运行库、模型、设置、密钥和任务逐项移到新目录。

    同一个盘里只是改名，不复制。新目录里已有同名项时不覆盖、留在旧目录；正被占用的
    （比如正在运行的开发用 venv）移不动也留下。旧目录空了就删掉。返回没搬走的项。
    """
    old, new = Path(old or OLD_HOME), Path(new or HOME)
    if not old.is_dir() or old.resolve() == new.resolve():
        return []
    new.mkdir(parents=True, exist_ok=True)
    left = []
    for item in old.iterdir():
        dst = new / item.name
        if dst.exists():
            left.append(item.name)
            continue
        try:
            os.replace(item, dst)
        except OSError:
            try:  # 不在同一个盘（新目录被指到别处）时复制过去再删
                shutil.move(str(item), str(dst))
            except OSError:
                left.append(item.name)
    cfg = new / "config.json"
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            fixed = _fix_paths(data, old, new)
            if fixed != data:
                cfg.write_text(json.dumps(fixed, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            pass
    try:
        old.rmdir()  # 只有空了才删得掉
    except OSError:
        pass
    return left


_migrated = False


def _ensure():
    global _migrated
    if not _migrated:
        _migrated = True
        # 指定了 CAPTIONJURY_HOME（测试用临时目录）时不碰旧目录
        if not os.environ.get("CAPTIONJURY_HOME"):
            migrate()
    JOBS.mkdir(parents=True, exist_ok=True)


def load_config():
    from . import engines  # engines 要用 store，放在这里免得循环导入
    _ensure()
    cfg = dict(DEFAULTS)
    if CONFIG.exists():
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        # 只支持 DeepSeek 时的旧设置名
        for old, new in (("deepseek_url", "proof_url"), ("deepseek_model", "proof_model")):
            if old in saved and new not in saved:
                saved[new] = saved[old]
        if "mode" not in saved and ("opt" in saved or "compare" in saved):  # 有模式之前的设置：按两个开关推出来
            opt, compare = saved.get("opt", True), saved.get("compare", saved.get("opt", True))
            saved["mode"] = "accurate" if opt and compare else "fast" if not opt and not compare else "custom"
        # 有「自动」之前的设置：运行库是引导页按驱动版本替用户选的，改成自动；已有的运行库路径照旧保留
        if "gpu_device" not in saved:
            saved["gpu_backend"] = "auto"
        if "apis" not in saved:  # 只有一个服务商接口时的旧设置：变成接口列表的第一个
            engines.migrate(saved)
            _migrate_custom_key(saved["apis"])
        cfg.update(saved)
    else:  # 还没有设置文件：默认一个 DeepSeek 接口
        fresh = {}
        engines.migrate(fresh)
        cfg.update(fresh)
    engines.apply_proof(cfg)
    # 去掉已经不支持的备用模型（Parakeet 在 2026-11-12 去掉了）；某种语言只勾了它的，改回默认
    backups = {}
    for lang, names in (cfg.get("backups") or {}).items():
        kept = [k for k in names if k in models.BACKUPS]
        backups[lang] = kept if kept or not names else list(models.DEFAULT_BACKUPS.get(lang, []))
    cfg["backups"] = backups or models.DEFAULT_BACKUPS
    if cfg["ffmpeg"] == "ffmpeg" and getattr(sys, "frozen", False) and BUNDLED_FFMPEG.is_file():
        cfg["ffmpeg"] = str(BUNDLED_FFMPEG)
    return cfg


def save_config(changes):
    cfg = load_config()
    changes = _proof_changes(cfg, dict(changes))
    cfg.update({k: v for k, v in changes.items() if k in DEFAULTS})
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return cfg


def _proof_changes(cfg, changes):
    """按旧字段改校对 AI 的（proof_mode / proof_provider / proof_url / proof_model）：转成改 proof_engine 和接口列表，
    不然读设置时又按 proof_engine 推回去，改了等于没改。"""
    if "proof_engine" in changes:
        return changes
    if changes.get("proof_mode") == "agent":
        changes["proof_engine"] = "agent"
    fields = {k[6:]: changes[k] for k in ("proof_provider", "proof_url", "proof_model") if k in changes}
    eid = cfg.get("proof_engine") or ""
    if changes.get("proof_mode") == "api" and not eid.startswith("api:") and cfg.get("apis"):
        eid = changes["proof_engine"] = "api:" + cfg["apis"][0]["id"]
    if fields and eid.startswith("api:"):
        apis = [dict(a) for a in cfg.get("apis") or []]
        for a in apis:
            if a["id"] == eid[4:]:
                a.update(fields)
        changes["apis"] = apis
    return changes


def _migrate_custom_key(apis):
    """旧版自定义地址的密钥存在 keys\custom.key，接口列表里的自定义接口按编号存（keys\custom<编号>.key）。
    升级时复制一份过去，不然原来能用的接口会显示没有密钥。DPAPI 加密的内容和文件名无关，直接复制就能解开。"""
    old = HOME / "keys" / "custom.key"
    for a in apis:
        new = HOME / "keys" / f"custom{a['id']}.key"
        if a.get("provider") == "custom" and old.exists() and not new.exists():
            shutil.copyfile(old, new)


def key_file(provider=None):
    """这个校对接口的密钥文件；不写接口时用设置里当前选的那个。"""
    _ensure()
    if not provider:
        cfg = load_config()
        provider = cfg.get("proof_key") or cfg["proof_provider"]
    if not provider.isalnum():
        raise ValueError("接口名不对")
    return KEYFILE if provider == "deepseek" else HOME / "keys" / f"{provider}.key"


def set_key(key, provider=None):
    """用 Windows DPAPI 加密：只有当前 Windows 账户能解开这个文件。"""
    _ensure()
    f = key_file(provider)
    f.parent.mkdir(parents=True, exist_ok=True)
    blob = win32crypt.CryptProtectData(key.strip().encode("utf-8"), "CaptionJury API key", None, None, None, 0)
    f.write_bytes(blob)


def get_key(provider=None):
    f = key_file(provider)
    if not f.exists():
        return None
    return win32crypt.CryptUnprotectData(f.read_bytes(), None, None, None, 0)[1].decode("utf-8")


def has_key(provider=None):
    return key_file(provider).exists()


def delete_key(provider=None):
    key_file(provider).unlink(missing_ok=True)


def new_job_dir():
    _ensure()
    jid = uuid.uuid4().hex[:12]
    d = JOBS / jid
    d.mkdir()
    return jid, d


# 界面的每次调用在各自的线程里跑（pywebview），快速连点时两次保存会同时写同一个任务文件。
# 加一把锁让读写排队；Windows 上目标文件正被别的进程读着时 replace 会失败，稍等重试几次。
_JOB_LOCK = threading.RLock()


def save_job(job):
    path = JOBS / job["id"] / "job.json"
    data = json.dumps(job, ensure_ascii=False)
    with _JOB_LOCK:
        tmp = path.with_name(f"job.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(data, encoding="utf-8")
        for k in range(10):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if k == 9:
                    tmp.unlink(missing_ok=True)
                    raise
                time.sleep(0.05)


def load_job(jid):
    _ensure()
    with _JOB_LOCK:
        return json.loads((JOBS / jid / "job.json").read_text(encoding="utf-8"))


BAD_NAME = set('<>:"/\\|?*')


def rename_job(jid, name):
    """改任务名（历史页显示的名字，导出字幕的文件名和交给 AI 的标题也跟着用它）。

    扩展名沿用原来的；去掉文件名里不能用的字符。导出过的路径清掉，下次按新名字导出。
    源文件是实时转写的录音（在数据目录的 recordings 里）时，录音文件一起改名，用这份录音的其他任务
    （比如从它重新转写的）的 source 跟着改；用户自己的视频和音频不动。返回新名字。
    """
    j = load_job(jid)
    stem = "".join(c for c in str(name or "") if c not in BAD_NAME and c >= " ").strip().rstrip(".")
    if not stem:
        raise ValueError("名字不能为空")
    suffix = os.path.splitext(j.get("name") or "")[1]
    src = Path(j.get("source") or "")
    if j.get("source") and src.parent == REC_DIR and src.exists():
        dst = src.with_name(stem + src.suffix)
        if dst != src:
            if dst.exists() and dst.resolve() != src.resolve():  # 只改大小写时 Windows 上 dst 就是 src
                raise ValueError("录音文件夹里已经有同名的录音，换个名字")
            _move_source(j, src, dst, "录音文件")
    j["name"] = stem + suffix
    j.pop("exports", None)
    save_job(j)
    return j["name"]


def _move_source(j, src, dst, what="源文件"):
    """把源文件 src 改名成 dst；用同一个文件的其他任务（比如从它重新转写的）的 source 跟着改。"""
    try:
        src.rename(dst)
    except OSError as e:
        raise ValueError(f"{what}改名失败（可能正在使用）：{e}")
    for d in JOBS.iterdir():
        f = d / "job.json"
        if d.name == j["id"] or not f.exists():
            continue
        try:
            o = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if o.get("source") == str(src):
            o["source"] = str(dst)
            if o.get("name") == src.name:
                o["name"] = dst.name
            o.pop("exports", None)
            save_job(o)
    j["source"] = str(dst)


def source_rename_target(j):
    """历史页改名后，要不要问用户同时改源文件名：返回改成的路径，不用问时返回 None。
    源文件不在了、是实时转写的录音（改任务名时已经一起改了）、名字本来就一样的，都不用问。"""
    src = Path(j.get("source") or "")
    if not j.get("source") or src.parent == REC_DIR or not src.is_file():
        return None
    dst = src.with_name(os.path.splitext(j["name"])[0] + src.suffix)
    return None if dst.name == src.name else dst


def rename_source(jid):
    """把任务的源文件改成和任务名一样（扩展名不变），返回新路径。"""
    j = load_job(jid)
    dst = source_rename_target(j)
    if dst is None:
        raise ValueError("源文件不在了，或者名字已经一样")
    src = Path(j["source"])
    if dst.exists() and dst.resolve() != src.resolve():
        raise ValueError(f"文件夹里已经有「{dst.name}」，没有改源文件名")
    _move_source(j, src, dst)
    save_job(j)
    return str(dst)


def list_jobs():
    """历史记录：每个任务的概要，新的在前。"""
    _ensure()
    out = []
    for d in JOBS.iterdir():
        f = d / "job.json"
        if not f.exists():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # 正在写或已损坏的任务文件跳过
            continue
        segs = j.get("segments", [])
        out.append({
            "id": j["id"], "name": j["name"], "source": j.get("source", ""), "created": j["created"],
            "duration": j.get("duration", 0), "lang": j.get("lang", ""), "opt": bool(j.get("opt")),
            "compare": bool(j.get("compare", j.get("opt"))), "speakers": len(j.get("speakers") or {}),
            "count": len(segs), "fix": sum(s.get("status") == "fix" for s in segs),
            "ask": sum(s.get("status") == "ask" for s in segs),
            "done": "written" in j, "written": j.get("written", []),
            # 没做完的任务：running（跑着或程序被关掉）、stopped（用户取消）、failed（出错）；有 params 的才能接着跑
            "state": j.get("state", "done" if "written" in j else "failed"), "error": j.get("error", ""),
            "params": j.get("params"), "diarize": bool(j.get("speakers")) or bool((j.get("params") or {}).get("diarize")),
            "no_punct": bool(j.get("no_punct")), "speaker_tags": bool(j.get("speaker_tags")),  # 导出选项，历史页的导出菜单用
            "live": bool(j.get("live")),
            "usage": (j.get("usage") or {}).get("total"),  # 这个任务用 AI 的合计（转写、实时和之后的翻译，usage.Meter）
        })
    return sorted(out, key=lambda x: x["created"], reverse=True)


def delete_job(jid):
    """删掉一个任务的目录（任务文件、音频和各模型的原始输出），不动源文件和导出的字幕。"""
    if not jid or not all(c in "0123456789abcdef" for c in jid):
        raise ValueError("任务编号不对")
    d = JOBS / jid
    if d.is_dir():
        shutil.rmtree(d)
