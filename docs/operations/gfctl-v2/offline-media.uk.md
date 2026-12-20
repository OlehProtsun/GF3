# Перевірка офлайн-комплекту gfctl v2

Це лише підготовка для одноразових Ubuntu 26.04 amd64 LAB. Жоден результат тут не дозволяє встановлення, запуск writer, merge/деплой або звернення до production. Старий інсталяційний ZIP і локальний Docker-архів не є кваліфікованим образом GF3 або повним комплектом.

## 1. Спочатку інвентар без підключень

У чистому checkout у Windows (у Linux заміни py -3.11 на python3):

    py -3.11 -B tools/gfctl/pipeline/inspect_installed_media.py "$media" --wheel-cache "$cached_wheels"

Потрібні Python 3.11+ і звичайний локальний каталог. Вивід JSON. Наявність дев’яти файлів у кеші підтверджує лише відповідність двом репозиторним lock-файлам. Кеш не підміняє файли, підписані для конкретного LAB. Якщо немає повного комплекту, команда дає BLOCKED (код 3), а не запускає добудову, завантаження чи встановлення.

Повна попередня перевірка декларацій (Ubuntu, а у Windows з наявним Git for Windows та py -3.11):

    python3 -B tools/gfctl/pipeline/inspect_installed_media.py "$media" \
      --host lab-a --release "$source_sha" --console "$independent_guest_receipt" \
      --manifest-sha256 "$reviewed_manifest_sha" --keyring "$enrolled_publisher_keyring" \
      --oci "$qualified_oci_tar" --debs-sha256 "$reviewed_debs_sha" --policy "$deny_service_start_policy"

- media: staging для одного майбутнього read-only ISO/UDF. OCI tar, незалежна квитанція консолі та відкритий keyring залишаються окремими. Дай повні SHA з переглянутої контрольної точки, а не з неперевіреної копії у media.
- console: незалежна квитанція саме для цього VM/диска/run; вона не є GitHub-артефактом. keyring: окремо зареєстрований **публічний** ключ LAB видавця. Не копіюй закриті ключі, реальні конфіги, БД чи журнали в комплект або звіт.
- Для дійсно попередньо підготовленого Ubuntu без DEB-транзакції на ISO є взаємовиключний --preinstalled-packages замість --debs-sha256 і --policy. Він не перевіряє пакети. Без фактичного native preflight це не готовий гість.
- MEDIA_CHECKED (код 0) означає збіг задекларованих байтів, структур і двох OCI digest, але не походження артефактів, закриття залежностей, завантажуваність, актуальність позасмугової реєстрації ключа чи ефект інсталяції. gpgv перевіряє detached signatures з переданим незалежним keyring; якість самої незалежної реєстрації перевіряє оператор. Відсутній gpgv не перетворюється на успіх.
- Окремий затверджений controller proof все одно потрібен і має задовольнити поточний [контракт контролера](host-operator-flow.md), включно з його перехідними пінами wheelhouse/Guard. Скрипт не генерує і не схвалює proof.

## 2. Звідки брати комплект і як зафіксувати замикання

