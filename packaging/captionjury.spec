# PyInstaller 打包配置：输出 dist\CaptionJury\CaptionJury.exe 和命令行版 CaptionJury-cli.exe（文件夹模式，启动快，安装包再把整个文件夹装进去）。
#     python -m PyInstaller packaging/captionjury.spec --noconfirm
# 在仓库根目录运行。
from pathlib import Path

import jieba
from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = Path(SPECPATH).parent
# jieba 只带主词典：分词用的 HMM 模型在 .py 文件里（会自动打包），词性标注、关键词提取的数据用不上（core/words.py）
JIEBA_DICT = Path(jieba.__file__).parent / "dict.txt"

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "ui"), "ui"), (str(JIEBA_DICT), "jieba")],  # 自带规则漏了也照样有词典
    # sherpa-onnx（无显卡轻量模式的 SenseVoice）的 onnxruntime 等 DLL 放在包的 lib 目录里，自动分析找不到
    binaries=collect_dynamic_libs("sherpa_onnx"),
    excludes=["tkinter", "unittest", "pydoc", "test", "jieba.lac_small", "jieba.analyse", "jieba.posseg"],
)
# PyInstaller 自带的 jieba 规则会把词性标注、关键词提取、paddle 模式的数据（约 25 MB）全带上，只留主词典
a.datas = [d for d in a.datas if not d[0].replace("\\", "/").startswith("jieba/") or d[0].replace("\\", "/") == "jieba/dict.txt"]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CaptionJury",
    icon=str(ROOT / "packaging" / "icon.ico"),
    console=False,
    upx=False,
)
# 命令行版（cli.py，issue #22）：控制台程序，和桌面版装在同一个文件夹里、共用依赖和自带的 FFmpeg
b = Analysis(
    [str(ROOT / "cli.py")],
    pathex=[str(ROOT)],
    datas=[(str(JIEBA_DICT), "jieba")],
    binaries=collect_dynamic_libs("sherpa_onnx"),
    excludes=["tkinter", "unittest", "pydoc", "test", "webview", "jieba.lac_small", "jieba.analyse", "jieba.posseg"],
)
b.datas = [d for d in b.datas if not d[0].replace("\\", "/").startswith("jieba/") or d[0].replace("\\", "/") == "jieba/dict.txt"]
exe_cli = EXE(
    PYZ(b.pure),
    b.scripts,
    [],
    exclude_binaries=True,
    name="CaptionJury-cli",
    icon=str(ROOT / "packaging" / "icon.ico"),
    console=True,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, exe_cli, b.binaries, b.datas, name="CaptionJury", upx=False)
