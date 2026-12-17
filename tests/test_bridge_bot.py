import datetime

import pytest

from bridge_bot.main import _clean_source, format_stats
from bridge_bot.storage import StartsStorage


@pytest.mark.asyncio
async def test_counts_starts_and_sources(tmp_path):
    st = StartsStorage(str(tmp_path / "s.db"))
    await st.init()
    now = datetime.datetime(2026, 12, 17, 12, 0)
    old = now - datetime.timedelta(days=10)

    assert await st.add_start(1, "a", None, now=old) is True
    assert await st.add_start(1, "a", "avito", now=now) is False
    assert await st.add_start(2, None, "avito", now=now) is True
    assert await st.add_start(3, None, None, now=now - datetime.timedelta(days=2)) is True

    s = await st.stats(now=now)
    assert s["total"] == 4
    assert s["unique"] == 3
    assert s["today_total"] == 2
    assert s["today_new"] == 1
    assert s["week_total"] == 3
    assert s["week_new"] == 2
    assert dict((src, (c, u)) for src, c, u in s["sources"]) == {"avito": (2, 2), "": (2, 2)}
    text = format_stats(s)
    assert "avito: 2 / 2" in text and "без метки" in text


def test_clean_source():
    assert _clean_source(None) is None
    assert _clean_source("") is None
    assert _clean_source("vk_ads-1") == "vk_ads-1"
    assert _clean_source("<b>") == "b"
