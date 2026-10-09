"""图文发布：每个平台一个模块，见 common.py。"""
from . import csdn, zhihu

PLATFORMS = {m.ID: m for m in (zhihu, csdn)}
