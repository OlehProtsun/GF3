# gfctl v2 implementation progress

- Branch: `gfctl-v2` (local only; no upstream configured for this branch).
- Baseline: `610ba19eab2b342cd24775ee5290d70e1a39be00` (verified GitHub PROD2 tip at creation).
- Clean isolated Git worktree. The user's dirty development checkout is not the work area.
- Scope: synthetic and local only, no production connectivity, publication, workflow dispatch, provider calls, global Docker changes, or legacy removal. Stale or skipped evidence is not a PASS.

| Package | Result and still-required evidence |
|---|---|
| 01. Private backup permissions | Private capture, restore identity and synthetic permission inventory built. A native offline Ubuntu guest denied a foreign UID access to a private fixture journal/state. Full existing-backup and three-principal Ansible installation proof deferred. |
| 02. Backup, offsite, DR | Real local Restic roundtrip with exact EF90 and a referenced GIF verified by the native GF private restore verifier. Same disk, no external backup provider and no real-host RPO/RTO claim. |
| 03. Versioned tool | Core wheel, optional Textual lock, clean offline install, independently restored package slot and standalone rescue. |
| 04. Core, CLI, journal and worker | Durable-intent and duplicate-request logic built. Native Ubuntu systemd-powered reboot of a fixture Engine verified; actual installed channel, Polkit and remote SSH not claimed. |
| 05. EF policy and startup roles | Immutable Hero plus independent current candidate extraction. Real EF transitions qualify from 89 to 90 and through an independently compiled 100-migration synthetic chain. Full disposable Docker qualification deferred. |
| 06. Release and one image | CLI-staged, exact same offline synthetic OCI digest used without rebuilding; post-write public-health fault retains new record. Future protected pipeline templates inert, no remote publish capability executed. Real GF Docker cutover deferred. |
| 07. Monitoring/doctor | Synthetic monitoring, drift and local alerts; short Windows measured 0/1/3 headless viewers. Three matched 15-minute profiles finished with no surviving viewers; no SSH wire measurement. |
| 08. Textual TUI | Windows TTY demonstration and 35 final renders across base and reviewed states; 30 focused TUI tests. No real SSH/TLS performance claim. |
| 09. Bootstrap and move | Offline controller and Ansible role validation, synthetic restore/move scenarios; no actual guest Ansible play or two-host handover. |
| 10. Regression/evidence | Dedicated local Python profile, frontline coverage from component suites; exact reviewed combined profile passed (161 pass, one Windows skip); .NET full baseline and final-source focused C# passed. Frontend full unit/lint/build and loopback smoke complete. |

The large benchmark and the test runner evidence are ignored runtime outputs, not Git artifacts. Before resuming, inspect the branch and active check IDs; do not start a duplicate test. Baseline push CI #276 is a result for the merged PROD2 base, not qualification of this branch. See [verification](verification.md) and [transition plan](transition.md).

Final reviewed source: "af21b166d3e8a3891902a0b1d83c5b755cd73943". See [R01-R09 acceptance and final T01-T15 results](RESULTS.md), including exact review run, benchmark scope and remaining installation gates.

## Final Integration checkpoint (2026-12-19 UTC)

- Verified prior review source HEAD `697d3e552b08aa14248ac4fd2ffd0d03af10191e`, prior ZIP SHA-256 `234b6955d813fadb4e40d6d257fc200bd2caf3bf92c791387dc3f25a7e2f3430`, local cached PROD2 base `610ba19eab2b342cd24775ee5290d70e1a39be00`. Existing user checkout and old ZIP remain separate. No fetch, production access, remote writes or CI dispatch.
- F01–F10 and ZIP/replay work were partitioned into six untouched-baseline detached copies; root sequences reviewed changes to avoid overlapping CLI writes. Current receipts in those copies are not acceptance evidence for the final commit.
- Imported two fresh amd64 Ubuntu 26.04.1 LTS VirtualBox guests using a Canonical OVA verified against SHA-256 `e33098bda30fd467e7af6351135407c33a44c472b1ac4b9d735cbed173681e9f`. The image's default bridged unit was ignored on import; an internal-only lab network and fixed RFC 5737 addresses were verified before boot. No NIC attached to the host/WAN; no shared folder; both guests reported no IPv4 or IPv6 default route and exchanged actual host-key-pinned nonprivileged SSH. The default wait-online unit timed out during boot; serial/SSH evidence followed it and did not declare full installed readiness.
- This is baseline OS/network/SSH evidence only. Controller isolation, signed offline artifacts, installed Docker/GF3/systemd/Polkit, writes and data recovery are still separate gates. Runtime evidence and temporary keys remain private and must not enter the ZIP.
- Next: synchronize exact controller and artifact identities, stage offline installs and public regression cases, then run only trials whose prerequisites are substantively proven. Use the existing laboratory run ledger, not the user checkout or a production target. Preserve R01–R09; after all feasible checks, render from the exact tested source and build a separate local final ZIP with honest BLOCKED results where necessary.
# gfctl-v2 · checkpoint відновлення

