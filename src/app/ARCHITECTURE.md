# Архитектурный контракт GUI

Дата фиксации: 2026-05-15.

Этот документ описывает текущее состояние кода. Главное правило простое:
окно показывает интерфейс, но не собирает приложение и не является общим
контейнером сервисов.

## Слои: ядро <- cli <- окно

Решение владельца 2026-12-25: «ядро -> cli -> окно, окно вообще ничего само не вызывает».

```text
ядро      features, runtime, settings, движки      делает работу
  ^
cli       src/cli/                                  одна команда = одно действие; единственная дверь к ядру
  ^
окно      src/ui/ и папка ui/ каждого модуля        рисует, даёт команду, показывает ответ
zapret-cli, агенты, проверки                        дают ту же команду снаружи работающей программе
```

Стрелка — кто кого вызывает. Обратно нельзя: ядро не знает ни команд, ни окна, команды не знают окна.

Путь нажатия «Запустить»:

```text
src/presets/ui/control/...            кнопка
  -> src/ui/launch_commands.py        commands.submit("start", flags=("--no-wait",))
  -> src/cli/bus.py -> dispatcher.py  находит команду в catalog.py, пишет строку «⌨ Команда (окно)» в журнал
  -> src/cli/commands/launch.py       команда start
  -> src/winws_runtime/launch_control.py  пульт ядра (в потоке окна: там живут его таймеры)
```

Путь той же команды снаружи: `exe\zapret-cli.exe start` (Linux: `zapret-cli start`) -> канал платформы
(`platforms.base.CommandChannel`: именованный канал Windows только для администраторов, сокет Unix только для того же
пользователя) -> `src/cli/server.py` -> тот же `dispatcher.py`.

Новая кнопка:

1. действие есть в ядре (функция feature, без Qt-виджетов);
2. команда в `src/cli/commands/<раздел>.py`: `text` для человека, `data` для агента; понятный отказ — `CommandFailed`;
3. окно вызывает её: `commands.submit(...)` из потока окна или `commands.run(...)` из фонового worker-а
   (готовые переходники — `src/ui/command_workers.py`);
4. тест команды (`tests/test_cli_commands.py`) и тест кнопки (`tests/test_cli_window_buttons.py`).

Без команды остаётся только то, что меняет вид самого окна: открыть вкладку, развернуть карточку, прокрутить.

Страницы получают не само ядро, а переходники (`main.window_page_deps_setup.window_features`): `ui.section_commands`,
`ui.feature_commands` и такие же файлы в папках `ui/` модулей. Переходник собирает фоновый поток тем же кодом ядра, но действие
внутри него идёт командой. Диалог или уведомление, которому команд никто не передал, берёт их из `ui.given_commands`.

Что окну можно брать без команды, записано поимённо, и это только чтение:

- `src/ui/core_reads.py` — имена функций ядра: `READS` (читать, слушать, составить текст) и `INSIDE` (внутренние дела программы;
  переходник на них отвечает ошибкой);
- `src/app/window_core_reads.txt` — что файлы окна импортируют из ядра сами.

Новая функция ядра не попадает к окну молча: `check_core_reads` требует сделать её командой или записать в один из списков.
Границу держат также `check_layers` и `check_window_gives_commands`. Обходных путей у окна нет (`app.window_checks`): файлы, программы,
сеть, реестр и браузер в папках `ui/` запрещены, модуль ядра берётся только поимённо, работник, которого запускает окно, получает
действие снаружи, ждать в окне нельзя (`check_window_never_waits`: ожидание — это зависание).

Что каждая кнопка на деле даёт команду, видно по нажатию: `tests/test_e2e_every_control.py` собирает все страницы настоящей
программы, нажимает всё, что нажимается, и падает, если кнопка не дала команды или код окна сам записал файл, запустил программу или
открыл соединение. Кнопка, которая меняет только вид, вписывается с причиной в `tests/window_view_controls.txt`. Без этого теста
Dev-выпуск не уходит (`submit_dev_release.check_every_button`).

HTTP-клиента даёт только `utils/http_session.py`: свой `requests` читает сертификаты на каждое соединение, и толпа таких потоков
останавливала окно (`check_http_clients_share_certificates`).
 Трей и приём сообщений Windows — тоже окно, хотя лежат не в
папке `ui/` (`WINDOW_SIDE_FILES`).

Правки, которые страница передаёт готовым объектом (перетаскивание, форма, текст редактора), идут скрытыми командами
`cli.commands.edits`; то же самое словами — `cli.commands.words`. Новой скрытой команде нужна и команда словами.

