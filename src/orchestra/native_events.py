"""События встроенного оркестратора: строки JSON, которые движок дописывает в файл.

Движок пишет их отдельным потоком (orch_events.c), по строке на событие:
{"t":1797504970,"ev":"lock","pool":"tls","host":"youtube.com","strategy":"fake_google","ok":3.00,"fail":0.00,"n":3}
Программа читает новые строки с конца файла и превращает их в строки журнала.
"""

from __future__ import annotations

import json
import os
from datetime import datetime


class EventTail:
    """Читает строки, которые появились в файле после прошлого вызова."""

    def __init__(self, path: str):
        self.path = str(path)
        self._offset = 0
        self._rest = b""

    def reset(self) -> None:
        self._offset = 0
        self._rest = b""

    def read(self) -> list[dict]:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self._offset:
            # the file was started over
            self.reset()
        if size == self._offset:
            return []
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            data = f.read(size - self._offset)
        self._offset += len(data)
        data = self._rest + data
        lines = data.split(b"\n")
        self._rest = lines.pop()
        events = []
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                event = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("ev"):
                events.append(event)
        return events


# the engine learns a named site over IPv6 apart from the same site over IPv4 (ORCH_V6_TAG of orch_core.h):
# its key is the name + "#6". IPv6 is never switched off (owner 2026-12-18), each family finds its own strategy
V6_TAG = "#6"


def site_name(host: str) -> str:
    """The site name without the IP family tag: rutracker.org#6 -> rutracker.org (for lists, copying, the whitelist)."""
    host = str(host or "")
    return host[: -len(V6_TAG)] if host.endswith(V6_TAG) and len(host) > len(V6_TAG) else host


def site_label(host: str) -> str:
    """How a site key reads in the program: rutracker.org#6 -> «rutracker.org (IPv6)»."""
    name = site_name(host)
    return f"{name} (IPv6)" if name != str(host or "") else name


# почему движок решил «сработала» или «не сработала» (поле why события)
WHY_TEXT = {
    "complete": "ответ пришёл целиком",
    "closed": "сервер закрыл соединение после ответа",
    "client_closed": "программа получила ответ целиком и закрыла соединение",
    "big": "получено {kb} КБ",
    "udp_answer": "есть ответ",
    # игры и прочий UDP (движок 2026-12-20): успех — только когда обмен продолжается, а не первый ответ
    "udp_sustained": "обмен с сервером идёт: сервер отвечает и дальше",
    "udp_cut": "сервер ответил на первые пакеты, потом замолчал, хотя программа продолжала слать",
    "cut": "поток оборван на {kb} КБ",
    "silent": "сервер не ответил",
    "rst": "соединение сброшено",
    "alert": "отказ TLS",
    "gave_up": "браузер не дождался ответа",
    "retrans": "запрос уходил повторно без ответа",
    "no_answer": "нет ответа на запросы",
    "udp_no_answer": "нет ответа",
    "throttled": "скорость урезана: {kbs} КБ/с",
    "stalled": "запрос остался без ответа",
    "quic_ok": "QUIC-соединение установлено",
    "quic_stuck": "QUIC: ответ на первый пакет, дальше рукопожатие застряло",
    "cut_late": "соединение оборвалось позже, на {kb} КБ, после маленького ответа",
    "stalled_late": "соединение замерло позже, на {kb} КБ, после маленького ответа",
    "client_alert": "браузер отверг ответ сервера (ошибка TLS)",
    "client_alert_late": "браузер позже отверг ответ сервера (ошибка TLS)",
    # движок 2026-12-22: сервер подтвердил больше байт, чем послал браузер (iana.org)
    "fake_reached": "сервер принял поддельный пакет стратегии за запрос браузера и ответил на него{bytes}",
    "unheard": "сервер отвечает, но браузер не принимает его ответ и шлёт запрос заново",
    "dpi_redirect": "вместо сайта провайдер подсунул переадресацию на {loc}",
    "closed_early": "сервер закрыл соединение сразу после запроса, ничего не отдав",
    "syn_broken": "стратегия кладёт данные в первый пакет соединения (syndata), а на такой пакет сервер не ответил",
    "udp_stalled_late": "звонок оборвался посреди разговора: программа шлёт, а сервер уже 4 с молчит",
    # звонки Discord (движок 2026-12-22): судят по ответам голосового сервера на пинги, а не по первому ответу
    "voice_ok": "звонок идёт: голосовой сервер отвечает и дальше",
    "voice_cut": "голосовой сервер ответил на первые пакеты и замолчал: пинги без ответа",
    "voice_lost": "звонок оборвался посреди разговора: сервер перестал отвечать на пинги",
    # служебный канал звонка Discord (*.discord.media; движок 2026-12-22): раньше удачей был первый ответ через 0,1 с
    "chat_ok": "служебный канал звонка живёт: сервер отвечает и через полминуты",
    "chat_cut": "служебный канал звонка замолчал: Discord шлёт, а сервер больше не отвечает",
    "chat_late": "служебный канал звонка оборвался после долгой работы: сервер перестал отвечать",
    "small": "сайт ответил на запрос браузера",
    "addr_down": "адрес сайта сейчас не отвечает вовсе",
    "answered": "сервер ответил: путь открыт (протокол не браузерный — дальше соединение живёт само)",
    # долгие соединения (DoH, синхронизация, управление VPN; движок 2026-12-21): вопросы и ответы без пауз
    "dialogue": "долгое соединение: сервер быстро отвечает на запросы программы",
}

# what such a failure usually means on a Russian network (TSPU, see the orchestrator v2 research of 2026-12-17);
# a hint for the user and the researcher, not a proof
BLOCK_KIND = {
    "silent": "тишина после запроса: блокировка по имени сайта или по адресу",
    "retrans": "запрос не доходит до сервера: блокировка по имени сайта или по адресу",
    "no_answer": "запрос не доходит до сервера: блокировка по имени сайта или по адресу",
    # без повтора причины: строка журнала пишет «причина: вид блокировки» («соединение сброшено: соединение
    # сброшено: …» в журнале владельца 2026-12-18)
    "rst": "фильтр провайдера или сам сервер",
    "alert": "фильтр подменил ответ или сервер отказал",
    "throttled": "замедление: скорость упирается в потолок",
    "stalled": "поток замер после части ответа: похоже на обрыв по объёму, как у ТСПУ",
    "udp_no_answer": "протокол режут целиком (часто QUIC)",
    "udp_cut": "фильтр пропускает первые пакеты и режет поток дальше (так режут игры и VPN)",
    "quic_stuck": "QUIC пропущен только до рукопожатия: браузер ждёт его около 10 с и уходит на TCP — страница открывается с задержкой",
    "cut_late": "первый ответ прошёл под обрывом, а следующие запросы по тому же соединению упёрлись в обрыв по объёму (около 16 КБ, как у ТСПУ) — страница висит",
    "stalled_late": "первый ответ прошёл под обрывом, а следующие запросы по тому же соединению упёрлись в обрыв по объёму (около 16 КБ, как у ТСПУ) — страница висит",
    "client_alert": "чаще всего поддельный пакет стратегии дошёл до сервера и испортил соединение (ERR_SSL_PROTOCOL_ERROR), реже браузер не принял сертификат сайта",
    "client_alert_late": "поддельный пакет стратегии дошёл до сервера и испортил соединение — браузер показывает ERR_SSL_PROTOCOL_ERROR",
    "fake_reached": "сайт не виноват: стратегия здесь портит соединение",
    "unheard": "похоже, поддельный пакет стратегии дошёл до сервера и сбил соединение",
    "dpi_redirect": "страница-заглушка блокировки: фильтр узнал сайт по имени в http-запросе и ответил за сервер",
    "closed_early": "стратегия, похоже, портит запрос (или соединение закрывает фильтр): картинки и стили с этого сервера не загрузятся",
    "syn_broken": "сам адрес открыт: соединение сломала стратегия, она уходит в конец очереди для этого сайта",
    "udp_stalled_late": "так выглядит «5000 мс» в Discord: голосовой сервер перестал получать или отдавать звук; следующий звонок получит другую стратегию",
    "voice_cut": "так выглядит «5000 мс» в Discord: стратегия провела только начало звонка; Discord сам пробует снова раз в минуту, и он получит другую стратегию",
    "chat_cut": "так выглядит звонок, где никого не слышно и Discord переподключается каждые 10–30 с при обычном пинге: ключи звонка идут по этому каналу; следующее подключение получит другую стратегию",
    "chat_late": "Discord сразу подключится заново; при повторе стратегия сменится",
    "voice_lost": "так выглядит «5000 мс» в Discord; Discord переподключится сам, при повторе стратегия сменится",
    "addr_down": "молчит и стратегия, которая здесь работала: адрес закрыт или недоступен, стратегия не виновата — неудача не засчитана, знания ждут, когда адрес оживёт",
}


def _fake_bytes(event: dict) -> str:
    """(браузер послал 185 байт, сервер подтвердил 681; соединение сброшено, чтобы браузер сразу попробовал снова)."""
    sent, acked = _count(event.get("sent")), _count(event.get("acked"))
    if sent <= 0 or acked <= sent:
        return ""
    reset = "; соединение сброшено, чтобы браузер сразу попробовал снова" if _count(event.get("reset")) else ""
    return f" (браузер послал {sent} байт, сервер подтвердил {acked}{reset})"


