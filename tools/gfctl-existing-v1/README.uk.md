# Односерверне встановлення gfctl v2 поруч із чинним v1

**Щоденний вхід після погодженої інсталяції:** через SSH із дозволеного облікового запису запустіть `gfctl-v2` у штатній адміністраторській TTY. Для Deploy натисніть **11**: прочитайте точний SHA та canonical CI, потім підтвердіть штатний план. Звичайний `gfctl` як і раніше веде до v1; право на операції має лише поточний власник Control. Не підмінюйте PATH чи команду v1.

**Не запускати зараз на production.** Це процедура для погодженої інсталяції, а не дозвіл інсталювати кандидат. Перевірене розміщення ≠ передача права запису ≠ дозвіл на Deploy. D04/D05 не потрібні для одного сервера та залишаються замороженими.

## Один комплект, один SHA

На довіреній машині зі вже перевіреними дев'ятьма pure wheels:

```sh
python3 -B tools/gfctl-existing-v1/build.py --repo . --revision ТОЧНИЙ_40_СИМВОЛЬНИЙ_SHA \
  --wheels /path/to/locked-wheelhouse --out /new/path/gfctl-existing-v1-kit
```

Команда читає точні Git blobs і друкує SHA-256 канонічного `kit.json`. Повторна збірка в **новий** каталог має дати ті самі байти. У каталозі: окремий штатний `gfctl-live-r4.pyz` з офіційними wheels, його `run-verified`, матеріал і штатні програми stage/commission, три точні stock-компоненти, операторська пара `gfctl` + `install.py` і один setup із перевіреними фазами. Це не ZIP для передачі готового релізу. У каталозі немає даних SQLite/GIF, live конфігурації, сертифікатів/секретів чи підписаних дозволів конкретного хоста.

Довірені сторони після перевірки видають **три різні підписи під різними документами**:

| Файл | Уже наявний довірений issuer / SSHSIG namespace |
| --- | --- |
| `kit.json.sig` | чинний **passive release** ключ, `gfctl-existing-v1-kit-manifest-v1` |
| `gfctl-live-r4.pyz.sig` | той самий **passive release** ключ, штатний `gfctl-live-placement-release-v1` |
| `hooks-manifest.json.sig` | чинний **managed hooks publisher**, штатний `gf3-same-host-managed-hooks-publisher-v1` |

Нове призначення підпису маніфесту не потребує нового ключа, account, VM або authority service. Воно **не** замінює штатні підписи пасивного розміщення, staging, холодної публікації чи консольного допуску. Закриті ключі не копіювати на сервер, у CI або в комплект.

## Перед першим встановленням

1. Узгодьте окреме вікно обслуговування. З іншої машини перевірте саме **місцеву аварійну консоль**; під час rescue SSH не працюватиме. Зафіксуйте попередній `systemctl get-default`, існування та точну ціль `/etc/systemd/system/default.target`, чинні параметри ядра та спосіб їх відновити. Не припускайте, що типовий target дорівнює `multi-user.target`.
2. Перевірте свіжу **відновлену** незалежно копію SQLite + медіа та маніфесту (копія не старша двох годин на момент passive plan); стан v1, HTTPS, БД і Guard, відсутність активних/запланованих mutating операцій і сторонніх входів. Не вимикайте старе резервування. Позитивні результати LAB, присутність файлів або просто перелік snapshots не є цією перевіркою.
3. Окремо затвердіть увесь SHA/manifest і provenance bootstrap. До першого запуску звірте байти `gfctl-v2-setup` з незалежного довіреного каналу. Штатні місця: root-owned `/usr/local/libexec/gfctl-v2-setup`; вхідні файли комплекту лише у `/var/lib/gfctl-v2-existing-v1-kit/inbox`. Перевіряються всі підписані учасники з маніфесту; не додавайте `README`, ключі, grant-файли або symlink у цей inbox. Публічні ключі ролей і допуски конкретного сайту мають власні штатні каталоги. Нічого з комплекту не надає цих повноважень.

## Один інсталятор: фази й підтвердження

Нижче `SETUP=/usr/local/libexec/gfctl-v2-setup`. Позначення в кутових дужках треба замінити реальними значеннями **після** перевірки. ID є унікальним непорожнім 32-символьним hex; різні операції мають різні ID. SHA-256 у підтвердженні стосується **названого документа**, а не Git SHA продукту.

