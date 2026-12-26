# Zapret: управление из консоли (для ИИ-агентов и скриптов)

Не нажимайте кнопки окна мышью и не правьте файлы программы, пока она открыта. Давайте ей команды: открытая программа выполнит
их сама, так же, как после нажатия кнопки.

- Windows: `exe\zapret-cli.exe` в этой папке. Нужна консоль с правами администратора.
- Linux: `zapret-cli` от имени того же пользователя, у которого открыто окно. Права root не нужны.

## Порядок работы

1. Программа должна быть открыта (окно или значок в трее). Код выхода 3 значит, что она закрыта или нет прав администратора:
   причина написана в ответе. Откройте её: Windows `_internal\Zapret.exe --tray`, Linux `zapretgui --tray`. Команды принимаются
   через несколько секунд после запуска, повторяйте `status` раз в секунду.
2. `exe\zapret-cli.exe help --json` — полный список команд этой версии. Он всегда точнее этого файла.
3. Давайте команды с `--json` и смотрите на код выхода.

## Примеры

```text
exe\zapret-cli.exe status --json
exe\zapret-cli.exe start --json
exe\zapret-cli.exe stop --json
exe\zapret-cli.exe preset list youtube --json
exe\zapret-cli.exe preset select "Default v1 (game filter)" --json
exe\zapret-cli.exe profile off "Steam" --json
exe\zapret-cli.exe profile strategy "Twitch" --set "General ALT9" --json
exe\zapret-cli.exe profile sites "Twitch" --add example.com --json
exe\zapret-cli.exe dns domain rutracker.org
exe\zapret-cli.exe hosts list --json
exe\zapret-cli.exe check run --json
exe\zapret-cli.exe check find rutracker.org --json
exe\zapret-cli.exe check apply --json
exe\zapret-cli.exe check verify rutracker.org --json
exe\zapret-cli.exe telegram status --json
exe\zapret-cli.exe settings list --json
exe\zapret-cli.exe look list --json
exe\zapret-cli.exe open list --json
exe\zapret-cli.exe orchestra sites youtube --json
exe\zapret-cli.exe log 100
```

## Ответ

`{"ok": true, "code": 0, "command": "start", "message": "…", "data": {…}}` — `message` для человека, `data` для программы.

| Код выхода | Что значит |
| --- | --- |
| 0 | получилось |
| 1 | не получилось, причина в `message` |
| 2 | нет такой команды или лишние слова |
| 3 | программа закрыта или нет прав администратора |
| 4 | не дождались результата: возможно, в окне висит вопрос к человеку |

## Полезно знать

- `start`, `stop` и `restart` сами ждут результата, обычно до 60 секунд. Другое время: `--timeout 120`. Не ждать: `--no-wait`.
- Имя пресета или профиля можно назвать частью. Если подходит несколько, ничего не изменится, а варианты будут в `data.candidates`.
- `status` отвечает и тогда, когда окно зависло: `data.window_answers` будет `false`.
- `stop` выключает обход блокировок, `exit` закрывает программу: без просьбы человека их не давайте.
- `profile delete`, `profile forget`, `preset delete`, `preset reset`, `preset reset-all` и `preset write` нельзя отменить. Перед опытами сделайте копию: `preset copy <имя>`.
- `orchestra clear-learned` и `orchestra clear-logs` стирают всё, что оркестратор подобрал сам: только по просьбе человека.
- `check run` (что блокирует провайдер) и `check find <сайт>` (подбор стратегии) идут минутами. Ход виден в `check status`,
  остановить их: `check stop` из другой консоли. На время подбора обход выключается, потом включается снова, если работал.
- `check find` ничего не записывает. Найденное записывает в пресет `check apply`, или сразу `check find <сайт> --apply`.
- `check verify <сайт>` открывает сайт через работающий пресет: сначала сама программа, потом браузер. Код 1 значит, что не открылся.
- `hosts write` заменяет файл hosts целиком, `settings set defender-off on` выключает защиту Windows: только по просьбе человека.
- `update install` ставит новую версию: программа закроется и откроется снова. `support prepare` откроет папку с архивом и сайт
  поддержки. Обе команды давайте только по просьбе человека.
- `window open <страница>` открывает страницу у человека на экране, `window shot --to ПУТЬ.png` делает снимок окна.
- `profile on <имя>` включает профиль, а если его нет в пресете, сначала добавляет. Остальные команды `profile` работают с профилями пресета.
- `check run <сайты>` проверяет обычный набор сайтов и названные. Только один сайт: `dns domain <сайт>`.
- `preset check` ищет ошибки в тексте пресета; с `--from ФАЙЛ` проверит файл до `preset write`.
- `fix …` чинит то, о чём программа пишет в уведомлениях (список: `help fix`). `fix network`, `fix proxy` и `fix hosts-lines` меняют
  Windows, `fix files` может запустить установщик: только по просьбе человека.
- `open …` открывает папку или страницу на экране у человека, `look set …` меняет вид окна сразу.
- Файлы для `--from` и `--to` ищутся на компьютере, где открыта программа. Давайте полный путь.
- `telegram check` показывает, каким путём открывается Telegram, это до минуты.
- Каждая кнопка окна, которая что-то делает, даёт команду. Без команды остаётся только вид окна: вкладки, прокрутка, развёрнутые карточки.
