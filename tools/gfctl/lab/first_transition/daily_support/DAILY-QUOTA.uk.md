# Щоденний Deploy: квота GitHub та відновлення перерваної підготовки

Зовнішнє доповнення до LAB14. Не змінює заморожені APP `566390e`, TOOL `c0032b9`, одноразовий перехід, встановлений [11] чи release gates. Відсутність налаштування не вмикає анонімний обхід. Це не дозвіл на production.

## Одноразові передумови

Окремо погодити транспорт та інсталяцію перевірених owner/site-файлів. До цього зовнішній шлях із канонічного GitHub **HOLD**. Створювати чи пересилати реальний токен для LAB не потрібно.

* Для кожного вузла окремо забезпечити fine-grained GitHub credential тільки для **OlehProtsun/GF3**, тільки **Contents: read**, **Actions: read** (Metadata: read автоматично). Без write, administration, secrets, packages, deployments чи workflow mutation; строк дії та відкликання контролює власник. Дві фізичні копії одного PAT не потрібні. Токен не є дозволом на Deploy або ключем підпису. Власник перевіряє фактичні repository/grants при створенні: префікс `github_pat_` сам по собі не доводить права. Transport додатково технічно дозволяє лише три конкретні GET на офіційний origin; запити на інші ресурси чи зміни процес не виконає.
* Linux/WSL owner (або локальний publisher, **від імені свого фактичного UID**): `~/.config/gfctl/credentials/github-read-token`; home береться з passwd, а не з SSH чи environment. Site: `/etc/gfctl-v2/credentials/github-read-token`, власник root. Окремий звичайний файл 0400 або 0600, без посилань, групового/стороннього запису в батьківських каталогах. Значення provision-иться приватно відповідним сховищем на цьому вузлі, не через shell argv. Звичайний owner-підписувач не має бути root. Якщо ізольований publisher запускають в іншій identity/WSL, автентифікувати його там окремо; ніякого SSH agent forwarding чи пересилання приватних ключів.
* Native Windows owner: Windows Credential Manager, **Generic** entry `GF3/gfctl-v2/GitHub-read/OlehProtsun-GF3`, user label `gfctl-readonly`, локальне чи session зберігання (не Enterprise/roaming). Читається лише цей точний запис поточного користувача через Win32 CredReadW. Не вкладати токен у site.json, командний рядок, .env, журнали, archive, SSH чи повідомлення. Підготовка Linux OCI як раніше потребує окремого схваленого Linux/WSL publisher.
* Покласти хешований `daily_rest.py` і оновлені конкретні helpers у перевірений owner bundle та захищений root-owned site supplement `/usr/local/libexec/gf3-publisher-import` лише через штатну процедуру з окремим погодженням. Не замінювати файли frozen hook або APP; не підміняти старі source/installation pins. До вводу в експлуатацію потрібні реальні preflight, role pins, робочі SSH та окремі owner approvals. Не копіювати токен на server/CI: якщо site потрібен власний read-only credential, окремо provision-ити його на цьому вузлі за рішенням Олега.

## Що перевіряється

Кожен `public_tip`, `verify_ci`, owner `ci`, перевірка publisher/receiver та штатний stock `[11]` продовжують робити свіжий запит; локальне сховище чи cached результат не дають дозволу. У приватній копії stock-коду зовнішній support замінює **тільки HTTP opener**; предикати незмінні. Встановлений процес [11] використовує початковий анонімний транспорт. Імпорт повторно звіряє поточну CI-пару **після** тривалого хешування, безпосередньо перед Docker load. Автоматичних повторних мережевих запитів/операцій після HOLD немає.

За кожною відповіддю читаються `X-RateLimit-Resource/Limit/Remaining/Reset`; неповний чи неочікуваний набір є HOLD. Потрібен достатній запас на core-квоті. Після стартового запиту власника мінімум 450 (site 440); перед прийманням transfer додатково щонайменше 340 у site; поріг під час звичайних auth-запитів 240. Для анонімного stock [11] залишок перевіряється окремо до site transfer, approval, плану/виконання import, плану/виконання stage: мінімум 32 після фактичної відповіді. Це запас, не ексклюзивне резервування: стороння робота на тій самій IP чи акаунті може змінити квоту між перевірками. Не запускати повторні заявки чи важкий паралельний трафік під час Deploy.