# код отказа TLS (RFC 8446, раздел 6.2): чем именно ответил сервер или фильтр
TLS_ALERT = {
    0: "закрыл соединение", 10: "неожиданное сообщение", 20: "испорченная запись", 22: "слишком длинная запись",
    40: "не договорились о шифровании", 42: "плохой сертификат", 43: "неподдерживаемый сертификат", 44: "отозванный сертификат",
    45: "просроченный сертификат", 46: "сертификат не принят", 47: "неверный параметр", 48: "неизвестный центр сертификатов",
    49: "доступ запрещён", 50: "не смог разобрать запрос", 51: "ошибка расшифровки", 70: "не та версия TLS",
    71: "слабое шифрование", 80: "внутренняя ошибка сервера", 86: "недопустимый откат версии", 90: "отменено",
    109: "не хватает расширения", 110: "лишнее расширение", 112: "не знает такого имени", 116: "нужен сертификат",
    120: "не поддерживает протокол",
}


def alert_text(event: dict) -> str:
    code = _count(event.get("alert"))
    return f"{TLS_ALERT.get(code, 'неизвестный код')}, код {code}" if code > 0 else ""


def srv_refuses_text(event: dict) -> str:
    """Сервер сам отказывает и проверенной стратегии (движок, orch_alert_counts): doh.sb в журнале пользователя 2026-12-22
    отказал и без обхода, и на чужое имя, а оркестратор забраковал стратегию с 3776 удачами и перебрал ещё полсотни."""
    n = _count(event.get("n"))
    more = f", отказов с прошлой такой строки: {n}" if n > 1 else ""
    code = alert_text(event)
    return (f"сервер {event.get('ip') or '?'} сам отказывает{f' ({code})' if code else ''}, хотя стратегия {event.get('strategy') or '?'} здесь "
            f"уже много раз работала: она остаётся, перебор не начинается, пока отказы не продлятся несколько минут{more}")


def browser_refuses_text(event: dict) -> str:
    """Браузер отвергает ответ сайта и без обхода (движок, orch_browser_refusal_counts): cdn.tbank.ru в отчёте 22.0.1.89
    подписан российским центром сертификатов, Chrome ему не доверяет, а журнал назвал сломанными полсотни стратегий."""
    n = _count(event.get("n"))
    more = f", отказов с прошлой такой строки: {n}" if n > 1 else ""
    code = alert_text(event)
    # без обхода соединение может обрывать сам фильтр: тогда движок судит по трём стратегиям без поддельных пакетов
    how = " с любой стратегией" if str(event.get("strategy") or "pass") != "pass" else " и без обхода"
    head = f"браузер отверг ответ сайта{how}{f' ({code})' if code else ''}: "
    tail = f". Стратегии ни при чём, неудачей это не считается{more}"
    cert, name, ip = str(event.get("cert") or ""), str(event.get("sni") or event.get("host") or "?"), str(event.get("ip") or "?")
    whose, issuer = str(event.get("cert_for") or ""), str(event.get("cert_by") or "")
    # сертификат посмотрела сама программа (orchestra.certificate_check)
    if cert == "foreign":
        why = f"сервер {ip} показывает чужой сертификат{f' (для {whose})' if whose else ''}, а не для {name}"
    elif cert == "expired":
        why = f"сертификат {name} просрочен"
    elif cert == "untrusted":
        why = f"сертификат {name} выпустил{f' «{issuer}»' if issuer else ' центр'}, которому Windows не доверяет"
    elif cert == "ok":
        why = f"сертификат {name} программа проверила, он в порядке: дело в самом браузере, его расширении или антивирусе"
    else:
        why = "чаще всего он не доверяет сертификату сайта (например, российскому «Russian Trusted CA»)"
    if event.get("hosts_line") and cert != "ok":
        why += f". Этот адрес задан в файле hosts: уберите строку «{ip} {name}», если сайт не работает"
    return head + why + tail


def why_text(event: dict) -> str:
    why = str(event.get("why") or "")
    template = WHY_TEXT.get(why, "")
    if not template:
        return ""
    try:
        kb = max(1, round(int(event.get("in") or 0) / 1024))
    except (TypeError, ValueError):
        kb = 0
    text = template.format(
        kb=kb,
        kbs=_count(event.get("kbs")) if _count(event.get("kbs")) > 0 else "?",
        loc=str(event.get("loc") or "другой сайт"),
        bytes=_fake_bytes(event),
    )
    if why == "retrans" and _count(event.get("resent")) > 0:
        text += f" (повторов {_count(event.get('resent'))})"
    if why == "alert" and alert_text(event):
        text += f" ({alert_text(event)})"
    # a stuck QUIC handshake turns QUIC off only for a short while, then another strategy is tried (engine 2026-12-18)
    off = _count(event.get("off"))
    if off > 0:
        text += f"; QUIC здесь выключен на {max(1, round(off / 60))} мин, потом попробуем другую стратегию"
    return text


# why the engine chose a strategy for a connection of a site being learned (the n of a choose event)
CHOOSE_REASON = {
    1: "работала на этом сайте",
    2: "ещё не пробовали здесь: лучшая по опыту этого компьютера",
    3: "лучшие уже пробуют соседние соединения, их итог ещё не ясен",
    4: "случайная проверка менее известной",
    5: "pass последним: сайт из списка известных заблокированных",
    6: "здесь не сработала ни одна: наименее плохая",
    7: "QUIC здесь ненадолго выключен: застревал, браузер сразу идёт на TCP, потом пробуем другую стратегию",
    20: "этот адрес по QUIC ещё ни разу не ответил: браузер сразу идёт на TCP и не ждёт, скоро проверим QUIC снова",
    8: "ещё не пробовали здесь, но работает у этого сайта по другому протоколу IP",
    9: "ещё не пробовали здесь, но работает у соседних адресов этой же сети",
    10: "ещё не пробовали здесь, но работает у других сайтов на серверах этой же сети",
    11: "закреплённая не работает на серверах этой сети (работает на других): здесь подбирается своя",
    12: "проба: может оказаться быстрее закреплённой",
    13: "работала на этом сайте и самая быстрая из рабочих",
    14: "российская сеть: сначала без обхода (pass), если не откроется — обычный подбор",
    15: "ещё не пробовали здесь, но работает у других людей с тем же провайдером (подсказка сервера отчётов)",
    16: "так же надёжна и быстра, как другая, но проще: меньше лишних пакетов",
    17: "поддельные пакеты здесь доходят до сервера и сбивают его: сначала стратегии без подделок",
    18: "подбор для одного этого сервера: другие серверы сайта открываются",
    19: "сервер отвечает, но браузер отвергает ответ при разных стратегиях: проверяем без обхода, не в самом ли сайте дело",
}


def ms_text(value) -> str:
    """180 мс, 1,2 с."""
    ms = float(value or 0)
    if ms <= 0:
        return "?"
    return f"{round(ms)} мс" if ms < 1000 else f"{ms / 1000:.1f} с".replace(".", ",")


def speed_text(value) -> str:
    """850 КБ/с, 6,1 МБ/с."""
    kbs = float(value or 0)
    if kbs <= 0:
        return "?"
    return f"{round(kbs)} КБ/с" if kbs < 1024 else f"{kbs / 1024:.1f} МБ/с".replace(".", ",")


def faster_text(event: dict) -> str:
    """Why the lock moved (an event «faster»): how much faster, first answer and download before and after."""
    parts = [f"быстрее на {_count(event.get('n'))} %"]
    if float(event.get("ms_old") or 0) > 0 and float(event.get("ms_new") or 0) > 0:
        parts.append(f"ответ {ms_text(event.get('ms_old'))} → {ms_text(event.get('ms_new'))}")
    if float(event.get("kbs_old") or 0) > 0 and float(event.get("kbs_new") or 0) > 0:
        parts.append(f"загрузка {speed_text(event.get('kbs_old'))} → {speed_text(event.get('kbs_new'))}")
    return ", ".join(parts)


def said_text(event: dict) -> str:
    """Что ответил сам сервер, когда движок его спросил (движок: ask_server). Раньше любой поздний ответ назывался «медленный
    сервер, а не блокировка», хотя журнал этого не доказывал (вопрос владельца 2026-12-25: «уверен, что это сайт, а не ТСПУ?»)."""
    said = str(event.get("said") or "")
    if said == "held":
        return "сервер подтвердил: запрос получил, ответ ещё не отправлял"
    if said == "lost":
        missing = _count(event.get("missing"))
        size = f" (не хватает {missing} Б)" if 0 < missing < 1024 else f" (не хватает {_kb(missing)})" if missing else ""
        return f"сервер ответ уже отправил, но он не дошёл{size}: теряется по дороге"
    if said == "unheard":
        return "до сервера дошёл не весь запрос: теряется по дороге"
    return "проверочный вопрос серверу: ответа не видно" if _count(event.get("asked")) > 0 else ""


def late_text(event: dict) -> str:
    """A failure taken back (an event «late»): the server answered after the «no answer» verdict."""
    dur = float(event.get("dur") or 0)
    when = f" через {dur / 1000:.1f} с после запроса".replace(".", ",") if dur > 0 else ""
    why = {"held": "медлил сам сайт, это не блокировка", "lost": "ответ терялся по дороге: линия или фильтр провайдера",
           "unheard": "запрос терялся по дороге: линия или фильтр провайдера"}.get(
        str(event.get("said") or ""), "полной блокировки нет, а кто задержал ответ, сайт или связь, не видно")
    return f"сервер всё же ответил{when}: неудача снята, {why}"


