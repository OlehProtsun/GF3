# CI317: фактична критична траєкторія (базові вимірювання)

Джерело: [51763703570 / attempt 1](https://github.com/OlehProtsun/GF3/actions/runs/51763703570/attempts/1), точний APP `566390e0ac3be1c75311c712b7a52234b904e24f`, `workflow_dispatch` (не канонічний PROD2 push). Первинні timestamps з `results/ci/jobs.json` та `results/ci/run.json` прийнятого FINAL-AUDIT ZIP, звірено 22 success/1 skipped read-only GitHub. Start — від run_started_at 2026-12-25T09:33:28Z; durations у хвилинах. Збережена доказова база, новий CI не запускався.

| Job | Результат | Start +min | Run min | End +min |
|---|---|---:|---:|---:|
| Playwright smoke | success | 31.63 | 1.10 | 32.73 |
| Browser regression (chromium-1) | success | 1.55 | 30.05 | 31.60 |
| Browser regression (mobile-chrome-2) | success | 1.55 | 28.28 | 29.83 |
| Browser regression (mobile-chrome-1) | success | 1.53 | 26.90 | 28.43 |
| Docker image | success | 1.40 | 26.68 | 28.08 |
| Browser regression (chromium-2) | success | 1.53 | 25.78 | 27.32 |
| Browser regression (webkit-iphone-x-2) | success | 1.55 | 24.27 | 25.82 |
| Browser regression (webkit-iphone-x-1) | success | 1.55 | 23.53 | 25.08 |
| Browser regression (webkit-laptop-3) | success | 1.55 | 22.62 | 24.17 |
| Browser regression (webkit-laptop-1) | success | 1.55 | 21.83 | 23.38 |
| Browser regression (webkit-laptop-2) | success | 1.55 | 21.25 | 22.80 |
| Browser regression (webkit-iphone-x-4) | success | 1.55 | 19.43 | 20.98 |
| Browser regression (webkit-iphone-x-3) | success | 1.55 | 19.33 | 20.88 |
| Browser regression (webkit-laptop-4) | success | 1.55 | 18.40 | 19.95 |
| Build and test | success | 17.50 | 0.05 | 17.55 |
| Backend tests | success | 0.07 | 17.40 | 17.47 |
| Critical browser smoke | success | 1.55 | 2.58 | 4.13 |
| Frontend lint and unit tests | success | 0.07 | 2.90 | 2.97 |
| Browser frontend build and inventory | success | 0.07 | 1.43 | 1.50 |
| Synthetic release fixtures | success | 0.07 | 1.30 | 1.37 |
| Browser API publish | success | 0.07 | 1.13 | 1.20 |
| Host Guard tests | success | 0.07 | 0.27 | 0.33 |
| diagnostic | skipped | 0.03 | 0.00 | 0.03 |

Успішні runner-minutes: **336.53**, wall від старту до останнього завершення **32.73 хв**. Найдовший браузерний shard Chromium-1 30,05 хв (end +31,60); фінальна Playwright smoke залежить від browser-smoke і browser-shards та додає ~1,10 хв. Docker — 26,68 хв (end +28,08) після synthetic fixtures; Backend — 17,40 хв. 12 браузерних shard виконуються паралельно, max-parallel 12; середній валовий час shard 23.47 хв. Це арифметична межа рівного розподілу при незмінній сумарній роботі, а не доказ досяжного runtime.

**Висновок:** точковий повтор може істотно заощадити runner-minutes, але не гарантує скорочення wall-time; просто перебалансувати браузери до цілі 10–15 хв недостатньо через окремі Docker/Backend гілки. Для майбутньої окремої CI-оптимізації виміряти per-test shards, dependency setup/caches/artifact download, .NET build vs execution і Docker layers/fixture reuse; розглянути розподіл на exact equivalent shards/cache лише зі збереженням 100% покриття і доказів, а також повтор тільки невдалого тесту з exact run/attempt/input lineage. Не зменшувати suite, timeout чи security gates заради цифри. Не редагувати ci.yml у frozen first-transition 13-path APP. В цьому етапі CI не є окремим багатоденним проєктом; спочатку D1 та реальна надійність і простота оператора. Зміни лише TOOL/owner-support не вимагають повторного повного APP CI без реальної залежності.