| Коли | Команда | Що відбувається |
|---|---|---|
| До записів | `$SETUP inspect` | Read-only: release та підписи, сумісність stock v1, active slot/receipt, наявні enrollments. Блокер не є дозволом на обхід. |
| Поруч із v1 | `$SETUP passive-plan --request <PLACE_ID> --expires <UNIX>` | Показує точний план, **plan_sha256**, обсяг та expiry. Чинний site enrollment + незалежне свіже свідчення в `/etc/gfctl-v2-live-placement`; [правила ролей](../gfctl-live-placement/README.uk.md). |
| Після підписання штатного `approval.json` | `$SETUP passive-place --request <PLACE_ID> --expires <ТОЙ_САМИЙ_UNIX> --confirm <PLAN_SHA256>` | Розміщує лише пасивний slot. Відокремлений підпис перевіряє той самий оригінальний інсталятор. Не змінює v1, БД, контейнери, сервіси чи власника. |
| Після passive, **до rescue**, поки v1 штатно обслуговує GF3 | `$SETUP startup-enroll-plan --request <IDENTITY_ID>`; потім `$SETUP startup-enroll --request <IDENTITY_ID> --confirm <SHA256_ПІДПИСАНОГО_ПЛАНУ>` | Лише за окремим рішенням: перевіряє точний живий контейнер, його `/data`, фізичні inode наявних `gf3-data` і SQLite та ставить три маркери без зміни БД. [Підписи, відновлення перерваного кроку та докази](STARTUP-ENROLLMENT.uk.md). |
| Інертна підготовка | `$SETUP stage --request <STAGE_ID> --confirm <SHA256_СТАДІЙНОГО_approval.json>` | Штатні site `review.json`, окремий `approval.json` та їх підписи в `/var/lib/gfctl-v2-managed-hooks/inbox`; stage приймає точні publisher-байти вже з перевіреного комплекту. При повторі читає той самий перевірений stage. `$SETUP inspect --stage-request <STAGE_ID>` перевіряє зв’язок з комплектом. |
| Лише локальна rescue-консоль, після окремо погодженого нового boot | `$SETUP cold-challenge --request <STAGE_ID>` | Однократний host/boot/scheduler challenge строком 300 с; окреме погодження site у namespace `gf3-same-host-operator-commission-v1`. Ключ сайт-власника не переносити на сервер. |
| Та сама rescue-консоль, після підпису | `$SETUP cold-publish --request <STAGE_ID> --confirm <SHA256_operator-cold.json>` | Читає `operator-cold.json` та `.sig` із managed inbox. Перевіряє докази повторно під штатними locks, зберігає оригінальне v1, ставить захищені hooks. **Власник досі v1**; reboot не виконується. |
| Перед поверненням у звичайний boot, у тій самій місцевій консолі | `$SETUP cold-status --request <STAGE_ID>` | Лише перевірка фізичних файлів та підписів. Нормальне завантаження вручну можна розглядати лише після **COLD_PUBLICATION_COMPLETE_V1_ONLY** або **COLD_STOCK_V1_UNTOUCHED**. Друге означає **v1 не змінено**, не завершену установку. Будь-який інший результат: залишайте rescue, див. нижче. |
| Після погодженого нормального boot і відновлення GF3/HTTPS/БД/Guard | `$SETUP operator-plan` | Звіряє початкового власника v1, три locks, поточний host і точний встановлений slot; повертає unsigned `gf3-same-host-operator-entry/2`. Site підписує канонічний файл в окремому `gf3-same-host-operator-entry-v2`. |
| Після перевірки site | `$SETUP operator-place --confirm <SHA256_admission.json>` | `admission.json` і `.sig` зі штатного managed inbox `operator-console-v1/` (root:root, 0600). Атомарно встановлює захищений операторський вхід і `/usr/local/bin/gfctl-v2`. Чужий файл/alias, інша версія чи невідомий стан → відмова; v1 не переписується. |

При обриві SSH не створюйте новий ID і не натискайте операцію знову навмання. Перевірте `inspect` з початковим ID стадії або штатну квитанцію Control за ID операції. Для обриву посеред cold-публікації **залиште стійкий rescue default**, знову відкрийте аварійну консоль, звірте точний стан; новий boot чи сплив часу вимагає свіжого challenge та підпису для **того самого STAGE_ID**. Немає `--force`, автоматичного запуску служб, видалення журналу або повернення в normal target за exit code. Детальна [процедура rescue та повернення](../gfctl-managed-hooks/COLD-HANDOVER.uk.md).

## Один власник після встановлення

Чинний Control: `/usr/bin/python3 -ISB /usr/local/libexec/gf3/gf3_same_host_control.py`.

1. `status` → `owner=v1`, немає активної/невідомої дії. Для передачі: `plan activate-v2 --request <NEW_ID>`; перегляньте boot, покоління, стан GF3, `issued` та `confirmation`; застосуйте `apply activate-v2 --request <ТОЙ_САМИЙ_ID> --issued <ISSUED> --confirm <CONFIRMATION>`. Невідомий стан, зайнята черга або застарілий план блокують перехід.
2. Для повсякденної роботи: **SSH → `gfctl-v2`**. Перевірте власника. Для Deploy **11**; повторно набирати Git SHA для звичайного плану не потрібно. Залишаються canonical CI/ціль, штатне фінальне підтвердження та, якщо застосовується, окремий строгий дозвіл міграцій. Backup, Rollback та Storage не отримують окремих прав з інсталяційного підпису.
3. Повернути **право керування**: `plan return-v1 --request <NEW_ID>`, потім точний `apply return-v1` з первісними `--request`, `--issued`, `--confirm`. Перевірте `status` → `owner=v1` і використовуйте звичний `gfctl`. Це не rollback релізу/БД, не видаляє v2 та не відновлює старі відкладені команди. Чинний операторський layout не оновлювати через неперевірений rebind/перемикання symlink.