def line_text(event: dict) -> str:
    """Линия стоит (движок, orch_line): сайты молчат или отвечают с опозданием все сразу, фильтр так не умеет. Неудачи
    этих секунд стратегиям не записываются (автоотчёты 2026-12-22: 38 из 255 «ничего не подбирается» были об этом)."""
    n = _count(event.get("n"))
    if str(event.get("ev") or "") == "line_up":
        return (f"линия снова отвечает, стояла {_count(event.get('sec'))} с; за это время не записано неудач: {n}")
    back = _count(event.get("relocked"))
    more = f"; возвращено закреплений: {back}" if back else ""
    return (f"стоит сама линия, а не блокировка: в {n} разных сетях сайты отвечают с опозданием или молчат даже там, где "
            f"всегда открывались без обхода. Неудачи этих секунд стратегиям не записываются{more}")


def rest_text(event: dict) -> str:
    """Безымянный адрес UDP не ответил ни с одной стратегией (движок: orch_rest). Автоотчёты 24–25.12.2026: из 51 516 таких
    адресов, которые вообще отвечали, после 16 разных стратегий ожили только 74, а впустую на молчащие ушло 146 тысяч попыток."""
    app = str(event.get("app") or "").strip()
    who = f" программе {app}" if app else ""
    return (f"адрес не ответил{who} ни с одной из {_count(event.get('n'))} стратегий: собеседник выключен или адрес закрыт. Перебор "
            "остановлен, программа идёт туда без обхода, а стратегии проверяются изредка")


def rest_over_text(event: dict) -> str:
    """Адрес, на котором перебор остановлен, ответил сам (движок: orch_rest_answered): обход ему не нужен."""
    app = str(event.get("app") or "").strip()
    return f"адрес ответил{f' программе {app}' if app else ''} без обхода: он был выключен, а не закрыт. Обход для него не подбирается"


def portal_text(event: dict) -> str:
    """Провайдер отправляет на свою страницу даже проверку связи самой Windows (движок: orch_portal): не оплачен счёт или
    сеть просит войти. Автоотчёты 24–25.12.2026: balance.beeline.ru, promo.south.rt.ru; 9 человек прислали 15 563 «неудачи»
    одного только steamconnecttest.com, а оркестратор перебирал стратегии и терял закрепления."""
    to = str(event.get("loc") or "").strip() or "свою страницу"
    if str(event.get("ev") or "") == "portal_over":
        return (f"сайты больше не переадресуются на {to}: это длилось {_count(event.get('sec'))} с, за это время не записано "
                f"неудач: {_count(event.get('n'))}")
    back = _count(event.get("relocked"))
    more = f"; возвращено закреплений: {back}" if back else ""
    return (f"провайдер вместо интернета отправляет на {to}: похоже, закончились деньги на счёте или сеть просит войти. "
            f"Откройте эту страницу в браузере. Обход тут не поможет, неудачи стратегиям не записываются{more}")


def tunnel_text(event: dict) -> str:
    """Соединения уходят в VPN-туннель этого компьютера (движок: orch_tunnels). Провайдер видит там только шифр, обход не
    нужен. ПК владельца 2026-12-24: чужой тестовый туннель оборвал IPv6, а журнал пять раз сказал «провайдер сменил
    блокировку» и сбросил 37 закреплений."""
    name, driver = str(event.get("name") or "").strip(), str(event.get("driver") or "").strip()
    what = f"«{name}»" if name else "без имени"
    if driver and driver.lower() != name.lower():
        what += f" ({driver})"
    if str(event.get("ev") or "") == "tunnel_over":
        # n 0: пакеты туннеля шли мимо движка, считать соединения было некому
        passed = f" через него прошло без обхода соединений: {_count(event.get('n'))}" if event.get("n") else " он шёл мимо движка"
        return (f"через VPN-туннель {what} больше ничего не идёт; за {_count(event.get('sec'))} с{passed}. "
                "Соединения идут напрямую, обход для них работает")
    if str(event.get("ev") or "") == "tunnel_past":
        return (f"всё, что идёт внутри VPN-туннеля {what}, теперь проходит мимо движка: обход там не нужен, а процессор и "
                "задержка экономятся. То, что сама программа VPN шлёт в интернет, движок видит как раньше")
    return (f"соединения идут через VPN-туннель {what}. Провайдер их не видит: обход для них не включается, а удачи и "
            "неудачи не записываются, пока туннель работает")


def relock_text(event: dict) -> str:
    """Закрепление вернулось: n 1 — сервер всё же ответил, 0 — стояла сама линия."""
    why = "сервер всё же ответил" if _count(event.get("n")) == 1 else "молчала сама линия, а не сайт"
    return f"закрепление возвращено: {why}"


def part_text(event: dict) -> str:
    """Часть сайта на своих серверах получает свой подбор (движок: orch_part). n 1 — обрыв по объёму, 0 — неудачи подряд."""
    where = f" ({event.get('net')})" if event.get("net") else ""
    why = ("там провайдер обрывает большие ответы, а остальной сайт открывается" if _count(event.get("n")) == 1
           else "там не работает то, что открывает остальной сайт")
    return f"часть сайта {site_label(str(event.get('from') or '?'))} на своих серверах{where}: {why}. Дальше у неё свой подбор и своё закрепление"


def chat_end_text(event: dict) -> str:
    """Служебный канал звонка закрылся раньше, чем его можно было оценить (движок: chat_end_say)."""
    who = {"client": "закрыл сам Discord", "server": "закрыл сервер", "reset": "сброшен"}.get(str(event.get("by") or ""), "закрыт")
    text = f"служебный канал звонка прожил {_count(event.get('dur')) / 1000:.0f} с, {who}"
    wait = int(event.get("wait") or 0)
    if wait >= 1000:
        text += f", последние слова Discord ждали ответа {wait / 1000:.0f} с (повторов: {_count(event.get('resent'))})"
    return text + ": стратегия не оценена"


_UNJUDGED = {
    "gave_up": "программа закрыла соединение, не дождавшись ответа",
    "left": "программа закрыла соединение посреди ответа",
    "unused": "соединение открыто про запас: программа поздоровалась с сервером и ничего не спросила",
    "short": "ответ слишком короткий, чтобы судить по нему об обходе",
    "tunnel": "соединение открыто до включения VPN и оборвалось вместе с этим",
    "refused": "сервер отказал до первого слова программы: закрыт порт или адрес, стратегия тут ни при чём",
    "server_held": "сервер подтвердил: запрос получил, ответа ещё не отправлял. Медлит сам сайт, стратегия тут ни при чём",
    "past_engine": "часть пакетов этого адреса прошла мимо движка, ответа он мог не увидеть: стратегия тут ни при чём",
    "server_slow": "сервер почти минуту держит запрос и сам подтверждает, что ещё не отвечал: так сайты ждут новостей, стратегия тут ни при чём",
}


def unjudged_text(event: dict) -> str:
    """Сайт раз за разом остаётся без оценки (движок: unjudged_say). В отчётах 2026-12-22 у 1,2 % сайтов шли попытка за
    попыткой, и ни одна строка не говорила почему."""
    why = _UNJUDGED.get(str(event.get("why") or ""), "оценить нечего")
    return f"соединений без оценки: {_count(event.get('n'))}, последнее: {why}"


def quic_dead_text(event: dict) -> str:
    """Адрес молчит по QUIC (движок с 2026-12-31: quic_silent). Chrome ждёт такой ответ 0,35 с на каждом новом соединении."""
    n, minutes = _count(event.get("n")), max(1, round(float(event.get("sec") or 0) / 60))
    return (f"адрес по QUIC ни разу не ответил ({n} {_plural(n, 'попытка', 'попытки', 'попыток')}), а другие сайты отвечают: браузер "
            f"{minutes} мин сразу идёт на TCP и не ждёт, потом QUIC проверим снова другой стратегией. Насовсем он не выключается")


def hang_text(event: dict) -> str:
    """Ответ замер посреди передачи (движок: hang_check). Браузер об этом не знает и держится за соединение: в отчётах
    2026-12-22 после 41 % обрывов он две минуты ничего не делал на этом сайте."""
    kb, wait = _kb(_count(event.get("in"))), f"{_count(event.get('wait')) / 1000:.1f} с".replace(".", ",")
    if not _count(event.get("in")) and str(event.get("ev")) == "hung":  # mute_check: на первый запрос не ответил никто
        return (f"сервер {wait} молчит на первый запрос, а эта стратегия здесь ещё не работала: движок закрыл соединение, "
                "чтобы браузер сразу попробовал следующую, а не ждал")
    if event.get("whole"):  # ничего не оборвано посередине: запрос ушёл, а ответа на него нет
        if str(event.get("ev")) == "resumed":
            return f"сервер всё же ответил на запрос через {wait}: полной блокировки нет"
        return (f"запрос ушёл, и {wait} ни байта в ответ, а другие сайты в это время отвечают: движок закрыл это соединение, "
                "чтобы программа сразу открыла новое, а не ждала")
    if str(event.get("ev")) == "resumed":
        return f"ответ замер на {kb} и продолжился сам через {wait}: это была пауза, а не обрыв"
    return (f"ответ замер на {kb}, {wait} ни байта, а другие сайты в это время отвечают: движок закрыл это соединение, "
            "чтобы программа сразу открыла новое, а не ждала")


