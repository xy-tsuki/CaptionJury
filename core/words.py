"""分词：只用来判断字幕在哪里断开不会切在词中间。中文用 jieba，带假名的（日语）用 TinySegmenter。

两个库都装不上或出错时 bounds() 返回 None，调用方退回按字形猜词的规则（subtitles._score）。
jieba 第一次分词要把词典读进内存（约 1 秒，之后有缓存文件会快一些），程序启动时在后台先读好（warm）。
"""
import functools
import logging
import os
import re
import threading

KANA = re.compile(r"[぀-ヿ]")
_lock = threading.Lock()
_jieba = None
_tiny = None
_broken = False


def _load():
    """第一次用时加载两个分词器，加载失败就记下，以后都不再试。"""
    global _jieba, _tiny, _broken
    if _broken or _tiny is not None:
        return not _broken
    with _lock:
        if _tiny is not None:
            return True
        try:
            import jieba
            import tinysegmenter
            jieba.setLogLevel(logging.WARNING)  # 不往控制台打「Building prefix dict」
            # 直接给词典的路径：jieba 默认经 pkg_resources 找词典，打包后找不到
            tok = jieba.Tokenizer(os.path.join(os.path.dirname(jieba.__file__), "dict.txt"))
            tok.initialize()
            _tiny, _jieba = tinysegmenter.TinySegmenter(), tok
        except Exception:  # 少了文件、打包漏了：退回旧规则，不影响导出
            _broken = True
    return not _broken


def warm():
    threading.Thread(target=_load, daemon=True).start()


def _tokens(text):
    if KANA.search(text):
        return _tiny.tokenize(text)
    return list(_jieba.cut(text, HMM=True))


@functools.lru_cache(maxsize=8192)
def bounds(text):
    """text 里词和词的分界：返回下标集合，p 在里面表示在第 p 个字前面断开不会切在词中间。分词器不能用时返回 None。"""
    if not text or not _load():
        return None
    try:
        toks = _tokens(text)
    except Exception:
        return None
    out, pos = set(), 0
    for t in toks:
        t = t.strip()
        if not t:
            continue
        at = text.find(t, pos)  # TinySegmenter 会丢掉空格，按位置找回去
        if at < 0:
            return None
        out.add(at)
        pos = at + len(t)
        out.add(pos)
    return frozenset(p for p in out if 0 < p < len(text))
