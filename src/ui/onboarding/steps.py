"""Шаги обучающего тура: что подсвечиваем, на какой странице и какой текст.

Каждый шаг умеет сам найти свою цель в живом окне. Если цели нет
(другой режим программы, пункт меню скрыт или ещё не построен), шаг
тихо пропускается. Так один список шагов подходит и для Zapret 1,
и для Zapret 2, и для Оркестратора.

Цель — это виджет или пара (виджет, прямоугольник внутри него). Пара
нужна для строк списков: строки профилей и пресетов рисует делегат,
отдельных виджетов у них нет.
"""

from __future__ import annotations

from platforms import Cap, current as current_platform

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from PyQt6 import sip
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QWidget

from app.page_names import PageName
from config.urls import ONBOARDING_WIKI_URLS
from ui.window_ui_session import get_window_ui_session


CONTROL_PAGE_NAMES: tuple[PageName, ...] = (
    PageName.ZAPRET2_MODE_CONTROL,
    PageName.ZAPRET1_MODE_CONTROL,
    PageName.ORCHESTRA,
)

# Страницы, общие для всех режимов: инструменты, диагностика, оформление.
COMMON_TOUR_PAGES: dict[str, PageName] = {
    "dpi_settings": PageName.DPI_SETTINGS,
    "dns": PageName.NETWORK,
    "custom_dns": PageName.NETWORK_CUSTOM_DNS,
    "hosts": PageName.HOSTS,
    "hosts_file": PageName.HOSTS_FILE,
    "telegram": PageName.TELEGRAM_PROXY,
    "telegram_advanced": PageName.TELEGRAM_PROXY_ADVANCED,
    "blockcheck": PageName.BLOCKCHECK,
    "appearance": PageName.APPEARANCE,
    "logs": PageName.LOGS,
    "about": PageName.ABOUT,
    "updates": PageName.SERVERS,
}

# Страницы тура для каждого режима: ключ шага → страница программы.
MODE_TOUR_PAGES: dict[PageName, dict[str, PageName]] = {
    PageName.ZAPRET2_MODE_CONTROL: {
        "control": PageName.ZAPRET2_MODE_CONTROL,
        "user_presets": PageName.ZAPRET2_USER_PRESETS,
        "preset_editor": PageName.ZAPRET2_PRESET_RAW_EDITOR,
        "preset_setup": PageName.ZAPRET2_PRESET_SETUP,
        "profile_order": PageName.ZAPRET2_PROFILE_ORDER,
        "profile_setup": PageName.ZAPRET2_PROFILE_SETUP,
        # Фейки, разбор журнала движка и фильтр по программам (--applist) есть только у winws2.
        "preset_programs": PageName.ZAPRET2_PRESET_PROGRAMS,
        "fakes_page": PageName.FAKES,
        "log_analyzer": PageName.WINWS_LOG_ANALYZER,
    },
    PageName.ZAPRET1_MODE_CONTROL: {
        "control": PageName.ZAPRET1_MODE_CONTROL,
        "user_presets": PageName.ZAPRET1_USER_PRESETS,
        "preset_editor": PageName.ZAPRET1_PRESET_RAW_EDITOR,
        "preset_setup": PageName.ZAPRET1_PRESET_SETUP,
        "profile_order": PageName.ZAPRET1_PROFILE_ORDER,
        "profile_setup": PageName.ZAPRET1_PROFILE_SETUP,
    },
    PageName.ORCHESTRA: {
        "control": PageName.ORCHESTRA,
    },
}

# Страницы, которым нужен параметр (какой пресет, какой профиль). Их
# открывает страница-родитель своим обычным путём через
# onboarding_open_subpage(ключ): сама выбирает пресет или профиль.
TOUR_SUBPAGE_PARENTS: dict[str, str] = {
    "preset_editor": "user_presets",
    "profile_setup": "preset_setup",
    # «Свой DNS» открывает страница DNS: она подаёт пустую форму нового сервера.
    "custom_dns": "dns",
}

