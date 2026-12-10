from slamdeck.downloader import format_duration, format_views, looks_like_url


def test_looks_like_url():
    assert looks_like_url("https://www.youtube.com/watch?v=abc")
    assert looks_like_url("  youtu.be/abc ")
    assert looks_like_url("www.youtube.com/watch?v=abc")
    assert not looks_like_url("airhorn sound effect")
    assert not looks_like_url("bruh")


def test_format_duration():
    assert format_duration(5) == "0:05"
    assert format_duration(125) == "2:05"
    assert format_duration(36001) == "10:00:01"
    assert format_duration(None) == "?"


def test_format_views():
    assert format_views(4031022) == "4M views"
    assert format_views(131926) == "131.9K views"
    assert format_views(999) == "999 views"
    assert format_views(None) == ""


def test_thumbnail_url():
    from slamdeck.downloader import thumbnail_url

    assert thumbnail_url("abc123") == "https://i.ytimg.com/vi/abc123/mqdefault.jpg"


def test_thumbnails_off_by_default():
    from slamdeck.config import Settings

    assert Settings().show_thumbnails is False
    assert Settings.from_dict({}).show_thumbnails is False