## Запуск

Каноническая цепочка запуска:

```text
src/main/entry.py
  -> создаёт QApplication
  -> создаёт ApplicationController
  -> ApplicationController создаёт LupiDPIApp
  -> ApplicationController создаёт AppRuntime
  -> window_runtime_setup.attach_app_runtime_to_window(...)
  -> окно показывает Fluent UI
  -> app.exec()
```

Второго пути создания окна нет. `src/main/window.py` содержит только
`LupiDPIApp`.

## Главное окно

`LupiDPIApp` — это оболочка интерфейса.

Окну разрешено:

- держать навигацию;
- держать `WindowUiSession`, то есть состояние страниц и бокового меню;
- показывать уведомления;
- принимать событие закрытия окна;
- отдавать пользовательские действия наружу через готовые команды.

Окну запрещено:

- создавать `AppRuntime`;
- собирать feature-слои;
- быть складом сервисов;
- хранить `window.app_runtime`;
- хранить `window.*_feature`;
- быть источником данных для страниц.

После подключения runtime окно получает только маленькие внутренние зависимости,
которые нужны самой оболочке окна:

```text
FeatureWindowDeps
  явный порт окна для сборки feature-зависимостей

WindowStateActions
  действия оформления окна и запись короткого UI-состояния

WindowPageActions
  набор callback-ов для страниц; не хранит полное окно

WindowStartupRuntime
  callback продолжения старта

ApplicationLifecycleWindowPort
  узкие действия окна для полного выхода и cleanup

WindowRuntimeBootstrapDeps
  runtime -> UI bridge и preset runtime binding

PostStartupHost
  узкий host для поздних задач после старта

TrayWindowPort
  узкие действия окна для системного трея
```

`src/main/window_runtime_setup.py` остаётся единственным входом подключения
runtime к окну, но сам не содержит подробную сборку. Внутренние части разнесены
по маленьким файлам:

```text
window_page_deps_setup.py
  PageDepsContext и WindowUiRoot

window_lifecycle_setup.py
  геометрия, close-flow и ApplicationLifecycle

window_notifications_setup.py
  уведомления runtime/tray

WindowPageActions создаётся только после `window_notifications_setup.py`.
Причина простая: действия страниц используют `window_notification_center.notify`,
а центр уведомлений появляется именно на этапе `window_notifications_setup.py`.

window_startup_setup.py
  WindowStartupRuntime для позднего старта

window_startup_signal_setup.py
  стартовые сигналы и первый показ окна
```

`PageDepsContext` — маленький набор feature-входов и callback-ов для страниц.
Он передаётся в `WindowUiRoot`, затем в `UiPageFactory`. Контекст не хранится как
`window.page_deps_context`, поэтому окно не становится складом зависимостей
страниц. Callback-и окна приходят в него через `WindowPageActions`, а не через
разбор полного окна. Builder-ы из `src/ui/page_deps/` получают уже этот контекст,
а не всё окно.

## AppRuntime

`AppRuntime` — тонкая сборка приложения.

В нём живут:

- `paths` — единый источник путей программы;
- `state` — состояние оболочки и runtime;
- `features` — публичные входы подсистем.

`AppRuntime` не должен превращаться в новый `AppContext`. В него нельзя добавлять
сценарии кнопок, логику страниц, запуск окна или закрытие приложения.

## AppFeatures

`src/app/features.py` — только dataclass-реестр feature-входов.

Сборка feature-входов живёт в:

```text
src/app/feature_assembly.py
```

Это разделение нужно, чтобы `AppFeatures` не стал большим объектом, который сам
знает, как устроены все подсистемы.

## Страницы

Страницы получают зависимости явно через page deps.

Цепочка такая:

```text
Navigation schema
  -> говорит, какие страницы есть

UiPageFactory
  -> создаёт страницу

page_composition
  -> выбирает builder зависимостей

ui/page_deps/*
  -> собирают конкретные зависимости страницы из PageDepsContext
```

`src/ui/page_composition.py` содержит только карту `PageName -> builder` и
проверку покрытия. Конкретные зависимости лежат в `src/ui/page_deps/`.
Builder-ы не получают окно целиком.

Страница не должна брать данные через:

```text
self.window().app_runtime
self.window().ui_session
self.window().navigationInterface
self.window().stackedWidget
```

`self.window()` можно использовать как родителя для `InfoBar`, `MessageBox` и
других окон сообщений.

## Состояние

