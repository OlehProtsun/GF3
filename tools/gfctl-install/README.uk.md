# gfctl v2 поруч із v1: пакет операторського інструмента

**Не запускайте на production.** Цей профіль підтримує лише окрему Ubuntu 26.04 amd64 VM без зовнішнього маршруту, із непорожнім синтетичним томом, працюючими GF3/v1 і незалежними ключами лабораторії. Це реальні CLI та Textual TUI з wheel; їх розміщення не переносить повноваження у v1 і не змінює застосунок. Ніяких `curl | sh`, доступу до registry або виконання старого меню.

## Розміщення для спостереження однією командою

Після підготовки LAB і незалежної перевірки самого `run-verified` запустіть `sudo /bin/sh /mnt/gfctl-offline/run-verified observe-install` у терміналі. Команда покаже повний план із даними незалежного свідчення. Звірте VM, пакет, backup/restore і термін дії та введіть повний `approval` вручну. Enter без дайджесту скасовує підтвердження. Перед перемиканням інсталятор повторює перевірки поточного стану. Після `TOOL_PLACED` або `NO_CHANGE` виконайте перевірки кроку 3 нижче. Передача керування потребує окремого допуску.

## Оператор: три команди в кваліфікованій лабораторії

Запускати з консолі лабораторії. `/mnt/gfctl-offline/run-verified` має бути **незалежно перевірено до першого запуску** (з довіреної, read-only збірки або перевірений за раніше отриманим SHA-256). Не довіряйте новій копії файлу лише тому, що вона лежить поруч із пакетом. `run-verified` спочатку перевіряє захищені шляхи і detached-підпис пакета ключем, уже вбудованим у VM, і лише потім запускає Python.

1. `sudo /bin/sh /mnt/gfctl-offline/run-verified` — лише план. Перевірте host/run, release, точний отриманий SHA-256 та термін. Очікуване місце: `/opt/gfctl-v2-tool`. Існуючий `/usr/local/bin/gfctl` залишається v1. Якщо немає підписів або реальних даних для перевірки, отримуєте відмову, а не дозвіл на пробне встановлення.
2. **Тільки після окремого схвалення цього плану для цієї VM:** `sudo /bin/sh /mnt/gfctl-offline/run-verified apply place --expires ЧИСЛО_З_ПЛАНУ --confirm ПОВНИЙ_ДАЙДЖЕСТ_ПЛАНУ`. Не обчислюйте ці поля автоматично із виводу в конвеєрі. Якщо план застарів, сформуйте новий. Якщо SSH зник, новим сеансом перевірте статус або повторіть той самий запит; він не перевстановить застосунок.
3. `/opt/gfctl-v2-tool/current/gfctl --json self check`, потім `/opt/gfctl-v2-tool/current/gfctl` (або `--json status`). Без допуску до незалежного worker інтерфейс показує **останнє підписане спостереження**, його вік і невідомі live-метрики, а не DEMO чи виміри, яких не було. Жодний запит до сокета для запуску служби не виконується. Після окремо перевіреної активації цей самий клієнт відкриває штатний інтерактивний TUI; права над командами, міграціями, резервуванням і відновленням додатково перевіряє сам worker.

Єдина окрема команда спостереження: `/opt/gfctl-v2-tool/current/gfctl production status --json`. Вона не підключає LAB-службу й не використовує її допуск. Без незалежного чинного production-допуску повертає відмову (код 3), а за дійсного допуску лише частковий локальний звіт (код 7). Підміни історичним знімком v1 немає. Цей маршрут не змінює LAB-обмежень інсталятора і не надає прав деплою. Див. [контракт спостереження](../../docs/operations/gfctl-v2/production-observation.md).

**Відкат тільки інструмента:** спочатку `sudo /bin/sh /mnt/gfctl-offline/run-verified plan tool-rollback`; після перегляду `sudo /bin/sh /mnt/gfctl-offline/run-verified apply tool-rollback --expires ЧИСЛО --confirm ДАЙДЖЕСТ`. Відновиться раніше вибраний підписаний slot або (при першому встановленні) v2 буде позначено як вилучений. Байти залишаються для перевірки. V1, служби GF3, дані й БД не перестворюються. Це **не** відкат версії застосунку чи відновлення резервної копії.

**Видалення активної команди v2 після одного чи кількох оновлень:** відкрийте `sudo /bin/sh /mnt/gfctl-offline/run-verified plan uninstall`, перевірте хост і дію, тоді виконайте `sudo /bin/sh /mnt/gfctl-offline/run-verified apply uninstall --expires ЧАС --confirm SHA_ПЛАНУ`. Після успіху `/opt/gfctl-v2-tool/current/gfctl` не існує. Підписані версії та попередні квитанції зберігаються для аудиту й повторного встановлення; v1 і дані GF3 не змінюються. `tool-rollback` призначено для повернення попередньої версії, це не заміна `uninstall`.

## Що входить у пакет