def choose_reason(n: int, host: str = "", event: dict | None = None) -> str:
    """Why a strategy was chosen (the n of a choose event); 8 names the other IP family of this site, 12 (a probe of a
    locked site) the lock it may beat and how fast that one answers here."""
    if n == 12 and event and event.get("from"):
        known = f", ответ {ms_text(event.get('ms_new'))}" if float(event.get("ms_new") or 0) > 0 else ""
        return f"проба: может оказаться быстрее закреплённой {event.get('from')} (у неё ответ {ms_text(event.get('ms_old'))}{known})"
    if n == 16 and event and event.get("from"):
        # движок кладёт в kbs_old / kbs_new «вес» обеих стратегий: лишние пакеты и вызовы на соединение
        heavy, light = _count(event.get("kbs_old")), _count(event.get("kbs_new"))
        weight = f" (вес {light} против {heavy})" if heavy > 0 else ""
        return f"так же надёжна и быстра, как {event.get('from')}, но проще: меньше лишних пакетов{weight}"
    if n == 8:
        other = "IPv4" if str(host or "").endswith(V6_TAG) else "IPv6"
        return f"ещё не пробовали здесь, но работает у этого сайта по {other}"
    return CHOOSE_REASON.get(n, "")


def unlock_facts(event: dict) -> str:
    """Сколько удач было у снятой стратегии, какой сервер стал последним и сколько неудач новых серверов не вошло в счёт:
    в журнале пользователя 2026-12-22 стояло только «3 неудач подряд», а сняли стратегию три разных закрытых сервера."""
    if "had" not in event:
        return ""
    facts = [f"до этого удач: {_count(event.get('had'))}"]
    if event.get("ip"):
        facts.append(f"последний сервер {event['ip']}")
    if _count(event.get("held")) > 0:
        facts.append(f"ещё неудач на новых серверах: {_count(event.get('held'))}")
    return "; " + ", ".join(facts)


def unlock_reason(n: int) -> str:
    """Why a lock was dropped: n failures in a row; -1 one cut by volume; -2 the QUIC handshake got stuck;
    -3 the browser refused the server's answer (the strategy broke the connection); -4 the provider answered a plain
    HTTP request with a redirect to its stub page."""
    if n == -2:
        return "застрял QUIC"
    if n == -3:
        return "стратегия сломала соединение"
    if n == -4:
        return "заглушка провайдера вместо сайта"
    if n < 0:
        return "обрыв по объёму"
    return f"{n} {_plural(n, 'неудача', 'неудачи', 'неудач')} подряд" if n else ""

SHORT_TEXT = {
    "cut": "обрыв {kb} КБ",
    "silent": "тишина",
    "rst": "сброс",
    "alert": "отказ TLS",
    "retrans": "нет ответа",
    "no_answer": "нет ответа",
    "udp_no_answer": "нет ответа",
    "throttled": "замедление {kbs} КБ/с",
    "stalled": "замер",
    "quic_stuck": "застрял QUIC",
    "cut_late": "обрыв {kb} КБ позже",
    "stalled_late": "замер {kb} КБ позже",
    "client_alert": "отказ браузера",
    "client_alert_late": "отказ браузера",
    "fake_reached": "подделка дошла",
    "unheard": "ответ не принят",
    "dpi_redirect": "заглушка",
    "closed_early": "закрыто сразу",
    "syn_broken": "syndata без ответа",
    "udp_stalled_late": "звонок оборвался",
    "voice_cut": "звонок замолчал",
    "voice_lost": "звонок оборвался",
    "chat_cut": "звонок затих",
    "chat_late": "звонок прервался",
    "addr_down": "адрес молчит",
}


def short_reason(event: dict) -> str:
    """Two or three words for the compact feed row; the full reason goes to the tooltip."""
    template = SHORT_TEXT.get(str(event.get("why") or ""), "")
    if not template:
        return ""
    kb = max(1, round(_count(event.get("in")) / 1024))
    kbs = _count(event.get("kbs"))
    text = template.format(kb=kb, kbs=kbs if kbs > 0 else "?").replace(" ? КБ/с", "")
    again = _count(event.get("resent"))
    return f"{text} ×{again}" if again > 1 else text


def block_kind(event: dict) -> str:
    """How the site was most likely blocked, from the reason of a failure; empty for successes."""
    why = str(event.get("why") or "")
    if why == "cut":
        kb = _count(event.get("in")) / 1024
        if 12 <= kb <= 26:
            return "обрыв по объёму, как у ТСПУ (около 16 КБ)"
        return "ответ оборван на середине"
    if "/" in str(event.get("host") or "") and why in ("silent", "udp_no_answer", "no_answer", "retrans"):
        # адрес без имени: участник раздачи, игрок, узел VPN — чаще всего он просто выключен (2026-12-22: 2/3 таких неудач)
        return "собеседник выключен или недоступен, либо его адрес закрыт"
    if why == "stalled" and event.get("said") == "held":
        return "сервер сам держит запрос, это не блокировка"
    return BLOCK_KIND.get(why, "")


def ping_text(event: dict) -> str:
    """Пинги звонка Discord — то число, которое он показывает сам: «пинг 74 мс (ответов 11 из 12)»."""
    sent, back = _count(event.get("pings")), _count(event.get("pongs"))
    if sent <= 0:
        return ""
    ping = event.get("ping")
    known = f"пинг {ms_text(ping)}" if isinstance(ping, (int, float)) and ping >= 0 and back else "пинг без ответа"
    text = f"{known} (ответов {min(back, sent)} из {sent})"
    silent = event.get("silent")
    if str(event.get("ev")) == "fail" and isinstance(silent, (int, float)) and silent > 0:
        text += f", сервер молчит {silent / 1000:.0f} с"
    return text


def details_text(event: dict) -> str:
    """Where and how the connection went, in plain words: 104.16.1.1:443 · ответ через 80 мс · 1,2 с · ↑2 КБ ↓17 КБ."""
    parts = []
    sni = str(event.get("sni") or "")
    if sni:
        # the full name the browser asked for: the site key is cut (ei.phncdn.com is learned as phncdn.com)
        parts.append(sni)
    ip, port = str(event.get("ip") or ""), _count(event.get("port"))
    if ip:
        parts.append(f"[{ip}]:{port}" if ":" in ip and port else (f"{ip}:{port}" if port else ip))
    ttfb = event.get("ttfb")
    if isinstance(ttfb, (int, float)) and ttfb >= 0:
        parts.append(f"ответ через {int(ttfb)} мс")
    dur = event.get("dur")
    if isinstance(dur, (int, float)) and dur >= 0:
        parts.append(f"{dur / 1000:.1f} с".replace(".", ","))
    out, inb = _count(event.get("out")), _count(event.get("in"))
    if "out" in event and (out or inb):
        parts.append(f"↑{_kb(out)} ↓{_kb(inb)}")
    # the speed means something only while the answer kept coming (a kept-alive idle connection looks slow)
    if _count(event.get("kbs")) > 0 and str(event.get("why") or "") in ("big", "throttled", "cut"):
        parts.append(f"{_count(event.get('kbs'))} КБ/с")
    if ping_text(event):
        parts.append(ping_text(event))
    if _count(event.get("inr")) > 0:
        parts.append(f"повторов от сервера: {_count(event.get('inr'))}")
    # пакеты ответа приходили не по порядку: на линии потери (движок с 22.0.1.81, раньше такой ответ считался оборванным)
    if _count(event.get("holes")) > 0:
        parts.append(f"потерь по пути: {_count(event.get('holes'))}")
    # самая долгая остановка посреди ответа, после которой он продолжился сам: по ней видно, сколько ждать до слова «обрыв»
    if _count(event.get("gap")) >= 1000:
        parts.append(f"остановка {_count(event.get('gap')) / 1000:.1f} с".replace(".", ","))
    # столько из этого времени сервер молчал, потому что его ни о чём не просили: в скорость не входит
    idle = _count(event.get("idle"))
    if idle >= 1000 and str(event.get("why") or "") in ("big", "throttled", "cut"):
        parts.append(f"из них пауза {idle / 1000:.1f} с".replace(".", ","))
    # the browser's requests after the server spoke, and the oldest one still waiting (engine 2026-12-18):
    # «запросов 1, без ответа 4,0 с» reads as "the handshake passed, the page data was swallowed"
    if "req" in event:
        req, wait = _count(event.get("req")), event.get("wait")
        waiting = isinstance(wait, (int, float)) and wait >= 0
        if req or waiting:
            text = f"запросов {req}"
            if waiting:
                text += f", без ответа {wait / 1000:.1f} с".replace(".", ",")
            parts.append(text)
        # движок с 22.0.1.84: Windows повторяет запрос, который не дошёл; без повторов сервер его получил и держит у себя
        if waiting and event.get("why") == "stalled" and "ask_resent" in event:
            again = _count(event.get("ask_resent"))
            if again >= 2 or not event.get("said"):
                parts.append(f"запрос не доходил, повторов {again}" if again >= 2 else "запрос до сервера дошёл")
    # YouTube держит запрос прямого эфира, пока не готов следующий кусок: раньше это считалось обрывом
    if _count(event.get("held")) >= 2000:
        parts.append(f"ответа ждали {_count(event.get('held')) / 1000:.1f} с".replace(".", ","))
    if str(event.get("ev") or "") != "late" and said_text(event):  # у «late» это уже сказано главными словами строки
        parts.append(said_text(event))
    if event.get("alone"):
        parts.append("других соединений в это время не было, поэтому ждали дольше")
    if event.get("unasked") == "left":
        parts.append("программа сама уже закрыла свою сторону")
    if event.get("refused"):
        parts.append("программе сразу отказано, чтобы взяла запасной сервер")
    return " · ".join(parts)


