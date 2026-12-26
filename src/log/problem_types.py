"""Тип и критичность каждой ошибки и каждого предупреждения журнала.

Владелец 2026-12-26: у каждой записи видно, что это за беда и насколько она важна. Коды общие с Zapret KVN (ProblemCatalog):
одна и та же беда в обеих программах зовётся одинаково. Правила одни на всех: журнал (log.log), отчёт (reports.issues) и
список на сервере (zr-report issues) берут их отсюда. Файл самостоятельный: сервер читает его без остальной программы.

Первое подходящее правило решает. Чего правила не знают — «Прочее»: догадка хуже честного «не знаю».
"""

from __future__ import annotations

import re
from dataclasses import dataclass

WARNING, ERROR, CRITICAL = "warning", "error", "critical"
SEVERITY_TITLES = {WARNING: "Внимание", ERROR: "Ошибка", CRITICAL: "Критично"}

TITLES = {
    "app.crash": "Сбой программы",
    "app.exit": "Программа закрывалась не сразу",
    "window.stall": "Окно зависало",
    "window": "Окно и значки",
    "core.crash": "Движок упал",
    "core.exit": "Движок закрылся",
    "core.config": "Движок не принял настройки",
    "core.start": "Движок не запустился",
    "core.complaint": "Жалоба движка",
    "driver": "Драйвер обхода",
    "driver.conflict": "Мешает другая программа обхода",
    "game.protection": "Защита игры",
    "files.lost": "Файлы программы удалены или повреждены",
    "rights": "Не хватает прав",
    "disk": "Диск",
    "preset": "Пресеты и профили",
    "hosts": "Файл hosts",
    "dns": "DNS",
    "update": "Обновление",
    "network.lost": "Нет связи",
    "telegram": "Telegram Proxy",
    "orchestra": "Оркестратор",
    "subscription": "Подписка",
    "settings": "Настройки",
    "system": "Настройка Windows",
    "check": "Проверка сайтов",
    "other": "Прочее",
}


@dataclass(frozen=True, slots=True)
class Problem:
    type: str
    severity: str

    @property
    def title(self) -> str:
        return TITLES[self.type]

    @property
    def label(self) -> str:
        """Как это стоит в строке журнала: «Драйвер обхода · driver · Ошибка»."""
        return f"{self.title} · {self.type} · {SEVERITY_TITLES[self.severity]}"


def _rule(code: str, words: str = "", place: str = "", severity: str = "") -> tuple:
    return code, re.compile(words, re.IGNORECASE) if words else None, place, severity


