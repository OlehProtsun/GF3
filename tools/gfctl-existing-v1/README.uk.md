# Єдиний preflight комплекту gfctl v2 для сервера з v1

**Статус: офлайн-збірка та read-only preflight. Це не готовий інсталятор для production.** Команда `gfctl-v2-setup inspect` перевіряє склад комплекту, наявний v1, точну вибрану версію та окремі допуски. Вона не міняє власника, застосунок, конфігурацію, БД чи служби, не створює дозволів і не виконує reboot. Немає `apply`, `--lab`, `--skip`, мережевого завантаження чи універсального виконання команд.

## Один комплект, один SHA

На довіреній машині зі вже перевіреними дев'ятьма pure wheels:

```sh
python3 -B tools/gfctl-existing-v1/build.py --repo . --revision ТОЧНИЙ_40_СИМВОЛЬНИЙ_SHA \
  --wheels /path/to/locked-wheelhouse --out /new/path/gfctl-existing-v1-kit
```

Команда читає точні Git blobs і друкує SHA-256 канонічного `kit.json`. Повторна збірка в **новий** каталог має дати ті самі байти. У каталозі: окремий штатний `gfctl-live-r4.pyz` з офіційними wheels, його `run-verified`, матеріал і штатні програми stage/commission, три точні stock hooks, операторська пара `gfctl` + `install.py` і один preflight. Це не ZIP для передачі готового релізу. У каталозі немає даних SQLite/GIF, live конфігурації, сертифікатів/секретів чи підписаних дозволів конкретного хоста.

Довірені сторони після перевірки видають **три різні підписи під різними документами**:

| Файл | Уже наявний довірений issuer / SSHSIG namespace |
| --- | --- |
| `kit.json.sig` | чинний **passive release** ключ, `gfctl-existing-v1-kit-manifest-v1` |
| `gfctl-live-r4.pyz.sig` | той самий **passive release** ключ, штатний `gfctl-live-placement-release-v1` |
| `hooks-manifest.json.sig` | чинний **managed hooks publisher**, штатний `gf3-same-host-managed-hooks-publisher-v1` |

Нове призначення підпису маніфесту не потребує нового ключа, account, VM або authority service. Воно **не** замінює штатні підписи пасивного розміщення, staging, холодної публікації чи консольного допуску. Закриті ключі не копіювати на сервер, у CI або в комплект.

## Один початок перевірки

Після окремого схвалення хоста адміністратор звіряє сам bootstrap `gfctl-v2-setup` за незалежним довіреним джерелом **до виконання** і розміщує його як root-owned `/usr/local/libexec/gfctl-v2-setup`. Вхідний захищений каталог `/var/lib/gfctl-v2-existing-v1-kit/inbox` містить лише точні файли з `kit.json`, сам `kit.json` і до трьох відокремлених `.sig` вище. Ключі беруться з чинних штатних trust paths, а не з inbox. Симлінки, додаткові файли або невідомі компоненти відхиляються. Ці інструкції не є поточним дозволом розміщувати щось на production.

```sh
/usr/local/libexec/gfctl-v2-setup inspect
/usr/local/libexec/gfctl-v2-setup inspect --stage-request ТОЧНИЙ_ID_32_HEX
```