### Офлайн-бюджет ordinary, не SLA

| Частина одного успішного проходу | Owner auth | Publisher auth | Site auth | Site anon |
|---|---:|---:|---:|---:|
| publisher-request | 7 | 0 | 4 | 0 |
| prepare_canonical (discover, build_once, load_exact, qualify_normal, final) | 0 | 49 | 0 | 0 |
| prepare-release (підпис, передача, import, profile, stage, receipt) | 36 | 0 | 91 | 6 |
| Frozen [11] Control.plan + повтор Control._apply + prepare_ordinary | 0 | 0 | 0 | 10 |
| **Разом** | **43** | **49** | **95** | **16** |

При спільному обліковому записі GitHub: **187 auth**, не три незалежні бюджети. У тесті вже використану auth-квоту моделювали залишком **451/5000** до першого GET: після проходу залишилось **264**; anonymous 60 → **44**. Тест пройшов окремо для спільної та різних зовнішніх IP. Git clone/fetch і передача OCI не є REST GET; це не вимір wall-clock чи GitHub навантаження. Числа не поширюються автоматично на EF maintenance, одноразовий перехід, паралельні міграції, ручні повтори чи чужий трафік.

## Якщо бачиш HOLD

* 403/429, secondary limit, 5xx, timeout чи невідомі заголовки: зупинитися. `retry_after_s` враховує Retry-After (секунди або HTTP-дата) та reset при нульовому залишку. `3601` означає, що рекомендований інтервал за межами однієї години. Це найраніший привід знову **прочитати стан**, не автоматичне схвалення чи повтор. При 401/403 перевірити обмеження ролі та строк дії, не послаблювати права.
* Перерваний unified prepare-release: у приватному робочому каталозі `intent-transfer.json`, `intent-import.json` чи `intent-stage.json` записано **перед** дією. Для transfer ідентифікатор — SHA256 повного delivery manifest; для import — SHA256 затвердженого плану; для stage — окремий request ID. За оброблюваної помилки — лише одне readback, жодного повтору, результат в `interrupted-readback.json`. При SIGKILL/вимкненні ПК автоматичний readback неможливий, збережений intent застосовується після відновлення зв'язку. Операція readback вимагає штатного SSH та фіксованих helpers, але не мережі GitHub для перевірки фактичних bytes/image. `EXACT_IMAGE_PRESENT_NOT_TERMINAL_RECEIPT` не є доказом нового успішного import, release qualification чи дозволом на [11]. Невідомий або partial стан означає HOLD; не видаляти pending, не чистити inbox і не повторювати Docker load.
* Переконатись у protected `stage-status` для точного request. Відсутність terminal receipt, pending чи mismatch означає HOLD, навіть якщо у startup-каталозі вже видно чотири файли. Запуск [11] — окремий штатний крок із власним авторитетним preflight і підтвердженням. Після втраченого SSH на [11] використовувати штатний статус записаного request ID, не повторювати [11].

## Перевірити без GitHub чи секретів

На Linux розпакувати **перевірений** старий DAILY INSTALL supplement (SHA-256 `5c5c30d43efb1a1cb587b1ee90495c8ee4e088966093a8534b6468755757d047`) у приватну директорію. `GFCTL_TEST_FROZEN_TOOL` для тесту вказує на його `OWNER/stock-tool`; це лише locator **тесту**, не змінна production. Запустити `python3 -IB test_daily_quota_transport.py` та `GFCTL_TEST_FROZEN_TOOL=/абсолютний/шлях/OWNER/stock-tool python3 -IB test_daily_quota_route.py` з нового daily support. Каталог для fixture має бути приватний і не під world-writable /tmp, оскільки реальні stock-перевірки відмовляють незахищеним предкам. Для окремого Windows-тесту: `py -3.11 -I -B test_windows_quota.py`; жодного читання наявного секрету чи запису в Credential Manager. Результати є component/integration evidence: справжні фінальні functions, temp SQLite, OCI bytes, OpenSSH signatures та readback; HTTP, TTY, Docker, OS і хостові межі — ізольовані fixtures. Це **не** нова фізична installed TUI/VM репетиція; production, PROD2, BX11 та реальні ключі не використовувалися.

Офіційне пояснення GitHub: [бюджети REST API](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api), [точкові read-only права fine-grained PAT](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens).
