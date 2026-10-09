"""图文发布：每个平台一个模块，公共部分在 common.py。发布入口在 publish.py。"""
from . import csdn, zhihu

PLATFORMS = {m.ID: m for m in (zhihu, csdn)}
