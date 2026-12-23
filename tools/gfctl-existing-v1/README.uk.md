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


### Окремий root-only read-only mirror для Start / Stop / Restart

Це **не** частина пасивного спостерігача і **не** передача керування. Встановлюється за окремим рішенням, коли штатний контролер і підписана консоль вже встановлені, але **власник ще v1** і немає активних/відкладених операцій. Потрібні незалежно перевірені й раніше provisioned enrolled-volume та ідентифікатор чинного gf3-data. Інсталятор не створює маркери у БД чи Docker volume. Наявний підпис release, observer, stage або cold не заміняє окреме погодження mirror.

1. `gfctl-v2-setup mirror-plan --request <32 hex>` друкує план на 5 хвилин. Уточніть абсолютне ім’я, якщо bootstrap не в PATH: `/usr/local/libexec/gfctl-v2-setup`. Власник перевіряє host, boot, source dev/inode, release kit, вид дії. Підписати **точні канонічні байти** зовні тим самим site key, в **окремому** namespace `gfctl-v2-existing-v1-mirror-change-v1`; приватний ключ на сервер не переносити. Root-owned `action.json` і `action.json.sig` знаходяться у `/etc/gfctl-v2-managed-hooks/inbox/workload-mirror/`.
2. Лише після окремого схвалення: `/usr/local/libexec/gfctl-v2-setup mirror-place --request <той самий id> --confirm <sha256 канонічного action.json>`. Публікує **лише** фіксований worker, unit, immutable інвентар та лінк у multi-user.target.wants, перевіряє їх і запускає тільки цей unit. Docker, GF3, мережа й база не змінюються. Цей unit не є залежністю GF3 чи завантаження ОС. Без потрібного Linux mount API він відмовляє, а не переходитиме на короткочасний writable bind.
3. Джерело у production лише `/var/lib/docker/volumes/gf3-data/_data`. Власник view `/run/gfctl-v2-workload-mirror` є root:root з правами 0700. Інші оператори і Dashboard не отримують шлях до БД. Після reboot успішний `gfctl-v2-workload-mirror.service` створює нову квитанцію з поточними boot та ID монтування. Фізичний RO, nosuid,nodev,noexec і ті самі dev/inode повторно звіряються під час приймання workload. Відсутня або чужа квитанція, новий inode після restore чи стороннє монтування блокують дію; не підмінювати докази. Старий ручний mount під `/run/gfctl-v2-live` не використовується і не вилучається.
4. Вилучення тільки після безпечного повернення до v1: `mirror-withdraw-plan --request <новий id>`, новий підпис на **withdraw**, потім `mirror-withdraw --request <id> --confirm <новий sha256>`. Якщо будь-який inode/unit/стан відрізняється або mount зайнятий, результат непідтверджений: не застосовувати force чи lazy unmount. Вилучаються тільки точна керована view та її власні файли; початковий Docker volume не чіпається.
