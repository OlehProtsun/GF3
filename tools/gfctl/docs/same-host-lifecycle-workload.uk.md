# Доказ готовності для Restart: лише читання

`read_restart_workload` формує один свіжий доказ для **вже запущеного штатного GF3**. Немає CLI, кнопки, service, автоматичної реєстрації, запуску Docker на зміну чи зміни ownership. Позитивна перевірка підтверджує **тільки спостереження**, не дозволяє перезавантаження сервера або іншу мутацію. Start / Stop / Restart у меню поки вимкнені. Не створюйте квитанцію з одних поточних даних, самопідписаних тестових фактів або LAB-артефакту.

## Незмінний підписаний еталон

Потрібні root-owned файли у захищеному `/etc/gfctl/same-host-lifecycle/`:

- `source.json` + `source.json.sig`: schema `gfctl-v2-same-host-lifecycle-workload-release/1`, scope `exact-running-restart-workload-observation-only`, `write_authorized:false`. Запис прив'язаний до машини і чинного Control review (хеш канонічного запису), конкретних контейнерів GF3 і Nginx, мережі, двох пар device/inode volume та SQLite, образу, Git tree і Compose. Має явний строк (макс. 30 днів). `guard_sha256` дорівнює SHA-256 від канонічного JSON зі списком хешів timer, service і виконуваного Guard у цьому порядку.
- `ci-proof.json`: формат повних перевірок `gfctl-release-ci/1`, **лише** exact `refs/heads/PROD2`, canonical push, required green jobs та найновіший run/attempt для цього SHA. Перевірка підписаного свідчення офлайн, без запитів на GitHub з host. QA/lab-branch CI або workflow dispatch не замінюють цей доказ.
- `platform.json` і `configuration.json`: raw OCI platform та config; роздільні SHA-256, revision, повний rootfs chain, перевірена семантика runtime image ID. Signed Storage або Rollback grant не приймається. Нормалізацію та звірку OCI перевикористано, права цих операцій ні.
- `compiled-ef.json`: точний хеш підписаного compiled SQLite EF catalog. Для реального комплекту його одержує наявний CI `release-fixtures` / `docker` із того самого OCI через `--gfctl-v2-inspect-ef` у `GfctlEvidenceLab`. Еталон `schema_sha256` обчислюється через `migrations.schema_stamp` на незалежній контрольній БД із цими міграціями, **не** на тій живій БД, яку будуть перевіряти. Випуски з невідомим seed блокуються. Поточний LAB export із `disposable-lab-only` лишається недійсним для production.

Окремий root-owned allowed-signers файл `/etc/gfctl/lifecycle-release.allowed_signers` містить **той самий** уже enrolled публічний ключ publisher, а не новий ключ. Принципал `gfctl-lifecycle-publisher`, SSHSIG namespace `gfctl-v2-same-host-lifecycle-workload-release`; існуюча pin-лінія `/etc/gfctl-v2-managed-hooks/trust/publisher` також перевіряється. Жодного приватного ключа в runtime. Файл, підпис і OCI/EF/CI хеші повинні бути узгоджені. Точні поля й перевірки є в `CLAIM` та `_signed_source` у коді.

## Що має підтвердити чинний хост

1. Обидва справжні Control locks і чинний v2 owner/ingress, той самий boot, той самий режим before/after та точний request. Proof повертається лише якщо всі факти вкладаються у свіжий інтервал. Дозвіл на дію лишається за окремим Control.
2. Звірені Git HEAD, active release manifest, Compose, образ, запущені GF3 і Nginx та штатний підписаний Guard contract, без systemd drop-in або очікуваного daemon-reload. Відомі мережа й ідентичність диска; stock workload окремо перевіряє HTTPS / GF3 / БД і Guard. Docker не може підставити одну лише назву або mutable tag.
3. Вже змонтоване **read-only** представлення цього ж volume (фіксований шлях `/run/gfctl-v2-live/workload-readonly-data`). Потрібні kernel readonly для директорії й кожного SQLite/WAL/SHM файла, та ті самі inode/device з обох боків. Відсутній або інший mirror, rollback journal, неповний WAL/SHM, EF lock або інша історія/схема блокують доказ. Модуль сам нічого не монтує і не створює. Observer, який уже тримає SQLite FD/map у цьому ж процесі, відхиляється: SQLite може повторно використати writable SHM існуючого підключення навіть після відкриття нової ro URI. Бізнес-рядки не читаються.
4. Незалежний host-level PID/cgroup proof: exact Running PID із Docker, cgroup v2 `/system.slice/docker-<full ID>.scope`, стабільні PID start/mount/PID namespaces і належність розпізнаного SQLite процесу до цього cgroup, з одним позитивним writable FD/shared mapping. Будь-який сторонній доступ до inode, неповний огляд або зміна PID відхиляються. Stock `docker_data_users` також окремо не допускає сторонні/привілейовані Docker workloads. Доказ не спирається на назву процесу і не виводить PID, шляхи чи чужу інформацію з `/proc`.

Цей running-only контракт не дозволяє Start або Stop. Статус зупиненого контейнера потребує окремого proof: нуль записувачів, правильна стартова конфігурація без живого endpoint і відсутність неперевірених змін. Для Restart також потрібна нативна Ubuntu VM перевірка фактичного systemd Docker cgroup, чинного release-каталогу та read-only mirror. Позитив проходження з fixture **не** є таким допуском.

## Перевірка тільки в одноразовій ізольованій Linux namespace

```sh
PYTHONPATH=tools/gfctl python3 -m unittest discover -s tools/gfctl/tests -p test_single_host_lifecycle_workload.py
unshare --user --map-root-user --mount --pid --fork --net /usr/bin/python3 -B tools/gfctl/lab/lifecycle_readonly_witness.py
```

Другий тест запускають непривілейовано. Він перевіряє реальну OpenSSH signature, stock Control flocks, kernel ro bind, live WAL/SHM від **окремого** SQLite writer PID, реальні Linux FD/maps та відмову для іншої mount namespace. Docker projection, цільова systemd cgroup і canonical CI документи у стенді синтетичні й не дозволяють операцію. База, WAL, SHM та журнал Control під час читання не змінюються; restart не викликається.