- **Passive**: незалежно перевіряє підпис архіву, джерело, exact selected slot, усі байти розпакованої бібліотеки та збережену підписану receipt цього slot. Формат довіреної ролі або наявність свіжого enrollment не означають, що відновлення БД/медіа вже перевірено. Перед `place`/ `upgrade` діє штатний [пасивний інсталятор](../gfctl-live-placement/README.uk.md): незалежні host enrollment, свіжа v1/HTTPS/DB/restore-observation, exact signed operation. Він не надає writer-доступ. Стадію passive можна оцінювати окремо від майбутнього керуючого профілю.
- **Stock hooks**: точні допустимі SHA штатного v1; невідома ревізія, непрямий alias, іншого покоління бібліотека або зайнятий Controller не трактуються як сумісність. За переданим ID перевіряє незалежні native stage-підписи та збіг файлів із комплектом. Якщо точна підписана стадія і runtime вже є, викликається лише native read-only `commission.py challenge`. У звичайному boot цей крок відмовить. Вхід через захищену локальну rescue-консоль, окремий exact site consent, повна публікація під персистентним бар’єром і окремий підтверджений normal boot описані в [handover](../gfctl-managed-hooks/COLD-HANDOVER.uk.md). Ні `stage-only`, ні preflight, ні cold draft не надають керування.
- **Operator**: точний окремий operator installer та його signed site admission залишаються обов’язковими. Preflight може показати **непідписану** прив’язку після перевірки exact runtime/stock review; нічого не записує в native inbox. Окремий операторський [вхід](../gfctl-operator/README.uk.md) поза системним PATH зберігає штатний v1. Після змін власника операції стартують лише через чинний Control. Для повернення потрібен native `plan return-v1` + exact підтвердження, а не видалення файлів. Withdrawal пасивного компонента можливий окремим підписаним passive запитом **до** публікації hooks; для керуючого layout preflight його не пропонує. Старий operator binding не переписується: безремонтний rebind/upgrade/withdraw цього комплекту для встановленого керуючого профілю ще окремо не кваліфікований.
- **Daily operations**: startup-маркери і profile/qualification, host/volume і окремі підписи site та publisher мають окремий життєвий цикл. Preflight перевіряє лише наявність фіксованих файлів; навіть їхня повна наявність **не** є startup qualification. Валідатор запускається в межах конкретного штатного Deploy під двома stock locks. Код не змінює SQLite volume і не вигадує допуск із копій LAB. Так само Monitor, Backup, Storage/Rollback та керування застосунком потребують відповідних оперативних доказів, а не лише успішної інсталяції .pyz.

### Що потрібно до звичайного встановлення

1. Один фінальний кандидат із green перевірками точних байтів; **повна** наскрізна репетиція на одному штатно підготовленому Ubuntu guest з v1, включно з SSH TUI, Backup, Deploy/EF, Rollback без заміни даних, Storage, reboot та поверненням до v1. Не приховувати LAB-маркери: потрібен окремий позитивний тестовий scope або перевірений штатний qualification path.
2. До production: окрема перевірка відомих реальних ingress/черг, відновлюваний backup і чинні purpose-bound підписані позитивні host/volume/runtime/operation receipts. Публікувати лише явно дозволений етап. Для першого Deploy реальний цільовий PROD2 SHA, canonical push CI та сумісність установлених hooks мають пройти точний контроль; комплект не ініціює merge, deploy або reboot.
3. Якщо лишається ambiguous operation, відсутній незалежний підпис або той самий пакет вказує на інший slot, не намагатися вирішити це новим прапорцем. Preflight дає конкретний блокер, а виконання лишається в рідному вузькому інсталяторі/Controller. D04/D05 поза цим односерверним шляхом.

## Перевірка розробника

Перевірити відтворюваність на двох різних вихідних каталогах та запустити:

```sh
GFCTL_TEST_KIT_DIRECTORY=/path/to/unsigned/exact-kit \
GFCTL_TEST_STOCK_REPO=/path/to/history-with-8d0bb090a0275b424115034d98c6fbdf98572b46 \
unshare --user --map-root-user --net /usr/bin/python3 -B \
  -m unittest discover -s tools/gfctl-existing-v1/tests -p test_preflight.py
```

Тестові підписи створюються лише в тимчасовому fixture. Тести читають реальні Git-байти й офіційні pure wheels, виконують OpenSSH та повторно звіряють повний native runtime. Позитивні host facts у тесті підставні; штатний fixed-entry окремо відмовляє реальному disposable-маркеру в ізольованому mount namespace. Жодної зміни production.
