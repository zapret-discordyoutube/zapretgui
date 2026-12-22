"""
Именованные константы для страниц окна.
Используй этот Enum вместо числовых индексов.
"""

from enum import Enum, auto


class PageName(Enum):
    """Имена страниц в pages_stack (QStackedWidget)

    Порядок значений НЕ ВАЖЕН - это просто уникальные идентификаторы.
    Фактический индекс в стеке определяется порядком добавления виджетов.
    """

    # === Основные страницы ===
    # Zapret 2: управление -> мои пресеты/raw preset или настройка preset-а через profiles
    ZAPRET2_MODE_CONTROL = auto()
    ZAPRET2_USER_PRESETS = auto()
    ZAPRET2_PRESET_RAW_EDITOR = auto()
    ZAPRET2_PRESET_SETUP = auto()
    ZAPRET2_PROFILE_SETUP = auto()
    ZAPRET2_PROFILE_ORDER = auto()
    FAKES = auto()                   # Фейки winws2: реестр и свои фейки (вложена в управление Zapret 2)

    # Zapret 1: зеркальный путь, отличается только strategy внутри profile
    ZAPRET1_MODE_CONTROL = auto()
    ZAPRET1_USER_PRESETS = auto()
    ZAPRET1_PRESET_RAW_EDITOR = auto()
    ZAPRET1_PRESET_SETUP = auto()
    ZAPRET1_PROFILE_SETUP = auto()
    ZAPRET1_PROFILE_ORDER = auto()

    DPI_SETTINGS = auto()            # Настройки DPI

    # === Настройки системы ===
    NETWORK = auto()                 # Сеть
    NETWORK_CUSTOM_DNS = auto()      # Свой DNS-сервер: добавить или изменить (вложенная в «Настройка DNS»)
    HOSTS = auto()                   # Разблокировка сервисов
    HOSTS_FILE = auto()              # Весь файл hosts с раскраской (вложенная в Hosts)
    BLOCKCHECK = auto()              # BlockCheck
    WINWS_LOG_ANALYZER = auto()      # Анализ debug-лога winws2
    APPEARANCE = auto()              # Оформление
    PREMIUM = auto()                 # Донат/Premium
    LOGS = auto()                    # Логи
    SERVERS = auto()                 # Серверы обновлений
    SHARING_ACTIVITY = auto()        # Кто подключается к раздаче обновлений (вложенная в «Серверы»)
    ABOUT = auto()                   # О программе
    SUPPORT = auto()                 # Поддержка (Forgejo Issues и каналы сообщества)

    # === Telegram Proxy ===
    TELEGRAM_PROXY = auto()          # Telegram WebSocket Proxy
    TELEGRAM_PROXY_ADVANCED = auto() # Продвинутые настройки Telegram Proxy (вложенная)

    # === Оркестратор (автообучение) ===
    ORCHESTRA = auto()               # Оркестр - главная
    ORCHESTRA_SITES = auto()         # Сайты оркестратора: таблица сайтов и действия по ним
    ORCHESTRA_SETTINGS = auto()      # Настройки оркестратора: закрепление, программы, передача знаний, сброс обучения

    # === Zapret 2: программы пресета (вложенная в «Настройка пресета») ===
    ZAPRET2_PRESET_PROGRAMS = auto() # Для каких программ работает обход (--applist, zapret2 v1.0.9)

    # === Оркестратор: белый список (отдельная вкладка, владелец 2026-12-19) ===
    ORCHESTRA_WHITELIST = auto()     # Свои сайты без обхода и сети российских сервисов (сначала без обхода)

    # === Оркестратор: запрещённые стратегии (отдельная вкладка, владелец 2026-12-22) ===
    ORCHESTRA_BANS = auto()          # Стратегии, которые человек запретил выбирать для сайта
