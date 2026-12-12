import unittest

from app import worker
from app.collectors import schedule
from app.models import FeedKind
from app.services import runtime_settings


class CollectModuleRegistryTests(unittest.TestCase):
    """抓取间隔按模块登记一次（issue #7）：设置项、定时任务、设置页的行都从登记表长出来。"""

    def test_every_module_gets_a_setting_with_its_default(self):
        for m in schedule.COLLECT_MODULES:
            field = runtime_settings.BY_KEY[m.key]
            self.assertEqual((field.kind, field.default, field.group), ("int", m.default, "schedule"), m.job)
            self.assertIn(m.label, field.label)

    def test_registry_is_consistent(self):
        jobs = [m.job for m in schedule.COLLECT_MODULES]
        keys = [m.key for m in schedule.COLLECT_MODULES]
        self.assertEqual(len(set(jobs)), len(jobs))
        self.assertEqual(len(set(keys)), len(keys))
        for m in schedule.COLLECT_MODULES:
            FeedKind(m.kind)                                       # 登记的类型都真实存在
            self.assertIn(m.runs_in, ("worker", "browser"))

    def test_worker_schedules_exactly_the_worker_modules(self):
        expected = {m.job for m in schedule.COLLECT_MODULES if m.runs_in == "worker"}
        self.assertEqual(set(worker.INTERVAL_KEYS) - {"pain"}, expected)
        self.assertEqual(worker.INTERVAL_KEYS["gh"], "github_interval_minutes")

    def test_settings_page_still_has_the_keys_collectors_read(self):
        for key in ("x_search_interval_minutes", "epwk_interval_minutes", "xhs_search_interval_minutes",
                    "social_search_interval_minutes", "rss_interval_minutes", "telegram_interval_minutes"):
            self.assertIn(key, runtime_settings.BY_KEY)


if __name__ == "__main__":
    unittest.main()
