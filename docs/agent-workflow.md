# Щоденна робота у GF3

Відкрий worktree з установленим `scripts/agent/check.py` і опиши зміну звичайною мовою. Для простого запиту достатньо одного речення з очікуваним результатом. Для складнішого опису можна вручну передати з Instant чотири рядки.

```text
Мета …
Зараз …
Очікувана поведінка …
Зміна прийнята, коли …
```

## Команди PowerShell

Before preparing a feature branch for PROD2, preview exactly what would run:

```powershell
py -3.11 scripts/agent/check.py targeted --plan --base origin/PROD2
```

This preview does not run tests, Docker, or GitHub Actions, create checkpoints, or fetch remote refs. It uses the local `origin/PROD2` reference. A planned status is not a pass. Review the steps: `full_local_fallback: true` means the selector could not narrow the diff and planned the complete local suite, including Docker. Even without Docker the plan may include all browser groups. Use `targeted --focus <test file>` for fast local iterations, and run full regression in GitHub Actions. Verify production qualification separately for the exact PROD2 push SHA.

```powershell
py -3.11 scripts/agent/check.py targeted
py -3.11 scripts/agent/check.py targeted --focus FrontEnd/src/shared/lib/timeRange.test.ts
$id = (py -3.11 scripts/agent/check.py full --background | ConvertFrom-Json).id
py -3.11 scripts/agent/check.py status $id
py -3.11 scripts/agent/check.py resume $id --background
py -3.11 scripts/agent/check.py release --background
```

Для статусу та відновлення підстав ID зі стартового JSON у змінну `$id`. Фоновий процес працює, поки увімкнено ПК. Після перезапуску віднови перевірку за тим самим ID. Checkpoint і повні журнали зберігаються у `.gf3-agent/`. У чат передавай компактний звіт. Детальні локальні журнали можуть містити значення з тестових даних.

`targeted` вибирає набір за файлами змін. Для окремого відтворення вкажи конкретний тест через `--focus`. Для перевірки змін гілки від спільного предка вкажи `--base origin/PROD2`. `full` запускає локальну регресію перед PR. Для frontend потрібні залежності з lockfile, для браузерів — рушії Playwright відповідної версії. Встановлюй їх у FrontEnd, якщо потрібний профіль повідомив про відсутню передумову. Для .NET потрібен відповідний SDK, для Docker — запущений engine.

### Підготовка релізу

Поточний `.github/workflows/ci.yml` слухає push у main, master, DEV2 та PROD2, а також PR і ручний запуск. Повний push для релізу запускається на PROD2. Для PR до PROD2 потрібен повний CI цього PR. Після push у PROD2 перевір точний SHA, workflow, подію та всі обов’язкові jobs одного attempt. Build and test об’єднує backend, frontend, host guard і browser build. Playwright smoke перевіряє критичний smoke, інвентар і повноту шардів. Docker image виконує кваліфікацію контейнера. Production approval і розгортання веде оператор за правилами GF3. [Процес CI/CD](ci-cd-optimization-report.md)

Для зміни в Fast Approve, блокуваннях, обмінах або корекціях зазнач конкретні перевірені дії двох менеджерів чи працівників, конфлікт запису, відновлення з’єднання і видимість SignalR, коли вони стосуються зміни. Успішний handshake підтверджує транспорт. Для доставки повідомлення між клієнтами потрібен відповідний поведінковий тест. Якщо такого доказу бракує, зазнач сценарій у прогалинах релізу.

### Помилки та витрати

Для збереженого CI-логу спочатку запусти py -3.11 scripts/agent/testlog.py summarize --exit-code <код> <лог>. Його код виходу належить початковому запуску. Почни від відповіді у stdout. Якщо присутні всі потрібні групи, немає omissions і позначок про невідомий формат чи втрату потрібних деталей, цього достатньо для переліку груп і висновку.

- За браком даних виконай testlog.py evidence <full_report_path> --group <id>. Ідентифікатор починається з 1. Вибіркове поле доступне через --field message, expected, actual, stack_trace, details або tests. Поле може містити приватні дані, тому використовуй лише в дозволеній локальній діагностиці.
- Для одного коду або категорії використай --code TS2300 або --code TypeError. Для потрібного діапазону початкового логу використай --lines <початок> <кінець>, максимум 40 рядків. Вивід обмежено байтами, а надто довгі рядки мають ознаку truncated.
- Evidence без селектора звіряє SHA-256 джерела локально й показує кількість розпізнаних та класифікованих як невідомі груп, parser warnings і код завершення. Значення recognized підтверджує групи, які вдалося класифікувати, і не доводить, що парсер розпізнає кожний можливий формат. Omitted groups у стислому звіті вимагають вузького додаткового читання. Звіти до V3.2 можуть не мати fingerprint. Якщо джерело змінилося, підготуй новий звіт.
- Для суперечливого, невідомого або явно запитаного повного аналізу відкрий чинне джерело з конкретною підставою. Повний локальний звіт і первинний лог доступні без обмежень V3.2. Для поточного виконання та автофіксу використовуй чинні команди check.py.

