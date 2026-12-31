"""The compact row of the orchestrator feed: the exact server, numbers behind icons, the width goes to the name.

Owner 2026-12-22: «надо писать конкретный гуглвидео, ведь у него есть подадрес», «при расширении нужно домен растягивать,
а не стратегию», «больше данных показывать через значки, чтобы всё влезало».
"""

from orchestra.event_view import FEED_KINDS, _KIND_SHORT, feed_line, log_lines, matches
from orchestra.native_events import format_event

COLORS = {"good": "#0f0", "bad": "#f00", "warn": "#fa0", "muted": "#888", "fg": "#ddd"}
SERVER = "rr2---sn-gvnuxaxjvh-nbjl.googlevideo.com"
VIDEO = {"t": 0, "ev": "success", "pool": "tls", "host": "googlevideo.com", "sni": SERVER, "strategy": "multidisorder_midsld", "ok": 3,
         "why": "big", "in": 3_400_000, "kbs": 6200, "ip": "188.254.91.173", "port": 443, "ttfb": 23, "app": "brave.exe"}


def test_the_row_names_the_exact_server_and_the_site_it_is_learned_as():
    row = feed_line(VIDEO, COLORS)
    assert (row.name, row.site) == (SERVER, "googlevideo.com")
    assert row.text.count(SERVER) == 1  # not repeated in the details
    assert matches(row, text="googlevideo.com", only_important=False) and matches(row, text="nbjl", only_important=False)
    plain = feed_line({**VIDEO, "sni": ""}, COLORS)
    assert (plain.name, plain.site) == ("googlevideo.com", "")  # an address in the details is not a name
    ipv6 = feed_line({**VIDEO, "host": "google.com#6", "sni": "www.google.com"}, COLORS)
    assert (ipv6.name, ipv6.site, ipv6.v6) == ("www.google.com", "google.com", True) and "www.google.com (IPv6)" in ipv6.text


def test_numbers_of_the_row():
    row = feed_line(VIDEO, COLORS)
    assert (row.wait, row.got, row.short, row.call) == ("23 мс", "3,2 МБ", "6,1 МБ/с", False)
    call = feed_line({"t": 0, "ev": "success", "pool": "discord", "host": "104.29.132.0/24", "strategy": "s", "why": "voice_ok",
                      "ping": 73, "pings": 4, "pongs": 4, "ttfb": 60, "in": 52000}, COLORS)
    assert (call.wait, call.got, call.call) == ("73 мс", "51 КБ", True)
    fail = feed_line({**VIDEO, "ev": "fail", "why": "retrans", "resent": 3, "in": 0, "ttfb": -1}, COLORS)
    assert (fail.wait, fail.got, fail.short) == ("", "", "нет ответа ×3")


def test_a_saved_log_gives_the_same_row():
    lines = "\n".join(format_event(event) for event in (
        VIDEO,
        {"t": 0, "ev": "lock", "pool": "tls", "host": "googlevideo.com", "sni": SERVER, "strategy": "s", "n": 3},
        {"t": 0, "ev": "unlock", "pool": "tls", "host": "googlevideo.com", "sni": SERVER, "strategy": "s", "n": 3, "had": 64, "ip": "1.2.3.4"},
        {"t": 0, "ev": "syn_broken", "pool": "tls", "host": "googlevideo.com", "sni": SERVER, "strategy": "s", "n": 3, "ip": "1.2.3.4", "port": 443},
    ))
    head, rows = log_lines(lines, COLORS)
    assert not head and [row.kind for row in rows] == ["success", "lock", "unlock"]
    assert all((row.name, row.site) == (SERVER, "googlevideo.com") for row in rows)
    assert (rows[0].wait, rows[0].got) == ("23 мс", "") or rows[0].got == "3,2 МБ"
    assert rows[2].short == "3 неудачи подряд"


def test_every_kind_of_the_feed_has_an_icon_and_words():
    # yellow rows «rr1---sn-u14g55-5c… TLS» had neither: nobody could tell what they meant
    from orchestra.ui.feed_view import _KIND_ICON

    assert FEED_KINDS <= set(_KIND_ICON)
    assert FEED_KINDS - {"success", "fail", "unlock"} <= set(_KIND_SHORT)


def test_the_width_goes_to_the_name_first():
    from orchestra.ui.feed_view import columns

    unit, counts, full = 7, 90, 300
    narrow, middle, wide, huge = (columns(free, unit, counts, full) for free in (300, 560, 900, 1400))
    assert narrow.name >= unit * 13 and narrow.app == 0
    assert middle.name > middle.strategy and middle.wait == 0
    assert wide.name == full and wide.wait and wide.got
    assert huge.name == full and huge.strategy > wide.strategy
    for free in range(260, 1500, 7):
        cols = columns(free, unit, counts, full)
        assert cols.name + cols.app + cols.strategy + cols.wait + cols.got + cols.counts + cols.words <= max(free, counts + unit * 17)
        assert min(cols.name, cols.strategy) >= 0
        assert cols.name == full or not cols.wait  # the numbers never push the name out


def test_the_reason_of_a_failure_is_readable_in_a_usual_window():
    # 22.0.1.84 on win10, window 1296 wide: «канал звонка замолчал» was shown as «канал звонка…»
    from PyQt6.QtGui import QFont, QFontMetrics
    from PyQt6.QtWidgets import QApplication

    from orchestra.event_view import _KIND_SHORT
    from orchestra.native_events import SHORT_TEXT
    from orchestra.ui.feed_view import columns

    app = QApplication.instance() or QApplication([])
    base = QFont(app.font())
    base.setPixelSize(14)
    small = QFont(base)
    small.setPixelSize(12)
    metrics = QFontMetrics(small)
    bold = QFont(base)
    bold.setBold(True)
    full = QFontMetrics(bold).horizontalAdvance("rr2---sn-gvnuxaxjvh-nbjl.googlevideo.com") + 12
    unit = metrics.horizontalAdvance("0")
    cols = columns(unit * 105, unit, metrics.horizontalAdvance("✓ 9999  ✗ 999") + 10, full)
    texts = [text.format(kb=17, kbs=48) for text in SHORT_TEXT.values()] + list(_KIND_SHORT.values())
    cut = [text for text in texts if metrics.horizontalAdvance(text) > cols.words - 8]
    assert not cut


def test_the_right_button_offers_the_name_and_quick_actions() -> None:
    """Owner 31.12.2026: «скопировать домен по ПКМ, быстрые действия и меню»."""
    from orchestra.event_view import FeedLine
    from orchestra.ui.feed_view import line_actions

    line = FeedLine("success", "irc-ws.chat.twitch.tv", "tls", "вся строка", "", strategy="seqovl_652", name="irc-ws.chat.twitch.tv", site="twitch.tv")
    actions = [action for _icon, _text, action in line_actions(line) if action]
    assert actions == [
        ("copy", "irc-ws.chat.twitch.tv"), ("copy", "twitch.tv"), ("copy", "вся строка"), ("pin", "twitch.tv", "tls", "seqovl_652"),
        ("ban", "twitch.tv", "tls", "seqovl_652"), ("forget", "twitch.tv", "tls"), ("whitelist_add", "twitch.tv")]
    assert [a[0] for _i, _t, a in line_actions(FeedLine("peers", "83.94.71.0/24", "udp", "x", "")) if a] == ["copy", "copy"]
    assert line_actions(FeedLine("line_down", "", "", "x", "")) == []
