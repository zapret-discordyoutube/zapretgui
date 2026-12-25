"""Картина блокировок по сайтам в журнале (владелец 2026-12-19: «блокируют по-разному, программа должна понимать»)."""

from __future__ import annotations

from orchestra.block_picture import pictures, summary_lines
from orchestra.native_events import details_text


def _ev(kind, host="phncdn.com", why="", strategy="s1", t=100, **kw):
    return {"t": t, "ev": kind, "pool": "tls", "host": host, "strategy": strategy, "why": why, **kw}


def test_a_site_cut_by_volume_is_named_so_with_advice_and_names():
    events = [_ev("fail", why="stalled", strategy=f"s{i}", sni="ei.phncdn.com", app="chrome.exe") for i in range(5)]
    events += [_ev("fail", why="retrans", strategy="s9"), _ev("success", host="ok.com")]
    [site] = [s for s in pictures(events) if s.host == "phncdn.com"]
    assert (site.ok, site.fail, site.main_kind, len(site.tried)) == (0, 6, "обрыв по объёму", 6)
    lines = summary_lines(events, title="ИТОГ ЗАПУСКА", now=0)
    text = "\n".join(lines)
    assert "ИТОГ ЗАПУСКА: сайты с блокировкой — 1" in text
    assert "обрыв по объёму ×5" in text and "ни одна не сработала" in text and "большие ответы" in text
    assert "ei.phncdn.com" in text and "chrome.exe" in text and "ok.com" not in text


def test_ip_ban_and_what_worked_are_shown():
    events = [_ev("unreach", host="www.pornhub.com"), _ev("fail", host="x.com", why="rst"),
              _ev("fail", host="x.com", why="rst", strategy="s2"), _ev("success", host="x.com", strategy="s3")]
    text = "\n".join(summary_lines(events, now=0))
    assert "адрес не принимает соединение" in text and "сработала s3" in text


def test_provider_stub_is_its_own_kind():
    events = [_ev("fail", host="porno365.plus", why="dpi_redirect", loc="blocked.mgts.ru", strategy=f"s{i}") for i in range(2)]
    text = "\n".join(summary_lines(events, now=0))
    assert "заглушка провайдера вместо сайта (http) ×2" in text and "https-ссылка" in text


def test_speed_lines_rank_strategies_of_a_site_and_name_moves():
    from orchestra.block_picture import speed_lines

    events = [_ev("success", host="meduza.io", strategy="slow", ttfb=400, kbs=900, **{"in": 70000}) for _ in range(3)]
    events += [_ev("success", host="meduza.io", strategy="fast", ttfb=100, kbs=6200, **{"in": 900000}) for _ in range(2)]
    # a small answer: its «speed» is not shown
    events.append(_ev("success", host="meduza.io", strategy="tiny", ttfb=300, kbs=4, **{"in": 1000}))
    events += [_ev("success", host="one.com", strategy="only", ttfb=50), _ev("success", host="1.2.3.0/24", strategy="a", ttfb=9),
               _ev("success", host="1.2.3.0/24", strategy="b", ttfb=90)]
    events.append({"t": 100, "ev": "faster", "pool": "tls", "host": "meduza.io", "strategy": "fast", "from": "slow", "n": 75,
                   "ms_old": 400, "ms_new": 100})
    text = "\n".join(speed_lines(events, now=0))
    assert "СКОРОСТЬ: сайты, где сработали разные стратегии — 1" in text
    assert "meduza.io [TLS] — быстрее всех fast: ответ 100 мс ×2, загрузка 6,1 МБ/с; tiny: ответ 300 мс ×1; slow: ответ 400 мс ×3" in text
    assert "4 КБ/с" not in text
    assert "закрепление перешло на более быструю: meduza.io [TLS] — fast вместо slow: быстрее на 75 %" in text
    assert "one.com" not in text and "1.2.3.0/24" not in text
    assert speed_lines([_ev("success", ttfb=10)], now=0) == []


def test_a_certificate_the_browser_refuses_is_not_blamed_on_strategies():
    events = [_ev("fail", host="tbank.ru", why="client_alert", strategy=f"s{i}") for i in range(5)]
    events += [_ev("fail", host="tbank.ru", why="fake_reached", strategy="s9"), _ev("browser_refuses", host="tbank.ru", strategy="pass", alert=48)]
    text = "\n".join(summary_lines(events, now=0))
    assert "браузер не доверяет сертификату сайта ×5, стратегия ломает соединение ×1" in text and "стратегии ни при чём" in text
    assert "она не подходит" not in text
    # the site opened with another strategy: the refusals before were the strategies' own
    text = "\n".join(summary_lines(events + [_ev("success", host="tbank.ru", strategy="good")], now=0))
    assert "стратегия ломает соединение ×6" in text and "сертификату" not in text


def test_events_before_since_are_left_out():
    assert summary_lines([_ev("fail", why="rst", t=1), _ev("fail", why="rst", t=2)], since=50, now=0) == []


def test_details_name_the_full_server_name():
    assert details_text({"sni": "ei.phncdn.com", "ip": "1.2.3.4", "port": 443}).startswith("ei.phncdn.com · 1.2.3.4:443")


def test_a_site_that_answers_slowly_is_not_called_blocked():
    # discord.com in a report of 22.0.1.98: «0✓/0✗ · обрыв по объёму ×1 · ни одна не сработала», the server answered after 9.8 s
    fail = {"t": 1, "ev": "fail", "pool": "tls", "host": "discord.com", "strategy": "alt9", "why": "stalled"}
    late = {"t": 2, "ev": "late", "pool": "tls", "host": "discord.com", "strategy": "alt9"}
    text = "\n".join(summary_lines([fail, late], now=10))
    assert "сайты с блокировкой" not in text and "ни одна не сработала" not in text
    assert "отвечают поздно, но не закрыты: discord.com ×1" in text and "сам сайт" not in text
    # a real cut of another strategy stays a block, the taken back failure is only mentioned
    cut = dict(fail, strategy="alt5", why="retrans")
    text = "\n".join(summary_lines([fail, late, cut, dict(cut, t=3)], now=10))
    assert "запрос не доходит (по имени) ×2" in text and "обрыв по объёму" not in text
    assert "поздних ответов: 1" in text and "отвечают поздно" not in text
    # the server itself said that it had not answered yet; since then such a request is waited for and ends as a success
    waited = {"t": 3, "ev": "success", "pool": "tls", "host": "discord.com", "strategy": "alt9", "held": 9300, "said": "held"}
    text = "\n".join(summary_lines([fail, dict(late, said="held"), waited], now=10))
    assert "discord.com ×2, из них медлил сам сайт: 2" in text and "сайты с блокировкой" not in text