# Страницы, о которых экскурсия сознательно не рассказывает, и почему. Любая
# страница программы должна быть либо в таблицах выше, либо здесь: новая
# страница без шагов и без записи тут роняет tests/test_onboarding_tour_drift.py.
TOUR_PAGES_WITHOUT_STEPS: dict[PageName, str] = {
    PageName.PREMIUM: "Подписка не нужна, чтобы научиться пользоваться программой.",
    PageName.SUPPORT: "Куда обращаться за помощью, рассказывает шаг about_help.",
    PageName.ORCHESTRA_SETTINGS: "Оркестратор — отдельный режим, у экскурсии для него только общие шаги.",
    PageName.ORCHESTRA_WHITELIST: "Оркестратор — отдельный режим, у экскурсии для него только общие шаги.",
    PageName.ORCHESTRA_BANS: "Оркестратор — отдельный режим, у экскурсии для него только общие шаги.",
    PageName.ORCHESTRA_SITES: "Оркестратор — отдельный режим, у экскурсии для него только общие шаги.",
    PageName.SHARING_ACTIVITY: "Журнал раздачи открывают кнопкой на странице «Обновления»; о нём рассказывают шаги updates_share и updates_share_internet.",
}

TourTarget = QWidget | tuple[QWidget, QRect]


@dataclass(slots=True)
class TourContext:
    window: QWidget
    control_page_name: PageName | None = None
    # Ключ страницы тура → PageName текущего режима.
    pages: dict[str, PageName] = field(default_factory=dict)
    # Страница, открытая текущим шагом.
    current_page: QWidget | None = None
    current_page_key: str = ""


TargetResolver = Callable[[TourContext], list[TourTarget]]


@dataclass(frozen=True, slots=True)
class TourStep:
    key: str
    target: TargetResolver | None = None
    # Какую страницу тура открыть перед шагом ("control", "user_presets",
    # "preset_setup"). None — остаться там, где пользователь сейчас.
    page: str | None = None
    # Цель может появиться не сразу (список профилей грузится в фоне):
    # шаг показывается по центру и ждёт её, а не пропускается.
    target_optional: bool = False
    # Крупная карточка по центру: приветствие и объяснения без подсветки.
    hero: bool = False
    # Что страница показывает вживую на время шага: открытое меню, нужную
    # вкладку. Тур передаёт его в page.onboarding_set_state(), а при уходе
    # с шага — None, и страница возвращает всё как было.
    page_state: str | None = None
    # Статья вики по теме шага — кнопка «Подробнее в вики» на карточке.
    wiki_url: str = ""
    # Анимированная схема на карточке (ключ сцены из ui.onboarding.illustrations).
    illustration: str = ""
    # Живые значения для текста: страница отдаёт их через
    # onboarding_text_values(text_key), тур подставляет в {…} текста.
    text_key: str = ""
    # Глава тура: её название стоит в счётчике шагов (ключ onboarding.chapter.<глава>).
    chapter: str = ""
    # Возможность системы (platforms.Cap), без которой шага нет: на ней нет и того, о чём он рассказывает.
    requires: str = ""
    # Шаг только для систем БЕЗ этой возможности: вариант текста для них (см. quick_actions_basic).
    excludes: str = ""


def is_alive_widget(widget) -> bool:
    return widget is not None and not sip.isdeleted(widget)


def is_widget_shown(widget) -> bool:
    if not is_alive_widget(widget):
        return False
    try:
        return bool(widget.isVisible()) and widget.width() > 0 and widget.height() > 0
    except RuntimeError:
        return False


def target_widget(target) -> QWidget | None:
    if isinstance(target, tuple):
        return target[0] if target else None
    return target


