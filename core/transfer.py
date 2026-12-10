"""导入设置和 API 密钥的迁移文件（.cjx，Windows 上用迁移包里的 cj_transfer.py 导出）。

文件格式见迁移包的 cj_transfer.py（version 1：scrypt 派生密钥，HMAC-SHA256 做密钥流和校验）。
这里只做导入那一半，是 issue #30（配置导入导出）的起点。

用法（在自己的终端里运行，密码只在终端里输入，不显示、不记录）：
    .venv/bin/python -m core.transfer import 文件.cjx

密钥按原来的文件名存（Mac 存进钥匙串，Windows 用 DPAPI），设置合并进 config.json；
本机才有的设置（运行库、模型路径、录音设备、悬浮窗位置）迁移文件里本来就没有。
"""
import base64
import getpass
import hashlib
import hmac
import json
import sys
from pathlib import Path

from . import models, platform, store

FORMAT = "captionjury-transfer"
VERSION = 1


def _unb64(s):
    return base64.b64decode(s.encode("ascii"))


def _stream(key, nonce, data):
    out = bytearray(len(data))
    for i in range(0, len(data), 32):
        block = hmac.new(key, nonce + (i // 32).to_bytes(8, "big"), hashlib.sha256).digest()
        for j, b in enumerate(data[i:i + 32]):
            out[i + j] = b ^ block[j]
    return bytes(out)


def unseal(doc, password):
    """解开迁移文件，返回 (settings, keys)。密码不对或文件被改过时抛 ValueError。"""
    if doc.get("format") != FORMAT:
        raise ValueError("不是字幕对照组的迁移文件")
    if doc.get("version") != VERSION:
        raise ValueError(f"不认识的版本：{doc.get('version')}")
    s = doc["secret"]
    kdf = s["kdf"]
    salt, nonce, data = _unb64(s["salt"]), _unb64(s["nonce"]), _unb64(s["data"])
    k = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=kdf["n"], r=kdf["r"], p=kdf["p"],
                       maxmem=256 * 1024 * 1024, dklen=64)
    enc, mac = k[:32], k[32:]
    head = {"format": FORMAT, "version": VERSION, "kdf": kdf, "salt": s["salt"], "nonce": s["nonce"],
            "settings": doc["settings"]}
    head = json.dumps(head, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if not hmac.compare_digest(hmac.new(mac, head + data, hashlib.sha256).digest(), _unb64(s["tag"])):
        raise ValueError("密码不对，或者文件被改过")
    return doc["settings"], json.loads(_stream(enc, nonce, data).decode("utf-8"))["keys"]


def apply(settings, keys):
    """密钥存好、设置合并进 config.json。返回导入的密钥名和跳过的设置。

    keys 的名字是相对数据目录、不带 .key 的路径（deepseek、keys/openai、keys/custom1……）。
    设置直接合并进 config.json 原文（不经过 save_config 的白名单），旧字段由 load_config 照常迁移。
    小内存的 Mac 不导入备用模型的选择：Windows 选的是本机的 MiMo / Whisper，这里跑不动，留着默认的云端模型。
    """
    for name, text in keys.items():
        if ".." in Path(name).parts:
            raise ValueError(f"密钥名不对：{name}")
        platform.save_secret(store.HOME / (name + ".key"), text.strip())
    skipped = []
    settings = dict(settings)
    if models.LOW_MEMORY and "backups" in settings:
        settings.pop("backups")
        skipped.append("backups（备用模型：这台 Mac 用默认的云端模型）")
    store.HOME.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(store.CONFIG.read_text(encoding="utf-8")) if store.CONFIG.exists() else {}
    live = settings.pop("live", None)
    cfg.update(settings)
    if isinstance(live, dict):
        cfg["live"] = (cfg.get("live") or {}) | live
    store.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return sorted(keys), skipped


def main(argv):
    if len(argv) != 3 or argv[1] != "import":
        sys.exit("用法：python -m core.transfer import 文件.cjx")
    doc = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    try:
        settings, keys = unseal(doc, getpass.getpass("迁移文件的密码（输入时不显示）："))
    except ValueError as e:
        sys.exit(str(e))
    names, skipped = apply(settings, keys)
    print(f"已导入 {len(names)} 个密钥（只显示名字）：" + "、".join(names))
    apis = settings.get("apis") or []
    print(f"设置合并了 {len(settings)} 项，服务商接口 {len(apis)} 个：" + "、".join(a.get("name") or a.get("provider", "?") for a in apis))
    if skipped:
        print("没导入：" + "；".join(skipped))
    print(f"数据目录：{store.HOME}。程序开着的话请关掉重开。确认能用以后，把 .cjx 文件删掉。")


if __name__ == "__main__":
    main(sys.argv)