Для оцінки впливу перевіряй поточні файли та незакомічений diff. Для HTTP звір маршрут, DTO, клієнта й тести. Для SignalR та DI звір реєстрацію, відправника, підписників та пов'язані тести. Для швидкого пошуку конкретного рядка використовуй Git/rg.

При збої відкрий локальний доказ за ID. Звіт містить категорію, кількість груп, дозволені значення expected/actual та команду відтворення. Повні імена й значення доступні локально. Для одного автоматичного виправлення звичайної помилки вкажи конкретний тест і файл. Наприклад, для помилки розбору часу виконай команду нижче. У разі підтвердженого падіння вона може використати одну платну сесію CLI. CLI читає код, пропонує одну зміну фрагмента, а скрипт звіряє попередній вміст, застосовує зміну й запускає тест і регресію. Звичайні запуск, очікування та підсумок працюють без звернення до моделі.

```powershell
py -3.11 scripts/agent/check.py targeted --focus FrontEnd/src/shared/lib/timeRange.test.ts --auto-fix --repair-file FrontEnd/src/shared/lib/timeRange.ts
```

Для обліку однієї прийнятої зміни вибери лише її rollout JSONL основного та дочірніх чатів. У спільному чаті переліч її `root_turn_id` через повторюваний `--root-turn`. Поклади звіт поруч із доказом перевірки й зафіксуй ID прийнятої зміни в її описі.

```powershell
py -3.11 scripts/agent/usage.py --aggregate --accepted-run $id --root-turn $turn --save .gf3-agent/usage.json @rollouts
```

У PowerShell `$rollouts` — масив абсолютних шляхів, `$turn` — ID логічного ходу. Агрегатор рахує кожну відповідь за thread і response ID один раз. Cached input входить в input, reasoning входить в output. Грошова ціна і внутрішні повтори API без квитанції мають значення `unavailable`. Якщо `complete_thread_tree` дорівнює false, сума часткова. Повторні команди тестів вимірюй за окремими `--test-summary`; порівнюй лише зміни, які пройшли однакове приймання.

### Недороге контрольне порівняння

1. Підготуй дві пари чистих тимчасових worktree одного SHA. У кожній парі поклади стару інсталяцію з dev26.11.2026 в один worktree, а цю версію в другий. Source GF3, залежності, тестові дані, права, модель й effort однакові. Збережи SHA і fingerprints до обох запусків. Для обох використовуй теплі кеші npm/NuGet однакових версій, свіжі чати і однаковий prompt. Звір фактичні cached input та модель. Якщо кеш моделі неможливо зафіксувати, познач порівняння непарним за цією умовою.
2. Для UI пари зміни одне вже знайдене CSS-значення відступу на однаковому екрані. До обох prompt підстав той самий selector, старе та нове значення, ширину viewport і критерій приймання. Приймання вимагає однакового computed style, непошкодженого сусіднього елемента та одного цільового тесту.
3. Для діагностичної пари використай однакові збережені synthetic full.log та структурований звіт. Завдання — назвати тест, категорію, усі різні групи, expected/actual і команду. Зістав з еталонним списком помилок. Для кожної версії занеси exit code, час, кількість повторів тесту, перевірені групи, розмір raw та summary у **байтах**.
4. Збери usage всього дерева для кожного прийнятого результату, включно з повторними ходами. Порівняй input, cached input, output, reasoning і тривалість окремо для UI та діагностики. За невідповідності SHA, моделі, effort, приймання чи стану кешу зафіксуй різницю умов. Це ручний експеримент із чотирма сесіями.

### Відкат установки

Спершу перевір manifest. Команда rollback звіряє контрольні суми всіх файлів перед записом, відновлює попередній вміст і прибирає додані файли. Якщо пізніша правка конфліктує, команда назве файл і зупиниться. Докази й копії містяться в `.gf3-agent/orchestrator-v2`.

```powershell
py -3.11 .gf3-agent/orchestrator-v2/manage_install.py verify-rollback
py -3.11 .gf3-agent/orchestrator-v2/manage_install.py rollback
```
