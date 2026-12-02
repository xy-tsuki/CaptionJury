"""app.open_ok：教程里的外部链接只放行 https。不需要模型和网络。"""
import os
import sys
import tempfile

os.environ.setdefault("CAPTIONJURY_HOME", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

OK = ["https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key", "https://aistudio.google.com/apikey"]
BAD = ["http://example.com", "file:///C:/Windows/system32/calc.exe", "javascript:alert(1)", "https://", "https://a.com/ x",
       "https://user@evil.com/", "ms-settings:", "", None, "https://a.com/\n", "C:\Windows\notepad.exe"]
for u in OK:
    assert app.open_ok(u), u
for u in BAD:
    assert not app.open_ok(u), u
assert app.Api().open_url("file:///C:/x") == {"error": "只能打开 https 开头的网址"}
print("open_url_unit ok")