`MainWindowStateStore` хранит только короткое состояние общей оболочки UI.
Подробная карта владельцев состояния находится в:

```text
src/app/STATE_OWNERSHIP.md
```

Feature state остаётся внутри feature-слоёв. Например DNS-подробности не должны
жить в общем store окна.

## Настройки И Файлы

Обычные настройки и состояние интерфейса хранятся в транзакционной базе:

```text
<install_dir>/user/settings.sqlite3
```

В `settings.sqlite3` хранятся:

- выбранные hosts-профили пользователя;
- геометрия окна;
- предупреждения;
- настройки интерфейса;
- состояние orchestra;
- другие данные, которые программа запоминает про пользователя.

Защищённое состояние Premium принадлежит отдельной базе:

```text
<install_dir>/user/premium.sqlite3
```

Она хранит идентификатор устройства, pairing, точную серверную привязку,
зашифрованный токен, подписанный кэш и долговечную очередь отзыва. Разделение
на две базы является границей ответственности: сброс внешнего вида или профилей
не должен удалять Premium-доступ, а обычный store не должен видеть токен.

Запрещено добавлять отдельные рабочие файлы пользовательского состояния:

```text
premium.ini
user_hosts.ini
новые .ini
отдельные .json для пользовательских настроек
```

Старый `settings.json` выведен из эксплуатации без импортера и fallback-веток.
Runtime его не читает и не переписывает. Каталог `user` является единственным
рабочим местом пользовательского состояния, и установщик не удаляет его
содержимое.

Реестр Windows не используется как хранилище настроек ZapretGUI. При этом
системные Windows-функции могут работать с реестром, если сам механизм Windows
этого требует: DNS, Defender, политики запуска, службы, проверка установленных
программ.

Hosts-каталог остаётся поставляемой базой доменов и hosts-записей:

```text
source: <project>/private_zapretgui/resources/system/hosts_catalog.sqlite3
exe:    <exe_dir>/system/hosts_catalog.sqlite3
```

`hosts_catalog.sqlite3` является готовым ресурсом только для чтения, а не
пользовательскими настройками. Приложение не создаёт и не мигрирует эту базу при
запуске. Постоянные `service_id`, категории, DNS-профили, домены и готовые
hosts-записи хранятся внутри неё. Пользовательский выбор сохраняется по
`service_id` только в `settings.sqlite3`. Старые `json/hosts_catalog` и
`hosts_catalog.json` не читаются и удаляются установщиком.

Встроенные ресурсы программы могут оставаться отдельными файлами, потому что это
не состояние пользователя: preset-ы, `system/templates`,
`system/strategy_catalogs`, поставляемые lua-файлы, иконки, темы, exe/bin.
Создаваемые оркестратором lua-файлы хранятся отдельно в `user/lua`.

## Fluent UI

Production UI требует `qfluentwidgets`.

Запрещено держать запасную ветку импорта, где при отсутствии Fluent-виджета
код подменяет его обычным Qt-виджетом.

Если `qfluentwidgets` не установлен, это ошибка окружения запуска. Программа не
должна строить другой интерфейс на обычных Qt-виджетах.

Переключатели и checkbox-элементы в production UI должны идти через stock
`qfluentwidgets`, например `SwitchButton` или `CheckBox`. Старый самодельный
`Win11ToggleSwitch` и прямой `QCheckBox` из `PyQt6.QtWidgets` не являются
рабочим UI-путём.

Многострочные поля ввода/лога должны использовать проектные fluent-обёртки,
например `ScrollBlockingTextEdit`, а не обычный `QTextEdit` из
`PyQt6.QtWidgets`.

Вложенные страницы используют `BreadcrumbBar`. Одиночная кнопка "Назад" не
является рабочим путём для подстраниц.

## Автопроверка

Границы проверяются командой:

```bash
PYTHONPATH=src python -m app.architecture_checks
```

Проверка ловит возврат старых слоёв:

- `app_context`;
- второй путь создания окна в `window.py`;
- создание `AppRuntime` внутри окна;
- хранение `window.app_runtime`;
- хранение `window.*_feature` в оконном слое;
- сборку feature-зависимостей из полного окна вместо `FeatureWindowDeps`;
- сборку page deps из полного окна вместо `WindowPageActions`;
- передачу полного окна в post-startup как feature-контейнера;
- передачу окна в Discord tray command;
- page signals как командную шину;
- qfluentwidgets fallback-и на обычный Qt UI;
- одиночную кнопку "Назад" во вложенных preset-страницах.