def addr_blocked_text(event: dict) -> str:
    """The engine saw many strategies fail alike on one address of a site (event «addr_blocked»)."""
    ip, n = str(event.get("ip") or ""), _count(event.get("n"))
    if event.get("first"):
        return (f"сервер {ip} молчит на стратегию, которая открывает другие серверы этого сайта. "
                "Программа сразу проверяет, не закрыт ли сам адрес")
    return f"адрес {ip} не открывается: {n} разных стратегий подряд без удачи (тишина или отказ). Программа проверяет, закрыт ли сам адрес"


def addr_fallback_text(event: dict) -> str:
    """What the search for another address found (GUI event «addr_fallback»)."""
    bad, ip, tried = str(event.get("bad_ip") or ""), str(event.get("ip") or ""), _count(event.get("n"))
    if event.get("probe"):
        return _probe_text(event)
    if event.get("sni_block"):
        return (f"адрес {bad} открыт: с другим именем сервер отвечает — провайдер режет имя сайта, другой адрес не нужен, "
                "нужна стратегия, которая прячет имя (оркестратор продолжает подбор)")
    if event.get("noname"):
        return (f"имя сайта на адресе {bad} узнать не удалось: браузер спрашивает DNS сам (DoH), "
                "а соседние адреса этой сети его не называют — другой адрес искать не для чего")
    search = _search_text(event)
    if ip and event.get("redirect"):
        return (f"вместо {bad} движок ведёт все соединения на {ip} — другой адрес того же сайта, он отвечает с его именем; "
                f"файл hosts не меняется, подмена на сутки{search}")
    if not ip and event.get("probe_was") == "tls_silent":
        return (f"другого рабочего адреса вместо {bad} не нашлось{search or f' (проверено {tried})'} — стратегии на этом адресе "
                "больше не перебираются: TLS к нему режут с любым именем; раз в 2 минуты программа проверяет, не ответит ли он снова")
    if ip:
        return f"вместо закрытого {bad} взят {ip}: записан в hosts на сутки (блок «Запасные адреса»), кэш DNS очищен{search}"
    return f"другого рабочего адреса вместо {bad} не нашлось{search or f' (проверено {tried})'}"


def dns_stub_text(event: dict) -> str:
    """DNS провайдера ведёт сайт на заглушку (orchestra.dns_stub)."""
    bad, ip = str(event.get("bad_ip") or ""), str(event.get("ip") or "")
    done = (f"в hosts записан настоящий адрес {ip} (блок «Запасные адреса»), кэш DNS очищен" if ip
            else "настоящий адрес записать не вышло")
    return (f"DNS провайдера ведёт сайт на {bad}: там не сайт, а заглушка с чужим сертификатом, стратегии ни при чём; {done}. "
            "Чтобы провайдер не подменял адреса и других сайтов, выберите шифрованный сервер на странице «Настройка DNS»")


# у серверов видео YouTube чужой адрес фильм не отдаёт, зато плеер сам знает запасной сервер
_SPARE_TEXT = ("это один из серверов видео, заменить его нечем, но у плеера есть запасной: движок будет сразу отказывать, "
               "и плеер перейдёт на него без ожидания; раз в 2 минуты программа проверяет, не ответит ли этот снова")


def _probe_text(event: dict) -> str:
    """Проба адреса по уровням (orchestra.address_fallback.probe_address): что ответило и что из этого следует."""
    bad, verdict, tls = str(event.get("bad_ip") or ""), str(event.get("probe") or ""), str(event.get("tls") or "")
    try:
        tcp = int(event.get("tcp_ms"))
    except (TypeError, ValueError):
        tcp = -1
    ping = event.get("ping")
    parts = [f"подключение: {'ответ за ' + str(tcp) + ' мс' if tcp >= 0 else 'нет ответа'}"]
    if tls:
        parts.append("TLS с чужим именем: " + {"ok": "ответил", "refused": "сервер отказал (это тоже ответ)", "silent": "тишина"}.get(tls, tls))
    if ping is not None:
        parts.append(f"пинг: {'есть' if ping else 'нет'}")
    facts = ", ".join(parts)
    if event.get("hosts"):
        if verdict == "ip_banned":
            return f"адрес {bad} из файла hosts закрыт по IP ({facts}) — он уходит из hosts, программа перепроверяет адреса hosts"
        if verdict == "net_down":
            return f"адрес {bad} из файла hosts не проверить: не отвечают и контрольные адреса ({facts})"
        return f"адрес {bad} из файла hosts не закрыт ({facts}) — остаётся в hosts: дело в имени сайта, нужна стратегия"
    if verdict == "ip_banned":
        return f"адрес {bad} закрыт по IP ({facts}; другие адреса отвечают) — " + (_SPARE_TEXT if event.get("spare") else "программа ищет сайту другой адрес")
    if verdict == "net_down":
        return f"адрес {bad} не проверить: не отвечают и контрольные адреса ({facts}) — похоже, пропал интернет"
    if verdict == "tls_silent":
        return (f"адрес {bad} принимает подключение, а на TLS молчит и с чужим именем ({facts}) — TLS к адресу режут "
                "целиком: " + (_SPARE_TEXT if event.get("spare") else "программа ищет другой адрес сайта, который отвечает с его именем"))
    return (f"адрес {bad} открыт ({facts}) — провайдер режет имя сайта, другой адрес не нужен, "
            "нужна стратегия, которая прячет имя (оркестратор продолжает подбор)")


def _search_text(event: dict) -> str:
    """Как шёл поиск другого адреса: что дали DNS-серверы, сколько соседей ответило, сколько открылось с именем."""
    if "candidates" not in event:
        return ""
    answers, candidates = _count(event.get("answers")), _count(event.get("candidates"))
    accepted, tried = _count(event.get("accepted")), _count(event.get("n"))
    return (
        f" · поиск: других адресов от DNS-серверов {answers}, проверено соединением {candidates}, "
        f"приняли соединение {accepted}, проверено с именем сайта {tried}"
    )


def dns_forged_text(server: str) -> str:
    """A DNS server whose answers the provider forges (engine event «dns_forged»)."""
    return (
        f"DNS-сервер {server} в этой сети подменяют: на заблокированные имена приходит «такого имени нет». "
        "Подменённый ответ отброшен, Windows берёт ответ другого DNS-сервера"
    )


def unreach_text(event: dict) -> str:
    """An address that never answered the connection (engine event «unreach»), with the names the hosts file
    points there (owner 2026-12-18: gql.twitch.tv sat on three dead relays and the log said nothing)."""
    n = _count(event.get("n"))
    text = f"адрес не отвечает на соединение ({_attempts(n)} без ответа) — сервер выключен или адрес закрыт провайдером"
    names = [str(name) for name in (event.get("hosts_names") or ()) if str(name)]
    if names:
        shown = ", ".join(names[:4]) + (f" и ещё {len(names) - 4}" if len(names) > 4 else "")
        text += f"; сюда ведёт файл hosts: {shown} — программа сразу перепроверит адреса hosts"
    elif str(event.get("host") or ""):
        # бан по IP (orchestra.unanswered_watch): стратегии тут бессильны, нужен другой адрес
        text += "; обход тут не поможет: запрос с именем сайта даже не уходит. Программа ищет сайту другой адрес"
    return text


def storm_text(event: dict) -> str:
    """Программа без остановки открывает соединения к молчащему серверу (движок, orch_storm_open): за час sing-box дал
    53 тысячи строк «пробует» и журнал на 12 МБ (ПК владельца 2026-12-22)."""
    return (f"программа открывает соединение за соединением ({_attempts(_count(event.get('n')))} с прошлой такой строки), а сервер не "
            "прислал ни байта: похоже, он выключен, перегружен или закрыт. Стратегии пробуются раз в 2 секунды, остальные "
            "соединения идут без обхода; первый же ответ сервера вернёт обычный подбор")


def peers_text(event: dict) -> str:
    """Программа опрашивает много чужих компьютеров, и часть выключена (движок, orch_peer_silent): в отчётах 23-24.12.2026
    это была половина всех строк «не сработала» — люди читали их как «ошибки по всем сайтам»."""
    n = _count(event.get("n"))
    more = f" (таких молчаний с прошлой строки: {n})" if n > 1 else ""
    return (f"программа опрашивает много чужих компьютеров, одни отвечают, другие выключены{more}. Это не блокировка и не сайты: "
            "неудачей не считается, стратегиям ничего не записано")


def torrent_text(event: dict) -> str:
    """Соединения участников раздач идут без обхода (движок, torrent_flow): у каждого десятого пользователя они забивали
    журнал, а молчание выключенных участников записывалось стратегиям (автоотчёты 2026-12-22)."""
    n = _count(event.get("n"))
    seen = "по программе" if event.get("by") == "app" else "по пакету торрента"
    more = f", соединений с прошлой такой строки: {n}" if n > 1 else ""
    return f"участник раздачи (узнан {seen}): без обхода, стратегиям ничего не записано; трекеры и сайты — с обходом{more}"


