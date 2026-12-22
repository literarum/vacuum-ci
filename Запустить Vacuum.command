#!/bin/sh
# Vacuum: двойной щелчок запускает Vacuum и встроенный Home Assistant в фоне
# и открывает браузер. Окно Терминала закроется само.
cd "$(dirname "$0")/app" || exit 1
for py in .venv/bin/python python3.13 python3.12 python3.11 \
          /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 \
          /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13 python3; do
    if "$py" -c 'import sys; assert (3,11)<=sys.version_info[:2]<=(3,13)' >/dev/null 2>&1; then
        "$py" launch.py --background
        result=$?
        if [ "$result" -eq 0 ]; then
            if [ "$TERM_PROGRAM" = "Apple_Terminal" ]; then
                # Close only this launcher's window, after this script has ended.
                (sleep 1; osascript -e 'tell application "Terminal" to close (every window whose name contains "Запустить Vacuum")') >/dev/null 2>&1 &
            fi
            exit 0
        fi
        printf 'Vacuum не запустился. Подробности: app/.vacuum-runtime/vacuum.log\nНажмите Enter, чтобы закрыть… '
        read -r ignored
        exit "$result"
    fi
done
# No suitable Python yet: ask once, in plain words.
if [ "$(uname)" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
        answer=$(osascript -e 'button returned of (display dialog "Для Vacuum нужен Python 3.13. Установить его сейчас через Homebrew? Это займёт пару минут." buttons {"Отмена", "Установить"} default button "Установить" with title "Vacuum")' 2>/dev/null)
        if [ "$answer" = "Установить" ]; then
            brew install python@3.13 && exec sh "$0"
        fi
    else
        answer=$(osascript -e 'button returned of (display dialog "Для Vacuum нужен Python 3.13 — бесплатный установщик с python.org. После установки снова дважды щёлкните «Запустить Vacuum»." buttons {"Отмена", "Скачать Python"} default button "Скачать Python" with title "Vacuum")' 2>/dev/null)
        [ "$answer" = "Скачать Python" ] && open "https://www.python.org/downloads/macos/"
    fi
    exit 1
fi
echo 'Для Vacuum нужен Python 3.11–3.13 (в Debian/Ubuntu: sudo apt install python3 python3-venv).'
echo 'Установите его и снова запустите «Запустить Vacuum».'
printf 'Нажмите Enter, чтобы закрыть… '
read -r ignored
exit 1
