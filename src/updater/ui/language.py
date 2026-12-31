"""Helper-слой обновления текстов Servers page при смене языка."""

from __future__ import annotations

from config.build_info import APP_VERSION, CHANNEL


from updater.ui.main_build import (
    rebuild_servers_breadcrumb,
    set_active_server_legend_accessibility,
    set_servers_page_title_accessibility,
    set_servers_section_title_accessibility,
)
from updater.ui.settings_build import set_auto_check_accessibility
from updater.ui.table_view import apply_server_table_headers
from ui.accessibility import set_control_accessibility, set_state_text
from utils.hidden_errors import hidden_error


def _label_text(label) -> str:
    try:
        value = label.text()
    except Exception:
        hidden_error()
        value = getattr(label, "text", "")
    return " ".join(str(value or "").strip().split())


def apply_servers_page_language(
    *,
    tr_fn,
    ui_language: str,
    update_card,
    breadcrumb,
    page_title_label,
    servers_title_label,
    legend_active_label,
    servers_table,
    settings_card,
    toggle_label,
    auto_check_card,
    share_lan_card=None,
    share_internet_card=None,
    version_info_label,
    telegram_card,
    telegram_info_label,
    telegram_button,
    refresh_server_rows,
) -> None:
    update_card.set_ui_language(ui_language)

    rebuild_servers_breadcrumb(breadcrumb, tr_fn=tr_fn)
    page_title_label.setText(tr_fn("page.servers.title", "Серверы"))
    servers_title_label.setText(tr_fn("page.servers.section.update_servers", "Серверы обновлений"))
    legend_active_label.setText(tr_fn("page.servers.legend.active", "активный"))
    set_servers_page_title_accessibility(page_title_label)
    set_servers_section_title_accessibility(servers_title_label)
    set_active_server_legend_accessibility(legend_active_label)
    apply_server_table_headers(servers_table, tr_fn=tr_fn)

    settings_title = tr_fn("page.servers.settings.title", "Настройки")
    settings_card.set_title(settings_title)
    title_label = getattr(settings_card, "titleLabel", None)
    if title_label is not None:
        title_label.setText(settings_title)

    if toggle_label is not None:
        toggle_label.setText(
            tr_fn("page.servers.settings.auto_check", "Обновлять программу автоматически")
        )

    if auto_check_card is not None:
        auto_check_title = tr_fn("page.servers.settings.auto_check", "Обновлять программу автоматически")
        auto_check_description = tr_fn(
            "page.servers.settings.auto_check.description",
            "Программа сама узнаёт о выходе обновления, скачивает новую версию и "
            "перезапускается, не спрашивая. Сразу после выхода версии обновления "
            "раздаются по очереди.",
        )
        auto_check_card.set_texts(
            auto_check_title,
            auto_check_description,
        )
        set_auto_check_accessibility(
            auto_check_card,
            title=auto_check_title,
            description=auto_check_description,
        )

    if share_lan_card is not None:
        share_lan_title = tr_fn(
            "page.servers.settings.share_lan", "Делиться обновлениями с компьютерами в моей сети"
        )
        share_lan_description = tr_fn(
            "page.servers.settings.share_lan.description",
            "Когда выходит новая версия, другие компьютеры с этой программой в вашей домашней или рабочей "
            "сети могут взять файлы у вас, а не с серверов. Каждый файл проверяется по подписанному списку "
            "выпуска. В интернет ничего не раздаётся, в публичном Wi-Fi раздача выключена.",
        )
        share_lan_card.set_texts(share_lan_title, share_lan_description)
        set_auto_check_accessibility(share_lan_card, title=share_lan_title, description=share_lan_description)

    if share_internet_card is not None:
        share_internet_title = tr_fn("page.servers.settings.share_internet", "Делиться обновлениями через интернет")
        share_internet_description = tr_fn(
            "page.servers.settings.share_internet.description",
            "Если серверы обновлений не отдают файлы (их заблокировали), программа возьмёт новые файлы у таких же копий в интернете, в том числе в других городах, а ваш компьютер будет отдавать файлы им. Для этого роутер откроет порт, а ваш IP-адрес увидят те, кто с вами соединится. Каждый файл проверяется по подписанному списку выпуска. Работает, если роутер умеет открывать порты (UPnP) и у вас не провайдерский NAT. Выключено, пока вы сами не включите.",
        )
        share_internet_card.set_texts(share_internet_title, share_internet_description)
        set_auto_check_accessibility(
            share_internet_card, title=share_internet_title, description=share_internet_description
        )

    version_info_label.setText(
        tr_fn("page.servers.settings.version_channel_template", "v{version} · {channel}").format(
            version=APP_VERSION,
            channel=CHANNEL,
        )
    )
    set_state_text(version_info_label, f"Версия ZapretGUI: {_label_text(version_info_label)}")

    telegram_title = tr_fn("page.servers.telegram.title", "Проблемы с обновлением?")
    telegram_info = tr_fn(
        "page.servers.telegram.info",
        "Если возникают трудности с автоматическим обновлением, все версии программы выкладываются в Telegram канале.",
    )
    telegram_card.set_title(telegram_title)
    if telegram_info_label is not None:
        telegram_info_label.setText(telegram_info)
    else:
        try:
            telegram_card.setContent(telegram_info)
        except Exception:
            hidden_error()
    telegram_button.setText(
        tr_fn("page.servers.telegram.button.open_channel", "Открыть Telegram канал")
    )
    telegram_action_name = tr_fn(
        "page.servers.telegram.accessible_name",
        "Открыть Telegram канал обновлений",
    )
    telegram_action_description = tr_fn(
        "page.servers.telegram.accessible_description",
        "Открывает Telegram канал, где публикуются версии программы и новости обновлений.",
    )
    set_control_accessibility(
        telegram_card,
        name=telegram_action_name,
        description=telegram_action_description,
    )
    set_state_text(telegram_card, telegram_action_name)
    set_control_accessibility(
        telegram_button,
        name=telegram_action_name,
        description=telegram_action_description,
    )
    set_state_text(telegram_button, telegram_action_name)

    refresh_server_rows()