def lag_text(event: dict) -> str:
    """Движок отстал от пакетов (движок, engine_lag). Все пакеты компьютера обрабатывает один поток: пока он занят или
    Windows не даёт ему процессор, ждут все сайты. До 2026-12-22 об этом в журнале не было ни слова, а накопившиеся
    пакеты движок принимал за молчание сайтов: 30 ложных неудач в одну секунду (журнал пользователя)."""
    ms, busy, orch = _count(event.get("ms")), _count(event.get("busy")), _count(event.get("orch"))
    n = _count(event.get("n"))
    if event.get("copy"):
        # с 22.0.1.111: опоздала копия скачивания (движок получает их для анализа), сами пакеты Windows отдала программе сразу. До
        # этого такая строка выглядела так, будто интернет стоял 8-10 с (стенд 2026-12-26, скачивание 900 Мбит/с)
        return (f"копии скачивания дошли до движка с опозданием {ms} мс. Само скачивание и сайты их не ждали" + (
                    _program_stood_too(event) or ": так бывает, когда процессор, который обслуживает сетевую карту, занят целиком") + (f" | таких опозданий с прошлой строки: {n}" if n > 1 else ""))
    own, cpu = event.get("own"), event.get("cpu")  # с 22.0.1.83: время процессора у движка и загрузка компьютера
    # с 2026-12-30: сколько движок ещё занимался прошлыми пакетами. До этого пачка, стоявшая за чужой долгой обработкой, писалась как
    # «Windows не давала движку процессор» (отчёт fb35d7: 250 мс поиска программы, а следующая строка винила Windows)
    before = _count(event.get("before"))
    if busy * 2 < ms and isinstance(own, int) and own * 2 >= ms:
        # busy — только последняя пачка; пакет ждал и предыдущие (стенд 2026-12-25: busy 8, own 328 — винили Windows зря)
        why = (f"движок не успевал сам: он работал {own} мс без передышки, пакетов пришло больше, чем он обрабатывает "
               f"(последняя пачка {busy} мс, из них подбор стратегий {orch} мс)")
    elif busy * 2 >= ms and isinstance(own, int) and 0 <= own * 2 < busy:
        why = f"обработка растянулась на {busy} мс, но сам движок работал не больше {own} мс: его держала Windows (занят процессор или диск)"
    elif busy * 2 >= ms:
        why = f"обработка заняла {busy} мс, из них подбор стратегий {orch} мс"
    elif before * 2 >= ms:
        why = f"движок ещё {before} мс занимался пакетами, которые пришли раньше" + (
            f", сам он при этом работал не больше {own} мс: его держала Windows" if isinstance(own, int) and own >= 0 else "")
    elif "before" in event:
        why = (f"сама обработка заняла {busy} мс. Движок был свободен и ждал пакеты, но Windows отдала их ему на "
               f"{max(ms - before - max(busy, 0), 0)} мс позже, чем приняла")
    else:
        why = f"сама обработка заняла {busy} мс, остальное время пакеты ждали: Windows не давала движку процессор"
    # с 22.0.1.105: на что ушло время. Движок часто стоял, хотя сам почти не работал и процессор был свободен (260 строк из 750 в
    # отчётах до 25.12.2026) — он ждал ответа Windows
    spent = [f"{name} {_count(event.get(key))} мс" for key, name in (
        ("send", "отправка пакетов"), ("files", "проверка файлов списков"),
        ("names", "поиск программы соединения"), ("net", "вопрос Windows о сетевых адаптерах"))
             if _count(event.get(key)) >= 20]
    why += f" (в том числе {', '.join(spent)})" if spent else ""
    why += _program_stood_too(event)
    more = f", таких задержек с прошлой строки: {n}" if n > 1 else ""
    load = f"процессор компьютера занят на {cpu} % · " if isinstance(cpu, int) and cpu >= 0 else ""
    # отчёты 2026-12-25: движок стоял до 21 с при свободном процессоре — диск был занят, а он ждал проверки файла списка.
    # С 22.0.1.105 её ждёт отдельный поток
    ram, disk = _count(event.get("ram")), _count(event.get("disk"))
    load += f"память компьютера занята на {ram} % · " if ram else ""
    load += f"диск отвечал на проверку файла {disk} мс, движок его не ждал · " if disk >= 200 else ""
    # с 2026-12-29: при забитой памяти Windows забирает страницы движка, и он ждёт их возврата с диска, ни о чём её не спрашивая.
    # Новая память тоже считается, поэтому говорит о чём-то только большое число. При забитой памяти и нескольких чтений хватает:
    # диск занят страницами всех программ (отчёт 00b922 на .147: 1156 страниц за 6,9 с, рядом 394 мс без причины)
    faults = _count(event.get("faults"))
    shown = faults >= (8 if ram >= 85 else 64)
    load += f"памяти движка не было на месте {faults} {_plural(faults, 'раз', 'раза', 'раз')}: Windows её забирала · " if shown else ""
    return (f"пакеты ждали движок {ms} мс, сайты в этот миг стояли — {why} | {load}пакетов {_count(event.get('packets'))} · "
            f"новых соединений {_count(event.get('fresh'))}{more}" + "".join(f" · {part}" for part in _computer_text(event)))


def _program_stood_too(event: dict) -> str:
    """program_s ставит программа (log.machine_pauses): движок и окно — разные процессы, вместе их останавливает только Windows."""
    seconds = float(event.get("program_s") or 0.0)
    return (f"; в те же секунды стояла и сама программа ({seconds:.1f} с): Windows остановила не только движок".replace(".", ",", 1)
            if seconds else "")


def slept_text(event: dict) -> str:
    return (f"компьютер спал {float(event['slept_s']):.0f} с. Пакеты, пришедшие до сна, движок взял после пробуждения: "
            "это не задержка движка")


def _computer_text(event: dict) -> list[str]:
    """Чем был занят компьютер (движок .125, load_watch): ядро и драйверы, пакеты всего, повторные отправки, программы. На снимке
    владельца 2026-12-26 процессор был занят на 100 %, и журнал не говорил, что ядро съел драйвер, а не программа."""
    if "drv" not in event:
        return []
    drv, full, again = (_count(event.get(key)) for key in ("drv", "full", "again"))
    parts = []
    if drv >= 20:
        parts.append(f"ядро {_count(event.get('core'))} занято на {_count(event.get('core_busy'))} %, из них драйверы {drv} %"
                     + (f" в худшую секунду, в среднем {_count(event.get('drv_mean'))} %" if "drv_mean" in event else "")
                     + (" (сетевая карта и перехват пакетов: ни одна программа этого не покажет)" if drv >= 50 else ""))
    if full:
        parts.append(f"занятых целиком ядер: {full}")
    parts.append(f"весь компьютер принимал {_count(event.get('rx'))} и отправлял {_count(event.get('tx'))} пакетов в секунду")
    if again >= 5:
        parts.append(f"повторно отправлено {again / 10:.1f} % пакетов TCP: они терялись по пути".replace(".", ",", 1))
    top = str(event.get("top") or "")
    if top:
        parts.append("больше всего процессора (в % одного ядра): " + top)
    return parts


# почему тяжёлая передача осталась в движке (движок .125, direct_no)
_DIRECT_NO = {
    "bypass": "этому адресу нужен обход или пока слишком мало успехов без него (нужно три подряд)",
    "chat": "на адресе открыт чат или звонок Discord, движок следит за ним до конца",
    "udp": "на адресе есть обмен без имени сайта (игра, звонок, торрент), движок следит, не замолчал ли он",
    "lost": "за последнюю минуту на адресе была неудача, движок ещё разбирается",
    "early": "на адресе есть соединение, итог которого ещё не ясен",
    "unknown": "движок не видел начала этих соединений: они открыты до его запуска",
    "busy": "ядро сетевой карты занято целиком, и новое правило Windows сейчас только остановило бы сеть. Движок попробует, когда станет легче",
    "redirect": "программа заменила здесь закрытый адрес сайта другим, пакеты переписывает движок",
}


def direct_no_text(event: dict) -> str:
    way = "скачивание" if event.get("down") else "отдача"
    why = _DIRECT_NO.get(str(event.get("why") or ""), str(event.get("why") or "причина неизвестна"))
    return f"быстрая передача ({way}, {_count(event.get('n'))} пакетов в секунду) остаётся в движке: {why}"


def direct_text(event: dict) -> str:
    """Тяжёлая передача без обхода идёт мимо движка (движок, orch_direct): один пакет через WinDivert стоит ~24 мкс, отдача
    упиралась в 58 МБ/с, и вместе с ней ждали все остальные сайты и игры (замер 2026-12-25). Скачивание на гигабите занимало
    процессор сетевой карты на 98 %, пинг остальных программ рос до 20 мс; мимо движка — 18 % и меньше 1 мс (2026-12-26)."""
    # движок .127: через сколько после первых признаков быстрой передачи адрес отпустили (у владельца в .125 — 3 секунды, и всё это
    # время остальные сайты ждали до 0,9 с)
    after = f" Движок отпустил её через {_count(event.get('after')) / 1000:.1f} с.".replace(".", ",", 1) if "after" in event else ""
    if event.get("half"):  # движок .125: у обхода меняются только исходящие пакеты, входящие движок лишь смотрит
        return (f"идёт быстрое скачивание ({_count(event.get('n'))} пакетов в секунду): входящие пакеты этого адреса идут мимо движка, на "
                "полной скорости. Исходящие по-прежнему идут через движок, обход работает. Любое новое соединение к адресу движок проверит целиком." + after)
    if event.get("peer"):  # движок с 2026-12-31: через движок такая отдача шла 60 МБ/с и занимала целое ядро, мимо него — 1000 МБ/с
        return (f"тяжёлая передача без имени сайта ({_count(event.get('n'))} пакетов в секунду), обход ей не нужен: раздача торрента, "
                "копирование файлов, игра. Пока она идёт, пакеты этого адреса идут мимо движка. Любое новое соединение к адресу движок снова проверит." + after)
    return (f"сайт работает без обхода, а передача тяжёлая ({_count(event.get('n'))} пакетов в секунду): пока она идёт, пакеты этого "
            "адреса идут мимо движка, на полной скорости. Любое новое соединение к адресу движок снова проверит." + after)