## Перевірка розробника

Перевірити відтворюваність на двох різних вихідних каталогах та запустити:

```sh
GFCTL_TEST_KIT_DIRECTORY=/path/to/unsigned/exact-kit \
GFCTL_TEST_STOCK_REPO=/path/to/history-with-8d0bb090a0275b424115034d98c6fbdf98572b46 \
unshare --user --map-root-user --net /usr/bin/python3 -B \
  -m unittest discover -s tools/gfctl-existing-v1/tests -p test_preflight.py
```

Тестові підписи створюються лише в тимчасовому fixture. Тести читають реальні Git-байти й офіційні pure wheels, виконують OpenSSH та повторно звіряють повний native runtime. Позитивні host facts у тесті підставні; штатний fixed-entry окремо відмовляє реальному disposable-маркеру в ізольованому mount namespace. Жодної зміни production.


### Приватний read-only mount: лише до першої cold-атестації

Встановлення виконується в **тому самому штатному rescue-завантаженні до першого cold-challenge**, поки ще працюють незмінені файли v1. Не створюйте unit після commissioning: контроль законно вважає зміну списку systemd зміною прав доступу. Production/SSH ніхто не переводить у rescue автоматично. Потрібні підписаний kit, точний пасивний slot, окремо перевірений маркер тому та `startup/enrolled-volume`, справжня місцева rescue-консоль, вільні штатні блокування та відсутність запланованих операцій. Mirror нічого не пише у source volume.

1. `/usr/local/libexec/gfctl-v2-setup mirror-plan --request <32 hex>` друкує план на п’ять хвилин. Він включає точні machine/boot, джерело та **повні** хеші журналу конфігурації планувальника до/після двох очікуваних записів. Підписати канонічні байти зовні ключем site у **окремому** namespace `gfctl-v2-existing-v1-precommission-mirror-v1`; приватний ключ не переносити. Root-owned `action.json` і `action.json.sig` знаходяться в `/etc/gfctl-v2-managed-hooks/inbox/workload-mirror/`.
2. Лише після окремої згоди: `/usr/local/libexec/gfctl-v2-setup mirror-place --request <той самий id> --confirm <sha256 канонічного action.json>`. У rescue фаза лише зберігає файл worker, unit, лінк, інвентар exact джерела; не запускає службу, не виконує daemon-reload. Старі stock locks переперевіряються; відсутній після boot волатильний /run lock може бути створений лише в точному штатному місці після підпису. **FILES_PLACED не означає, що view вже змонтовано.**
3. Лише тепер отримати **нову** пропозицію cold-challenge і підписати її за окремою процедурою: вона охопить реальні unit+link серед усіх інших рядків. Не перевикористовувати попереднє погодження і не ігнорувати ці файли в inventory. Після завершення штатного commissioning та переходу в normal boot незалежно перевірити `gfctl-v2-workload-mirror.service`, нову квитанцію boot/mount, точні dev/inode і `ro,nosuid,nodev,noexec` на `/run/gfctl-v2-workload-mirror/data`. Ця view є root-only (0700 на батьківській директорії), не є залежністю GF3 або завантаження ОС. Без потрібного Linux API служба відмовляє.
4. **До** першого cold-publish ще можливі `mirror-withdraw-plan --request <новий id>` та `mirror-withdraw --request <id> --confirm <новий sha256>` за новим окремим підписом у тій же закритій rescue-сесії. Після commissioning, зокрема після штатного повернення v2 → v1, **не видаляйте unit, helper або лінк**: працездатна пасивна view залишається встановленою, нових прав v1/v2 не одержують. Змінити її на вже commissioned host можна лише за окремою повністю переатестованою холодною процедурою, якої ці команди **не** виконують.
**Підпис і версія.** План mirror має тип `gfctl-existing-v1-precold-mirror-change/3`. До й після запису порівнюється той самий версійний профіль планувальника, який звірить новий cold-документ `gf3-same-host-cold-commission/3`. Старі підписи, навіть чинного site-ключа, не конвертуються. Якщо залишився незавершений запис попереднього формату, збережіть його й rescue-режим; діагностуйте старий перехід первісним точним комплектом, не поновлюйте його новим.

**Запобіжник першого переходу.** Штатний `inspect --stage-request …` покаже, чи бракує окремо підписаного startup enrollment або підготовленого root-only mirror. Новий `cold-challenge` та перший `cold-publish` відмовляють без них, навіть якщо старий cold-підпис валідний. До першого запису контролер повторює перевірку під штатними блокуваннями. У rescue вона не вимагає активного mount, ані Docker: перевіряє фізичні ідентичності тому/БД та marker-файлів, підпис початкового enrollment і точні байти unit/helper/link. БД не відкривається. Це не є дозволом на deploy, міграцію чи будь-який lifecycle-ефект. Пасивна установка, `cold-status` і автентичне відновлення перерваного cold-запису використовують попередні умови й не вимагають створювати маркери заднім числом.

Окремо: [сумісні оновлення самого TOOL без зміни GF3](TOOL-UPDATE.uk.md). Старий `c0032b9` не містить нового updater.