- Цільовий worktree: C:/Users/Oleg/.codex/worktrees/gfctl-v2/GF3. HEAD 2bbfbf46b71d8be386f7005a6cd6381dfc38fde7, чистий. Основний dev checkout містить сторонні зміни.
- Після 697d3e5 інтегровано 3b49cf8 (ZIP/replay), 2fc05c8 (F01/F02), 94da9fc (F05/F06), 2cca391 (інсталятор F04/F10) і 2bbfbf4 (allowlist). Рівень доказів залежить від сценарію.
- F03/F07 і F08/F09 залишилися у detached worktree final-backup і final-worker. Патч F08/F09 конфліктує з новими імпортами/CLI. Поточна роль інсталяції посилається на ще не інтегрований gfctl-lab.service.
- Старі успішні Python runs: 750c5893e42a45c18cac8250 @ af21b16; 9708fbdbbc604ec29b423418 @ 4f025b8; b16336a1bc6642b0bd993071 @ 59a36dd. 94916470615348ccba29f2e6 — stale. Збережені runs завершені; інші Python-процеси не чіпали (WMI відмовив у доступі).
- VirtualBox: три VM gfctl-final-3f31ee83 (a, b, controller) працюють. Serial controller підтвердив boot без default routes та видимість офлайн-носія. Із цього не випливає встановлення Ansible, Docker/GF3 чи відновлення. VM залишені як є.
- Наступна дія: об'єднати F08/F09 та F03/F07 у копії HEAD, перевірити сумісність CLI/worker/backup. До змін VM підтвердити стан роботи в гостях і підготувати весь перевірений офлайн-набір. Production, віддалені операції та публікація заборонені.

## Етап 2 · локальна інтеграція
- Копія source від 2bbfbf4: об'єднано F03/F07 і F08/F09, збережено rollback qualify та наявний host CLI. Виправлено fixture незалежного відновлення: робочий каталог відповідає контракту встановленого Restic.
- Python 3.11: test_installed*.py — 57 PASS, 1 skip; test_public_host_commands.py — 18 PASS. Python 3.10 не відповідає вимогам (tomllib та unittest.enterContext).
- gfctl-v2-resume.patch пройшов git apply --check --whitespace=error у цільовому worktree. Далі: інтеграція патча, точні фінальні перевірки, кваліфікація встановленого стенда й ZIP.

## Етап 3 · інтеграція в gfctl-v2
- Перший повний Python-прогін Windows 3.11: 257 тестів, 1 помилка, 10 пропусків. Worker замінив configure, але Linux-монітор імпортував видалений символ. Переведено на чинний guest/identity gate, профіль моніторингу 6/6 PASS.
- Установлений worker забороняє IP, тому незалежний Restic недоступний через поточну службу. Для реального T04/T14 потрібні ізольований виконавець або вузько дозволений шлях до сховища, кваліфікований офлайн-набір та окрема перевірка відновленого GF3.
- Патч перенесено в цільову гілку. Перша спроба запису в зовнішній worktree частково вилучила 16 цільових файлів. Перевірені інтегровані версії всіх 16 файлів відновлено контрольованим копіюванням; git diff --check після відновлення пройшов.