# (тип, слова в строке, начало места в коде, критичность вместо обычной). Слова и место, если заданы, нужны оба.
# Порядок важен: сначала причина, потом раздел программы, в котором она всплыла.
_RULES = (
    _rule("app.crash", r"^UNCAUGHT|Fatal Python error|Windows fatal exception|^Прошлый запуск .* упал|^Необработанное исключение", severity=CRITICAL),
    _rule("window.stall", place="ui.ui_freeze_watchdog"),
    _rule("app.exit", place="main.process_exit"),
    _rule("files.lost", r"Файлы программы (удалены|повреждены)|проверкой целостности|Не хватает: ", severity=CRITICAL),
    _rule("game.protection", r"Easy Anti-Cheat|BattlEye|FACEIT|Vanguard|защитой? (игр|от читов)|Открыта игра"),
    _rule("driver.conflict", r"посторонний winws|чужой процесс с WinDivert|чужой драйвер|установлен другой программой|держит другая программа"),
    _rule("core.crash", r"0xC0000005|0xC0000374|0xC0000409|код:? ?3221225477|Падение winws|упал на проверке"),
    _rule("driver", r"WinDivert|\bMonkey\b|драйвер|\bdriver\b"),
    _rule("core.config", r"движка? не принял|нет такого параметра|unknown option|проверк[аи] пресета|ссылки на отсутствующие файлы|winws2? завершился сразу"),
    _rule("disk", r"No space left|Errno 28|disk I/O|нет места|диск (переполнен|заполнен)"),
    _rule("rights", r"Permission denied|Отказано в доступе|WinError 5\b|Нет (прав|доступа)|защищён от записи|недоступен для изменения"),
    _rule("core.exit", r"неожиданно завершился|exited unexpectedly|закрылся сам|закрыла (система|другая копия Zapret)|process exited|не закрыла его"),
    _rule("core.start", r"не запустился|не удалось запустить (пресет|оркестратор|DPI)|не сообщил о готовности|асинхронного запуска DPI|не подтвердил"),
    _rule("update", place="updater."),
    _rule("update", place="zapret_update."),
    _rule("update", r"^Обновление |обновлени[ея] не|взялась за установку|наблюдател[ья] обновления|GitHub не отдал"),
    _rule("hosts", place="hosts."),
    _rule("hosts", r"^Hosts\b|файл[а-я]* hosts"),
    _rule("dns", place="dns."),
    _rule("dns", r"^DNS\b|шифрованный DNS|DnsApplyWorker"),
    _rule("telegram", place="telegram_proxy."),
    _rule("telegram", r"Telegram Proxy|MTProxy|SOCKS5"),
    _rule("subscription", place="donater."),
    _rule("subscription", r"подписк|premium"),
    _rule("check", place="diagnostics."),
    _rule("orchestra", place="orchestra."),
    _rule("orchestra", r"^Оркестратор"),
    _rule("preset", place="presets."),
    _rule("preset", place="profile."),
    _rule("preset", place="core.runtime.preset"),
    _rule("preset", r"пресет|\bpreset\b|\bprofile\b"),
    _rule("settings", place="settings."),
    _rule("settings", place="config."),
    _rule("system", place="windows_features."),
    _rule("system", r"OneDrive|firewall|gpupdate|автозапуск|Autostart|scheduled task", ),
    _rule("core.start", place="platforms.linux.runner"),
    _rule("core.start", r"Запуск движка на Linux"),
    _rule("dns", r"серверов DNS|GetInterfaceDnsSettings"),
    _rule("system", place="platforms.windows.tcp_timestamps"),
    _rule("window", place="platforms.linux.tray"),
    _rule("window", place="platforms.windows.tray"),
    _rule("window", place="ui."),
    _rule("window", place="main.window"),
    _rule("network.lost", r"ConnectionError|Read timed out|getaddrinfo|нет (сети|связи)|WinError 100(51|60|65)"),
    _rule("core.start", place="winws_runtime."),
    _rule("window", place="app.state_store"),
)


def classify_report(kind: str, message: str, frames: list[str], warning: bool) -> Problem:
    """Строка отчёта (reports.collector): kind — «log.warning», «engine.error» или имя исключения, frames — место и текст."""
    if kind == "engine.error":
        found = classify(ERROR, message)
        return found if found.type != "other" else Problem("core.complaint", ERROR)
    if not kind.startswith("log."):
        return Problem("app.crash", CRITICAL)  # необработанное исключение или падение самого процесса
    level = WARNING if warning else CRITICAL if kind == "log.critical" else ERROR
    return classify(level, message, frames[0] if frames else "")


def classify(severity: str, message: str, place: str = "") -> Problem:
    """severity — «warning», «error» или «critical» по уровню строки (reports.issues.severity); правило может его поменять."""
    text, where = str(message or "").strip()[:1500], str(place or "")
    for code, words, start, own in _RULES:
        if start and not where.startswith(start) or words is not None and not words.search(text):
            continue
        # предупреждение правило делает важнее, но обычную строку бедой не объявляет: это решает её уровень
        return Problem(code, own or severity)
    return Problem("other", severity)


__all__ = ["CRITICAL", "ERROR", "Problem", "SEVERITY_TITLES", "TITLES", "WARNING", "classify", "classify_report"]