1. **ОС і пакети.** У відокремленому одноразовому Linux-середовищі підготовки, не на A/B і не на продуктиві, зафіксуй версію та підпис образу за [порядком Canonical](https://documentation.ubuntu.com/security/software-integrity/image-verification/). Для .deb вибери одну узгоджену сім’ю Docker/Compose (дистрибутив або [Docker Engine для Ubuntu](https://docs.docker.com/engine/install/ubuntu/)). Не змішуй їхні containerd/runc. Завантаж повне замикання залежностей для чистої версії гостя на основі підписаних InRelease/Packages ([ланцюжок Ubuntu Archive](https://documentation.ubuntu.com/security/software-integrity/archive-verification/)), збережи версії, архітектуру, джерела та digest. Мінімум для перевірки в гості: systemd, OpenSSH, Python/venv/pip, iproute2, gpgv, sudo/runuser, Polkit, OpenSSL, nginx, ACL, Docker, Compose v2. Сформуй значення installed-debs.json за [контрактом ролі](../../../deploy/bootstrap/roles/gfctl_installed/README.md) і перевір dependency closure на чистому клоні **без мережі**. Перевір, що deny-start policy повертає 101 для потрібних сервісів і що dpkg --audit порожній після офлайн-інсталяції. Локальний .tgz плюс sidecar не підтверджує походження і не заміняє пакет Compose, решту залежностей або OCI-образ.
2. **Колеса і контролер.** Побудуй gfctl wheel з остаточного чистого Git checkout через штатний wheel_backend.py або [команду wheel](03-04-core.md), без отримання build-залежностей у LAB. Для TUI використовуй тільки універсальні колеса з requirements-tui.lock; [pip download](https://pip.pypa.io/en/stable/cli/pip_download/) приймає --only-binary=:all: --require-hashes. Замкни Ansible і його залежності в окремому wheelhouse, з копією playbook/ролей/callback тієї самої ревізії. [Ansible](https://docs.ansible.com/projects/ansible/latest/installation_guide/intro_installation.html) потребує окремого Linux-контролера; наявність Windows-клієнта Docker або внутрішньої службової WSL не означає такий контролер. Не використовуй загальний Docker/WSL користувача.
3. **OCI і схема.** Збери один linux/amd64 образ на погодженому ізольованому runner або Linux-builder для точного source SHA. Експорт: [тип OCI у Buildx](https://docs.docker.com/build/exporters/oci-docker/); у репозиторії вже є inspect_oci.py та експериментальний render_qualification.py. Наявний docker tar із двійковими файлами Docker або тег-only image tar не є цим образом. Потрібні platform manifest digest, config/image ID, кваліфікація того самого образу і каталог EF зі скомпільованого релізу. Зроби офлайн-доставку в приватний LAB без перебудови або зміни digest. Не випускай тег чи registry-подію, яка може бути підхоплена production.
4. **Незалежна підготовка гостьового диска й ISO.** Спочатку доведи з консолі, що synthetic volume/SQLite і медіа належать цьому VM та run, зафіксуй точний device/inode/volume ID і лише потім формуй підписаний guest manifest. Створи одноразові TLS та операторські ключі для LAB, ізолюй controller/VM/диски, зберігай закритий видавничий ключ лише у відокремленому місці. Закрий набір підписаними manifest і (за необхідності) DEB manifest, перевір попередньою командою, змонтуй завершене ISO лише для читання та повторно доведи ізоляцію/нативну перевірку всередині гостя. Не відновлюй і не реєструй невідомий непорожній том.
5. **Незалежне сховище.** Потрібний окремий диск/вузол та окремі тестові ролі/облікові дані. Звір Linux Restic з pinned archive/executable у gfctl для цього точного кандидата та [підписаними upstream checksums](https://restic.readthedocs.io/en/v0.18.1/020_installation.html). Відсутність незалежного кваліфікованого каналу не є приводом відкрити глобальний вихід worker або назвати локальну копію незалежною.

Під час онлайн-підготовки не переносити Node/.NET caches, .env, домашній Docker config або історичні БД. Pin toolchains і повний набір npm/NuGet пакетів у відокремленій підготовці; у чистому офлайн-прогоні фіксуй результати та спроби виходу. Команду/пакети для audit перевіряй на етапі з офіційними джерелами, а не приховуй неочікуваний network у LAB.

## 3. Що потрібно після MEDIA_CHECKED

З окремої консолі повторно звір A/B/controller і окреме сховище, зафіксуй DMI та диски, NIC тільки internal, нуль default route/shares для обох сімей, відсутність чужих даних і пін host key. Новий і повторний install виконуй через [штатний план і окреме підтвердження](host-operator-flow.md), не прямим запуском playbook, не з Windows/Docker Desktop і не після невдалого гейта.

| Доказ | Наступна дія лише в кваліфікованому LAB |
|---|---|
| D01 | Чистий installed A → повторний і перерваний bootstrap → справжні дві SSH-сесії, CLI й TUI → дозволений restart, приватний HTTP/TLS health, конфлікт дій і відмови для стороннього UID; фактичні systemd/Polkit, 80×24 і 120×36. |
| D02 | Два кандидати з різними підтримуваними EF-змінами через той самий незмінний gfctl, кожен з одним зафіксованим digest. Запиши каталог, старі й нові дані, health і час простою; відмова без зміни даних для невідомого образу/схеми. |
| D03 | Довга реальна встановлена операція більш ніж 120 секунд → втрата SSH → attach за тим самим ID/seq → доказ збереження зробленого через GF3 нового запису після 503 і відновлення сумісного образу. Невідомий стан не дозволяє відкат даних. |
| D04 | Створити рядок+GIF через GF3 → незалежна копія → ізолювати конкретний тестовий A та його диск → чистий B з копії незалежного сховища. Окремо міряти RPO/RTO, HTTP, авторизацію, GIF і наступну копію; матеріалізація сама по собі не PASS. |
| D05 | Окремий план: private B → доведено зовнішнє блокування writer/sender A та фінальна копія → лише після фіксації межі B приймає записи. Повторити старим маршрутом, з втратою контролера і reboot; потрібен незалежний механізм fencing, а не лише відсутній SSH. |

Якщо відповідна команда або виконавець ще не встановлені, познач саме цей крок BLOCKED і не підміняй його DEMO, TUI-моком, sockets-only тестом чи старою VM. Зберігай очищений доказ з SHA, digest, часом, operation ID і незалежним спостереженням окремо від будь-яких приватних ключів.