- Весь встановлюваний wheel gfctl з конкретного Git commit; дев'ять wheel для TUI з `requirements-tui.lock`; перевірені SHA-256; Unix-лаунчер, контролер розміщення й дерево Ansible для окремо схваленого bootstrap. Системний Python 3.11+ запускається з `-I -S -B`. Проєкт, git, pip і мережа на машині користувача не потрібні.
- Пасивне розміщення ніколи не запускає playbook, не створює акаунтів, unit-файлів чи сокетів та не активує Guard/worker. Штатний bootstrap чистої кваліфікованої LAB має інший вхід; не спрямовуйте його на активну v1. Щоб не дати два writer, fresh-host role перевіряє відсутність чужого меню і використовує лише `/usr/local/bin/gfctl-v2`.
- Пакет **не є образом GF3**. OCI, підписаний release-set, TLS/SSH, резерви Restic, зовнішні сервери і ключі не генеруються та не імпортуються при розміщенні. Приватні ключі ніколи не додаються до пакета або review-архіву. Драйвер переносу і fencing належать лише окремому контролеру: розміщення не встановлює його на v1.

## Підготовка незалежної LAB

Потрібні справжні F/W UUID і machine-id, знімок тільки test-VM без uplink/NAT/спільних тек і непорожній **синтетичний** сумісний v1. Значення не видає сам інсталятор. Не послаблюйте gates для production або незнайомого образу.

1. Канал видавця перевіряє артефакт із SHA коміту, підписує точні байти `gfctl-r4.pyz` і кладе detached `gfctl-r4.pyz.sig` разом із wrapper на read-only носій у `/mnt/gfctl-offline`. Для підпису використовується OpenSSL `pkeyutl -sign -rawin`; закритий ключ залишається на машині видавця. Три різні публічні ключі вже довірені у VM: `/etc/gfctl-r4/trust/{publisher,observations,lab-authority}.pem`. Файли та батьківські каталоги належать root, не доступні іншим для запису, без symlink. Для інсталятора системного root немає режиму «вимкнути перевірку».
2. Контролер лабораторії **сам перевіряє** ізоляцію, унікальні UUID/диски, резерв і тестові дані. Підписує `/etc/gfctl-r4/disposable-v1.json` окремим `lab-authority`, поруч `.sig`. Точні поля: `format=1, kind=gfctl-r4-disposable-enrollment, target=v1-analogue, host=(lab-a|lab-b), run=32 lowercase hex, dmi_uuid, machine=SHA256(trimmed machine-id), package_sha256, independent_console=true, internal_only=true, synthetic_nonempty=true, no_shared_folders=true, purpose=place-tool-only, not_after=UTC epoch, production=false`. Не підписуйте true, доки не звірили це на незалежній консолі.
3. На VM `sudo /bin/sh /mnt/gfctl-offline/run-verified facts` читає реальні v1 і дає `v1_binding`. Окремий свідок **перевіряє**, що SHA, runtime, Nginx/Docker, єдиний writer, остання EF migration, `backup_time` та конкретна успішна проба restore/HTTPS відповідають саме цьому стану. Формує `/etc/gfctl-r4/v1-observations.json{,.sig}` за протоколом R3: `kind=gf3-v1-observations-v1, binding, issued, expires, schema, writer=v1-only, backup, restore_tested=true, backup_time, proxy_tls_health=true`. TTL не більш ніж 300 с; облік backup не старіше 2 год. За одними лише прапорцями або `/api/health` свідчення видавати не можна. Факти змінюються після перезавантаження.
4. Апгрейд оператора вимагає нової незалежної прив'язки до точного пакета. Для інтерактивного керування потрібні окремо кваліфіковані установлення і fence попереднього writer. Лише після них authority може надати `/etc/gfctl-r4/managed-client.json{,.sig}` із `kind=gfctl-r4-qualified-lab-service-client, machine, boot=<raw boot UUID>, package_sha256, source, core_wheel_sha256, issued, expires (<=24 год), independently_fenced_v1=true, qualified_service=true, production=false`. Сам інсталятор ніколи не видає цей дозвіл, не вимикає v1 та не підключає worker, якщо допуск відсутній. Поновлення допуску після reboot окреме; без нього знову доступне тільки останнє спостереження.
5. Native acceptance: зафіксувати до та після menu/helper/unit/container IDs, хеші синтетичної SQLite/перелічених media на послідовній копії, єдиного writer й відновлюваний backup; перевірити ідемпотентність, іншу/прострочену згоду, обрив SSH до/після перемикання, залишений стан v1 та reboot тестової VM. Додатково перевірити відновлення осиротілого процесу, старий slot і читання після відкату. Не переносити ці результати на production чи на фізичний offsite.

## Збірка й перевірка з чистої теки

```text
python3 -I -S -B tools/gfctl-install/build.py --revision <40-hex-git-sha> --wheels <directory-of-nine-locked-wheels> --out <new-directory>/gfctl-r4.pyz
python3 -I -S -B tools/gfctl-install/verify_clean.py <new-directory>/gfctl-r4.pyz --source <40-hex-git-sha> --sha256 <expected-package-sha256> --openssl <absolute-openssl-path>
python3 -I -S -B tools/gfctl-install/tests/test_operator_placement.py -v
```

Перевірка з порожньої теки виконує справжню CLI self-check, імпорт повного TUI та всіх залежностей, і правильний/зіпсований підпис тимчасовим ключем; цей ключ **не** засвідчує готовність до експлуатації. Тести slot із синтетичними admissions перевіряють атомарний стан і поведінку відмови, а не D01/D04/D05. Перед використанням потрібні окремі позитивні native receipts саме для точних байтів, які обрано.