def is_target_shown(target) -> bool:
    if isinstance(target, tuple):
        if len(target) != 2 or not is_widget_shown(target[0]):
            return False
        rect = target[1]
        return isinstance(rect, QRect) and rect.isValid() and not rect.isEmpty()
    return is_widget_shown(target)


def resolve_control_page_name(window) -> PageName | None:
    """Главная страница текущего режима — та, чей пункт виден в меню."""
    session = get_window_ui_session(window)
    if session is None:
        return None
    for page_name in CONTROL_PAGE_NAMES:
        if is_widget_shown(session.nav_items.get(page_name)):
            return page_name
    return None


def build_tour_context(window) -> TourContext:
    control_page_name = resolve_control_page_name(window)
    pages: dict[str, PageName] = {}
    if control_page_name is not None:
        pages.update(COMMON_TOUR_PAGES)
        pages.update(MODE_TOUR_PAGES.get(control_page_name, {}))
    return TourContext(window=window, control_page_name=control_page_name, pages=pages)


def _nav_item(*page_names: PageName) -> TargetResolver:
    def _resolve(ctx: TourContext) -> list[TourTarget]:
        session = get_window_ui_session(ctx.window)
        if session is None:
            return []
        for page_name in page_names:
            item = session.nav_items.get(page_name)
            if is_widget_shown(item):
                return [item]
        return []

    return _resolve


def _nav_items(*page_names: PageName) -> TargetResolver:
    """Несколько пунктов бокового меню сразу — все, что видны."""

    def _resolve(ctx: TourContext) -> list[TourTarget]:
        session = get_window_ui_session(ctx.window)
        if session is None:
            return []
        items = [session.nav_items.get(page_name) for page_name in page_names]
        return [item for item in items if is_widget_shown(item)]

    return _resolve


def _nav_group(group_name: str) -> TargetResolver:
    """Заголовок группы бокового меню вместе со всеми её видимыми пунктами."""

    def _resolve(ctx: TourContext) -> list[TourTarget]:
        session = get_window_ui_session(ctx.window)
        if session is None:
            return []
        header = session.nav_header_by_group.get(group_name)
        widgets: list[TourTarget] = []
        if is_widget_shown(header):
            widgets.append(header)
        for entry_header, page_names, _header_key in session.nav_headers:
            if entry_header is not header:
                continue
            for page_name in page_names:
                item = session.nav_items.get(page_name)
                if is_widget_shown(item):
                    widgets.append(item)
        # Один заголовок без пунктов подсвечивать бессмысленно.
        return widgets if len(widgets) > 1 else []

    return _resolve


def _page_target(name: str) -> TargetResolver:
    def _resolve(ctx: TourContext) -> list[TourTarget]:
        page = ctx.current_page
        if not is_alive_widget(page):
            return []
        getter = getattr(page, "onboarding_target", None)
        if not callable(getter):
            return []
        target = getter(name)
        # Список — несколько виджетов, подсвечиваем их вместе.
        targets = target if isinstance(target, list) else [target]
        return [item for item in targets if is_target_shown(item)]

    return _resolve


def _preset_section(section: str) -> TourStep:
    """Шаг разбора пресета: подсветить часть в редакторе и рассказать о ней."""
    target = f"section:{section}"
    return TourStep(
        f"preset_{section}",
        _page_target(target),
        page="preset_editor",
        page_state=target,
        text_key=target,
    )


def _chapter(key: str, *steps: TourStep) -> tuple[TourStep, ...]:
    return tuple(replace(step, chapter=key) for step in steps)


def _blockcheck(key: str, target: str, state: str, *, optional: bool = False) -> TourStep:
    """Шаг на странице BlockCheck: страница показывает нужную вкладку или пример."""
    return TourStep(key, _page_target(target), page="blockcheck", page_state=state, target_optional=optional)


