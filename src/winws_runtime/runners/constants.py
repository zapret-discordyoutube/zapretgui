# winws_runtime/runners/constants.py

"""
Константы для системы стратегий Zapret
"""

# Метки для стратегий
LABEL_RECOMMENDED = "recommended"
LABEL_CAUTION = "caution"
LABEL_EXPERIMENTAL = "experimental"
LABEL_STABLE = "stable"
LABEL_GAME = "game"
LABEL_WARP = "warp"

# Константы для скрытого запуска
SW_HIDE = 0
CREATE_NO_WINDOW = 0x08000000
STARTF_USESHOWWINDOW = 0x00000001
DETACHED_PROCESS = 0x00000008

# How the engines (winws2.exe, winws.exe) are started: with no console at all (WinAPI DETACHED_PROCESS).
# CREATE_NO_WINDOW still gives a console app a hidden console, and Windows runs a «Console Window Host»
# (conhost.exe) for it next to the engine (owner 2026-12-18: «уберем conhost … без лишних окон»).
# The engine needs no console: its output goes to pipes or files, and it is stopped by the named events
# Global\winws2_sig_<pid>_term (winws_runtime/engine/process_control.py), not by a console Ctrl+C.
ENGINE_CREATION_FLAGS = DETACHED_PROCESS

# Настройки отображения меток
LABEL_COLORS = {
    LABEL_RECOMMENDED: "#00B900",  # Зеленый для рекомендуемых
    LABEL_CAUTION: "#FF6600",      # Оранжевый для стратегий с осторожностью
    LABEL_EXPERIMENTAL: "#CC0000", # Красный для экспериментальных
    LABEL_STABLE: "#006DDA",       # Синий для стабильных
    LABEL_GAME: "#FFC862",         # Оранжевый для игровых
    LABEL_WARP: "#EE850C"          # Оранжевый для WARP
}

LABEL_TEXTS = {
    LABEL_RECOMMENDED: "Рекомендуется",
    LABEL_CAUTION: "Осторожно",
    LABEL_EXPERIMENTAL: "Эксперимент",
    LABEL_STABLE: "Стабильная",
    LABEL_GAME: "Для игр",
    LABEL_WARP: "WARP"
}

MINIMUM_WIDTH_STRAG = 800  # Увеличиваем ширину для таблицы
MINIMUM_WIDTH = 900  # Уменьшаем минимальную ширину основного окна
MINIMIM_HEIGHT = 650  # Минимальная высота окна