def direct_light_text(event: dict) -> str:
    """Много мелких потоков, которых движок не касается (раздача сотням участников): 57 % его нагрузки в отчётах 23–31.12.2026."""
    n = _count(event.get("n"))
    return (f"лёгкие потоки без обхода (раздача торрента, игра) уходят мимо движка: {n} {_plural(n, 'адрес', 'адреса', 'адресов')} с прошлой "
            f"такой строки, сейчас мимо него идут {_count(event.get('away'))}. Обход им не нужен, новые соединения движок проверяет как всегда")


def direct_over_text(event: dict) -> str:
    """Адрес вернулся в движок: по этой строке видно, сколько он был снаружи и не возвращается ли слишком часто."""
    why = {"connect": "к нему открылось новое соединение", "time": "прошло две минуты, движок проверяет его снова",
           "others": "WinDivert занял ещё одну программу"}.get(str(event.get("why") or ""), "передача закончилась")
    n = _count(event.get("n"))
    more = f", всего возвращений с прошлой такой строки: {n}" if n > 1 else ""
    return f"адрес {event.get('ip') or '?'} снова идёт через движок: {why}. Мимо движка он шёл {_count(event.get('sec'))} с{more}"


def direct_slow_text(event: dict) -> str:
    """Windows меняет свои правила, только когда процессор сетевой карты хоть на миг свободен (стенд 2026-12-26)."""
    seconds = f"{_count(event.get('ms')) / 1000:.1f}".replace(".", ",")
    if "stood" in event:  # движок сам смотрел, стояли ли пакеты, пока Windows отвечала
        what = "вернула в движок" if event.get("back") else "отпустила мимо движка"
        text = f"адрес {event.get('ip') or '?'} Windows {what} только через {seconds} с: процессор, который обслуживает сетевую карту, был занят. "
        if event.get("care"):
            return text + (f"Самая долгая остановка пакетов рядом с этим: {_count(event.get('stood'))} мс. Сеть здесь от этого останавливается, "
                           "поэтому до перезапуска движок убирает передачи со своего пути осторожнее")
        return text + (f"Сеть при этом не стояла (самое долгое ожидание {_count(event.get('stood'))} мс), движок и дальше отпускает "
                       "быстрые передачи сразу")
    if event.get("back"):  # новое соединение ждало, пока движок снова увидит адрес
        return (f"адрес {event.get('ip') or '?'} Windows вернула в движок только через {seconds} с: процессор, который обслуживает сетевую "
                "карту, был занят целиком. Дальше, до перезапуска, движок убирает передачи со своего пути осторожнее")
    return (f"правило для адреса {event.get('ip') or '?'} Windows приняла только через {seconds} с: процессор, который обслуживает сетевую "
            "карту, был занят целиком. Всё это время передача шла через движок, как раньше")


def ask_slow_text(event: dict) -> str:
    """Windows долго не говорила, чьё это соединение. До 2026-12-29 движок ждал ответа, и вместе с ним стояла вся сеть
    (отчёты .132–.144: до 20,8 с); теперь спрашивает отдельный поток."""
    seconds = f"{_count(event.get('ms')) / 1000:.1f}".replace(".", ",")
    n = _count(event.get("n"))
    ram = _count(event.get("ram"))
    return (f"Windows до {seconds} с не отвечала, какая программа открыла соединение: заняты процессор, память или диск. Движок не стал ждать "
            f"({n} {_plural(n, 'раз', 'раза', 'раз')}), сайты в это время работали" + (f" | память компьютера занята на {ram} %" if ram else ""))


def direct_off_text(event: dict) -> str:
    code = str(event.get("code") or "")
    if code in ("", "0x0", "0"):
        return ("тяжёлые передачи без обхода остаются в движке: WinDivert занят ещё одной программой, и адрес пропал бы и у неё. "
                "На обход это не влияет")
    return f"тяжёлые передачи без обхода остаются в движке: Windows не приняла правило (код {code}). На обход это не влияет"


def _late_cause(late) -> str:
    """На что ушла самая долгая задержка от 50 мс (движок с 2026-12-29). Своей строки «ENGINE LATE» она не получает (та с 200 мс),
    и в журнале владельца 98 и 81 мс стояли без причины."""
    if not isinstance(late, dict):
        return ""
    spent = [f"{name} {_count(late.get(key))} мс" for key, name in (
        ("send", "отправка пакетов"), ("files", "проверка файлов списков"),
        ("names", "поиск программы соединения"), ("net", "вопрос Windows о сетевых адаптерах"))
             if _count(late.get(key)) >= 10]
    own, cpu, fresh, faults = (_count(late.get(key)) for key in ("own", "cpu", "fresh", "faults"))
    parts = [f"сам движок работал {max(own, 0)} мс"] + spent
    if cpu > 0:
        parts.append(f"процессор компьютера был занят на {cpu} %")
    if fresh:
        parts.append(f"новых соединений {fresh}")
    if faults >= 64:
        parts.append(f"памяти движка не было на месте {faults} {_plural(faults, 'раз', 'раза', 'раз')}")
    return f" (в секунду перед этим: {', '.join(parts)})"


def load_text(event: dict) -> str:
    """Движок под нагрузкой (движок, engine_load): скорость, задержка и работа потоков отправки. По этой строке видно, чем был
    занят компьютер, когда что-то тормозило (владелец 2026-12-25: «в логах писать будем всё»)."""
    secs, threads, waits, errors = (_count(event.get(key)) for key in ("sec", "threads", "waits", "errors"))
    text = (f"{secs} с под нагрузкой: {_count(event.get('mbit'))} Мбит/с через движок, {_count(event.get('packets'))} пакетов в секунду; "
            f"дольше всего пакет ждал {_count(event.get('ms'))} мс")
    text += _late_cause(event.get("late"))
    text += f" | поток движка занят на {_count(event.get('engine'))} %, все потоки вместе на {_count(event.get('all'))} % одного ядра"
    if threads:
        text += f" · потоков отправки {threads}, через них {_count(event.get('by_threads'))} % пакетов, очередь до {_count(event.get('queue'))} пачек"
        text += f", движок ждал места в ней {waits} раз" if waits else ""
        moved = _count(event.get("moved"))
        text += f", переводов между потоками {moved}" if moved else ""
    cost = _count(event.get("send10"))  # десятые доли микросекунды: предел скорости одного потока на этом компьютере
    text += f" · отправка одного пакета {cost / 10:.1f} мкс".replace(".", ",") if cost else ""
    ram = _count(event.get("ram"))
    text += f" · память компьютера занята на {ram} %" if ram else ""
    copies = _count(event.get("copies"))
    text += f" · копий для анализа {copies} в секунду" if copies else ""
    lost = _count(event.get("lost"))
    text += f" · пачек копий движок не успел посмотреть: {lost}" if lost else ""
    text += f" · НЕ ОТПРАВЛЕНО: {errors} (код {_count(event.get('code'))})" if errors else ""
    if "idle" in event:  # движок с 2026-12-31: сколько его работы было впустую и чья она (владелец: «чтобы дальше такое проще находить»)
        text += (f" · впустую {_count(event.get('idle'))} % пакетов: движок их только пропустил"
                 f" (адресов в движке {_count(event.get('addrs'))}, мимо него идут {_count(event.get('away'))})")
        text += f" · чьи пакеты: {event['who']}" if event.get("who") else ""
    text += "".join(f" · {part}" for part in _computer_text(event))
    bursts = _count(event.get("n"))
    text += f" · коротких всплесков до этого: {bursts}" if bursts else ""
    return text + (" · нагрузка закончилась" if event.get("over") else "")


def server_text(event: dict) -> str:
    """У сайта много серверов, и один не открывается, пока другие работают (движок, orch_server): googlevideo.com на 2026-12-22
    был одним «сайтом» на тысячи серверов, и закрытый сервер портил стратегию для всех остальных."""
    return (f"сервер {event.get('from') or '?'} не открылся {_count(event.get('n'))} раза подряд, а другие серверы сайта работают: "
            "для него свой подбор, закреплённая стратегия остаётся остальным серверам")


def refused_text(event: dict) -> str:
    """Закрытый сервер видео: молчание плеер ждёт около 7 секунд, а после отказа берёт запасной сразу (замер 2026-12-22)."""
    n = _count(event.get("n"))
    more = f", {_attempts(n)} с прошлой такой строки" if n > 1 else ""
    return (f"сервер {event.get('ip') or '?'} закрыт провайдером, обход тут не поможет: движок сразу отказал программе, "
            f"и она берёт запасной сервер без ожидания{more}")


# n события «fail»: неудача записана только серверу, а не сайту
OWN_SERVER_NOTE = "записано только этому серверу, не сайту"


def _attempts(n: int) -> str:
    """«1 попытка», «3 попытки», «5 попыток»."""
    return f"{n} {_plural(n, 'попытка', 'попытки', 'попыток')}"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def _kb(n: int) -> str:
    return f"{n} Б" if n < 1024 else f"{round(n / 1024)} КБ"


def _count(value) -> int:
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def app_name(event: dict) -> str:
    """The program that opened the connection (engine: the program lookup of winws2), «» when unknown."""
    return str(event.get("app") or "").strip()


def app_tag(event: dict) -> str:
    """« ‹chrome.exe›» after the protocol of a log line: which program asked for the site (owner 2026-12-19)."""
    app = app_name(event)
    return f" ‹{app}›" if app else ""