# Главы идут в том порядке, в каком новичок знакомится с программой: сначала
# главная и пресеты, потом инструменты вокруг них.
_TOUR_STEPS: tuple[TourStep, ...] = (
    *_chapter(
        "intro",
        TourStep("welcome", hero=True),
        TourStep("how_it_works", hero=True),
        TourStep("building_blocks", hero=True),
    ),
    *_chapter(
        "control",
        TourStep("control_nav", _nav_item(*CONTROL_PAGE_NAMES), page="control"),
        TourStep("start", _page_target("start"), page="control"),
        TourStep("status", _page_target("status"), page="control"),
        TourStep("preset", _page_target("preset"), page="control"),
        # Две версии одного шага: плитка «Сбросить сеть Windows» есть не везде, и текст не должен о ней рассказывать.
        TourStep("quick_actions", _page_target("quick_actions"), page="control", requires=Cap.NETWORK_RESET),
        TourStep("quick_actions_basic", _page_target("quick_actions"), page="control", excludes=Cap.NETWORK_RESET),
        TourStep("program_settings", _page_target("program_settings"), page="control"),
        TourStep("windows_settings", _page_target("windows_settings"), page="control", requires=Cap.DEFENDER),
        TourStep("fine_tuning", _page_target("fine_tuning"), page="control"),
    ),
    *_chapter(
        "presets",
        TourStep("presets_list", _page_target("presets_list"), page="user_presets", target_optional=True),
        TourStep("preset_menu", _page_target("preset_menu"), page="user_presets", page_state="preset_menu"),
        TourStep("preset_file", _page_target("editor"), page="preset_editor", target_optional=True),
        _preset_section("header"),
        _preset_section("lua_init"),
        _preset_section("engine_options"),
        _preset_section("interception"),
        _preset_section("blobs"),
        _preset_section("profile"),
        _preset_section("profile_name"),
        _preset_section("profile_match"),
        _preset_section("profile_packets"),
        _preset_section("profile_strategy"),
        _preset_section("profile_new"),
        TourStep("presets_toolbar", _page_target("presets_toolbar"), page="user_presets"),
    ),
    *_chapter(
        "profiles",
        TourStep("profiles_list", _page_target("profiles_list"), page="preset_setup", target_optional=True),
        TourStep("profile_group", _page_target("first_group"), page="preset_setup"),
        TourStep("profile_row", _page_target("first_profile"), page="preset_setup"),
        TourStep("profile_menu", _page_target("profile_menu"), page="preset_setup", page_state="profile_menu"),
        TourStep("profiles_toolbar", _page_target("profiles_toolbar"), page="preset_setup"),
        TourStep("profile_order", _page_target("order_list"), page="profile_order", target_optional=True),
        TourStep("preset_programs", _page_target("programs_mode"), page="preset_programs"),
    ),
    *_chapter(
        "strategies",
        TourStep("list_type", _page_target("list_type"), page="profile_setup", target_optional=True),
        TourStep("ranges", _page_target("ranges"), page="profile_setup"),
        TourStep("profile_tabs", _page_target("tabs"), page="profile_setup"),
        TourStep("strategy_choice", _page_target("strategies"), page="profile_setup", illustration="blocked"),
        TourStep(
            "strategy_try",
            _page_target("strategy_try"),
            page="profile_setup",
            page_state="try_panel",
            target_optional=True,
        ),
        TourStep("strategy_find", _page_target("strategy_find"), page="profile_setup", target_optional=True),
        TourStep("strategy_details", _page_target("details_steps"), page="profile_setup", page_state="details"),
        TourStep("strategy_details_places", _page_target("details_places"), page="profile_setup", page_state="details"),
        TourStep("profile_geo_notice", _page_target("geo_notice"), page="profile_setup", page_state="geo_notice"),
        TourStep("technique_fake", page="profile_setup", illustration="fake"),
        TourStep("technique_multisplit", page="profile_setup", illustration="multisplit"),
        TourStep("technique_multidisorder", page="profile_setup", illustration="multidisorder"),
        TourStep("technique_fakedsplit", page="profile_setup", illustration="fakedsplit"),
        TourStep("technique_hostfakesplit", page="profile_setup", illustration="hostfakesplit"),
        TourStep("technique_tcpseg", page="profile_setup", illustration="tcpseg"),
        TourStep("technique_oob", page="profile_setup", illustration="oob"),
        TourStep("technique_syndata", page="profile_setup", illustration="syndata"),
        TourStep("list_entries", _page_target("list_entries"), page="profile_setup", page_state="editor"),
    ),
    *_chapter(
        "fakes",
        TourStep("fakes", _page_target("fakes"), page="control"),
        TourStep("fakes_table", _page_target("table"), page="fakes_page", target_optional=True),
        TourStep("fakes_blob", _page_target("blob"), page="fakes_page", page_state="blob"),
        TourStep("fakes_own", _page_target("actions"), page="fakes_page"),
    ),
    *_chapter(
        "mode",
        # Where only Zapret 2 has an engine there is nothing to choose between: no steps about the modes.
        TourStep("dpi_mode", _nav_item(PageName.DPI_SETTINGS, PageName.ORCHESTRA_SETTINGS), requires=Cap.LEGACY_ENGINE_MODES),
        TourStep("dpi_modes", _page_target("modes"), page="dpi_settings", requires=Cap.LEGACY_ENGINE_MODES),
    ),
    *_chapter(
        "tools",
        TourStep("tools", _nav_group("system")),
        # Two versions of these steps: the full ones talk about the built-in encrypted DNS and about Windows.
        TourStep("dns_now", _page_target("now"), page="dns", requires=Cap.LOCAL_DNS_PROXY),
        TourStep("dns_now_basic", _page_target("now"), page="dns", excludes=Cap.LOCAL_DNS_PROXY),
        TourStep("dns_providers", _page_target("providers"), page="dns", requires=Cap.LOCAL_DNS_PROXY),
        TourStep("dns_providers_basic", _page_target("providers"), page="dns", excludes=Cap.LOCAL_DNS_PROXY),
        TourStep("dns_ai", _page_target("ai"), page="dns", page_state="ai"),
        TourStep("dns_custom", _page_target("form"), page="custom_dns"),
        TourStep("geo_blocks", _nav_items(PageName.NETWORK, PageName.HOSTS)),
        TourStep("hosts_summary", _page_target("summary"), page="hosts", requires=Cap.LOCAL_DNS_PROXY),
        TourStep("hosts_summary_basic", _page_target("summary"), page="hosts", excludes=Cap.LOCAL_DNS_PROXY),
        TourStep("hosts_direct", _page_target("direct_tile"), page="hosts", target_optional=True),
        TourStep("hosts_ai", _page_target("ai_tile"), page="hosts", target_optional=True),
        TourStep("hosts_file", _page_target("legend"), page="hosts_file"),
        TourStep("telegram_status", _page_target("status"), page="telegram"),
        TourStep("telegram_connect", _page_target("connect"), page="telegram"),
        TourStep("telegram_settings", _page_target("settings"), page="telegram"),
        TourStep("telegram_hosts", _page_target("hosts"), page="telegram"),
        TourStep("telegram_logs", _page_target("logs"), page="telegram", page_state="logs"),
        TourStep("telegram_advanced", _page_target("upstream"), page="telegram_advanced"),
        TourStep("telegram_cloudflare", _page_target("cloudflare"), page="telegram_advanced"),
    ),
    *_chapter(
        "diagnostics",
        TourStep("diagnostics", _nav_group("diagnostics")),
        _blockcheck("blockcheck_start", "start", "main"),
        _blockcheck("blockcheck_domains", "domains", "main"),
        _blockcheck("blockcheck_summary", "summary", "report"),
        _blockcheck("blockcheck_cards", "cards", "report"),
        _blockcheck("blockcheck_checks", "checks", "report"),
        _blockcheck("blockcheck_card_detail", "card_detail", "card_detail"),
        _blockcheck("blockcheck_history", "history", "report"),
        _blockcheck("blockcheck_past_check", "past_check", "past_check"),
        _blockcheck("blockcheck_report", "footer", "report"),
        _blockcheck("blockcheck_tabs", "tabs", "main"),
        _blockcheck("strategy_scan", "scan_control", "strategy_scan"),
        _blockcheck("strategy_scan_result", "scan_result", "strategy_scan_result"),
        _blockcheck("domain_lookup", "tab_page", "domain_lookup", optional=True),
        _blockcheck("dns_servers_check", "tab_page", "dns_servers", optional=True),
        _blockcheck("dns_spoofing_check", "tab_page", "dns_spoofing", optional=True),
        TourStep("log_analyzer_source", _page_target("source"), page="log_analyzer"),
        TourStep("log_analyzer_connections", _page_target("connections"), page="log_analyzer", page_state="sample"),
        TourStep("log_analyzer_packets", _page_target("packets"), page="log_analyzer", page_state="sample"),
    ),
    *_chapter(
        "appearance",
        TourStep("appearance", _nav_group("appearance")),
        TourStep("appearance_theme", _page_target("theme"), page="appearance"),
        TourStep("appearance_accent", _page_target("accent"), page="appearance"),
        TourStep("appearance_performance", _page_target("performance"), page="appearance"),
        TourStep("logs_view", _page_target("log"), page="logs", page_state="logs"),
        TourStep("logs_send", _page_target("send"), page="logs", page_state="send"),
        TourStep("about_version", _page_target("version"), page="about", page_state="about"),
        TourStep("about_help", _page_target("help"), page="about", page_state="help"),
        TourStep("updates", _page_target("update"), page="updates"),
        TourStep("updates_share", _page_target("share"), page="updates"),
        TourStep("updates_share_internet", _page_target("share_internet"), page="updates"),
    ),
    *_chapter(
        "finish",
        TourStep("finish", _page_target("tour_card"), page="control", target_optional=True),
    ),
)

