<img src="icon.png" width="96" align="right" alt="">

# AutoBackup: Автоматический бэкап

Создаёт ZIP-копии выбранных папок по расписанию, хранит заданное число последних копий, ведёт журнал и присылает уведомления в Telegram.

![AutoBackup](docs/screenshot.png)

## Что умеет

- **Работа в фоне**: при закрытии окна программа сворачивается в трей рядом с часами (на macOS остаётся в Dock) и продолжает делать копии. В меню значка есть пункты «Открыть», «Сделать все копии сейчас» и «Выход»
- **Автозапуск вместе с системой**: включается одной галочкой в «Настройках», программа стартует сразу свёрнутой
- **Восстановление**: выберите задание, затем копию по дате, и файлы вернутся на исходное место или в другую папку. Существующие файлы по умолчанию не трогаются
- Повторный запуск программы не создаёт вторую копию, а показывает уже открытое окно
- Несколько заданий: у каждого своя папка-источник, место хранения и расписание
- Расписание: каждые 30m / 6h / 1d или ежедневно в заданное время
- Если в момент запуска компьютер был выключен, копия создастся при следующем старте программы
- Старые копии удаляются автоматически, остаются только последние N
- Исключения: node_modules, .git, *.tmp и любые другие
- Журнал `backup.log` в папке с копиями, история в программе
- Telegram сообщает об успехе и ошибках

## Возможности интерфейса

