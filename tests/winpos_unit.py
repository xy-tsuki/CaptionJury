"""悬浮窗摆放规则（core/winpos.place）的单元测试，不需要图形界面。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core.winpos import place  # noqa: E402

# 用户的实际配置：主屏 4K 150%（任务栏 60 像素），副屏 1080p 100% 在右下方
MONS = [((0, 0, 3840, 2100), 1.5, True), ((3840, 906, 5760, 1946), 1.0, False)]

# 第一次打开：主屏工作区下方正中，尺寸按 150% 放大
r = place(None, MONS)
assert r == (1200, 1650, 2640, 2010), r  # 960×240 放大到 1440×360，离任务栏 60×1.5 像素

# 上次在副屏上：照旧
assert place((4000, 1500, 4960, 1650), MONS) == (4000, 1500, 4960, 1650)

# 上次存下的位置在屏幕外（混合缩放算错的 y=1920 逻辑像素那种）：放回主屏下方
bad = (1440 * 1.5, 1920 * 1.5, 1440 * 1.5 + 1440, 1920 * 1.5 + 225)
assert place(tuple(int(v) for v in bad), MONS) == place(None, MONS)

# 一大半在屏幕里、一部分露在外面：挪回工作区里，大小不变
r = place((2600, 1950, 4040, 2175), MONS)
assert r == (2400, 1875, 3840, 2100), r

# 大半在屏幕外：当作找不到，放回默认位置
assert place((3000, 2000, 4440, 2225), MONS) == place(None, MONS)

# 比工作区还大：缩到工作区大小
r = place((3840, 906, 7000, 3000), MONS)
assert r == (3840, 906, 5760, 1946), r

# 拔掉副屏后，原来在副屏的位置放回主屏
assert place((4000, 1500, 4960, 1650), MONS[:1]) == place(None, MONS[:1])

# 拿不到显示器信息时不出错
assert place(None, []) == (0, 0, 960, 240)

# 拖动：move 整体平移（可以拖到负坐标的副屏上），size 左上角不动、不小于最小尺寸
from core.winpos import dragged  # noqa: E402
assert dragged((100, 100, 500, 300), -700, 20, "move") == (-600, 120, -200, 320)
assert dragged((100, 100, 500, 300), 50, 40, "size", (320, 70)) == (100, 100, 550, 340)
assert dragged((100, 100, 500, 300), -300, -200, "size", (320, 70)) == (100, 100, 420, 170)

print("winpos_unit: 全部通过")