# Ссылки на вики живут в config.urls вместе с остальными адресами.
# Все шаги, какие есть в программе на любой системе. Проверки текстов и ссылок идут по этому списку.
ALL_TOUR_STEPS: tuple[TourStep, ...] = tuple(
    replace(step, wiki_url=ONBOARDING_WIKI_URLS.get(step.key, "")) for step in _TOUR_STEPS
)


def step_is_available(step: TourStep, platform=None) -> bool:
    """Есть ли у этой системы то, о чём шаг рассказывает (``requires``) и нет ли того, от чего он избавляет (``excludes``)."""
    system = platform if platform is not None else current_platform()
    if step.requires and not system.has(step.requires):
        return False
    if step.excludes and system.has(step.excludes):
        return False
    return True


def tour_steps_for(platform=None) -> tuple[TourStep, ...]:
    """Тур для данной системы: без шагов о том, чего на ней нет."""
    return tuple(step for step in ALL_TOUR_STEPS if step_is_available(step, platform))


# Тур этой системы: страницы строят то же, поэтому тесты и сам тур берут этот список.
TOUR_STEPS: tuple[TourStep, ...] = tour_steps_for()


__all__ = [
    "COMMON_TOUR_PAGES",
    "CONTROL_PAGE_NAMES",
    "MODE_TOUR_PAGES",
    "TOUR_PAGES_WITHOUT_STEPS",
    "ALL_TOUR_STEPS",
    "TOUR_STEPS",
    "step_is_available",
    "tour_steps_for",
    "TOUR_SUBPAGE_PARENTS",
    "TourContext",
    "TourStep",
    "TourTarget",
    "build_tour_context",
    "is_alive_widget",
    "is_target_shown",
    "is_widget_shown",
    "resolve_control_page_name",
    "target_widget",
]