- 6 языков: English, Русский, Українська, Deutsch, Español, Français. По умолчанию выбирается язык системы, сменить его можно в меню слева.
- Светлая, тёмная или системная тема.
- История всех операций хранится в локальной базе SQLite.
- Работает на Windows, macOS и Linux.
- Уведомления в Telegram. Укажите токен бота и ID чата в «Настройках» и нажмите «Отправить тест».

  Как получить: в Telegram откройте [@BotFather](https://t.me/BotFather), отправьте `/newbot` и скопируйте токен. Затем напишите своему боту любое сообщение, откройте `https://api.telegram.org/bot<ТОКЕН>/getUpdates` и скопируйте число из `"chat":{"id": ...}`.

## Установка

### Вариант 1. Готовая программа

Скачайте архив для своей системы на странице **Releases** этого репозитория, распакуйте его и запустите `AutoBackup`.

> Windows может показать предупреждение SmartScreen, потому что программа не подписана. Нажмите «Подробнее», затем «Выполнить в любом случае».
> На macOS при первом запуске нажмите на программу правой кнопкой мыши и выберите «Открыть».

### Вариант 2. Из исходников (Python 3.10+)

```bash
git clone https://github.com/Cr1stal17/auto-backup.git
cd auto-backup
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py              # окно программы
python app.py --lang en    # сразу на нужном языке
```

> На Linux для окна может понадобиться Tk: `sudo apt install python3-tk`.

## Командная строка

Всё то же самое доступно без окна, например для запуска по расписанию:

```bash
python backup.py --source ~/Documents --dest D:/Backups --every 6h --keep 14
python backup.py --source ~/Documents --dest D:/Backups --daily 03:00
python backup.py --config backup_config.json            # настройки из файла (см. backup_config.example.json)
python backup.py --config backup_config.json --once     # одна копия и выход
python backup.py --dest D:/Backups --list               # список копий
python backup.py --restore D:/Backups/Documents_2026-12-21_03-00-00.zip --to C:/Users/me   # вернуть на место
python backup.py --restore копия.zip --to D:/Restored --overwrite                          # в другую папку, с заменой
```

> Архив содержит папку целиком (`Documents/...`). Чтобы вернуть файлы на место, укажите в `--to` папку, в которой лежит исходная (для `C:/Users/me/Documents` это `C:/Users/me`).

Обычно достаточно включить автозапуск в «Настройках»: программа будет работать в трее. Если программу запускать не хочется вовсе, можно поставить `backup.py ... --once` в планировщик системы:

- **Windows**: Планировщик заданий → Создать задачу → Действие: `python C:\path\backup.py --config C:\path\backup_config.json --once`
- **macOS / Linux** (cron): `0 3 * * * /usr/bin/python3 /path/backup.py --config /path/backup_config.json --once`

Справка: `python backup.py -h`. Язык сообщений задаётся флагом `--lang ru|en|uk|de|es|fr`.

## Где хранятся данные

Настройки, история, задания бэкапа и настройки Telegram лежат в файле `data.db`:

| Система | Папка |
|---|---|
| Windows | `%APPDATA%\AutoBackup` |
| macOS | `~/Library/Application Support/AutoBackup` |
| Linux | `~/.local/share/autobackup` |

Путь можно задать переменной окружения `AUTOBACKUP_DATA`.

## Обновления

Программа сама, не чаще раза в день, проверяет на GitHub, не вышла ли новая версия. Если вышла, она покажет, что нового, и предложит обновиться:
- **Обновить сейчас**: загрузка, проверка целостности (SHA-256), замена и перезапуск. Настройки и данные сохраняются;
- **Позже**: спросит снова при следующей проверке;
- **Пропустить эту версию**: больше не напоминать о ней.

Проверить вручную или отключить автопроверку можно в «Настройках» → «Обновления». Работает и для готовой программы (EXE / .app), и для запуска из исходников (`python app.py`).

### Как выпустить новую версию

1. Внесите изменения и поменяйте номер в `app.py`: `APP_NAME, VERSION = "AutoBackup", "1.6.1"`.
2. Загрузите и поставьте метку версии:
   ```bash
   git commit -am "Что изменилось"
   git push
   git tag v1.6.1 && git push origin v1.6.1
   ```
3. GitHub Actions прогонит тесты, соберёт программу для Windows, macOS и Linux и опубликует выпуск (вкладка **Releases**). Установленные программы сами предложат обновиться.

Метка должна совпадать с версией в `app.py`, иначе сборка остановится с понятной ошибкой.

## Автотесты

```bash
pip install -r requirements-dev.txt
pytest                # на Linux без экрана: xvfb-run -a pytest
```

Тесты проверяют логику программы, все 6 языков и открытие окна. GitHub запускает их сам на Windows, macOS и Linux после каждого пуша (вкладка **Actions**), и перед каждой сборкой EXE.

## Сборка EXE

```bash
pip install pyinstaller
python build.py          # dist/AutoBackup.exe (Windows), dist/AutoBackup.app (macOS), dist/AutoBackup (Linux)
python build.py --cli    # дополнительно консольная версия AutoBackup-cli
```

PyInstaller собирает программу только для той системы, на которой его запускают. Чтобы получить версии для всех трёх систем сразу, используйте GitHub Actions.

## Публикация на GitHub

```bash
git init
git add .
git commit -m "AutoBackup 1.6.0"
git branch -M main
git remote add origin https://github.com/Cr1stal17/auto-backup.git
git push -u origin main
git tag v1.6.0 && git push origin v1.6.0   # запускает сборку и выпуск
```

После пуша тега GitHub Actions соберёт программу для Windows, macOS и Linux и приложит архивы к релизу. Ход сборки виден на вкладке **Actions**.

## Структура проекта

| Файл | Назначение |
|---|---|
| `app.py` | Окно программы (CustomTkinter) |
| `backup.py` | Логика и версия для командной строки |
| `gui_common.py` | Общие элементы интерфейса: меню, журнал, история, настройки |
| `db.py` | Локальная база SQLite |
| `i18n.py`, `translations.py` | Языки интерфейса |
| `build.py` | Сборка EXE через PyInstaller |
| `tests/` | Автотесты (pytest) |
| `.github/workflows/tests.yml` | Запуск тестов на трёх системах |
| `.github/workflows/build.yml` | Автосборка для трёх систем |

---

## English

**AutoBackup**: scheduled ZIP backups of folders with rotation, a log and Telegram notifications.

Interface in 6 languages (EN, RU, UK, DE, ES, FR), light/dark theme, SQLite history, Windows/macOS/Linux.

```bash
pip install -r requirements.txt
python app.py            # GUI
python backup.py -h       # command line
python build.py          # single-file executable via PyInstaller
```
Push a tag like `v1.0.0` to let GitHub Actions build Windows, macOS and Linux versions and attach them to a release.
