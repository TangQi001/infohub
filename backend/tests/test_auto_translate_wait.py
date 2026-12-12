import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.models import FeedKind
from app.services.auto_translate import awaiting_page


def entry(status, age_minutes):
    return SimpleNamespace(page_status=status, fetched_at=datetime.now(timezone.utc) - timedelta(minutes=age_minutes))


class AwaitingPageTests(unittest.TestCase):
    def test_new_github_entry_without_readme_waits(self):
        self.assertTrue(awaiting_page(entry(None, 1), FeedKind.github_trending))
        self.assertTrue(awaiting_page(entry("pending", 1), FeedKind.github_trending))

    def test_ready_failed_or_old_entries_do_not_wait(self):
        self.assertFalse(awaiting_page(entry("ready", 1), FeedKind.github_trending))
        self.assertFalse(awaiting_page(entry("failed", 1), FeedKind.github_trending))
        self.assertFalse(awaiting_page(entry(None, 30), FeedKind.github_trending))

    def test_other_kinds_never_wait(self):
        self.assertFalse(awaiting_page(entry(None, 1), FeedKind.rss))


if __name__ == "__main__":
    unittest.main()