def _server_tail(event: dict) -> str:
    """« | rr1---sn-u14g55-5c.googlevideo.com»: на каком сервере сайта это решилось (движок с 22.0.1.83)."""
    return f" | {event['sni']}" if event.get("sni") else ""


def format_event(event: dict) -> str | None:
    """Строка журнала для события ; None для событий, которые журнал не показывает."""
    kind = str(event.get("ev") or "")
    pool = str(event.get("pool") or "").upper()
    host = site_label(str(event.get("host") or ""))
    strategy = str(event.get("strategy") or "")
    try:
        stamp = datetime.fromtimestamp(float(event.get("t") or 0)).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        stamp = datetime.now().strftime("%H:%M:%S")
    ok, fail, n = _count(event.get("ok")), _count(event.get("fail")), _count(event.get("n"))
    why = why_text(event)
    kind_text = block_kind(event) if str(event.get("ev") or "") == "fail" else ""
    if kind_text:
        why = f"{why}: {kind_text}" if why else kind_text
    why = f" — {why}" if why else ""
    details = details_text(event)
    why += f" | {details}" if details else ""
    if kind == "success":
        return f"[{stamp}] ✓ SUCCESS: {host} [{pool}]{app_tag(event)} strategy={strategy} ({ok}✓/{fail}✗){why}"
    if kind == "fail":
        why = f" — {OWN_SERVER_NOTE}{why.replace(' — ', ': ', 1) if why.startswith(' — ') else why}" if n == 1 else why
        return f"[{stamp}] ✗ FAIL: {host} [{pool}]{app_tag(event)} strategy={strategy} ({ok}✓/{fail}✗){why}"
    if kind == "lock":
        return f"[{stamp}] 🔒 LOCKED: {host} [{pool}] = strategy {strategy} ({n} проверок)" + _server_tail(event)
    if kind == "unlock":
        # n < 0: one cut by volume (-1) or a stuck QUIC handshake (-2) was the proof, not failures in a row
        reason = unlock_reason(n)
        reason = f", {reason}{unlock_facts(event)}" if reason else ""
        return f"[{stamp}] 🔓 UNLOCKED: {host} [{pool}] (strategy {strategy}{reason})" + _server_tail(event)
    if kind == "dpi_changed":
        return (f"[{stamp}] ⚠️ DPI CHANGED [{pool}]: закреплённые стратегии перестали работать почти на всех сайтах сразу: "
                f"сброшено закреплений: {n}, оркестратор переучивается")
    if kind == "reset":
        return f"[{stamp}] 🔄 RESET: {host} [{pool}]"
    if kind == "addr_blocked":
        return f"[{stamp}] ⛔ ADDRESS SILENT: {host} [{pool}]{app_tag(event)} — {addr_blocked_text(event)}"
    if kind == "addr_fallback":
        return f"[{stamp}] 🔀 ADDRESS: {host} [{pool}] — {addr_fallback_text(event)}"
    if kind == "dns_stub":
        return f"[{stamp}] 🪧 PROVIDER STUB: {host} — {dns_stub_text(event)}"
    if kind == "dns_forged":
        server = str(event.get("ip") or "")
        return f"[{stamp}] 🛡 DNS FORGED: {host} [DNS] — {dns_forged_text(server)}"
    if kind == "unreach":
        where = details_text({"ip": event.get("ip"), "port": event.get("port")})
        who = host or where
        return f"[{stamp}] ⛔ UNREACHABLE: {who} [{pool}]{app_tag(event)} — {unreach_text(event)}" + (f" | {where}" if who != where else "")
    if kind == "server":
        return f"[{stamp}] 🧭 SERVER: {host} [{pool}] — {server_text(event)}" + _server_tail(event)
    if kind == "srv_refuses":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🙅 SERVER REFUSES: {host} [{pool}]{app_tag(event)} — {srv_refuses_text(event)}" + (f" | {where}" if where else "")
    if kind == "browser_refuses":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 📜 BROWSER REFUSES: {host} [{pool}]{app_tag(event)} — {browser_refuses_text(event)}" + (f" | {where}" if where else "")
    if kind == "refused":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🚪 REFUSED: {host} [{pool}]{app_tag(event)} — {refused_text(event)}" + (f" | {where}" if where else "")
    if kind in ("line_down", "line_up"):
        return f"[{stamp}] 📶 LINE: {line_text(event)}"
    if kind == "rest":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 📴 SILENT: {host} [{pool}] — {rest_text(event)}" + (f" | {where}" if where else "")
    if kind == "rest_over":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 📳 ANSWERS: {host} [{pool}] — {rest_over_text(event)}" + (f" | {where}" if where else "")
    if kind in ("portal", "portal_over"):
        return f"[{stamp}] 💳 PROVIDER PAGE: {portal_text(event)}"
    if kind in ("tunnel", "tunnel_past", "tunnel_over"):
        return f"[{stamp}] 🔐 VPN TUNNEL: {tunnel_text(event)}"
    if kind == "relock":
        return f"[{stamp}] 🔒 RELOCKED: {host} [{pool}] = strategy {strategy} — {relock_text(event)}"
    if kind == "part":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🧩 PART: {host} [{pool}] — {part_text(event)}" + (f" | {where}" if where else "")
    if kind in ("hung", "resumed"):
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        word = "✂ HUNG" if kind == "hung" else "↩ RESUMED"
        return f"[{stamp}] {word}: {host} [{pool}]{app_tag(event)} strategy={strategy} — {hang_text(event)}" + (f" | {where}" if where else "")
    if kind == "chat_end":
        where = details_text({key: event.get(key) for key in ("in", "out", "ip", "port")})
        return f"[{stamp}] ☎ CHAT END: {host} [{pool}]{app_tag(event)} strategy={strategy} — {chat_end_text(event)}" + (f" | {where}" if where else "")
    if kind == "unjudged":
        where = details_text({key: event.get(key) for key in ("sni", "in", "out", "dur", "ip", "port")})
        return f"[{stamp}] ❔ NO VERDICT: {host} [{pool}]{app_tag(event)} strategy={strategy} — {unjudged_text(event)}" + (f" | {where}" if where else "")
    if kind == "direct":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🚀 DIRECT: {host} [{pool}]{app_tag(event)} — {direct_text(event)}" + (f" | {where}" if where else "")
    if kind == "direct_no":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🚀 DIRECT NO: {host or where} [{pool or '?'}]{app_tag(event)} — {direct_no_text(event)}" + (f" | {where}" if where and host else "")
    if kind == "direct_light":
        return f"[{stamp}] 🚀 DIRECT LIGHT: {direct_light_text(event)}"
    if kind == "direct_over":
        return f"[{stamp}] 🚀 DIRECT OVER: {direct_over_text(event)}"
    if kind == "direct_slow":
        return f"[{stamp}] 🚀 DIRECT SLOW: {direct_slow_text(event)}"
    if kind == "direct_off":
        return f"[{stamp}] 🚀 DIRECT OFF: {direct_off_text(event)}"
    if kind == "load":
        return f"[{stamp}] ⚙ ENGINE LOAD: {load_text(event)}"
    if kind == "quic_dead":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 💤 QUIC SILENT: {host} [{pool}]{app_tag(event)} — {quic_dead_text(event)}" + (f" | {where}" if where else "")
    if kind == "lag" and event.get("slept_s"):
        return f"[{stamp}] 💤 COMPUTER SLEPT: {slept_text(event)}"
    if kind == "lag":
        return f"[{stamp}] 🐢 ENGINE LATE: {lag_text(event)}"
    if kind == "ask_slow":
        return f"[{stamp}] ⚙ WINDOWS SLOW: {ask_slow_text(event)}"
    if kind == "storm":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🌊 STORM: {host} [{pool}]{app_tag(event)} — {storm_text(event)}" + (f" | {where}" if where else "")
    if kind == "peers":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 👥 PEERS: {host} [{pool}]{app_tag(event)} — {peers_text(event)}" + (f" | {where}" if where else "")
    if kind == "torrent":
        where = details_text({key: event.get(key) for key in ("ip", "port")})
        return f"[{stamp}] 🧲 TORRENT: {host} [{pool}]{app_tag(event)} — {torrent_text(event)}" + (f" | {where}" if where else "")
    if kind == "syn_broken":
        where = details_text({key: event.get(key) for key in ("sni", "ip", "port")})
        return (f"[{stamp}] ⚠ SYN BROKEN: {host} [{pool}]{app_tag(event)} strategy={strategy} — на первый пакет с данными "
                f"стратегии сервер не ответил: адрес не закрыт, неудача записана стратегии" + (f" | {where}" if where else ""))
    if kind == "late":
        where = details_text({key: event.get(key) for key in ("sni", "ip", "port")})
        return f"[{stamp}] ↩ LATE: {host} [{pool}]{app_tag(event)} strategy={strategy} — {late_text(event)}" + (f" | {where}" if where else "")
    if kind == "faster":
        return f"[{stamp}] ⚡ FASTER: {host} [{pool}] = strategy {strategy} вместо {event.get('from') or '?'} — {faster_text(event)}"
    if kind == "choose":
        reason = choose_reason(n, str(event.get("host") or ""), event)
        if event.get("guess"):  # имя взято из памяти адресов: сама программа его ещё не назвала
            reason = f"{reason} (имя угадано по адресу)" if reason else "имя угадано по адресу"
        return f"[{stamp}] → TRY: {host} [{pool}]{app_tag(event)} strategy={strategy}" + (f" — {reason}" if reason else "")
    return None
