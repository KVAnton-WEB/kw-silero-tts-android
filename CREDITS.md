# Компоненты и лицензии

Проект собран из нескольких независимых частей. У каждой — своя лицензия.

| Компонент | Где используется | Лицензия / источник |
|---|---|---|
| **Silero Models v5_6_ru** (`v5_6_ru.pt`) | синтез речи в Termux (`speak_share.py`) | CC BY-NC-SA 4.0, https://github.com/snakers4/silero-models — только некоммерческое использование, при распространении нужна атрибуция |
| **ru-normalizr 1.3.0** | нормализация текста в `speak_share.py` | MIT, https://github.com/NickZaitsev/ru-normalizr |
| **PyTorch 2.15.0 (Termux community wheel)** | инференс Silero | BSD-3-Clause (сам PyTorch); колесо собрано сообществом: https://github.com/nsyhykui/python_wheels_for_termux — используйте на свой риск, ставьте только `torch` с этого индекса и с `--no-deps` |
| **Termux** (GitHub debug v0.118.3) | среда выполнения | GPL-3.0, https://github.com/termux/termux-app |
| **Termux:API** (GitHub debug v0.54.1) + пакет `termux-api` | wake-lock, toast, ручной `termux-media-player` | GPL-3.0, https://github.com/termux/termux-api |
| **pymorphy3 / pymorphy3-dicts-ru** | зависимость ru-normalizr | MIT / CC-BY-SA-3.0 (словарь OpenCorpora) |
| **num2words, phonenumberslite, eng-to-ipa, roman, DAWG2** | зависимости ru-normalizr | LGPL-2.1+ / Apache-2.0 / MIT и т. п. — см. их пакеты |
| **Material Symbols Rounded (Google)** | иконки приложения, уведомлений и ярлыков (`android-app/res/`) | Apache-2.0, https://github.com/google/material-design-icons |
| **Android build-tools, android.jar, Temurin JDK** | только для сборки APK (`build-apk.sh`) | Apache-2.0 / GPL-2.0 с Classpath Exception |
| **android.jar (Sable/android-platforms)** | только для компиляции (`build-apk.sh`) | Apache-2.0 |

Скрипты этого проекта (`setup.sh`, `build-apk.sh`, `termux/*.py`, `termux/*.sh`, `android-app/`) — личный проект; сторонние файлы сохраняют свои лицензии.