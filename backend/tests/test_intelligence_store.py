from datetime import datetime, timedelta, timezone

from app.services import intelligence_store as store


def test_archive_dedupes_searches_and_preserves_proof(tmp_path):
    path = tmp_path / "telegram.sqlite3"
    now = datetime.now(timezone.utc)
    raw = {"url": "https://t.me/example_ai/12", "source": "公开 AI 群", "text": "GLM 倍率 0.3", "at": now}
    item = {"key": "relay:glm", "category": "relay", "title": "GLM", "body": "倍率 0.3", "at": now,
            "evidence": [{"url": raw["url"], "source": raw["source"]}]}

    with store.connect(path, write=True) as db:
        assert store.save_messages(db, [raw, raw, dict(raw, url="https://t.me/example_ai/11", at=now-timedelta(days=31))]) == 2
        store.save_items(db, [item, dict(item, body="GLM 倍率 0.3")])
        store.save_items(db, [dict(item, key="different", category="news", title="版本更新")])
        assert store.prune_messages(db) == 1
        store.sample_ram(db, "collector", 4096)

    summary = store.overview(path)
    assert summary["entries"] == 2 and summary["messages"] == 1 and summary["ram_bytes"] == 4096
    assert summary["sources"] == [{"source": raw["source"], "messages": 1, "selected": 1}]
    first = store.search(path, limit=1)
    second = store.search(path, before=first["next_before"], limit=1)
    assert first["items"][0]["id"] != second["items"][0]["id"] and second["next_before"] is None
    filtered = store.search(path, category="relay", query="0.3", source=raw["source"], days=1)["items"]
    assert len(filtered) == 1 and filtered[0]["evidence"] == item["evidence"]
    assert store.search(path, query="%") == {"items": [], "next_before": None}


def test_missing_repository_returns_empty_without_initializing(tmp_path):
    path = tmp_path / "missing.sqlite3"
    assert store.overview(path)["ram_bytes"] is None
    assert store.search(path) == {"items": [], "next_before": None}
    assert not path.exists()
