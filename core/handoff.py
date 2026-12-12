"""命令行的 Agent 校对交接（issue #22）。

桌面端「复制给 Agent」是流水线线程停下来等用户粘贴；命令行没有人在旁边等，所以改成按批交接：
流水线走到要 AI 回答的地方，把这一批的材料（提示词和输入数据）记进任务目录的 handoff.json，然后整个任务停下，
状态记成 waiting（命令行返回）。用户的 Agent（Codex、Claude Code……）用 `cli.py proof-next` 取材料，
自己处理后用 `cli.py proof-submit` 交回，回复按材料的指纹存进 handoff_replies.json；全部交齐后接着跑任务，
流水线再走到同一个地方时，指纹一样就直接用存好的回复，接着用现有的校验（deepseek._proof_batch）。
校验没过的条目由 _proof_batch 带着原因要求只重写这几条：这又是一批新材料（指纹里带着上一轮的回复和反馈），
所以「只重试校验失败的条目」不用另写逻辑。

桌面端接着跑同一个任务时也先查这里存好的回复（pipeline._Agent），命令行交过的不用再粘贴。
"""
import hashlib
import json
import os
import threading
import time
import uuid

from . import deepseek

PENDING = "handoff.json"
REPLIES = "handoff_replies.json"
BATCH = 60  # 命令行交给 Agent 时每批多少句（0 表示全文一次给完）；会话模型的上下文够大，批大一点少来回几次
_LOCK = threading.Lock()  # 校对分批并发跑（deepseek.proofread 的线程池），几批同时登记材料
STEPS = {"outline": "AI 大纲", "proof": "AI 校对"}


def key(step, system, payload, history=()):
    """一批材料的指纹：步骤、提示词、输入数据和这一批之前的（回复, 反馈）。"""
    raw = json.dumps([step, system, payload, [list(h) for h in history]], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path, data):
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for k in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows 上别的进程正读着
            if k == 9:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def prompt(system, payload, history=()):
    """交给 Agent 的完整提示词。重试的那一批附上上一轮的回复和要改的地方。"""
    text = deepseek.prompt_text(system, payload)
    for raw, feedback in history:
        text += "\n\n你上一次的回复是：\n" + raw + "\n\n" + feedback
    return text


def reply(d, k):
    """存好的回复：(解析出的 JSON, 原文)，没有时 None。"""
    got = _read(d / REPLIES, {}).get(k)
    return (got["reply"], got["raw"]) if got else None


def save_reply(d, k, reply_obj, raw, by="cli"):
    with _LOCK:
        data = _read(d / REPLIES, {})
        data[k] = {"reply": reply_obj, "raw": raw, "by": by, "at": time.time()}
        _write(d / REPLIES, data)


def clear(d):
    """开始（接着）跑任务时清掉上一轮登记的材料：还没回答的，这一轮跑到时会重新登记。"""
    (d / PENDING).unlink(missing_ok=True)


def add(d, step, system, payload, history=()):
    """登记一批要 Agent 回答的材料，返回它的指纹。"""
    k = key(step, system, payload, history)
    with _LOCK:
        data = _read(d / PENDING, {"batches": []})
        if not any(b["key"] == k for b in data["batches"]):
            ids = [r["id"] for r in payload.get("segments", []) if isinstance(r, dict) and "id" in r]
            data["batches"].append({
                "key": k, "step": step, "system": system, "input": payload,
                "retry": [{"reply": r, "feedback": f} for r, f in history],
                "ids": [ids[0], ids[-1]] if ids else None, "answered": False,
            })
            # 校对分批并发登记，顺序不定：按句子编号排好，「下一批」总是最靠前的那批
            data["batches"].sort(key=lambda b: (b["step"] != "outline", (b["ids"] or [0])[0], len(b["retry"])))
            _write(d / PENDING, data)
    return k


def pending(d, everything=False):
    """还没回答的材料（everything 时包括已回答的）。"""
    return [b for b in _read(d / PENDING, {"batches": []})["batches"] if everything or not b["answered"]]


def material(b, n=None, total=None):
    """给命令行输出的一批材料。"""
    return {
        "batch": b["key"], "step": b["step"], "step_name": STEPS.get(b["step"], b["step"]),
        "index": n, "total": total, "ids": b["ids"], "retry": bool(b["retry"]),
        "prompt": prompt(b["system"], b["input"], [(r["reply"], r["feedback"]) for r in b["retry"]]),
        "system": b["system"], "input": b["input"],
        "reply_format": ("一个 JSON 对象：{\"outline\": \"大纲正文\", \"terms\": [\"专有名词\", ...]}" if b["step"] == "outline" else
                         "一个 JSON 对象：{\"items\": [{\"ids\": [编号, ...], \"text\": \"改后的文字\", \"reason\": \"依据\", \"uncertain\": false}, ...]}"),
    }


def submit(d, k, text):
    """交回一批的回复。先查格式（和桌面端粘贴时一样），不对返回原因；对了存下，返回 None。

    k 为空时交给最靠前的那批。返回 (错误, 这批的指纹)。
    """
    todo = pending(d)
    if not todo:
        return "这个任务现在没有等 Agent 回答的材料", None
    b = next((x for x in todo if x["key"] == k), None) if k else todo[0]
    if b is None:
        done = next((x for x in pending(d, True) if x["key"] == k), None)
        return ("这一批已经交过了" if done else f"找不到这一批材料：{k}"), None
    try:
        obj = deepseek.parse_reply(text)
    except ValueError as e:
        return str(e), b["key"]
    why = deepseek.check_shape(b["step"], obj)
    if why:
        return why, b["key"]
    if b["step"] == "proof":
        bad = [i for i, it in enumerate(obj["items"]) if not isinstance(it, dict) or "ids" not in it]
        if bad:
            return f"items 里第 {bad[0] + 1} 项不是带 ids 的对象", b["key"]
    save_reply(d, b["key"], obj, str(text))
    with _LOCK:
        data = _read(d / PENDING, {"batches": []})
        for x in data["batches"]:
            if x["key"] == b["key"]:
                x["answered"] = True
        _write(d / PENDING, data)
    return None, b["key"]


def preview(b, obj):
    """交回的校对结果里结构上套用不了的条目（编号不在这批、不相邻、跨说话人……），先告诉 Agent；
    接着跑时流水线会再要一次这些条目（deepseek._proof_batch），这里只是提前说。"""
    if b["step"] != "proof":
        return []
    # 输入里每句的写法见 deepseek._row：primary 是 Qwen 的文字，only_others 是只有其他模型听到的补插段
    own = {r["id"]: {"qwen": r.get("primary", ""), "speaker": r.get("speaker"), "extra": bool(r.get("only_others"))}
           for r in b["input"].get("segments", []) if isinstance(r, dict) and "id" in r}
    out, taken = [], set()
    for it in obj.get("items") or []:
        if not isinstance(it, dict):
            continue
        why = deepseek.structure_error(it, own, taken)
        if why:
            out.append({"ids": it.get("ids"), "error": why})
        else:
            taken.update(int(i) for i in it["ids"])
    return out
