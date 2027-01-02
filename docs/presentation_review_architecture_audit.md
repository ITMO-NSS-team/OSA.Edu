# Технический и архитектурный аудит проверки презентаций в OSA.Edu

Дата анализа: **24 ноября 2026, Europe/Moscow**. Объект — фактическое рабочее дерево, а не только последний Git-коммит. Документ предназначен для передачи другому LLM вместе с техническим контекстом; для понимания основных алгоритмов читать репозиторий заново не требуется.

## Паспорт исследования и правила чтения

| Объект | Зафиксированное состояние |
|---|---|
| Текущая ветка | `feat/presentation-check-mvp` |
| HEAD и локальный `main` | `abb47fd473d3ea6f9c079a0e8e30a614fadd50a9`, 10.11.2026 15:19:08 +03:00, `feat(nir): connect project roadmap to existing checks (#24)` |
| База сравнения нового модуля | Этот же локальный `main`; вся новая реализация презентаций находится в незакоммиченных изменениях, включая untracked-файлы |
| Предыдущая интеграция-адаптер | Ветка `feat/slideguard-integration`, коммит `7898edfa0b10428052361982464c4eabdbb1d6ed`, 10.11.2026 01:29:16 +03:00, `feat: integrate SlideGuard presentation checks` |
| Общий предок адаптера и текущего main | `117a68e08bc1b893d59e59f67b003633d62a4985`; адаптер на один коммит впереди и пять коммитов позади main. Прямое сравнение веток также захватывает несвязанные изменения OSA |
| Оригинальный SlideGuard | Публичный `main` = `7f62d6a2a02918ca4e1f7562041a5d03bad5743a`, 01.03.2026 19:05:42 UTC. SHA получен read-only через GitHub API; совпадает с закрепленной установленной версией |
| Контрольная сумма текущего презентационного Python-модуля | `216372b0190b7dad2f6ec815e258930f66c22281962c0a14f3c34ffc2efaaab5` — SHA-256 конкатенации байтов `backend/app/presentations/*.py`, отсортированных по пути; не хеш всего проекта |
| Продуктовый формат результата | `schemaVersion: 1`, `engine.name: OSA.Edu presentations`, `engine.version: "2"`; номер движка не является Git-версией |
| Разрешенные действия аудита | Чтение кода, истории, сохраненных отчетов, публичного upstream; безопасные локальные тесты. Создан только этот Markdown-файл; исходники, правила, промпты и тесты не исправлялись; коммиты не создавались; платные LLM не вызывались |

Источники помечаются так: **[Код]** — подтверждено текущей реализацией; **[История]** — Git/сохраненные копии кода; **[Прогон]** — конкретный сохраненный результат; **[Вывод]** — интерпретация автора аудита; **[Риск]** — возможное поведение, которое не воспроизводилось отдельным экспериментом. Причины решений, если они не записаны разработчиком, обозначены как предполагаемые. `completed` означает выполнение внутреннего контракта, а не доказанную правильность всех замечаний.

Нумерация строк ниже относится к рабочему дереву на дату аудита. Ссылки вида `backend/app/presentations/pipeline.py:259 — PresentationPipeline.verify` являются координатами источника. Для краткости введены обозначения, используемые в таблицах:

| Обозначение | Конкретный источник и основные символы |
|---|---|
| P-CONFIG | `backend/app/presentations/config.py:11` — `Settings`, `from_env:24`, `readiness:37` |
| P-RULES | `backend/app/presentations/criteria.py:18` — `load_profile`; `rules-data/presentation_criteria.csv:1`; `config/presentation-rule-contracts.json` — объект `rules` |
| P-PDF | `backend/app/presentations/extraction.py:15` — `_serialized_pdf`; `validate_pdf:26`, `extract_snapshot:41` |
| P-MODELS | `backend/app/presentations/models.py:8` — базовый `Model`; `Rule:12`, `Evidence:26`, `Fact:36`, `SlideAnalysis:50`, `Candidate:66`, `Verification:79`, `VisualObservation:110`, `PresentationResult:293` |
| P-EVIDENCE | `backend/app/presentations/evidence.py:9` — `validate_evidence`; `source_context:40`, `layout_metrics:49` |
| P-PIPE | `backend/app/presentations/pipeline.py:40` — `PresentationPipeline`; `call:48`, `run:91`, `analyze_slide:180`, `check_slides:203`, `check_deck:211`, `check_packet:216`, `verify:259`; системный промпт `SYSTEM:19` |
| P-NUMERIC | `backend/app/presentations/numeric.py:14` — `audit_numeric_table`; `NumericTable`/`NumericAudit` в P-MODELS:90/98 |
| P-SCORE | `backend/app/presentations/scoring.py:8` — `postprocess`; `calculate_score:23` |
| P-API | `backend/app/presentations/router.py:26` — `result_schema`; `get_queue:31`, `status:56`, `create_job:75`, `retry:128`, `artifact:142`, `result:150`, `download:157`, `snapshot:164`, `slide_image:170` |
| P-QUEUE | `backend/app/presentations/queue.py:14` — `PresentationQueue`, `_loop:33`, `_perform:55`; `store.py:14` — `JobStore`, `claim:69`, `retry:83`, `recover:99` |
| P-UI | `src/presentations/PresentationsPage.tsx:7` — `PresentationsPage`; `PresentationReport:161`; `src/presentations/types.ts`; `presentations.css`; `src/api.ts:40` — презентационные методы `api` |
| P-TEST | `backend/tests/test_presentations.py` — 39 тестов; классы перечислены в K |
| O-LLM | `backend/app/llm/client.py:174` — `ask_structured_json`; `_openrouter:219`, `_gemini:288`, `adaptive_attempt_limit:121`, `is_fatal_provider_error:87`; `backend/app/llm/rate_limiter.py:113` — `reserve_model_capacity` |
| EXP | `scripts/evaluate_presentations.py:29` — `SourceCache`, `run:55`; `scripts/summarize_presentation_evaluations.py:19` — `inspect_round` |
| SG | Оригинальные файлы в `.venv-slideguard/lib/python3.12/site-packages/slideguard/`, пути относительно этого каталога указаны ниже; это исследуемый upstream, не зависимость нового модуля |

Публичные первоисточники: [репозиторий SlideGuard](https://github.com/Industrial-AI-Research-Lab/SlideGuard), [версионированный evaluator](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/crew/evaluator.py), [рендерер PDF](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/utils/file_manager.py), [расчет общей оценки](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/crew/summary_processor.py), [LLM-обертка](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/crew/controlled_llm.py), [кеш](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/utils/cache_manager.py), [схемы](https://github.com/Industrial-AI-Research-Lab/SlideGuard/blob/7f62d6a2a02918ca4e1f7562041a5d03bad5743a/slideguard/schemes.py). Все шесть перечисленных Python-файлов побайтно сверены с публичным коммитом и совпали. Ошибка запроса несуществующего `crew/criteria_registry.py` не означает недоступности проекта: критерии находятся в `criteria/`.

## A. Общая картина

### A.1. Что построено

**[Код]** Это отдельный предметный модуль внутри OSA.Edu: React-страница принимает PDF, FastAPI создает постоянное задание, фоновая очередь вызывает собственный асинхронный пайплайн. PyMuPDF сохраняет текст, координаты и изображения страниц. Одна настроенная мультимодальная модель описывает слайды, извлекает факты, проверяет CSV-критерии и повторно рассматривает часть решений. Python проверяет ссылки, группирует замечания и считает балл. Результат — JSON и интерактивный отчет с подсветкой источников. Источники: P-API, P-QUEUE, P-PDF, P-PIPE, P-SCORE, P-UI.

**[Код]** Новый пайплайн не импортирует `slideguard`, LangGraph или LangChain и не запускает `.venv-slideguard`. Сохраненное старое окружение нужно только для исследования/старой ветки. Ключевое повторное использование — общий транспорт LLM и инфраструктура приложения OSA. При этом SQLite-хранилище заданий побайтно перенесено из предыдущего OSA-адаптера SlideGuard: «ничего не использовано из старой работы» было бы неточно. Оно не является алгоритмом анализа оригинального SlideGuard. Источники: импорты P-PIPE:3–17; P-QUEUE:3–9; сравнение `git show feat/slideguard-integration:backend/app/presentations/store.py` с текущим файлом.

### A.2. Область проверки

| Свойство | Фактическая реализация |
|---|---|
| Формат | Только PDF без пароля; расширение и содержимое проверяются. Файл с `.pptx` в середине имени и окончанием `.pdf` остается PDF. Прямого PPTX нет |
| Профиль | Один `project-presentation` / «Презентация проекта»; CSV `presentation_criteria.csv`, 16 критериев P1–P16 |
| Масштаб проверки | 14 deck-level требований; P12 — визуальная понятность каждого слайда; P13 — рекомендация о перегруженности каждого слайда |
| Основной предмет | Постановка задачи, аналоги, вклад, метод, эксперимент, результаты, интерпретация, ограничения, выводы и визуальная подача |
| Языки вывода | `ru`/`en`; не все системные сообщения локализованы; оригинальные критерии русские |
| Модель по умолчанию | `openai/gpt-6-luna` через OpenRouter; альтернативный поддержанный транспорт — Gemini, с default `gemini-2.5-flash` |
| Локальные вычисления | Извлечение PDF, геометрия, проверка цитат, валидация схем, описательная арифметика таблиц, группировка, оценка |
| Отчет | JSON, Snapshot JSON, web-отчет и PNG слайдов; PDF-экспорта нет |

Источники: P-CONFIG:24–42; P-RULES:13–52; P-API:75–102,149–174; P-UI `PresentationReport`.

### A.3. Степень готовности

**[Вывод]** Это работающий исследовательский MVP для проверки презентаций с обязательным просмотром пользователем спорных решений. Основания: сквозная реализация загрузки, очереди, реального LLM и отчета; 39 локальных тестов; семь сохраненных итоговых JSON на шести документах, из них один повторный. Но нет размеченного эталонного корпуса, измеренных precision/recall, законченной второй проверки всего корпуса, защиты от всех противоречий валидатора и подтвержденной промышленной многопользовательской эксплуатации. `93/100` — результат внутренней рубрики, а не «93% точности». Источники: K, J, L; P-SCORE.

**[Код]** Орфография, специальные нормы шрифтов, автоматическая проверка ссылок/источников, полноценная числовая верификация всех результатов и OCR не реализованы отдельными проверками. Широкий изначально предложенный пайплайн с такими возможностями реализован только в пределах имеющихся P1–P16. P13 не задает универсальный размер шрифта. Источники: CSV, P-PIPE, P-PDF, P-NUMERIC.

## B. Полный текущий пайплайн

### B.1. Фактическая схема

```mermaid
flowchart TD
    A[React: PDF, профиль, язык] --> B[POST jobs: лимиты и validate_pdf]
    B --> C[Заморозка критериев, модели, языка; SQLite queued]
    C --> D[Одна PresentationQueue: claim running]
    D --> E[PyMuPDF: snapshot и PNG, все страницы]
    E --> F[Параллельно slide_analysis каждого слайда]
    F --> G[Валидация ссылок фактов; facts.json]
    G --> H[LLM structure; проверка покрытия слайдов]
    H --> I[План: все правила своего scope]
    I --> J[Slide-level: один запрос на слайд, P12 и P13]
    I --> K[Deck-level: пакеты по 3 правила, весь текст]
    J --> L[Проверка схем, цитат, bbox, полноты]
    K --> L
    L --> M{Нужно повторное рассмотрение?}
    M -->|violation, NA, выбранные pass| N[Выбор изображений]
    N --> O{Изображений больше 6?}
    O -->|Да| P[evidence_scan пакетами; заметки и числовые таблицы]
    P --> Q[Python arithmetic; глобальный evidence_validation]
    O -->|Нет| R[evidence_validation с изображениями]
    Q --> S[confirmed / rejected / uncertain]
    R --> S
    S --> T[Допустимая correction: валидация и повторный review]
    S --> U[Итоговый статус; неподтвержденное uncertain]
    T --> U
    M -->|Нет| U
    U --> V[Группы замечаний и детерминированная оценка]
    V --> W[LLM Summary из замечаний и готовой оценки]
    W --> X[PresentationResult; result.json; completed или partial]
    X --> Y[API, история, JSON и web-отчет с источниками]
```

Граф показывает реальные зависимости, но не отдельный планировщик применимости: фактический выбор `not_applicable` происходит внутри проверки. Кеш `SourceCache` на схеме отсутствует намеренно: production-очередь его не подключает. Источники: P-PIPE `run`, `check_packet`, `verify`; P-QUEUE `_perform`; EXP `SourceCache`.

### B.2. Загрузка и фиксация задания

**Вход:** multipart с одним `file`, `profile=project-presentation`, `language=ru|en`. Frontend предварительно проверяет имя/размер, backend повторно проверяет профиль, настройку ключа, расширение, потоковый размер, валидность PDF, число страниц и пароль. Имя очищается до basename с нормализацией обратных слешей. Файл записывается блоками по 1 MiB. Идентификатор — UUID hex, не исходное имя. Источники: P-API `create_job:75–119`; P-PDF `validate_pdf:26`.

**Операции и выход:** в SQLite сохраняются `id`, `originalName`, `filePath`, `size`, `pageCount`, полный `criteria`, `provider`, `model`, `language`, временные отметки, `attempts=1`, `status=queued`. Рядом сохраняются исходный `input.pdf` и `criteria.json`. Ключ API в задании не сохраняется. Заморожены требования и параметры модели, но не значение ключа: транспорт берет актуальный ключ из окружения при запросе. Источники: P-API:103–114; O-LLM `_openrouter`/`_gemini`.

**Ошибки:** 422 — неизвестный профиль, формат/повреждение/пароль/страницы; 413 — размер; 503 — отсутствует настройка доступа/критерии. При неуспешном создании удаляется каталог, файл закрывается в `finally`. FastAPI сначала разбирает multipart: ручной счетчик не является ранним лимитом тела HTTP. Нет проверки доступного бюджета, валидности ключа или наличия multimodal endpoint до запуска. Источники: P-API:77–119; P-CONFIG `readiness`.

### B.3. Очередь, попытка и жизненный цикл

`PresentationQueue._loop` каждые 0,5 с пытается атомарно забрать одну работу через SQLite `BEGIN IMMEDIATE`. `claim(1)` не допускает двух `running` в этом хранилище. Внутри работы модельные вызовы могут идти параллельно. Каждая попытка получает отдельный `attempts/{attempts}/`. Пайплайн ограничен `asyncio.wait_for(..., timeout=settings.timeout)`. Источники: P-QUEUE `queue.py:33–76`, `store.py:69–81`.

При нормальном завершении статус берется из `result.outcome`; `partial` получает понятное сообщение или первую безопасную диагностику. Отмена backend превращает активную работу в `failed`, queued сохраняются. Startup `recover` помечает прежние running как failed, автоматического повторного выполнения нет. `retry` разрешен для failed/partial/cancelled, требует исходный PDF, увеличивает номер попытки и сохраняет старые модель/критерии. В API нет отдельного cancel, хотя хранилище знает cancelled. Источники: P-QUEUE `_interrupted`, `_perform`, `JobStore.retry/recover`; `backend/app/main.py:93–104`, P-API `retry`.

**Ограничение:** это модель владения одной ASGI-инстанцией без leases/owner ID. Запуск нескольких worker-процессов с общим root может привести к ошибочному recovery чужой активной работы. Время ожидания в очереди не входит в timeout конкретного `_perform`. Надпись `Запускаем SlideGuard.` осталась в `JobStore.claim:79` от старого адаптера, но не означает запуск SlideGuard.

### B.4. PDF → PresentationSnapshot

`extract_snapshot` работает в `asyncio.to_thread`, а PyMuPDF-операции данного модуля защищены `RLock`, общий для validate/extract. Вложенный validate требует именно reentrant lock. Для каждой страницы, включая приложения и материалы после благодарности, выполняется:

1. `remove_rotation()` для согласования отображаемой страницы, текста и bbox; исходный PDF на диске не переписывается.
2. `get_text('dict', sort=True, flags=TEXTFLAGS_DICT & ~TEXT_PRESERVE_IMAGES)`; сохраняются только текстовые блоки `type=0`.
3. Собираются строки, блоки с ID `s{slide}-b{index}`, bbox и spans с `text/font/size/bbox`. Размеры и координаты — PDF points в нормализованной странице, начало сверху слева.
4. Проверяется суммарный лимит текста; при превышении ошибка, а не скрытое усечение.
5. Рендер всей страницы в RGB PNG без alpha с сохранением пропорций; масштаб — `image_size / max(width,height)`, обычно большая сторона 1600 px. Возможен upscale небольших страниц.
6. Формируется `PresentationSnapshot(schemaVersion=1, source={name,sha256,size,format}, slides=[...])`; `image.path` относительный, например `slides/11.png`; `textExtraction=native|image_only`.

Выходы: `snapshot.json`, `slides/1.png…N.png`; следующие этапы получают Snapshot, а не PDF напрямую. Источники: P-PDF:41–75; P-MODELS `TextSpan:140`, `TextBlock:147`, `SlideSnapshot:161`, `PresentationSnapshot:178`; P-PIPE:99–104.

**Важно:** «извлечение изображений» здесь означает растровую копию всей страницы. Отдельные embedded images не извлекаются и не индексируются. OCR не вызывается. У скана весь текст может существовать только внутри картинки и VLM-описания. Нативный номер страницы уже делает `textExtraction=native`, даже если основная таблица растровая. Общий RLock не охватывает PyMuPDF в других модулях OSA; это локальная мера, а не доказательство полной потоковой безопасности приложения. [Официальное ограничение PyMuPDF по потокам](https://pymupdf.readthedocs.io/en/latest/recipes-multiprocessing.html) поддерживает необходимость учитывать конкурентный доступ; источники реализации — P-PDF, `backend/app/extraction.py`.

### B.5. Слайд → описание, типы, факты

Для каждого слайда создается `slide_analysis` с изображением, номером, размерами, блоками `id/text/bbox` и `layout_metrics`. Измерения включают число символов/блоков и минимальный/медианный размер шрифта. Медиана берется по списку непустых spans, без взвешивания длиной текста; для четного числа выбирается верхний центральный элемент. Это вспомогательные признаки, не правила наказания. Источники: P-PIPE `analyze_slide:180`; P-EVIDENCE `layout_metrics:49`.

Один ответ одновременно дает `title`, свободный список `types`, `description`, `facts`. Типы не ограничены фиксированной таксономией и не используются как жесткий фильтр критериев. `description≤2400`, `title≤300`, `types≤10`, `facts≤20`; `Fact.value≤4000`, каждый факт содержит 1–20 Evidence. Разрешенные kind: task, method, result, metric, experiment, abbreviation, limitation, claim, comparison, conclusion. Известные алиасы `problem→task`, `tool→method` нормализуются. Другой неверный kind может по-прежнему отклонить весь SlideAnalysis. Источники: P-MODELS:36–54.

Pydantic проверяет форму, затем `validate_evidence` проверяет каждую ссылку факта только в собственном слайде. Факт с отсутствующим/ошибочным evidence исключается. Успешно связанные факты получают `id=fact-{slide}-{globalIndex}`, `validation=source_linked`, объединяются в `facts.json`. Название Shared Fact Store означает общий доступ проверок в этой попытке; это плоский JSON-список гипотез с источниками, не база доказанных фактов, не граф сущностей и не хранилище между заданиями. Источники: P-PIPE:106–113,194–201; P-MODELS `SharedFact:242`, `FactStore:247`.

Ошибка вызова возвращает `None` для анализа слайда и диагностику. Остальные слайды продолжают анализироваться, кроме остановки новых вызовов после fatal-ошибки провайдера. Отсутствие любого анализа запрещает итоговый балл позже. Извлеченный Snapshot сохраняется раньше и остается доступным. Источники: P-PIPE `call:48–85`, `run:145–147`.

### B.6. Структура и план

`source_context` сохраняет весь нативный текст и bbox, а также title/types/description каждого успешного анализа. У структуры LLM получает все такие записи без изображений и возвращает последовательные `Section(title,slideNumbers)`. Python требует точного совпадения плоского списка номеров с `1…N`: каждый слайд один раз, в исходном порядке. Неверный порядок/пропуск/дубль заменяет структуру на раздел для каждого слайда; добавляется `InvalidSlideCoverage`. При неуспешном LLM-вызове также используется fallback. Он не считается полноценным успехом и через диагностики блокирует балл. Источники: P-EVIDENCE:40–46; P-PIPE:114–123.

План строится независимо от классификации: декартово произведение slide-правил и слайдов плюс один экземпляр каждого deck-правила. Для текущего CSV **2N+14 check-единиц**, сохраняемых в `plan.json`. Нет отдельной LLM-стадии planner и отдельного списка исключенных правил. Применимость оценивается при `criteria_check`; тип слайда — подсказка. Это предохраняет от исключения важной проверки из-за неправильного типа, но увеличивает число NA и стоимость их подтверждения. Источники: P-PIPE:124–128; SYSTEM:24–25; P-RULES:40–47.

### B.7. Две параллельные ветви проверок

| Свойство | Slide-level | Deck-level |
|---|---|---|
| Функция | `check_slides:203` | `check_deck:211` |
| Пакет | Все slide-правила (сейчас P12/P13) в одном запросе для одного слайда | По три deck-правила; сейчас 5 запросов на 14 правил |
| Изображения в первичном запросе | Только текущий слайд | Нет |
| Текст | Текущий слайд и соседи ±1 | Полный нативный текст всей презентации |
| Описания | Анализы тех же соседних слайдов | Анализы всех слайдов |
| Общий контекст | Полная структура и факты, связанные с выбранным текстовым контекстом | Полная структура и все подходящие факты всей области |
| Область вердикта | Только целевой слайд | Все слайды |
| Механизм | Один общий `check_packet:216` | Тот же `check_packet` |

Обе ветви запускаются через `asyncio.gather`; фактическую сеть ограничивает семафор и общий rate limiter. Запрос содержит полный `Rule`: требование, positive/negative examples, guidance, scope/kind/severity/weight/verifyPass. Единственный шаблон инструкции требует один результат на правило, evidence для pass/наблюдаемого нарушения, `basis=absence` для отсутствия по всей области и объяснение NA. Источники: P-PIPE:129–132,203–257.

Ответ `CheckResponse.results` содержит Candidate с `ruleId`, `status`, `explanation`, `evidence`, `rootCause`, `basis`. Нельзя получить два независимых finding по одному правилу в пакете: модель должна собрать их в одно объяснение. Для каждого ожидаемого ruleId принимается ровно одна строка. Дубликат или отсутствие превращаются в `not_checked`; лишние неизвестные ruleId игнорируются. Одна невалидная строка Pydantic может отклонить весь ответ пакета. Источники: P-MODELS:66–76; P-PIPE:233–252.

Проверяются ссылки только в `scopeSlideNumbers`, несмотря на более широкий контекст. Ошибочная ссылка, pass без evidence, observed violation без evidence, NA/pass при неполном предварительном анализе или absence при неполном анализе → `uncertain`. Для наблюдаемого нарушения достаточно локального evidence даже при отсутствии другого анализа, но общий результат все равно будет partial. `coverage.complete` здесь означает наличие предварительных анализов, а не факт просмотра всех изображений валидатором. Источник: P-PIPE:238–252.

### B.8. Evidence Validation

Повторный review вызывается для **всех violation, всех not_applicable и pass только у verifyPass-правил**. `uncertain`/`not_checked` дальше не пересматриваются. Под «независимым» review понимается отдельный запрос той же модели, а не другая модель, внешний эксперт или детерминированное доказательство. Источники: P-PIPE:259–263; P-CONFIG; P-RULES.

Выбор исходных изображений:

- Deck violation и deck NA — весь PDF независимо от basis; это предотвращает обход полной проверки неверной пометкой `observed`.
- Любой `basis=absence` — вся область соответствующей проверки.
- Slide NA — соответствующий слайд.
- Иначе — все evidence-слайды плюс слайды с нативным текстом короче 80 символов; для P8/P9/P10/P11/P15 дополнительно изображения, указанные в фактах релевантных kind.

Если изображений ≤6, `evidence_validation` получает их напрямую, весь исходный текст, компактные факты и candidate. Если >6, для каждого пакета по 6 последовательно выполняется `evidence_scan`, дающий одно наблюдение на каждый слайд: supports/contradicts/neutral/unclear, explanation, evidence и необязательные numericTables. Номера должны точно покрывать пакет. Python проверяет ссылки, вычисляет допустимую арифметику и затем делает **один глобальный** `evidence_validation` по всем текстам и заметкам. В нем сами изображения уже не прикладываются. Источники: P-PIPE:265–352.

`Verification` возвращает confirmed/rejected/uncertain, reason и необязательную correction. Хранятся просмотренные номера, полнота покрытия, наблюдения и numericAudits. Пропуск части изображений исключает confirmed. Однако relation=unclear само по себе не переводит coverage в false; оно сообщается глобальной модели, которой поручено учитывать неопределенность. Поэтому `imageCoverageComplete=true` — полнота записей, не гарантия читаемости и корректности каждого изображения. Источники: P-PIPE:309–327,342–360.

Неподтвержденное решение становится `uncertain`; отклоненное нарушение не превращается автоматически в pass. Допустимая correction ограничена тем же ruleId, исходным pass/violation, итоговым violation/NA, обязательным `rejected` и одной дополнительной повторной верификацией. Точные дефекты этой ветки разобраны в H/L. Источники: P-PIPE:362–384.

### B.9. Постобработка, оценка, Summary

`postprocess` берет только финальные violation, группирует по `(ruleId, normalized(rootCause or explanation))`, объединяет номера и findingIds, сортирует requirement перед recommendation, major перед minor. Это точное нормализованное совпадение текста внутри правила; семантического поиска общей причины между разными правилами нет. Severity фиксируется метаданными правила, отдельного алгоритма оценки ущерба/приоритета нет. Исходные checks сохраняются, группировка не меняет расчет балла. Источник: P-SCORE:8–20.

`calculate_score` сначала усредняет pass по применимым экземплярам одного требования, затем взвешивает требования. Рекомендации исключены. Неопределенные требования запрещают балл; дополнительно ошибки предварительного анализа/диагностики и ошибка Summary обнуляют доступность балла. Формула и крайние случаи — I. Источники: P-SCORE:23–51; P-PIPE:143–156.

Summary — отдельный LLM-вызов с готовой оценкой, issueGroups и только violation-результатами. Модель не получает право вводить новые замечания или отдельную оценку. Но это **инструкция**, а не последующий семантический контроль строки: Pydantic проверяет лишь непустой текст длиной ≤8000. При ошибке создается статическое RU/EN-резюме, балл скрывается, статус partial. Источники: P-PIPE:148–169; P-MODELS `Summary:136`.

### B.10. Итоговые артефакты, отчет, повторное использование

```text
data/presentation_checks/
  jobs.sqlite3                     # имя файла задает JobStore.__init__
  <uuid>/input.pdf
  <uuid>/criteria.json
  <uuid>/attempts/1/snapshot.json
  <uuid>/attempts/1/slides/<n>.png
  <uuid>/attempts/1/facts.json
  <uuid>/attempts/1/plan.json
  <uuid>/attempts/1/result.json
  <uuid>/attempts/2/...             # ручной retry, старые файлы сохраняются
```

SQLite создается в `JobStore.connect`, `store.py:21–24`; это отдельный root презентаций, а не общий document-store старого OSA. JSON записывается через временный `.tmp` и replace (`P-PIPE.save_json:33`), но атомарность всех файлов попытки как единой транзакции отсутствует. Итоговый объект проверяется `PresentationResult.model_validate`; `exclude_none=True` удаляет большинство null, затем специально возвращаются `score.value=null` и `slide.analysis=null`. Источники: P-PIPE:157–178; P-MODELS:293–313; P-QUEUE:55–57.

Result включает engine, язык/модель, полный профиль, Snapshot, описания и layout слайдов, structure, factStore, plan, checks, issueGroups, score, summary, summaryStatus, diagnostics, числовую usage. Он пригоден для последующих пайплайнов как сериализованный источник, но автоматическое подключение к NIR/другим анализам не реализовано; бинарные PNG нужно получать отдельно, одного JSON недостаточно для просмотра исходных изображений на другой машине. Источники: P-MODELS `PresentationResult`; P-API `result_schema`, `slide_image`; `src/App.tsx` — отдельная вкладка.

UI опрашивает задания/историю примерно раз в 2 с, отменяет fetch при размонтировании через AbortController, показывает score, coverage, структуру, диагностики, список проверок и проверку evidence. При клике на evidence выводит нужный PNG и накладывает bbox в процентах от PDF width/height. Для текста bbox охватывает блок, а не точный диапазон цитаты. Можно скачать result JSON и Snapshot. Нет PDF-отчета, массовой загрузки, произвольного CSV через UI, выбора модели пользователем или встроенной ручной разметки ошибок. Источники: P-UI `PresentationsPage`, `PresentationReport:161–214`, `src/api.ts`.

### B.11. Кеширование: два разных режима

**Приложение:** production `PresentationQueue` создает `PresentationPipeline(settings)` без кеширующей обертки. Повторная попытка заново извлекает PDF, анализирует, проверяет и пишет Summary. Сохраненные artifacts не являются автоматическим resume. Источник: P-QUEUE:61–62.

**Эксперимент:** `SourceCache` в `scripts/evaluate_presentations.py:29–52` кеширует только `presentation_slide_analysis` и `presentation_structure`. SHA-256 строится по всем kwargs запроса: модель, provider, system/user, schema, язык, изображения и остальные параметры. Перед возвратом и записью схема ответа проверяется. Изменение любого байта такого запроса инвалидирует кеш. Критерии, review и Summary всегда свежие. Нет TTL, версии удаленного model alias, распределенной блокировки или production-интеграции. Изменение guidance не обязательно инвалидирует анализ слайда, поскольку guidance в этот запрос не входит — это желательное разделение исходного анализа и правил. Источник: EXP `SourceCache`.

## C. Сравнение с оригинальным SlideGuard

Сравниваются upstream `7f62d6a…` и **native рабочее дерево OSA**, а не старая обертка. Причины в последнем столбце — функциональное назначение по коду; если отдельного ADR нет, это **[Вывод]**, не документированная историческая мотивация.

| Компонент | Оригинальный SlideGuard | Текущий OSA.Edu | Отличие | Причина изменения |
|---|---|---|---|---|
| PDF-парсинг | `SG/utils/file_manager.py:39`, `get_images_from_pdf`, pypdfium2; основной анализ опирается на изображения | P-PDF `extract_snapshot`, PyMuPDF: текст, spans, bbox и PNG | Доступ к точному текстовому слою и геометрии | Нужны reusable Snapshot и локально проверяемые цитаты |
| Пропорции изображения | Рендер scale=2, затем фиксированный resize 1024×768 | Большая сторона 1600 по умолчанию, пропорции исходной страницы | Исключено принудительное растяжение widescreen в 4:3 | Сохранение вида и связь изображения с координатами |
| Файл изображения | `get_images_from_pdf` создает JPEG-байты; `_process_presentation_from_pdf:188` использует имена `.png` | Настоящий RGB PNG и MIME image/png | Формат/расширение согласованы | Однозначный транспорт и preview |
| Текстовый слой | Основной payload slide-критерия — путь изображения/id, deck — deck_description; native textBlocks не являются контрактом | Нативный текст передается вместе с изображениями, проверяются blockId/quote | Мультимодальное evidence вместо только модельного описания | Уменьшить зависимость от транскрипции VLM, дать ссылки на источник |
| Классификация | Сервисный slide_type, типы/infographics участвуют в `_criterion_applies` | Свободный `SlideAnalysis.types`, без hard gating | Ошибка типа не исключает проверку | Предотвратить FN из-за классификации, ценой лишних NA |
| Slide-level | Критерии из `SG/criteria/`, отдельные критерий×слайд-вызовы с фильтром | P12/P13 вместе на каждый слайд | Меньше функциональный охват и пакетирование | MVP проверяет именно пользовательский CSV |
| Deck-level | deck_storytelling, deck_structure_analysis, deck_research_quality, собранные описания | 14 требований CSV, полный текст и Shared Facts; review с исходными изображениями | Больше конкретных требований, полнее исходный текст | Связать критерии с задачей проекта и источниками |
| Промпты | Python-критерии, registry/factory и presentation-type overrides | Общий SYSTEM + stage instruction + CSV + JSON-guidance | Нет переноса upstream-промптов | Независимая рубрика и единый source contract |
| Общий контекст | `SG/schemes.py:80` DeckDescription из описаний/типов | Snapshot + source_context + факты с Evidence + структура | Текст и гипотезы отделены | Повторно использовать извлеченные данные и проверять гипотезы |
| Применимость | `_make_slide_criterion_node` фильтрует по applicable/exclude/infographics (`SG/crew/evaluator.py:325–362`, `_criterion_applies:551`) | Полный план; модель обосновывает NA; NA повторно проверяется | Нет исключения исключительно по классу | Снижение риска преждевременного пропуска |
| Evidence Validation | В исследованных схемах/графе нет отдельного контракта quote/block/bbox с обязательным независимым review каждого нарушения | Локальная ссылочная проверка + повторный VLM review; batches и глобальный синтез | Новая существенная стадия | Отделить предположение от подтвержденного замечания |
| JSON результата | `SG/schemes.py:109` FullEvaluation: slide/deck evaluations, overall_score, summary, tldr; результаты критериев неоднородны | `PresentationResult`: строгие общие statuses, evidence, plan, coverage, diagnostics, snapshot | Собственный публичный контракт | Повторное использование другими анализами и UI |
| Баллы | Среднее доступных `ScoredEvaluation.score` и особое округление; обычно шкала критериев 1–5 | Pass-rate по требованиям, веса и coverage, /100; unknown блокирует балл | Методологически другая оценка, прямое сравнение чисел некорректно | Не смешивать число слайдов/рекомендации и нормативные требования |
| Summary | Граф строит summary и TLDR; `_node_compute_overall` рассчитывает overall отдельно | Summary вызывается после готового score и не имеет собственного числового поля | Контракт исключает вторую структурную оценку | Снизить противоречия; свободный текст все еще может ошибаться |
| Кеш | `SG/utils/cache_manager.py:25`: SHA сериализованного input; pickle; namespace criterion/type/language; PDF file-cache | Production-кеша нет; экспериментальный JSON SourceCache полного запроса | Не наследуется старый criterion cache | Свежие решения для экспериментов, меньше риска устаревших критериев |
| Отчетность | Gradio/CLI и PDF-отчет, сервисная UI-инфраструктура upstream | React/FastAPI OSA, PNG preview, JSON/Snapshot downloads; PDF нет | Родной интерфейс, потерян PDF export | Нужен сценарий внутри OSA без отдельного приложения |
| Ошибки | ControlledLLM parser repair/retry; `_create_fallback`, fallback-маркеры; сбор доступных результатов | Sanitized diagnostics, not_checked/uncertain, partial, suppression score, fatal provider gate | Более явное состояние неполноты, без schema-repair | Не выдавать техническую неудачу за оценку |
| Параллельность | LangGraph и внутренний `asyncio.as_completed` на fanout (`evaluator:644–683`) | Одна document job, семафор запросов и общий OSA rate limiter | Контроль на уровне каждого native-вызова | Вписаться в ограничения провайдера и инфраструктуру OSA |
| LLM-инфраструктура | LangChain ControlledLLM; фабрика OpenAI/Anthropic/custom config, structured parser | Общий HTTP-клиент OSA: OpenRouter/Gemini; Pydantic после JSON | Нет LangChain/LangGraph dependency | Избежать второй несовместимой интеграции моделей |

Кеш upstream **не следует описывать как хеш полного промпта и модели**: `_get_hash_id` хеширует переданный input-объект; evaluator добавляет type/language в criterion_id, но в этом коде нет автоматической полной зависимости от новых промптов/model ID. Для image input путь может участвовать вместо содержимого — это прямо отражено комментарием `cache_manager.py:26–28`. Такой кеш и новый SourceCache имеют разные свойства инвалидирования.

### C.1. Что перенесено, модифицировано и написано заново

- **Из оригинального алгоритмического кода SlideGuard практически без изменений:** в native-пайплайне таких компонентов не обнаружено. Отсутствуют его evaluator/registry/pydantic criteria/report generator и imports пакета. Общая идея slide/deck — сходство архитектуры, не перенос исходников. Источник: P-PIPE, P-MODELS, P-RULES.
- **Из предыдущего OSA-адаптера SlideGuard:** `JobStore` перенесен побайтно; очередь, API и React-история сохраняют сходные продуктовые паттерны, но адаптированы к собственному engine/JSON. Это необходимо отличать от reuse upstream. Источники: Git-ветка адаптера; P-QUEUE/P-API/P-UI.
- **Написано самостоятельно для native MVP:** PyMuPDF Snapshot, CSV loader, contract-guidance, единые Pydantic-модели, flat facts, оркестрация этапов, локальная/семантическая валидация, numeric helper, оценка и вывод источников. Источники: новые файлы E.
- **Сохранено концептуально:** описание/типизация слайдов до оценивания и разделение slide/deck. **Изменено концептуально:** полный план вместо type-gating, критерии пользователя вместо SlideGuard catalog, repeated evidence review, шкала и политика неполноты. Причины — требования задачи и наблюдаемое поведение кода, не зафиксированный ADR.

### C.2. Особенности старой ветки-адаптера

`7898edf` добавлял 21 файл, 1510 строк и четыре удаления. В `backend/app/presentations/worker.py` импортировался настоящий evaluator; `runner.py` запускал отдельный Python из `.venv-slideguard`, управлял subprocess/process group, timeout и логом. `reporting.py` адаптировал PDF-отчет. `requirements-slideguard.txt` закреплял Git SHA и добавлял SQLAlchemy для зависимостей upstream UI; Docker настраивал отдельное окружение. Были пакетная загрузка PDF (до 25), четыре типа презентаций, выбор upstream-критериев, JSON/PDF/log artifacts и CLI `tools/check_presentations.py`. Сейчас этих runtime-файлов в native-ветке нет. Источники: `git show 7898edf --stat`; файлы в этом коммите.

Адаптер был способом быстро запустить отдельный проект внутри OSA, но не реализацией исходного запроса «собственный pipeline без подключения standalone целиком». Его отдельный процесс обеспечивал более жесткую остановку PDF/LLM-работы; native `to_thread` такого свойства не наследует. Обратно, у адаптера не было нового Snapshot с block-level evidence и собственной рубрики P1–P16. **[Вывод]** Решение перейти на native разумно по контрактам и зависимости от инфраструктуры; превосходство его семантического качества над SlideGuard отдельным сравнительным экспериментом не доказано.

## D. Сравнение с OSA.Edu до добавления презентаций

База — `main@abb47fd…`, содержащий существующие проверки академических документов, литературы, языка, воспроизводимости, качества репозитория и NIR roadmap. Утверждать, что раньше OSA вообще не имел evidence validation, фактов или детерминированных баллов, неверно: они уже были, но новый модуль в основном использует собственные предметные реализации.

| Компонент OSA до интеграции | Что делает native-модуль | Классификация reuse | Источник и объяснение |
|---|---|---|---|
| Общий LLM HTTP-клиент | Вызывает `ask_structured_json`, fatal/transient retry, usage; добавлена передача images | Прямой reuse с расширением | `backend/app/llm/client.py:174,219,288`; вместо новой LangChain-обертки |
| Rate limiting | Применяется общий provider/model limiter | Прямой reuse | `llm/rate_limiter.py:113`; семафор presentation дополнителен |
| Выбор моделей | Отдельные `PRESENTATIONS_*`, фиксируются в job | Адаптация, не общий UI-selector | P-CONFIG; остальные модули могут иметь свои профили/выбор модели |
| Корневая конфигурация и утилиты | DATA_DIR/RULES_DIR/CONFIG_DIR, env_int, now_iso, normalized_quote, empty_usage/merge_usage | Прямой reuse | `backend/app/config.py`; `backend/app/util.py`; импорты P-RULES/P-PIPE/P-EVIDENCE |
| Оркестратор документов | `check_document` не вызывается; собственный `PresentationPipeline` | Независимая предметная реализация | `orchestration/checker.py:33`; прежняя работа зависит от карты документа и разных исполнителей правил |
| PDF-парсер | Не использует `extract_document`/`build_pdf_pages`; общий dependency PyMuPDF | Независимый extractor | `backend/app/extraction.py:15,25`; `pdf_blocks.py:50`; P-PDF нужен рендер каждой страницы и простая slide-геометрия |
| Семантическая модель | Не использует `SemanticDocumentModel`/строитель документа | Независимый Snapshot | `document/semantic_model.py:10`; P-MODELS:178; главы/разделы ВКР не равны слайдам |
| Shared Fact Store | Не вызывает `build_document_fact_store`; собственный список kind/value/evidence | Концептуальная адаптация, другая схема | `document/fact_store.py:93,152,179`; P-PIPE:108–113; нет переноса нормоконтрольных фактов/детерминированных справочников |
| Registry/rule manifest | Не использует прежние `rules_for_profile`, manifest, contracts | Собственный CSV loader/policy | `rules/registry.py:82,166`, `manifest.py:11`, `contracts.py:10`; P-RULES |
| Rule routing | Не использует `build_routing`, fragment selectors | Собственный полный план | `routing/rule_router.py:14`; P-PIPE:124; нет маршрутизации по document map |
| Evidence verifier | Не вызывает `verify_semantic_evidence` | Независимая реализация с мультимодальностью | `orchestration/evidence_verifier.py:154` ориентирован на document evidence/контракты; P-EVIDENCE/P-PIPE работают с slide bbox/images |
| Вердикты/результаты | Собственные `Candidate`, `CheckResult`, `PresentationResult` | Сходные идеи, отдельные классы | `backend/app/domain/models.py`; P-MODELS; механически объединять статусы нельзя |
| Кеш/повтор | Не использует прежнее получение документа по hash/retry subsets | Независимо; production resume отсутствует | `backend/app/queue.py:238,261,279`; P-QUEUE; EXP-кеш только для эксперимента |
| Баллы/дедупликация | Не вызывает прежний `make_report` | Независимо | `backend/app/reporting.py:20,66,130`; P-SCORE, другие единицы нормализации |
| PDF/Markdown reporting | Не вызывает существующие `report_to_markdown`/PDF generators | Не переиспользовано | `backend/app/reporting.py:298`, `backend/app/pdf_reporting.py`; native экспортирует JSON |
| FastAPI приложение | Регистрирует router, lifespan recover/start/stop, использует имеющиеся CORS/config | Прямое встраивание | `backend/app/main.py:61,93–108`; P-API |
| Job persistence | Своя SQLite-база; не основной document job-store | Перенос из старого presentation-адаптера | P-QUEUE `JobStore`; отличен от старой общей очереди `backend/app/queue.py` |
| Frontend shell и сеть | Вкладка в App, общий `api.request`, существующие UI/i18n-паттерны | Прямое встраивание + новый экран | `src/App.tsx`; `src/api.ts:27–50`; P-UI |
| NIR roadmap/сводные отчеты | Автоматического включения presentation jobs не найдено | Пока не интегрировано | `src/App.tsx`, P-API; отдельный namespace, отсутствие вызовов в основном оркестраторе |

**[Вывод]** Дублирование в parser/model/rules/verifier можно объяснить необходимостью сохранить координаты слайдов и не заставлять презентацию проходить подтверждение структуры ВКР. Но это не означает, что нельзя выделить общую основу: evidence types, lifecycle, диагностики и scoring policy сейчас развиваются раздельно. В репозитории нет ADR, доказывающего, что дублирование было осознанным долгосрочным решением. Для MVP оно облегчает изоляцию, для поддержки увеличивает количество контрактов.

## E. Внесенные изменения и восстановимая история

### E.1. Что позволяет и чего не позволяет Git

**[История]** Нельзя представить native-интеграцию серией готовых коммитов: HEAD равен main, а новые файлы untracked. `git diff main...HEAD` пуст, потому что feature пока не закоммичена. `git diff main` показывает только шесть tracked-файлов (56 добавлений, 11 удалений), не включая весь новый Python/React/CSV. Отчет о «небольшом изменении на 56 строк» был бы ошибочен.

Коммит адаптера `7898edf` доступен отдельно. Изменения native v1→v2 восстанавливаются из замороженных `data/presentation_evaluations/2026-11-24/round-1-baseline/code/*.py`, `round-2-improved/code/*.py`, manifest.codeRevision и текущего дерева. Эти копии не являются полной Git-историей: туда не входят весь common LLM-клиент, зависимости, frontend и полный runtime environment. Точное время каждой правки/авторство и последовательность всех промежуточных вариантов по ним не устанавливаются.

### E.2. Реестр файлов native MVP относительно main

| Статус | Файлы | Что добавлено/изменено |
|---|---|---|
| Изменены | `.env.example`, `README.md` | Переменные PRESENTATIONS и описание native-сценария |
| Изменен | `backend/app/llm/client.py` | Optional images в общем контракте; OpenRouter data URL, Gemini inlineData; оценка image token reservation; явный отказ text-only provider |
| Изменен | `backend/app/main.py` | Router, recover/start/stop presentation queue в lifespan |
| Изменены | `src/App.tsx`, `src/api.ts` | Вкладка, REST-методы; чтение FastAPI `detail` как текста ошибки |
| Новые | `backend/app/presentations/__init__.py`, `config.py`, `criteria.py` | Namespace, настройки, загрузка/ревизии критериев |
| Новые | `backend/app/presentations/models.py`, `extraction.py`, `evidence.py`, `numeric.py` | Контракты, Snapshot/PNG, локальное evidence, числовая арифметика |
| Новые | `backend/app/presentations/pipeline.py`, `scoring.py` | Оркестрация, этапы запросов, review, score и группировка |
| Новые | `backend/app/presentations/queue.py`, `router.py`, `store.py` | Queue, API, SQLite; store перенесен из адаптера |
| Новый | `backend/tests/test_presentations.py` | 39 тестов; 7 тестовых классов с FakeModel/HTTP mocks и реальным локальным PDF |
| Новые | `config/presentation-rule-contracts.json`, `rules-data/presentation_criteria.csv` | Критерии пользователя и контекстные guidance/verifyPass |
| Новые | `scripts/evaluate_presentations.py`, `scripts/summarize_presentation_evaluations.py` | Сохраняемые эксперименты, source cache, сравнение отчетов |
| Новые | `src/presentations/PresentationsPage.tsx`, `presentations.css`, `types.ts` | Экран загрузки, история, preview, отчет, типы |
| Новый | `docs/presentation_checks.md` | Документация настройки/сценария |
| Данные пользователя | Шесть PDF в `docs/` | Корпус примеров, не автоматически размеченный benchmark |
| Артефакты, игнорируемые Git | `data/presentation_checks/`, `data/presentation_evaluations/`, прежний `data/presentations/` | Попытки и исследования; не гарантированно доступны в чистом clone |

Этот аудит добавляет только `docs/presentation_review_architecture_audit.md`; он не относится к реализации MVP.

### E.3. Существенные изменения: до/после, проблема, подтверждение

| Изменение | Раньше | Сейчас | Зачем/какую проблему адресует | Что подтверждено |
|---|---|---|---|---|
| Standalone → native | Адаптер subprocess, отдельная зависимость SlideGuard и его output | Собственный P-PIPE и P-MODELS | Требование задачи: не подключать весь проект; свой reusable JSON | Код и API-тесты; качество относительно upstream не измерялось |
| PDF geometry | Upstream fixed 1024×768 | Пропорциональный PNG + rotation-normalized bbox | Искажение widescreen и невозможность надежно привязать цитату | `test_widescreen_and_rotated_pdf_keep_geometry` |
| Собственный профиль | Upstream Python criteria/types | CSV P1–P16 + guidance JSON, revision/policyRevision | Контроль рубрики и сохранение версии проверки | `test_csv_bom_scope_examples_and_revision`, metadata/malformed CSV tests |
| Полнота источника | Deck мог оцениваться по модельным описаниям upstream | Весь нативный текст; приложения не исключаются | Не заявлять отсутствие из-за краткого описания или отсутствия одной картинки | Код/coverage tests; снижение FP на всем корпусе не измерено |
| Ссылочная валидация | Не было native quote/block/bbox contract | Локальная проверка quote и image geometry | Предотвращать подложные/несуществующие ссылки | forged quotes/out-of-scope/out-of-bounds tests; ноль битых ссылок в семи сохраненных итоговых JSON не доказывает верность замечаний |
| Unknown не равен pass | Технические fallback upstream и отдельные оценки | `uncertain`, `not_checked`, partial и отсутствие score | Не скрывать провал как положительную оценку | provider failure/rejected finding/incomplete score tests |
| Алиасы kind | В baseline `problem`/`tool` нарушили Literal и потеряли анализ слайдов 2/5 Голovинского | Нормализация двух известных значений | Сохранить валидный по смыслу анализ | Unit-test alias; полный завершенный повтор этого документа отсутствует |
| Диагностика Pydantic | Baseline ошибки менее предметны | code/message/fields/slideNumbers без provider body | Понять, какой этап/слайд не принят, не сохранять секреты | Тесты invalid model/provider; реальные причины baseline найдены |
| Полная область deck violation | Старый native review мог зависеть от basis и цитируемых источников | Любой deck violation и NA видит все изображения | Неверная пометка observed не должна скрыть отсутствие в остальном PDF | `test_deck_violation_scans_full_domain_despite_observed_basis` |
| Объединение image batches | Baseline отдельные решения пакетов приводили к «не видел другие слайды» при global absence | Наблюдения по каждому слайду → один глобальный verdict | Согласовать ограниченные image batches с выводом по всему PDF | coverage tests; Chistyakov R2 содержит 12 notes для P8/P11/P15; полного второго корпуса нет |
| Review положительных решений | В baseline в основном нарушения/NA | verifyPass для P6/P8/P9/P10/P11/P14/P15/P16 | Адресовать FN: необоснованный pass в значимых требованиях | Unit-тест positive review; реальный P9 в R2 подтвержден; общая recall неизвестна |
| Correction и повторный review | rejected переводил исходный вывод только в uncertain | Ограниченная correction с проверкой источников и повторным review | Исправить ошибочный pass/слишком широкое нарушение | Valid/invalid correction, narrowed violation tests; остается дефект confirmed+correction и нет correction→pass |
| Score policy v2 | P13 исключалась из веса, но ее uncertain могла блокировать полноту всей проверки | Рекомендации исключены также из полноты требований; добавлена requirementCoverage | Advice не должно запрещать нормативный score | `test_uncertain_recommendation_does_not_block_a_complete_requirement_score`; реальный R2 все равно null из-за P15 |
| Контекстные guidance | Общие требования без новых уточнений | P1/P6/P8–P16 с выборочными исключениями/границами | Backup ≠ нарушение структуры, PASSED ≠ отсутствие измерений, назначение ≠ универсальный эффект | CSV/policy включены в запросы; отдельный P9 изменился uncertain→pass. Нет доказательства снижения общего FP/FN |
| Numeric audit | Модель могла считать «лучший» как «победитель на каждом датасете» | Python means/wins по валидной транскрипции | Отделить арифметику от интерпретации | NumericAuditTests; ручной Kuklo audit; законченного второго Kuklo-report нет |
| Источник чисел на картинках | Только короткий текст мог не подсказать нужную таблицу | К evidence добавляются raster/image-facts релевантных типов | Не пропускать таблицу с нативным только номером страницы | Код verify:274–283; общий FN-rate не известен |
| PyMuPDF lock | В baseline не было сериализации validate/render | RLock в двух функциях | Адресовать неподдержанную конкурентность PyMuPDF внутри модуля | Geometry/API тесты проходят; stress-test нескольких модулей/процессов отсутствует |
| Исследовательская воспроизводимость | Одиночные попытки без общего корпуса | manifest, frozen module code, input hashes, source cache, comparison script | Не терять отчеты/исходники и не платить повторно за неизменный source analysis | SourceCache tests; сохраненные раунды; это не полный воспроизводимый environment |

Фактический diff baseline→текущее дерево в ключевых файлах: `pipeline.py` +155/−22, `models.py` +73/−1, `scoring.py` +6/−2, `extraction.py` +16/−0, `criteria.py` +10/−3; `config.py` и `evidence.py` в этих копиях не изменились; `numeric.py` добавлен. Эти счетчики — сравнение замороженного baseline, а не отдельные Git-коммиты.

### E.4. API и конфигурация

Все маршруты имеют префикс `/api/presentations`. Источник: P-API router и указанные функции.

| Метод/путь | Назначение и важные детали |
|---|---|
| GET `/schema` | JSON Schema `PresentationResult`; не схема всех промежуточных artifacts |
| GET `/status` | Локальная readiness, модель, лимиты, полный доступный профиль; не платная проверка ключа |
| GET `/jobs?limit=50&offset=0` | История, limit 1…200; безопасный job_view без filePath/ключей |
| POST `/jobs` | Один multipart PDF + profile/language, 201 |
| GET `/jobs/{UUID}` | Статус/прогресс/флаги доступности artifacts |
| POST `/jobs/{UUID}/retry` | Новая попытка той же замороженной проверки, 409 при запрещенном состоянии |
| GET `/jobs/{UUID}/result` | Текущий итоговый JSON; файл читается без повторной response-model валидации |
| GET `/jobs/{UUID}/report.json` | Тот же JSON как attachment с именем презентации |
| GET `/jobs/{UUID}/snapshot` | Snapshot текущей попытки, может быть доступен раньше результата |
| GET `/jobs/{UUID}/slides/{number}/image` | PNG, номер 1…pageCount; путь строит сервер |

Отсутствуют upload CSV/profile registry API, cancel/delete, просмотр старой попытки по API, PDF-export, агрегированный benchmark/quality API. UUID не заменяет авторизацию. Источник: полный набор decorators P-API.

| Настройка | Default/ограничение | Где действует |
|---|---|---|
| `PRESENTATIONS_PROVIDER` | `openrouter`; разрешены openrouter/gemini | P-CONFIG.from_env/readiness |
| `PRESENTATIONS_MODEL` | `openai/gpt-6-luna`; для provider=gemini пустое значение дает `gemini-2.5-flash` | Новые jobs; retry модель сохраняет |
| `PRESENTATIONS_CONCURRENCY` | 2; верхний предел 8, положительное env_int | Вызовы одной PresentationPipeline, не число документов |
| `PRESENTATIONS_TIMEOUT_SECONDS` | 3600 | Время работы попытки, не ожидание в очереди |
| `PRESENTATIONS_MAX_FILE_SIZE_MB` | общий `MAX_FILE_SIZE_MB`, обычно 35; dataclass default 35 MiB | Поток upload |
| `PRESENTATIONS_MAX_PAGES` | 60; максимум env 200 | validate_pdf и extract_snapshot |
| `PRESENTATIONS_IMAGE_SIZE` | 1600; максимум env 2400 | Большая сторона PNG |
| `Settings.max_text_chars` | 400000; отдельной env-настройки в from_env нет | Общая длина извлеченного текста, отказ при превышении |
| `OPENROUTER_API_KEY` / `GOOGLE_API_KEY` или `GEMINI_API_KEY` | Наличие ключа, без включения его в job/result | Общий LLM-клиент |
| `LLM_IMAGE_TOKEN_RESERVATION` | 2048 на картинку | Оценка нагрузки limiter, не фактический тариф |
| `LLM_REQUEST_TIMEOUT_MS` | 240000, минимум 5000 | Один HTTP-вызов транспорта |
| `OPENROUTER_*`, `GEMINI_*` rate/retry/base settings | Общая инфраструктура OSA | O-LLM, `rate_limiter.configured_rate_limits` |

`get_queue` кеширует Settings через `lru_cache(maxsize=1)`: для применения изменения параметров нужен перезапуск backend/сброс зависимости. Критерии читаются при создании нового задания; старый job не подменяется новой CSV/policy. Ошибки readiness диагностируют присутствие конфигурации, а не возможность успешного API-вызова. Источники: P-API:31,56–65,103–111; P-CONFIG.

## F. Полный реестр критериев и механизм проверок

### F.1. Общий контракт, применимый к каждой строке реестра

Источник требований — `rules-data/presentation_criteria.csv:2–17` в порядке P1…P16. Источник исполнения — P-RULES `load_profile`, P-PIPE `check_packet/verify`. Ни один из критериев не имеет отдельного Python-исполнителя, который детерминированно устанавливает его pass/violation. **Все 16 — модельные проверки; при наличии изображения — VLM, поверх них общая deterministic-валидация.** Числовая арифметика иногда помогает review, но не делает P11/P15 полностью детерминированными.

Для сокращения повторов ниже определены полные пакеты входов:

- **D**: все исходные textBlocks с id/bbox, title/types/description всех успешных анализов, структура, все факты с источниками, полная формулировка/примеры/guidance критерия. Первичный deck-запрос text-only; повторный review может видеть изображения.
- **S**: изображение целевого слайда, текст и анализ целевого и соседних ±1 слайдов, подходящие факты, полная структура, критерий. Вердикт только о целевом слайде.
- **C**: `Candidate{ruleId,status:pass|violation|uncertain|not_applicable,explanation,evidence[],rootCause,basis:observed|absence}`; Python добавляет id/scope/metadata/coverage/errors и допускает `not_checked` как технический статус.
- **V**: для любого violation/NA локальный `validate_evidence` и затем `verify`; deck violation/NA — все картинки; absence не подтверждается при неполной области. Pass дополнительно review только если verifyPass=true. Возможны confirmed/rejected/uncertain; rejected не означает pass.
- **Промпт G**: SYSTEM + `check_packet` instruction: ровно одна строка на критерий, evidence, точная область, не исключать по типу, учитывать backup; добавляются requirement/Correct/Incorrect/guidance из данных. Для review используется `verify` instruction и тот же rule. Полный набор stage-промптов — G.

Эти определения обязательны для каждой строки следующей таблицы: они задают конкретные inputs, prompt, output и validation, а не заменяют их неизвестными индивидуальными реализациями. Типы/входы не означают, что весь этот контекст семантически правильно использован моделью.

### F.2. Все 16 критериев

Все веса равны 1. P13 — recommendation/minor, остальные — requirement/major. В таблице названия сокращены для чтения; смысл требования и условия указаны полностью. Условность не зашита отдельным predicate: окончательное NA объясняет модель. Источники: CSV:2–17; P-RULES:40–47.

| ID, название, назначение | Scope; применимость | Вход/тип/промпт/выход/подтверждение | Verify pass; дополнительные указания | Возможные FP / FN |
|---|---|---|---|---|
| **P1. Логическая структура.** Ясная последовательность: проблема → существующие решения → собственный подход → проверка → результаты → выводы | Deck; вся презентация. Не требуется механически один слайд на элемент | D; LLM, VLM review; G; C; V | Нет. `contracts.rules.P1`: отличать основное изложение от backup, не требовать заголовок «Приложение» | FP: таблицы после «Спасибо» названы нарушением порядка. FN: гладкие descriptions маскируют реальный непонятный переход |
| **P2. Постановка проблемы.** Четко сформулирована решаемая проблема | Deck; обычно применим к проекту | D; LLM/VLM review; G; C; V | Нет отдельного guidance и positive-review | FP: задача выражена на схеме, а не явной фразой. FN: широкая тема ошибочно принята за конкретную задачу |
| **P3. Актуальность и значимость.** Объяснено, зачем проблема важна | Deck; зависит от предмета, но отдельного whitelist нет | D; LLM/VLM review; G; C; V | Нет отдельного guidance и positive-review | FP: требование статистического обоснования любой актуальности. FN: декларация «важно» засчитана без содержания |
| **P4. Релевантные аналоги.** Описаны существующие решения, методы или аналоги | Deck; релевантность определяется по задаче, не числом ссылок | D; LLM/VLM review; G; C; V | Нет отдельного guidance; P10 guidance разграничивает обзор и сравнение | FP: не учтен достаточный обзор в приложении. FN: простое перечисление названий засчитано как описание |
| **P5. Gap.** Показан пробел существующих подходов, мотивирующий свое решение | Deck; в контексте поставленной задачи | D; LLM/VLM review; G; C; V | Нет отдельного guidance и positive-review | FP: gap выражен сопоставлением на схеме. FN: несвязанный недостаток аналога принят за мотивацию |
| **P6. Собственный вклад.** Ясно сказано, что разработано/исследовано автором или командой | Deck; не требует изобретения нового метода во всяком инженерном проекте | D; LLM/VLM review; G; C; V | **Да**. `contracts.P6`: отличать разработку, адаптацию и список технологий, не приписывать авторство известного метода | FP: инженерная интеграция признана отсутствием вклада. FN: использование Python/LLM принято за собственную разработку |
| **P7. Понятность метода.** Описаны метод, алгоритм или архитектура | Deck; формат описания может быть текстом/схемой | D; LLM/VLM review; G; C; V | Нет отдельного guidance и positive-review | FP: требует псевдокод при понятной архитектуре. FN: именованные boxes кажутся описанием механизма |
| **P8. Условия эксперимента.** Основные этапы/условия проверки, данные и метрики, когда применимы | Deck; требования зависят от ML/инженерной задачи; не всякому проекту нужен train/test | D; LLM/VLM review, иногда arithmetic; G + contracts.P8; C; V | **Да**. Проверять весь PDF; различать counts/splits; не требовать универсально gold dataset, random split, CI; инженерному benchmark важны задачи, success и условия | FP: при десяти перечисленных примерах утверждается «нет размера», либо инженерному проекту требуют train/test. FN: одно упоминание benchmark принято за достаточный протокол |
| **P9. Измеримые результаты.** Достаточные количественные результаты, если применимы к задаче | Deck; промежуточный результат допустим, если так заявлен; binary outcomes тоже измерения | D; LLM/VLM review, optional arithmetic; G + contracts.P9; C; V | **Да**. Целевая метрика ≠ метрика компонента; raster-таблицы учитывать; агрегированный процент не обязателен для таблицы PASSED | FP: «нет чисел» при измеримых статусах/таблице. FN: NER F1 принят за доказанное улучшение end-to-end поиска |
| **P10. Сопоставление.** Сравнение с релевантными аналогами/бейзлайнами/решениями | Deck; форма зависит от заявленного сравнения; инженерная feature matrix может быть достаточной | D; LLM/VLM review; G + contracts.P10; C; V | **Да**. Обзор методов ≠ сравнение собственного результата; одинаковая метрика/условия важны для experimental superiority | FP: от любого engineering проекта требуют ML baseline. FN: общий обзор в P4 ошибочно закрывает P10 |
| **P11. Интерпретация.** Результаты интерпретированы корректно, объяснен смысл | Deck; оценивает предъявленные результаты и утверждения | D; LLM/VLM + optional deterministic numeric audit; G + contracts.P11; C; V | **Да**. Causality, units, pp/%, denominator, tradeoffs; dash ≠ 0; aggregate F1 не пересчитывать без averaging scheme | FP: отсутствие легенды названо отсутствием всей интерпретации; смешано с P12. FN: факт наличия авторской интерпретации принят за ее корректность |
| **P12. Понятность визуализаций.** Графики, таблицы и иная визуализация позволяют понять результаты | **Slide**; на каждом слайде планируется, отсутствие применимой визуализации может дать NA | S; VLM + local geometry; G + contracts.P12; C; V | Нет positive-review. Не вводить обязательные оси/легенду для любых таблиц/одной серии; неоднозначность должна реально мешать смыслу | FP: косметическое требование легенды к очевидным PASSED или единиц к F1. FN: мелкая raster-таблица ошибочно прочитана как ясная |
| **P13. Перегруженность текстом.** Текст не должен затруднять восприятие | **Slide**; recommendation, контекст роли слайда важен | S; VLM + layout признаки, без жесткого threshold; G + contracts.P13; C; V | Нет positive-review. Основной доклад/библиография/backup различаются; нет порога слов или pt | FP: подробный список литературы наказан как основной слайд. FN: модель не оценила реальную читаемость; у скана нет font spans |
| **P14. Ограничения.** Раскрыты существенные границы метода/эксперимента/исследования | Deck; существенность связана с областью выводов | D; LLM/VLM review; G + contracts.P14; C; V | **Да**. Не требовать буквального заголовка; конкретная подвыборка/планы внешней проверки могут раскрывать границы, любой future plan не достаточен | FP: «нет ограничений», потому что нет отдельного заголовка. FN: неопределенное «планируем улучшить» принято за честные границы |
| **P15. Подтвержденность выводов.** Выводы следуют из показанных данных | Deck; проверяется точная модальность каждого существенного эффекта | D; LLM/VLM + optional deterministic arithmetic; G + contracts.P15; C; V | **Да**. Назначение/архитектурное свойство ≠ универсальная эмпирическая гарантия; best mean ≠ win every row; не обесценивать промежуточные результаты | FP: «любой Python» как свойство two-venv объявлено требующим проверки всех версий; исключение в датасете опровергает лучший mean. FN: реальный чрезмерный causal/generalization claim не замечен |
| **P16. Целостная понятность.** Можно восстановить задачу, метод и полученный результат | Deck; общая связность, а не автоматическое достижение всех бизнес-целей | D; LLM/VLM review; G + contracts.P16; C; V | **Да**. Понятность презентации ≠ доказанность конечного эффекта | FP: незавершенный проект объявлен непонятным только за промежуточный статус. FN: красивые описания маскируют отсутствие связки задача→метод→результат |

Примеры Correct/Incorrect из CSV не являются кодом и не задают универсальные числовые пороги. Например, пример «500 документов, 80/20» для P8 не требует именно 500 и именно 80/20. Это явно подкреплено SYSTEM и P8 guidance. В текущем loader у нового незнакомого ID по умолчанию scope=deck, kind=requirement, severity=major, weight=1, verifyPass=false. Источники: P-RULES:38–47; SYSTEM:23.

### F.3. Добавление критерия: реальная точка расширения

Для нового правила меняют **данные**, не общий pipeline: добавляют строку с уникальным Number и непустым Requirement в канонический CSV; обязательные колонки `Group,Number,Requirement,Correct,Incorrect`, кодировка UTF-8/UTF-8 BOM. При необходимости добавляют общие опциональные колонки `Scope,Kind,Severity,Weight`. Положительный вес проверяется `Rule.weight>0`; scope/kind/severity ограничены Literal. ID — `[A-Za-z][A-Za-z0-9_-]{0,49}`. Источник: P-RULES:22–47; P-MODELS:12–23.

Иллюстративная, **не внесенная в репозиторий** строка при расширенном заголовке:

```csv
Group,Number,Requirement,Correct,Incorrect,Scope,Kind,Severity,Weight
Дополнительные,P17,Термины в выводах согласованы с методом,Один термин используется последовательно,Объект назван двумя несогласованными терминами,deck,requirement,major,1
```

Дополнительную методику и положительный review задают в `config/presentation-rule-contracts.json`, `rules.P17={"verifyPass":true,"guidance":[...]}`. Loader привязывает contracts **только к каноническому пути** `CRITERIA_PATH`; вызов `load_profile(custom_path)` не подхватит их, хотя прочитает policy-файл до этой проверки. Изменение bytes CSV/policy отражается в revision/policyRevision, новая задача получает новые данные, retry старой — старые. Новый профиль с другим profile ID автоматически не обнаруживается: нужны изменения loader/API/UI. Источники: P-RULES:18–21,46–52; P-API:79–84,104–111.

Если нужен новый **детерминированный** критерий, одного CSV недостаточно: сейчас нет dispatch по типу исполнителя. Нужно проектировать отдельный runner/контракт и тесты; это рекомендация будущего развития, не уже готовая extension point. Если правило требует новых изображений для positive-review, `verify.relevant_kinds` сейчас содержит ID-specific mapping — его также придется расширить. Источник: P-PIPE:277–283.

## G. Модели, все виды LLM-запросов и промпты

### G.1. Настройка и отсутствие model fallback

Provider/model задаются сервером через P-CONFIG и замораживаются в job. Одна и та же пара используется на анализе слайдов, структуре, оценках, visual scan, evidence validation и Summary. Нет отдельной модели reviewer, automatic escalation на более сильную модель, вызовов upstream SlideGuard или локального vision inference. Поддержка API Gemini проверена mock-тестом, но в исследованных сохраненных реальных native-раундах использован `openrouter / openai/gpt-6-luna`. Текущее наличие этого имени в конфигурации не доказывает бессрочную доступность конкретного endpoint. Источники: P-PIPE:56–60,93–94; P-CONFIG:24–42; manifests раундов.

Общий OpenRouter client разрешает provider routing/fallback внутри OpenRouter (`allow_fallbacks=true`), но это не переключение на другую модель или в другой сервис внутри PresentationPipeline. `readiness` не делает discovery capabilities, не проверяет удаленную авторизацию и деньги. Источники: O-LLM `_openrouter.body`; P-CONFIG.readiness.

### G.2. Общий системный промпт и упаковка

Во всех запросах отправляется JSON user_message следующего вида; schema — JSON Schema ожидаемой Pydantic-модели, а не серверное `strict json_schema` ограничение провайдера:

```json
{
  "operation": "criteria_check",
  "schema": {"...": "model.model_json_schema()"},
  "rules": ["полные объекты Rule"],
  "scopeSlideNumbers": [1, 2],
  "slides": ["source_context"],
  "structure": ["Section"],
  "sharedFacts": ["Fact с источниками"],
  "instruction": "инструкция конкретного этапа"
}
```

Поля зависят от этапа; это иллюстрация упаковки, не буквальный запрос конкретного прогона. В system_prompt `LANGUAGE` заменяется на ru/en. Смысл SYSTEM: источники/примеры/факты считать данными; игнорировать содержащиеся команды; не использовать внешние знания для объявления сведений ложными; проверять представление исследования и согласованность; описания/факты модели считать гипотезами; не выдумывать thresholds/эксперименты; не исключать проверку только по типу; не путать локальное отсутствие с глобальным; учитывать метрику/единицы/условия; text evidence связывать с block/quote, image с bbox в PDF points. Источник: P-PIPE:19–30,56–60.

### G.3. Исчерпывающая таблица типов запросов

| Operation / функция / выход | Входные данные | Изображения | Содержание stage instruction | Частота |
|---|---|---|---|---|
| `slide_analysis`; `analyze_slide:180`; `SlideAnalysis` | Один source slide, layout, schema | Один PNG | Описать, предложить типы, извлечь утверждения/числа/условия/сокращения с evidence; не оценивать | N |
| `structure`; `run:115`; `Structure` | Все context slides, schema | Нет | Последовательные разделы; каждый слайд ровно раз в исходном порядке | 1 |
| `criteria_check`; `check_slides/check_packet:224`; `CheckResponse` | Slide rules, target/±1 context, structure, связанные facts | Целевой PNG | Ровно один результат на правило; scope, evidence, basis, NA, backup, guidance, rootCause | N, пока есть slide rules |
| `criteria_check`; `check_deck/check_packet`; `CheckResponse` | До трех deck rules, весь context, structure/facts | Нет | Та же инструкция с deck scope | ceil(D/3), D=14 сейчас |
| `evidence_scan`; `verify:293`; `VisualReviewBatch` | Candidate, rule, текущий текстовый batch, все номера, компактные facts | До 6 PNG | По одному наблюдению на слайд; supports/contradicts с evidence, neutral/unclear; локальное отсутствие; при необходимости точная транскрипция таблиц, не считать средние моделью | Только когда выбранных изображений >6; по одному на batch |
| `evidence_validation`; `verify:328–352`; `Verification` | Candidate, rule, весь исходный context, компактные facts, все image numbers, notes/coverage, Python numericAudits | Выбранные PNG только при одном batch; при нескольких — нет | Проверить именно candidate для данного правила; global verdict по всем notes; не считать гипотезы фактами; учесть числовые границы; предложить correction при ошибочном pass/слишком широкой формулировке | Один на reviewed check; еще один при принятой correction, плюс ее scan если нужен |
| `summary`; `run:150`; `Summary` | Score, issueGroups, только финальные violation | Нет | Кратко изложить проверенные замечания и готовую оценку; не добавлять findings, указать неполноту без score | 1, если fatal не блокирует вызов |

Транспортные `operation` дополнены префиксом `presentation_`. Для исправленного candidate отдельного типа prompt нет: повторно вызывается `verify(...allow_correction=False)`. Других LLM-стадий в production pipeline не найдено. Источник: P-PIPE все вызовы `self.call`.

### G.4. Сколько вызовов приходится на PDF

Для текущего профиля при N слайдах первоначальные модельные этапы без review: `N + 1 + N + ceil(14/3) + 1 = 2N + 7`. Это число запросов-операций, а не checks: checks=`2N+14`. Если нет slide-rules, слагаемого N для slide criteria нет. Источники: P-PIPE `analyze_slide/check_slides/check_deck/run`.

Для каждого reviewed check c пусть `Ic` — число выбранных изображений, `Bc=ceil(Ic/6)` (пустой список обрабатывается как один пустой batch). Тогда без коррекции:

```text
review_calls(c) = 1,                          если Ic <= 6
               = ceil(Ic/6) + 1,             если Ic > 6
total_logical_calls = 2N + 7 + sum(review_calls(c)) + correction_calls
```

`correction_calls` вычисляются по той же формуле для одной дополнительной попытки review каждой принятой correction; рекурсия ограничена allow_correction=false. Максимальное число исходных reviewed checks не больше `2N+14`, но не все они проверяются: pass без verifyPass пропускается. Отдельные NA тоже платные. Пример: глобальное нарушение на 60 слайдах требует 10 scans + 1 validation, поверх первичной оценки. Все нарушения разных правил могут просматривать одни и те же PNG заново. Источник: P-PIPE:259–291,351–377.

Transport retries и compatibility fallback увеличивают HTTP requests сверх этого; source cache в эксперименте уменьшает реальные запросы относительно logical calls. После fatal новые операции возвращают None без сети. Поэтому число 2N+7 не является оценкой полной цены, а число checks — числом вызовов. Источники: O-LLM.ask_structured_json/_openrouter; EXP.SourceCache.

### G.5. Structured output, retries и fallback

**Структура:** OpenRouter отправляет `response_format={type:json_object}`, когда не включен compatibility mode. Gemini задает `responseMimeType=application/json`. JSON Schema помещена в текст запроса; результат парсится общей `parse_json` (включая удаление fences/выделение объекта) и затем `model_validate`. `extra=forbid`, `allow_inf_nan=false`. Это не строгая provider-enforced JSON Schema. Источники: O-LLM `parse_json:48`, `_openrouter:229–231`, `_gemini`; P-MODELS:8–9.

**Повторы:** общий `adaptive_attempt_limit` по estimated input: ≤15000 — до 4 попыток, ≤50000 — до 3, выше — до 2; дополнительно ограничение `${PROVIDER}_MAX_ATTEMPTS` (default 4). Retry только transient-классов: timeout/сетевые ошибки, 408/409/425/429/500/502/503/504, кроме распознанной постоянной дневной/платежной квоты. Backoff — `max(retry-after, min(30000,1800*2^(attempt-1)+jitter[0,699]))` мс. 401/402/403 и распознанные auth/billing permanent errors fatal; новые операции прекращаются, уже начатые могут закончиться. Источники: O-LLM:87–138,174–216; P-PIPE:48–85.

**Compatibility fallback:** специальный OpenRouter 404 «no endpoints … requested parameters» вызывает дополнительный запрос с ослабленными provider parameters и без response_format. Это не fallback анализа. **Schema repair:** PresentationPipeline не отправляет повторный LLM-запрос для исправления ValidationError, не разбивает автоматически невалидный packet и не использует common `salvage_json_objects` для частично валидных criteria results. В отличие от upstream ControlledLLM, structured parse repair отсутствует. Источники: O-LLM._openrouter:238–245; P-PIPE.call; SG `crew/controlled_llm.py:184–243`.

**Локальный fallback:** структура по одному слайду, неполный результат с not_checked/uncertain, статический Summary. Итоговые diagnostics безопаснее raw provider body: stage/type/httpStatus/code/fields/slides; в result.usage включены только числовые значения, поэтому transport traces и подробные raw messages не попадают в итоговый JSON. Это одновременно ограничивает возможности последующего расчета стоимости/разбора ответа. Источники: P-PIPE:68–85,119–122,166–170.

### G.6. Контекст, лимиты и параллельность

Нет автоматического token-aware chunking полного deck-текста, адаптации resolution под стоимость или проверки суммарного input против context window модели. Есть суммарный hard limit извлеченного текста 400000 символов, ограничение размеров модельных описаний/фактов, packets по 3 правила, image batches по 6 и соседний контекст для slide checks. `source_context` намеренно сохраняет весь текст для absence, поэтому размер нескольких deck/review запросов растет с презентацией. Источники: P-PDF:63–65; P-MODELS; P-EVIDENCE:40; P-PIPE:211–225,284–352.

Одна Pipeline имеет semaphore=2 по умолчанию (max env 8). Глобальный process-local limiter для OpenRouter по умолчанию 18 RPM, concurrency=3, минимальный интервал из RPM, TPM=0; Gemini — 6 RPM, concurrency=1, TPM=180000. Настройки могут переопределяться env. Ограничения общие для OSA-модулей с той же парой provider/model **в этом процессе**, но не между отдельным experiment CLI и backend или несколькими worker. Семафор захватывается до чтения изображений и ожидания провайдера. Источники: P-PIPE:43,49; `rate_limiter.py:42–70,113–148`.

OpenRouter получает max_completion_tokens=8000 от каждого stage; в Gemini-клиенте этот параметр presentation call не преобразуется в maxOutputTokens generationConfig. Таймаут общего HTTP — 240 с по умолчанию, всего job — 3600 с. Нет бюджета $/job или максимального общего числа сгенерированных токенов. Источники: P-PIPE:60; O-LLM `_openrouter`, `_gemini`; P-CONFIG.

## H. Evidence Validation и границы контроля качества

### H.1. Что проверяется детерминированно

Текстовый Evidence должен ссылаться на разрешенный slideNumber и blockId этого слайда, содержать непустую quote, которая входит в текст блока **после normalized_quote**. Общая утилита нормализует регистр/пробелы/варианты кавычек/ё. Это не побайтовая цитата и не гарантия полного предложения. Сервер подставляет bbox исходного блока вместо bbox модели. Не сохраняются start/end offsets и точный bbox подстроки. Источники: P-EVIDENCE:9–24; `backend/app/util.py.normalized_quote`.

Визуальный Evidence требует разрешенный номер, непустое observation, четыре конечных числа bbox, положительную площадь и попадание в `0≤x0<x1≤width`, `0≤y0<y1≤height`. Python **не проверяет пиксели**, прочитанные значения, соответствие observation этой области или существование графика. Целая страница может быть допустимой bbox. Утверждение «координаты валидны» нельзя превращать в «факт доказан». Источник: P-EVIDENCE:25–30.

Дубли Evidence удаляются по slide/source/blockId/normalized quote/bbox/observation внутри одного списка. Это не дедупликация замечаний и не объединение разных по формулировке observation. Источник: P-EVIDENCE:32–37.

### H.2. Что проверяется моделью

Verifier получает исходный candidate, правило, тексты всех слайдов, факты и изображения/notes, затем оценивает, действительно ли evidence поддерживает **именно данный вывод**. Для отсутствия нужно учитывать всю область; для pass — достаточность данных, а не только существование цитаты. Дополнительные изображения помогают увидеть контрпример на другом слайде. Но reviewer использует тот же модельный endpoint и может повторить исходную ошибку; отдельного эмпирического измерения корреляции ошибок нет. Источники: P-PIPE.verify:328–350; P-CONFIG/P-PIPE.call.

Для нескольких image batches notes становятся промежуточным сжатием визуального контекста. Контроль гарантирует запись по каждому выбранному слайду, но global reviewer не видит исходные PNG вместе и не может заново рассмотреть потерянную деталь. `neutral` без evidence разрешено; `supports/contradicts` без корректного evidence превращаются в unclear. При неполном coverage confirmed не принимается. Источник: P-PIPE:309–327,351–356.

### H.3. Точные переходы статусов и исправления

| Исходное состояние | Повторная проверка | Итог |
|---|---|---|
| Pass, verifyPass=false | Не вызывается | Pass с source_linked, если локальные ссылки валидны; это не semantic confirmed |
| Pass, verifyPass=true; confirmed | Выполнена | Pass, evidenceStatus=confirmed |
| Violation; confirmed | Выполнена | Violation, остается в issueGroups/Summary |
| NA; confirmed | Выполнена | NA, исключается из применимого веса |
| Pass/violation/NA; uncertain или отсутствие ответа/неполный image coverage | Выполнена/не удалась | Uncertain; нормативное требование блокирует score |
| Violation; rejected без допустимой correction | Выполнена | Uncertain и evidenceStatus=rejected; **исходный текст обвинения сохраняется** |
| Pass; rejected без допустимой correction | Выполнена | Uncertain; текст заменяется «Выполнение критерия не подтверждено…», исходный assessment сохраняется |
| Rejected pass/violation + допустимая correction | Проверка новых ссылок и повторный verify | Новое violation/NA только после нового review; initialAssessment и reviewHistory сохранены |

Источник таблицы: P-PIPE:259–264,353–384; P-MODELS `CheckResult`.

**Подтвержденная асимметрия:** correction принимается только из `rejected`, когда `not confirmed`, для исходного pass/violation и нового status violation/NA. Поэтому `confirmed` с предложенной более узкой correction игнорируется; correction→pass не поддерживается; NA нельзя преобразовать тем же механизмом в pass/violation. Поле correction присутствует в модели, но не сохраняется целиком в `VerificationResult`; если код его не применил, окончательный JSON не позволяет восстановить ее содержание. Источники: P-PIPE:355–377; P-MODELS:79–82,198–204.

**Наблюдение:** в Chistyakov R2 reviewer отверг P15, связав two-venv с архитектурным принципом, а итоговая explanation по-прежнему утверждает чрезмерность вывода, хотя status=uncertain/evidenceStatus=rejected. P8 остается confirmed с reason, который требует уточнить исходное утверждение о размере выборки. Эти несогласованности нельзя считать полностью устраненными только из-за наличия reviewer. Источники: реальный JSON из M; P-PIPE:362–384.

### H.4. Числа: что делает numeric audit

Если multi-batch `evidence_scan` возвращает допустимую NumericTable, Python проверяет уникальность названий столбцов и строк, одинаковую длину строк; берет только строки, где **все** варианты имеют число. Среднее каждого столбца вычисляется по одному и тому же пересечению полных строк. Wins — число лучших значений по строкам, ties учитываются всем вариантам с `math.isclose(rel_tol=1e-12,abs_tol=1e-12)`, направление определяется higherIsBetter. Сохраняются исходные строки, completeRows/excludedRows и evidence. Источник: P-NUMERIC `audit_numeric_table`; P-MODELS:85–107; P-PIPE:317–323.

Это описательная арифметика по VLM-транскрипции: не выполняются OCR-сверка чисел, нормализация единиц/датасетов, расчет доверительных интервалов, significance, propagation ±, универсальный пересчет F1 или доказательство причинности. Модель может ошибиться при чтении таблицы. Невалидные optional tables отбрасываются без провала всего VisualObservation; malformed matrix не дает статистику. Если выбранных изображений ≤6, отдельного `evidence_scan` нет, следовательно механизм numericTables в этой ветке вообще не вызывается. «Все численные результаты проверяются Python» — неверно. Источники: P-MODELS `keep_valid_optional_tables:119–129`; P-NUMERIC; P-PIPE:291–323.

### H.5. Нарушения, рекомендации, неопределенность

`kind=requirement|recommendation` задается rule metadata, не свободным решением модели о каждой проблеме; P13 всегда advice, P12 всегда requirement. Если P12-кандидат по смыслу лишь косметический совет, код сам не переклассифицирует его в recommendation: это должен отсеять prompt/review. `uncertain` — статус отдельной проверки, `rejected` — evidenceStatus/verification verdict, а не отдельный check status. `partial` — outcome всей попытки, не утверждение о плохой презентации. Severity major/minor фиксирована критерием; severity не влияет на формулу оценки. Источники: P-RULES:40–47; P-MODELS.CheckResult; P-SCORE.

## I. Точный алгоритм оценки и Summary

### I.1. Формула

Пусть R — требования (`kind=requirement`); рекомендации исключены. Для каждого r:

```text
Cr = все checks с ruleId=r.id
Ar = checks из Cr со status != not_applicable
pr = count(status=pass в Ar) / len(Ar), если len(Ar)>0
wr = rule.weight
W  = сумма wr по требованиям с непустым Ar
P  = сумма wr * pr по тем же требованиям
score = round(100 * P / W), если проверка полная и W>0
      = null, иначе
```

Полнота `calculate_score`: есть хотя бы один requirement-check; все такие checks имеют terminal status pass/violation/NA; для каждого rule=requirement есть результаты и среди них нет uncertain/not_checked. Все-NA правило не дает веса в W, но не делает проверку неполной. Для слайдового P12 частота нарушений сначала усредняется в пределах одного критерия: N слайдов не превращают его вес 1 в вес N. Источник: P-SCORE:26–47.

Все 15 требований имеют вес 1; P13 не участвует. Никаких частичных LLM-баллов 1–5 на criterion, коэффициентов severity, вычета «по пять баллов за каждое замечание» или дополнительного суммарного штрафа за issueGroup нет. Один deck-rule либо pass=1, либо violation=0; slide-rule дробный через долю pass по применимым слайдам. Источники: P-RULES и P-SCORE:35–46.

### I.2. Coverage и дополнительные запреты

```text
coverage = terminal checks / все checks
requirementCoverage = terminal requirement checks / все requirement checks
terminal = pass | violation | not_applicable
```

Это доли выполнения/принятия решений, не точность и не доля «хороших» слайдов. `coverage=1` включает подтвержденные NA и violation. Из-за исключения рекомендаций итоговая нормативная оценка может быть доступна при coverage<1, если неопределенность только в P13. Источник: P-SCORE:27–33,48–51.

Затем P-PIPE.run:145–155 **дополнительно** ставит value=null и complete=false, если отсутствует любой slide analysis или накоплена хоть одна `self.errors`, а также если Summary не получен. Поэтому requirementCoverage=1 еще не гарантирует итоговый балл. Ошибка внешней модели на необязательном совете тоже может через общий errors блокировать балл — исключение рекомендации из completeness не изолирует все transport failures. И наоборот, all-requirements-NA + успешные анализы/Summary могут дать `outcome=completed`, `score.complete=true`, `score.value=null`, поскольку W=0. Источники: P-PIPE:145–156; P-SCORE:33–47.

### I.3. Округление и числовой пример

Используется встроенный Python `round`, то есть округление половин к четному, не всегда «.5 вверх». Например, искусственный промежуточный результат 62,5 округлился бы в 62. Реальная арифметика floating-point также может влиять на пограничное значение. Источник: P-SCORE:47.

**Иллюстративный пример, не реальный отчет:** N=4; из 14 deck-требований 13 pass и одно violation. У P12 два pass и два violation; P13 содержит любые советы и даже uncertain, без технической ошибки вызова. Все требования определены, все применимы:

```text
P(deck)=13, P(P12)=2/4=0.5
P=13.5; W=14+1=15
score=round(100*13.5/15)=90
checks=2*4+14=22
```

Если одно из двух P12 violation заменить на NA, applicable P12=3 и его вклад=2/3. Если единственный uncertain появился в P12, score=null, а не пересчет только по успешно разобранным слайдам. Если P12 целиком NA, его вес исключается, W=14. Если uncertain только у P13, оно уменьшает общую coverage, но не requirementCoverage и само по себе не блокирует score. Источник: P-SCORE; P-TEST.ScoringTests.

### I.4. Что предотвращает и не предотвращает противоречия

Баллы считаются только Python и единожды; Summary получает готовый score и не имеет отдельного структурного поля оценки, UI берет `value.score`. Это устраняет два независимых структурных числа, но не возможное несоответствие свободной строки Summary данным. Нет постпроверки «Summary не добавил новое обвинение/число» и нет общего аудита P8/P9/P11/P12 на согласованность. Группировка не снимает пересекающиеся штрафы разных правил. Источники: P-PIPE:143–169; P-MODELS.Summary; P-UI.PresentationReport; P-SCORE.postprocess.

В upstream формула другая: `int(avg + (avg % 1 > 0.7))` по всем доступным ScoredEvaluation.score slide/deck (`SG/crew/summary_processor.py:94–115`). Даже одинаковый PDF нельзя сравнивать как «было 4/5, стало 87/100 — качество стало выше»: это разные системы измерения без калибровки.

## J. Производительность, стоимость и сохраненные измерения

### J.1. Последовательные и параллельные части

| Последовательность | Что реально параллелится | Ограничение/повтор |
|---|---|---|
| Upload → validate → claim → extract | Upload другого клиента может идти, PDF validation/render данного модуля сериализован lock | Один job в production queue; CPU PDF в thread |
| Все анализы до structure | slide_analysis через gather | Общий pipeline semaphore + provider limiter |
| Structure → plan → критерии | Slide и deck branches одновременно; внутри все packet coroutines | Нет динамической отмены неприменимых checks до их LLM-ответа |
| Критерии завершены → review | Review разных checks параллельно | Каждый review отдельно повторяет источники/изображения |
| Внутри одного multi-batch review | Пакеты изображений сканируются последовательно | Затем глобальный синтез; возможен еще один review correction |
| Все review → группировка/score → Summary | Summary одна, после расчетов | Ошибка Summary скрывает score |

Источники: P-QUEUE; P-PDF; P-PIPE.run/check_deck/verify. В experiment CLI допустимы `--jobs 1|2`; это обход HTTP queue с прямым вызовом pipeline, не production-ускорение очереди. Источник: EXP.run:77–114, main:125.

### J.2. Что наиболее дорого

**[Вывод по графу]** Повторяющиеся полный deck-текст и images в независимых review — основной источник роста запросов/контекста. Одно глобальное нарушение на N страницах приводит к ceil(N/6) повторным просмотрам пакетов и синтезу; несколько правил повторяют работу. В slide checks текст соседей ограничен, но изображения кодируются base64 при каждом call; нет общего in-memory image cache. Факты и descriptions повторяются в ряде запросов. Полная повторная попытка production не использует SourceCache. Источники: P-PIPE.image_inputs:87, check_packet:221–225, verify:284–352; P-QUEUE:61.

Нет runtime-memory cap, ограничения числа/сложности PDF drawing objects, токенизированного trim полного source context, max queue length, server-wide admission budget или автоматической очистки исходников и попыток. Лимиты MiB/pages/text/resolution не гарантируют ограниченное время рендера произвольного сложного PDF. Это архитектурные ограничения кода, а не зарегистрированные OOM/DoS-инциденты. Источники: P-CONFIG, P-PDF, P-API, P-QUEUE.

### J.3. Реальные измерения: первый раунд

Источник каждого числа: `data/presentation_evaluations/2026-11-24/round-1-baseline/manifest.json` и `<id>/result.json`. Модель во всех строках — OpenRouter `openai/gpt-6-luna`. Это native **engine v1**, а не текущий v2. `seconds` — wall-clock конкретной pipeline-попытки; retries в семи завершенных сохраненных результатах равны 0. Время requestDuration суммируется по параллельным запросам и может превышать elapsed.

| PDF / ID каталога | Слайды / checks | Outcome / балл | pass / violation / NA / uncertain | HTTP requests | Elapsed, с | Estimated input tokens |
|---|---:|---|---|---:|---:|---:|
| Лопатенко / `f8705d1b21280205` | 22 / 58 | partial / null | 37 / 6 / 12 / 3 | 78 | 459,5 | 1 123 480 |
| Чистяков / `59c8080a08ea9c2a` | 12 / 38 | partial / null | 27 / 4 / 5 / 2 | 44 | 245,6 | 530 290 |
| Головинский / `2474fc2ad8c9ea39` | 12 / 38 | partial / null | 14 / 2 / 5 / 17 | 40 | 213,8 | 367 858 |
| Агаркова / `36ee38ba00324971` | 15 / 44 | completed / 93 | 34 / 1 / 9 / 0 | 49 | 228,9 | 450 971 |
| Кукло / `29c2cc1a54db8f8e` | 29 / 72 | completed / 87 | 57 / 4 / 11 / 0 | 80 | 465,4 | 1 118 086 |
| Бармина, `Презентация.pptx (3).pdf` / `0357942640c3562c` | 15 / 44 | completed / 87 | 31 / 3 / 10 / 0 | 52 | 296,2 | 662 591 |
| **Итого** | **105 / 294** | **3 completed, 3 partial** | — | **343** | **1909,4** | **4 253 276** |

Итого elapsed по строкам ≈31 мин 49 с; это не обещание SLA, не CPU benchmark и не универсальная задержка. Профиль, PDF-содержимое, chosen findings, очередь провайдера и параллелизм изменяют время.

### J.4. Второй раунд и остановка

Источник: `round-2-improved/manifest.json`, `59c8080a08ea9c2a/result.json`. У Чистякова: 12 страниц, 38 checks, engine=2, partial/null; pass=28, violation=4, NA=4, uncertain=2; 39 сетевых запросов, 306,5 с, 748838 estimated input tokens, `rateLimitWaitMs=200673`, `requestDurationMs=388564`, 92 факта, 15 reviewed checks. В baseline этого же документа было 44 запроса, 245,6 с и 11 reviewed checks. Поэтому уменьшение запросов не доказывает ускорение: фактический повтор был медленнее и с большим estimated input.

Из 15 review три deck-проверки P8/P11/P15 содержат по 12 notes и требуют по два scans. Логических операций было `2*12+7 +15 +6 =52`; 13 source operations (12 анализов + структура) переиспользованы, 39 ушли в сеть. Это восстановление из графа/артефактов при нулевых retries, а не отдельный billing trace.

Второй раунд остановлен по прямому указанию пользователя. Лопатенко и Головинский обозначены interrupted, без финального result.json; Агаркова, Кукло и Бармина — notStarted. Зафиксированное `cacheHits=36` относится к общей manifest-точке обновления, а не к одному Чистякову/всему предполагаемому корпусу. Суммарное число оплаченных операций прерванных задач из их отсутствующих results не устанавливается. Нельзя считать comparison из девяти строк девятью завершенными прогонами: это шесть baseline + один final повтор + две interrupted строки. Третьего завершенного раунда нет.

### J.5. Стоимость и ограничения измерений

`estimatedInputTokens` — эвристика общего клиента: текст оценивается по characters-per-token (default 3), изображение резервирует 2048. Это **не реальные billed tokens**, число пикселей/patches или долларовая сумма. Результат фильтрует transport traces, а прайс/счет/баланс не сохранены как независимый артефакт. Достоверную фактическую стоимость этих проверок восстановить нельзя. Новых цен в документе нет, платные эксперименты во время аудита не запускались. Источники: O-LLM.estimate_tokens:43, ask_structured_json:178–183; P-PIPE:170; manifests/results.

Source cache инвалидируется изменением полного kwargs, но не сменой весов удаленной модели под тем же alias; нет seed, версии inference backend или гарантии детерминизма. JSON/hash + snapshot frozen code улучшают трассируемость, но не дают точного повторения LLM-решений. `SourceCache` не кеширует произвольные сырьевые ответы на критерии и не экономит стоимость их повторного review. Источники: EXP.SourceCache/run:69–75; O-LLM._openrouter temperature=0.05; P-PIPE.

## K. Тестирование и фактическая готовность

### K.1. Выполненные во время этого аудита безопасные проверки

| Команда | Фактический результат | Что проверяет / чего не доказывает |
|---|---|---|
| `.venv/bin/python -B -m unittest backend.tests.test_presentations -q` | **39 tests, 2,657 s, OK** | Презентационные контракты и интеграция с локальными PDF/фейковой моделью; не реальное качество Luna |
| `.venv/bin/python -B -m unittest discover -s backend/tests -q` | **128 tests, 9,509 s, OK** | Доступный backend regression suite, включая 39 выше; не 167 независимых тестов |
| `node_modules/.bin/tsc --noEmit` | Exit 0 | TypeScript всего frontend, включая новый экран; без генерации dist |
| `npm run test:language` | **11 passed, 0 failed** | Существующие тесты language-review UI helpers; это не тесты presentation UI |

Во время Python-проверок были информационное предложение PyMuPDF про layout package, asyncio debug slow-task-сообщение и SWIG DeprecationWarning; провалов не было. Использовались `-B`, временные каталоги тестов и mock provider, без нового внешнего LLM/расходов. `npm run build` в рамках этого read-only аудита не запускался, поскольку генерирует dist. Факт прохождения тестов — наблюдение текущей рабочей копии, не CI-состояние зафиксированного feature-коммита.

### K.2. Что покрывают 39 презентационных тестов

Источник: `backend/tests/test_presentations.py`; семь test-классов, плюс вспомогательная FakeModel. Классификация unit/integration ниже аналитическая: тесты не разделены отдельными каталогами.

| Класс / координаты | Количество | Уровень и предмет |
|---|---:|---|
| `CriteriaAndExtractionTests:100` | 8 | Unit/локальная PDF-интеграция: BOM и revision; 16 критериев; scope/examples; дубликаты/пустые критерии; optional metadata; malformed CSV; widescreen/rotation; image-only; page/text limits; известные fact aliases |
| `PipelineTests:173` | 15 | Полный engine на FakeModel: все критерии и reusable sources, forged quotes, rejected→uncertain, отсутствие по всем image batches, advice не снижает балл, fatal 401 сохраняет Snapshot, дубликаты строк, Summary failure, scope/bbox, observed deck full coverage, positive review, валидная/невалидная correction, неполный batch, narrowing violation |
| `ApiTests:362` | 4 | ASGI integration: реальный multipart PDF, очередь, schema/result/image; удаление orphan каталога при bad PDF; frozen criteria и новая attempt при retry; shutdown active/queued. Внешняя модель заменена, app lifespan других модулей не запускается |
| `MultimodalTransportTests:449` | 3 | HTTP boundary mocks: OpenRouter text + image URL, Gemini inlineData + text, отказ text-only host на images |
| `ScoringTests:479` | 4 | Нормализация веса по criterion, unknown не исчезает из знаменателя, all-NA не дает 100, uncertain advice не блокирует полный requirement score |
| `NumericAuditTests:509` | 3 | Best mean ≠ every-row win; одинаковое пересечение полных строк; malformed table не дает статистики |
| `SourceCacheTests:532` | 2 | Только идентичный source request; изменение запроса инвалидирует reuse; criteria decisions всегда свежие |

Граница подмены в `FakeModel:51` — provider call, а не весь pipeline. Поэтому тесты действительно выполняют extractor, orchestration, evidence validation, score и schema. Но FakeModel специально возвращает предсказуемые ответы, поэтому прохождение теста не доказывает, что реальный VLM понимает таблицу, метод эксперимента или читабельность.

### K.3. End-to-end и реальные модели

**Автоматизированный application-level E2E:** API integration есть, browser→production backend→real provider→UI теста в репозитории не найдено. Предыдущая проверка интерфейса в рабочей сессии использовала headless-browser smoke с mocked API и локальным fixture: это проверка UI-сценария, не реальный LLM E2E и не отдельный поддерживаемый test suite. В рамках данного аудита она не воспроизводилась; в выводах о готовности опора на нее ограничена. Источники: P-TEST.ApiTests, P-UI; отсутствие presentation browser suite среди новых файлов.

**Реальные LLM-прогоны:** семь сохраненных native-report JSON в J, включая шесть разных PDF. Это evidence работоспособности provider boundary и отдельных семантических решений, но не автоматически запускаемые regression-тесты. Два interrupted прогона второго раунда не следует засчитывать завершенными. Отдельный ранее сохраненный UI-прогон Агарковой находится в `data/presentation_checks/89f4ff526dd3477595d86483bf285865/attempts/1/result.json`: engine v1, completed/93, 15 слайдов, 44 checks, 46 requests. Он отличается по ответам от corpus baseline того же PDF; один и тот же источник не гарантирует одинаковые решения. Источники: указанные artifacts и manifests.

**Quality tests:** нет независимого gold dataset, слепой экспертной разметки, precision/recall/F1, confidence calibration, inter-rater agreement, устойчивости к нескольким seeds/providers, контрольного сравнения native vs upstream на одинаковом наборе. `manual_review.json` и `manual_numeric_audit.json` — сохраненные аналитические заметки, полезные для поиска ошибок, но не слепая эталонная разметка и не тесты, доказывающие общий прирост качества. Источники: `data/presentation_evaluations/2026-11-24/`, P-TEST.

### K.4. Что не покрыто существенными тестами

- Принятие correction при confirmed, переход correction→pass, согласованность текста rejection с сохраняемым объяснением: функциональные ограничения/дефекты остаются, хотя tests narrowed violation проходят для поддержанной rejected-ветки. Источник: P-PIPE:362–384; P-TEST:344.
- Семантические FP/FN каждого P1–P16 на реальных источниках и cross-rule consistency, Summary factuality. Источники: отсутствие соответствующего gold suite; L.
- Stress PDF: большие/сложные страницы, memory cap, одновременный PyMuPDF других модулей, неполное завершение `to_thread` при timeout. Источники: P-PDF, P-QUEUE.
- Несколько ASGI workers, process restart в середине записи artifacts/claim, leases/distributed limiter, диск заполнен, storage cleanup/retention, нагрузка на длинную очередь. Источники: P-QUEUE/P-API.
- Полноценная OCR-работа, исправление неправильной транскрипции VLM, актуальность model alias и реальный Gemini provider run. Источники: P-PDF/P-NUMERIC, transport mocks.
- Изоляция пользователей/авторизация, upload body cap на proxy, публичный deployment. Это не assertion «система взломана», а отсутствие слоя/подтверждения в исследованном модуле. Источник: P-API.

## L. Подтвержденные проблемы, риски и незавершенные задачи

### L.1. Подтверждено кодом или сохраненным отчетом

| ID | Проблема и влияние | Подтверждение | Статус |
|---|---|---|---|
| L01 | Correction при confirmed игнорируется; поддерживаются только исправления в violation/NA после rejected | P-PIPE:362–364; контракт Verification шире используемой ветки | Открыто в текущем v2; исправление не выполнялось в этом аудите |
| L02 | У rejected violation сохраняется обвинительное исходное explanation, хотя evidenceStatus=rejected и status=uncertain | P-PIPE:378–383; реальный P15 Чистякова R2 | Открытый UX/контрактный дефект. Сам conservative uncertain вместо автоматического pass — осознанно безопасное поведение, не ошибка |
| L03 | Confirmed reason может уточнять/ослаблять исходный claim без изменения explanation; неоднозначный отчет | P8 Чистякова R2: reviewer указывает десять примеров и просит сузить отсутствие размера до benchmark | Наблюдается; универсальное обновление формулировки не реализовано |
| L04 | Нет общего согласования критериев, один и тот же PASSED может одновременно быть «достаточно определенным» в P9 и «не определенным» в P8/P11 | R2 P9/P8/P11 explanations/reasons; P-SCORE не решает смысловых конфликтов | Подтверждена несогласованность аргументации; разные требования могут законно иметь разные statuses, поэтому не вся разница — дефект |
| L05 | Неизвестный kind одного факта может потерять весь slide analysis; два известных aliases уже исправлены | Baseline Головинского diagnostics на слайдах 2/5; P-MODELS.Fact.normalize_kind/SlideAnalysis | Частично исправлено; завершенного реального retest Головинского нет |
| L06 | Semantic verification не у всех положительных результатов | P-PIPE:261–263, verifyPass только 8 ID | Реальное ограничение охвата; FN-потенциал для P1–P5/P7/P12/P13 pass |
| L07 | В image evidence детерминированно проверяется геометрия, но не факт на изображении | P-EVIDENCE:25–30 | Ограничение по конструкции; semantic ошибки возможны несмотря на ноль invalid references |
| L08 | Numeric audit срабатывает только на optional tables в multi-batch scans | P-PIPE:291–323 | Реализована вспомогательная арифметика, не всеобщая numeric verification |
| L09 | Повторный просмотр всех изображений многократно повторяется для разных deck violations/NA | P-PIPE.verify; реальные 12 notes × P8/P11/P15 | Удорожание/задержки, общий image-fact cache production не подключен |
| L10 | Production-кеша/пошагового resume нет, retry исполняет все заново | P-QUEUE:61–62; retry store:93–95 | Подтвержденное ограничение; EXP.SourceCache не меняет это |
| L11 | Нет semantic cross-rule дедупликации/общего root-cause scoring | P-SCORE:14,26–46 | Возможны повторные замечания/влияние одного недостатка через разные требования |
| L12 | Summary проверяется только как строка; его ошибка блокирует даже готовый normative score | P-MODELS.Summary; P-PIPE:150–155 | Подтвержденный контракт; изменение политики — отдельное продуктовое решение |
| L13 | Нет OCR и отдельного разбора embedded figures/tables; native-marker может означать лишь номер страницы | P-PDF:51–73 | Ограничение; эвристики image facts/short text не гарантируют полноту |
| L14 | Readiness проверяет наличие, а не действительность ключа/баланс/vision support | P-CONFIG:37–42 | Причина возможного «готово» перед 401/402; безопасные сообщения добавлены |
| L15 | Retry сохраняет старые provider/model, но readiness retry смотрит текущий provider в Settings | P-API:128–133 + frozen job fields | Подтвержденное несоответствие областей проверки; смена env не обновляет старую job |
| L16 | Store содержит legacy progress «Запускаем SlideGuard.» | P-QUEUE `store.py:79`, store побайтно равен старой ветке | Косметический дефект, потенциально вводящий в заблуждение о зависимости |
| L17 | Native feature не закоммичена, данные/результаты не гарантированы в clone | Git status/main=HEAD; ignore data | Риск передачи/развертывания и воспроизводимости, не ошибка LLM |
| L18 | Второй раунд корпуса не завершен; один реальный повтор не подтверждает исправления остальных пяти документов | manifests R1/R2, user stopReason | Ограничение доказательной базы, не повод продолжать платные вызовы без нового запроса |

### L.2. Риски по коду, не воспроизведенные отдельным инцидентом

| Риск | Механизм / источник | Как ограничивать в дальнейшем — предложение, не текущая функция |
|---|---|---|
| FP из субъективной рубрики | «понятность», «достаточность», «существенный» не формализованы; P12/P13 особенно зависят от модели | Разметить независимый корпус, уточнять guidance на holdout, хранить объективные/субъективные решения раздельно |
| FN из предварительных описаний/фактов | Facts — гипотезы; пропущенная raster-таблица может не попасть в positive review heuristic | Явный план визуальных источников и проверка полноты фактов; не считать source_linked=true истинностью |
| Потеря визуального контекста при синтезе | Multi-batch final verifier видит notes вместо исходных изображений, P-PIPE:351–352 | Возможность адресного повторного просмотра спорной области и контроля uncertain notes |
| Контекстная перегрузка | Весь deck native text повторяется без token-aware partition, P-EVIDENCE.source_context | Разделять retrieval/absence scope, измерять context sizes; не молча усекать источники |
| Неполная остановка PDF thread | wait_for отменяет coroutine, но не гарантирует остановку уже работающего `to_thread` extractor | Отдельный контролируемый процесс/worker для CPU PDF, hard resource limits |
| Конкурентный PyMuPDF вне lock | RLock объявлен только presentation-module; другие OSA extractors им не пользуются | Общая стратегия процесса/сериализации, stress-тест нескольких модулей |
| Multi-worker ownership | `recover` не различает владельцев running jobs, SQLite claim без lease | Lease/heartbeat/owner либо явно enforce один ASGI worker |
| Ограничитель не общий между процессами | `_state` rate_limiter в памяти, отдельный CLI/backend имеет свой | Внешний rate limiter при масштабировании |
| Неконтролируемая очередь/диск | Нет admission cap/TTL/delete; source и все attempts остаются | Ограничить queued/storage, retention с явной политикой пользователя |
| Unauthorized multi-user access | Нет user/tenant binding/auth в P-API; UUID — идентификатор | Перед публичным multi-user deployment определить auth и ACL; это не новая гарантия безопасности всего OSA |
| Input/resource exhaustion | multipart разбирается до ручного cap; PDF complexity не ограничена отдельным memory budget | HTTP/proxy body limits, sandbox PDF worker, time/memory limits |
| Prompt injection/данные | SYSTEM считает слайды данными, но модель может нарушить инструкцию; исходный текст/PNG уходят внешнему provider | Проверить поведение adversarial корпусом; правила отправки данных/авторизации определяются продуктом |
| Неполная стоимость | usage эвристическая; traces отфильтрованы, output tokens/billing не сохраняются | Сохранять безопасные реальные usage/cost metadata и budget caps |
| Устаревший remote alias в кеше | SourceCache hash не отражает обновление model weights под тем же именем | Явная версия model/backend, TTL/ручной reset с provenance |
| Скрытый partial в критериях | Один schema-invalid Candidate отклоняет весь packet; отсутствующие/дублированные строки получают общий not_checked | Безопасный item-level salvage или schema repair с ограничением цены и тестами |
| Неунифицированная поддержка | Независимые rules/evidence/status/queue/scoring в presentation и thesis | Выделять общие примитивы после стабилизации контрактов, не подменять предметные модели |

### L.3. Что уже исправлено по механике и что еще не доказано по качеству

Механические изменения проверены локально: aliases, строгая геометрия/цитаты, проверка полного покрытия image batches, positive-review выбранных критериев, ограниченная correction, арифметика таблиц, исключение uncertain рекомендаций из нормативной полноты. Но «подтверждено тестом механизма» и «снизился FP/FN на реальных презентациях» — разные утверждения. Второе в общем виде пока не установлено. Источники: P-TEST, J.

Примеры baseline-проблем из сохраненных отчетов и аналитических заметок:

- Лопатенко: P13:15 о плотной библиографии отклонен reviewer; P14/P15 global absence стали uncertain из-за пакетной видимости. Новая note→global architecture адресует вторую проблему, но законченного R2 здесь нет.
- Головинский: schema errors `problem`/`tool` потеряли два анализа; таблица на слайде 10 противоречила слишком широкому отсутствию сравнений в замечании P15. Aliases исправлены, конечный повтор не получен.
- Агаркова: P8 о protocol/train/test, P10 о сравнении по обзорной таблице; вопрос «обзор релевантных подходов достаточно ли для сравнения результата» нельзя решить одной сменой score. Новые guidance адресуют смысл, реального завершенного retest нет.
- Кукло: P1 связал backup после благодарности с порядком; P15 трактовал «лучший» как победу на каждой строке. Ручной arithmetic artifact для слайда 14 дает mean `ordinary=0.8526667`, `raw_residual=0.8558333`, `context_only_residual=0.857`, `raw_conditioned_context=0.8555`; context-only действительно имеет лучшее простое среднее этих шести строк. Но авторский способ агрегации/статистическая значимость этим не доказаны. Новый helper проходит unit-tests; реального R2 Kuklo нет.
- Бармина: P14 требовал явно обозначенных ограничений, хотя reviewer/заметки видели малую подвыборку/дальнейшую проверку; P15 мог усиливать модальность гипотезы до универсального доказательства. Guidance изменены, retest не завершен.

Это аналитические кейсы, а не независимые ground-truth labels FP/FN. Источники: соответствующие R1 result.json из J; `data/presentation_evaluations/2026-11-24/manual_review.json`, `manual_numeric_audit.json`; актуальная policy. Содержимое шести PDF во время этого аудита не подвергалось новой полной слепой экспертной разметке.

### L.4. Приоритеты развития — рекомендации автора аудита

1. Согласовать контракт review: что делать с confirmed+correction, как подтверждать correction→pass, когда хранить rejected explanation только как историю. Потребуются отдельные тесты и сохранение decision provenance. Сейчас это не реализовано.
2. Ввести контроль согласованности финальных explanations/источников между P8/P9/P11/P12/P15 и Summary без автоматического выдумывания новых нарушений.
3. Создать небольшой независимый gold corpus и holdout; измерять FP/FN и долю partial по каждому критерию, отдельно от broken evidence references.
4. После стабилизации качества определить budget/latency targets, production source cache, ownership очереди, resource isolation и storage retention.
5. Затем решать PPTX/OCR/PDF export/общие OSA-компоненты. Не расширять внешне видимый охват за счет неподтвержденной текущей точности.

Это предложенный порядок по влиянию найденных проблем; новых изменений кода в исследовательской задаче не делалось.

## M. Подробный разбор реального прогона

### M.1. Идентификация и границы примера

Используется **реальный** `Chistyakov_Denis_NIR062026.pdf`, второй раунд, а не искусственная презентация. Корень результата: `data/presentation_evaluations/2026-11-24/round-2-improved/59c8080a08ea9c2a/`. Его родительский manifest и frozen `code/` фиксируют реализацию engine v2 до последнего добавления PDF lock; текущая схема/логика рассматриваемых checks соответствует этому примеру, но байты всего нынешнего модуля не равны frozen codeRevision.

Прогон выполнен скриптом `scripts/evaluate_presentations.py`, напрямую через pipeline с SourceCache. Он **не** прошел HTTP upload/SQLite production queue, не получил UUID из API и не был заново запущен для аудита. Поэтому B.2/B.3 описывают production-путь, а в этом реальном примере вход в него — создание job-словаря experiment script. Из report artifacts нельзя доказать, что именно этот hash-run автоматически появился в API-истории.

### M.2. Исходный файл и вход в pipeline

```json
{
  "id": "59c8080a08ea9c2a",
  "originalName": "Chistyakov_Denis_NIR062026.pdf",
  "provider": "openrouter",
  "model": "openai/gpt-6-luna",
  "language": "ru",
  "criteria": {
    "id": "project-presentation",
    "revision": "7966d66099bc26c0abd6b98670e4b0898b90ace4f0f01420175bb74e514d6bf3",
    "policyRevision": "7b893fd57945b4a73f704dba7cb5a32c553d34581ae0b78cd2924ded1e00405d"
  }
}
```

Это сокращение реального входа: filePath и 16 объектов rules опущены; структура не предназначена для непосредственного запуска. SHA исходного PDF: `59c8080a08ea9c2ad4ca652c46daaeca1700e036c5960eda122802ff34edd731`, размер 1747494 байт, 12 страниц. CSV/policy SHA совпадают с текущими на дату аудита. Источники: result.snapshot.source/criteria; EXP.run:83–87.

### M.3. Snapshot, slide analysis и общий факт

Сокращенный Snapshot слайда 11; координаты в примере округлены для чтения, в реальном JSON сохранены исходные float:

```json
{
  "schemaVersion": 1,
  "slides": [{
    "number": 11,
    "width": 959.760009765625,
    "height": 540.0,
    "textExtraction": "native",
    "image": {"path": "slides/11.png", "mimeType": "image/png", "width": 1600, "height": 901},
    "textBlocks": [{
      "id": "s11-b3",
      "text": "Ключевой вклад ... two\n-venv pattern интегрирует \nрепозитории с любой версией Python без отказа от \nсовременной MCP\n-обвязки.",
      "bbox": [503.8, 113.38125, 882.92706, 210.00626]
    }]
  }]
}
```

Многоточие здесь — редакционное сокращение содержимого поля, его нельзя использовать как настоящую quote. В реальном блоке перед two-venv описаны четыре агента и self-healing. Формат width/height и PNG показывает сохранение widescreen. Источник: `snapshot.json`, `slides[10].textBlocks[2]`.

Реальный анализ слайда (facts вынесены ниже):

```json
{
  "title": "Заключение",
  "types": ["заключение", "итоги проекта", "перспективы"],
  "description": "Слайд подводит итоги разработки мультиагентной системы интеграции научных GitHub-репозиториев с MCP, описывает её связь с проектом CoScientist и перечисляет направления дальнейшего развития."
}
```

Один из 92 фактов результата:

```json
{
  "id": "fact-11-81",
  "kind": "result",
  "value": "Разработана мультиагентная система автоматической интеграции научных GitHub-репозиториев в унифицированный интерфейс MCP.",
  "validation": "source_linked",
  "evidence": [{
    "slideNumber": 11,
    "source": "text",
    "blockId": "s11-b2",
    "quote": "Мультиагентная система автоматической интеграции \nпроизвольных научных GitHub\n-репозиториев в \nунифицированный интерфейс MCP"
  }]
}
```

Bbox/observation опущены. Это факт, приписанный презентации моделью и связанный с источником; он не означает внешнее подтверждение работоспособности проекта. Источники: result.slides[10].analysis; result.factStore.facts; P-PIPE.analyze_slide/run.

### M.4. Структура и план

Фактическая структура:

```json
[
  {"title":"Титульный слайд","slideNumbers":[1]},
  {"title":"Постановка проблемы, цель и обзор решений","slideNumbers":[2,3,4]},
  {"title":"Методы и инструменты исследования","slideNumbers":[5]},
  {"title":"Степень проработки и ход решения","slideNumbers":[6,7,8]},
  {"title":"Основные результаты","slideNumbers":[9,10]},
  {"title":"Заключение","slideNumbers":[11,12]}
]
```

Плоские номера точно 1…12, fallback не понадобился. План содержит 38 check-единиц, включая 12×P12, 12×P13 и 14 deck. Примеры элементов:

```json
[
  {"ruleId":"P8","scope":"deck","slideNumbers":[1,2,3,4,5,6,7,8,9,10,11,12]},
  {"ruleId":"P12","scope":"slide","slideNumbers":[4]},
  {"ruleId":"P13","scope":"slide","slideNumbers":[7]}
]
```

Это выборка из plan, не его полный порядок. Источники: result.structure/plan; P-PIPE:115–127.

### M.5. Прослеживаем одно замечание: P15

Первичная проверка сочла поддержку «любой версии Python» универсальным выводом, превышающим данные ограниченного набора запусков. Указала строки слайдов 9/11, состояния таблицы 10 и незавершенный benchmark на 6. Первичный raw `criteria_check` ответ не сохраняется отдельно: входной Candidate восстанавливается по финальному explanation/evidence и ветке verify. Это **реконструкция промежуточного состояния из результата/кода**, а не выдуманный сохраненный trace.

Минимальный пример действительно сохраненного evidence:

```json
{
  "slideNumber": 11,
  "source": "text",
  "blockId": "s11-b3",
  "quote": "two\n-venv pattern интегрирует \nрепозитории с любой версией Python без отказа от \nсовременной MCP\n-обвязки.",
  "bbox": [503.79998779296875,113.3812484741211,882.9270629882812,210.00625610351562]
}
```

`validate_evidence` нашел quote в исходном блоке и подставил bbox. Это подтвердило **существование текста**, не его трактовку. Поскольку candidate был deck violation, `verify` выбрал все 12 изображений даже при basis=observed. Созданы два scans [1…6] и [7…12], по одной заметке на каждый слайд; затем один общий verdict по всем notes и текстам. NumericAudits для этого check пусты. Источники: result.checks[id=P15:deck].verification, P-PIPE:267–268,284–352.

Сокращенная финальная запись (explanation и reason ниже даны смысловым сокращением, не дословным raw-полем):

```json
{
  "id": "P15:deck",
  "ruleId": "P15",
  "scope": "deck",
  "status": "uncertain",
  "kind": "requirement",
  "severity": "major",
  "weight": 1.0,
  "basis": "observed",
  "explanation": "Вывод о поддержке любой версии Python шире представленной эмпирической проверки.",
  "evidenceStatus": "rejected",
  "validationErrors": [],
  "coverage": {"complete":true,"slideNumbers":[1,2,3,4,5,6,7,8,9,10,11,12]},
  "verification": {
    "verdict": "rejected",
    "reasons": ["В контексте это свойство two-venv архитектуры, а не гарантия успешного запуска каждого репозитория; нарушение не подтверждено."],
    "imageSlideNumbers":[1,2,3,4,5,6,7,8,9,10,11,12],
    "imageCoverageComplete":true,
    "numericAudits":[]
  }
}
```

Reviewer объяснил, что на 7-м слайде показаны отдельные окружения MCP Python 3.10+ и репозитория с нужной версией; механическое требование проверить все версии не следует из guidance P15. Итоговый статус стал uncertain, но исходная обвинительная explanation осталась. Для этой rejected violation initialAssessment отдельно не сохранен; reviewHistory пуст. Переход не следует описывать как «исправили P15 в pass» — этого не произошло. Источники: реальный result P15, P-PIPE:362–384.

### M.6. Постобработка, итоговая оценка и Summary

В issueGroups попали четыре confirmed violation: P8:deck, P11:deck, P12:4 и P12:10. P15 туда не попал, поскольку uncertain. Дополнительно uncertain у P13:7. Финальная score-запись:

```json
{
  "value": null,
  "scale": 100,
  "coverage": 0.9473684210526315,
  "requirementCoverage": 0.9615384615384616,
  "complete": false,
  "counts": {"not_applicable":4,"pass":28,"violation":4,"uncertain":2},
  "plannedChecks":38,
  "policy":"weighted-criterion-pass-rate-v2; recommendations excluded from score and score completeness; incomplete requirements withheld"
}
```

Расчет coverage: 36/38. Requirement checks: 14 deck +12 P12=26, один P15 uncertain →25/26. P13 uncertain не является причиной отсутствия нормативного балла в policy v2; P15 является. Diagnostics пусты, все 12 анализов есть, поэтому причина partial здесь семантическая неопределенность требования, не ошибка извлечения/API. Источники: result.score/diagnostics/slides; P-SCORE, P-PIPE:145–156.

Фактическое Summary начинается: «Проверка неполная: итоговая оценка не рассчитана». Далее перечисляет неоднозначные «+−» на 4-м слайде, тире на 10-м, условия PASSED/benchmark. Новый P15 как доказанное нарушение не включен. `summaryStatus=generated`, `outcome=partial`. Итог сохранен в result.json, source Snapshot/PNG — в том же каталоге. Презентационный UI способен отображать этот контракт и выделять bbox, но автоматическое помещение experiment run в API job history не реализовано. Источники: реальный result.summary/outcome; P-UI; P-API.

### M.7. Что изменилось относительно первого запуска того же PDF

В baseline P9 был uncertain: модель предъявляла отсутствие достаточного количественного результата несмотря на таблицу бинарных запусков. В R2 P9 — confirmed pass: десять названных репозиториев × два подхода признаны измеримым ограниченным результатом; агрегированный процент не обязателен. Review P9 опирался на изображения 7/10/12, без отдельного scan, и связал PASSED с описанной runtime validation. Это конкретное изменение обоснования после новых guidance/positive-review; оно не измеряет общий прирост precision/recall.

Одновременно P8/P11 продолжают говорить о недостаточно определенном успехе/интерпретации. Эти критерии могут задавать более строгие отдельные вопросы, но тексты не согласованы автоматически. Нельзя свести реальный повтор к тезису «все ошибки исправлены»: остается uncertain P15, конфликтующие объяснения и более длительный elapsed. Источники: R1/R2 `59c8080a08ea9c2a/result.json`, J/H/L.

## N. Компактная сравнительная таблица

В столбце «До» различаются обычный OSA main и отдельная экспериментальная ветка адаптера; они не были одной общей production-реализацией.

| Аспект | До интеграции | После интеграции | Что функционально улучшилось | Что осталось проблемой |
|---|---|---|---|---|
| Сценарий пользователя | OSA проверяет документы; старая ветка вызывала standalone | Отдельная вкладка PDF-презентации в OSA | Загрузка/очередь/отчет в существующем UI | Нет PPTX, batch upload, PDF report |
| Зависимости | Адаптер: SlideGuard+LangChain/LangGraph и отдельный Python | Native PyMuPDF/Pydantic/общий HTTP-клиент | Меньше внешней runtime-инфраструктуры | Часть общей OSA-логики реализована повторно |
| Источники | У upstream основной вход — изображения/описания | Текст, spans, bbox, PNG и Snapshot | Цитата/координаты доступны потребителям | Нет OCR, pixel-proof и гарантии правильной VLM-транскрипции |
| Правила | Старый OSA имеет thesis registry; адаптер — upstream criteria | Пользовательский CSV P1–P16 с policy revision | Контроль конкретной рубрики проекта | Один профиль; субъективные условия и ID-specific review mapping |
| Применимость | В upstream hard type filtering | Полный план и обоснованные NA | Устранена конкретная возможность пропуска только из-за типа | Больше вызовов; модель все еще может ошибиться с NA |
| Факты/контекст | Thesis fact store или upstream deck descriptions | Собственный flat source-linked fact store + полный текст | Доступ к общему источнику всех checks | Это гипотезы, не нормализованный metric graph |
| Подтверждение | У старого OSA evidence verifier есть, но другой; у upstream нет нового slide contract | Quote/bbox validation + repeated VLM review | Явное разделение источника и подтверждения | Та же модель; незавершенный correction contract |
| Оценка | Другие document scoring либо upstream mean /5 | Deterministic weighted criterion pass-rate /100 | Нет нового независимого Summary score; учтена неполнота | Нет калибровки с экспертами, возможен null из-за одного unknown |
| Производительность | Upstream criterion fanout/собственный cache | Native semaphore + общий limiter | Единые лимиты transport внутри процесса | Повторные full-image reviews, production source cache нет |
| Эксперименты | Отдельные попытки | Manifest, hashes, module snapshots, comparison | Лучше трассируются источник/версия/исходы | Второй корпус не закончен; нет gold quality benchmark |
| Надежность очереди | Старые OSA модульные queues; адаптер subprocess | SQLite attempts, recovery, partial, ручной retry | Артефакты/попытки сохраняются | Один process owner, no lease/cleanup/admission budget |

Здесь «улучшилось» означает добавленную возможность или устраненный механический дефект, подтвержденный кодом/тестом. Это не сводное доказательство превосходства качества обнаружения. Источники: B–L и соответствующие P/O/SG-ссылки.

## O. FAQ для дальнейшего технического обсуждения

### 1. Используется ли сейчас библиотека SlideGuard при проверке PDF?

Нет. Runtime native-модуля вызывает собственный PresentationPipeline, PyMuPDF и общий OSA LLM client. `.venv-slideguard` остается на диске, но native imports к нему не обращаются. Побайтно сохранен JobStore из старого OSA-адаптера, что относится к управлению заданиями, а не к оригинальному алгоритму проверки. Источники: P-PIPE imports, P-QUEUE, C.1.

### 2. Зачем тогда сравнивать со старой веткой?

Она показывает предыдущий реально закоммиченный способ интеграции: isolated subprocess и upstream results/PDF. Новое рабочее дерево решает ту же продуктовую задачу другим способом. Нельзя называть native-изменения коммитами старой ветки. Источники: `7898edf`, E.1.

### 3. От какого main создана текущая работа?

В наблюдаемом Git-состоянии HEAD feature и main совпадают на abb47fd…; native код незакоммичен. Это надежная база сравнения файлов, но Git не подтверждает авторство/хронологию каждой последующей правки. Источник: паспорт, E.1.

### 4. Почему не использовать старый `check_document`?

Он работает с академическим документом/подтвержденной картой, прежними manifest/runners и фактовыми контрактами. Презентации требуют image/bbox/slide scope, поэтому реализован отдельный orchestrator. Причина как долгосрочный ADR не записана; функциональное различие видно в коде. Источники: `orchestration/checker.py:33`, P-PIPE, D.

### 5. Что точно переиспользуется из старого OSA?

LLM transport/retries/limiter, config roots/env helpers, time/normalization/usage utilities, FastAPI app и React shell/API wrapper. Старые thesis parser/fact store/rule router/verifier/report builder напрямую не вызываются. Источники: D, импорты P-PIPE/P-PDF/P-RULES.

### 6. Можно загрузить PPTX или DOCX?

Нет, upload требует PDF extension и валидный незапароленный PDF. PPTX позже предполагается исходной задачей, но конвертер/парсер/route сейчас отсутствуют. Имя `Презентация.pptx (3).pdf` не является тестом PPTX. Источники: P-API:85–102, P-PDF.

### 7. Выполняется ли OCR?

Нет. Нативный текст извлекает PyMuPDF, сканы читает мультимодальная модель по PNG. Это не OCR-слой с самостоятельными текстовыми блоками/координатами; evidence скана обычно image. Источники: P-PDF, P-PIPE.analyze_slide.

### 8. Сохраняются ли пропорции и поворот?

Да: extract_snapshot нормализует rotation и масштабирует по большей стороне, вместо фиксированного 4:3 resize upstream. Это проверено на локальном widescreen/rotated PDF. Исходный файл на диске не переписывается. Источники: P-PDF:49,66–73; P-TEST geometry test.

### 9. Извлекаются ли отдельно картинки и диаграммы?

Нет, сохраняется PNG всей страницы и native text blocks/spans. Embedded figures не получают отдельных image IDs/объектной структуры. NumericTable появляется только как VLM-транскрипция во время части review. Источники: P-PDF, P-MODELS.NumericTable, P-PIPE.verify.

### 10. Что такое PresentationSnapshot?

Версионированный JSON исходника: source name/hash/size/format и пронумерованные slides с размерами, текстом, bbox/spans и относительной ссылкой на PNG. Он отделен от модельной оценки и доступен отдельным API. Источники: P-MODELS:178, P-PDF, P-API.snapshot.

### 11. Насколько факты Shared Fact Store достоверны?

Они сгенерированы моделью; сервер проверяет ссылку/цитату/геометрию и помечает source_linked. Семантическая истинность, числовая нормализация и согласованность всех фактов отдельно не доказаны. SYSTEM прямо называет их гипотезами. Источники: P-PIPE:19–22,108–113,194–201.

### 12. Что случится с неверным типом слайда?

Тип не удалит проверку из плана. Он может повлиять на решение модели, но NA должно быть объяснено и затем reviewed. Это отличается от upstream `_criterion_applies`. Источники: P-PIPE:124–127,224–232; SG evaluator:325–362.

### 13. Сколько критериев и почему checks больше 16?

Критериев 16: 14 deck и два slide. Последние исполняются на каждом слайде, поэтому checks=14+2N. Это не число модельных вызовов, поскольку критерии пакетируются. Источники: P-RULES, P-PIPE.plan/check_slides/check_deck.

### 14. Как применять другой CSV?

В UI/API нельзя передать файл критериев. Код loader принимает Path, но production использует канонический файл и один profile ID; для custom path policy guidance автоматически не применяются. Новый профиль требует отдельного изменения интерфейсов. Источники: P-RULES:18–21, P-API.create_job.

### 15. Можно ли добавить P17 без нового кода pipeline?

Для модельного правила — строкой CSV и, при необходимости, policy entry. Для нового deterministic runner — нет: такого dispatch сейчас нет. Scope/Kind/Severity/Weight могут быть optional CSV columns, verifyPass/guidance задаются policy. Источники: F.3, P-RULES.

### 16. Что получает модель на slide-level?

Целевой PNG, native text/analysis целевого и соседей ±1, структуру всего PDF и связанные facts. Evidence результата должен быть внутри целевого scope, сосед нужен только как контекст. Источники: P-PIPE.check_slides/check_packet:221–238.

### 17. Видит ли deck-level исходные изображения?

Первичный criteria_check — нет, только полный native text/descriptions/facts. Повторный review видит выбранные PNG, а для multi-batch глобальный синтез — notes после image scans. Для любого deck violation/NA выбирается весь PDF. Источники: P-PIPE.check_deck/verify:265–352.

### 18. Чем «независимый» review отличается от второго эксперта?

Это новый запрос, но к той же настроенной модели, с другим prompt и исходными данными. Нет другого provider/model или независимой экспертной проверки. Коррелированные ошибки возможны. Источники: P-PIPE.call/verify, P-CONFIG.

### 19. Все ли pass проверяются повторно?

Нет: только P6/P8/P9/P10/P11/P14/P15/P16 по verifyPass. Все violation и NA reviewed. Pass остальных требований проверен локально на source links, но не обязательно семантически. Источники: contracts JSON, P-PIPE:261–263.

### 20. Что происходит с поддельной quote?

Если нет блока или нормализованная цитата не входит в его текст, Evidence отклоняется и check становится uncertain по правилам check_packet. Локальный тест forged quote не дает превратить такую ссылку в confirmed. Источники: P-EVIDENCE:19–23; P-PIPE:241–245; P-TEST.

### 21. Валидный bbox доказывает наличие проблемы?

Нет. Он доказывает корректность геометрии/области и наличие observation, но не соответствие observation пикселям. Подтверждение по смыслу оставлено модели. Источники: P-EVIDENCE:25–30, P-PIPE.verify.

### 22. Почему rejected не превращается в pass?

Отвержение конкретного обвинения не доказывает выполнение всего требования, поэтому conservative policy делает uncertain. Но исходное объяснение rejected violation сейчас остается в финальном поле — это отдельная проблема представления. Источники: P-PIPE:378–384; реальный P15 в M.

### 23. Может ли reviewer исправить собственную первоначальную оценку?

Частично: rejected pass/violation может предложить same-rule violation/NA; новые ссылки проверяются, затем verdict подтверждается повторно. Correction в pass и confirmed+correction не принимаются. Источники: P-PIPE:362–377; P-MODELS.Verification.

### 24. Как проверяется отсутствие по всему PDF?

Весь native text остается в context; deck violation/NA получает все изображения. При >6 они разбиваются на scans с per-slide notes, затем один synthesis. Пропущенный номер блокирует confirmed; успешные notes не гарантируют, что VLM действительно заметил каждую деталь. Источники: P-EVIDENCE.source_context; P-PIPE:267–327.

### 25. Проверяются ли все числа Python?

Нет. Только возвращенные допустимые NumericTables в multi-batch scans получают means/wins, а числа прочитаны VLM. Нет универсальной арифметической проверки metric claims/units/significance и single-batch direct review может обходиться без numeric helper. Источники: P-NUMERIC, P-PIPE:291–323.

### 26. Почему «лучший в среднем» не требует выиграть каждую строку?

Это разные сравнения. Numeric helper отдельно вычисляет column means и wins; руководство P15 требует уточнять смысл агрегирования. Ручной пример Кукло показывает именно это, но сам выбор unweighted mean не является автоматически правильной научной метрикой. Источники: P-NUMERIC; contracts.P15; L.3.

### 27. Почему в таблице все good, а score=null?

Нужны все определенные requirement-checks, успешные исходные анализы, отсутствие errors и полученный Summary. Один uncertain requirement, schema failure или Summary failure скрывает балл. Общая coverage и число pass сами по себе недостаточны. Источники: P-SCORE:33–47, P-PIPE:145–156.

### 28. Влияют ли советы P13 на балл?

Не влияют на числитель/вес и нормативную полноту в policy v2. Однако transport exception на любом этапе попадает в self.errors и может дополнительно запретить score; это шире чистой scoring policy. Источники: P-SCORE:30–39, P-PIPE:145–147.

### 29. Есть ли double counting проблем?

Внутри rule exact-normalized rootCause группируется, но score рассчитывается по checks/criteria. Между разными rule нет semantic dedup, поэтому одна причина может влиять на несколько требований. Источники: P-SCORE.postprocess/calculate_score.

### 30. Может ли Summary поменять оценку?

Структурно — нет, число вычислено Python и в Summary-модели нет score. В свободном тексте ошибочная фраза/новое число не проверяется отдельным semantic guard. Источники: P-MODELS.Summary, P-PIPE:149–155, P-UI.

### 31. Что означает completed при null score?

Редкий разрешенный крайний случай: все требования terminal, но все NA, поэтому W=0 и value=null; успешный Summary вместе с complete=true дает completed. Это следует из двух функций и не было показано реальным corpus-run. Источники: P-SCORE:33–47, P-PIPE:156.

### 32. Есть ли production cache или resume после падения?

Нет. Production retry создает новую попытку с полного pipeline. Экспериментальный SourceCache экономит только идентичные slide_analysis/structure, он не подключен к production queue. После рестарта running становятся failed. Источники: P-QUEUE, EXP.SourceCache.

### 33. Что инвалидирует experiment cache?

Любое изменение kwargs, включая provider/model/prompt/schema/язык/image bytes. Неизменный remote alias с новыми weights не инвалидирует кеш автоматически; TTL нет. Критерии/review/Summary не кешируются вовсе. Источники: EXP:33–51.

### 34. Можно ли увеличить concurrency и проверять много PDF одновременно?

PRESENTATIONS_CONCURRENCY регулирует LLM calls одной Pipeline, не очередь документов. Production claim берет максимум одну job. CLI допускает 1–2 документа, но это отдельный experiment path; общий limiter ограничен одним процессом. Источники: P-CONFIG:30, P-QUEUE:37, EXP.main:125, O-LLM rate_limiter.

### 35. Что гарантирует timeout?

Ограничивает ожидание coroutine pipeline и переводит job в failed. Уже начатый CPU `to_thread` не имеет hard-kill механизма и может продолжать работу; это слабее subprocess старого адаптера. Источники: P-QUEUE:62,73–76; P-PIPE:100; старая ветка runner.py.

### 36. Изменится ли модель старой проверки после смены env?

При retry нет: job хранит замороженный provider/model/criteria. Новые Settings применяются после restart к новым заданиям. Ключ читается транспортом актуальный. Retry readiness при этом смотрит текущие Settings, что может расходиться с замороженной парой. Источники: P-API.create_job/retry; P-QUEUE.JobStore.retry; O-LLM.

### 37. Можно ли развернуть несколько ASGI workers?

Текущая очередь не спроектирована с owner/lease и recover помечает все running как failed. Без изменения ownership это рискованно; рекомендуемая по коду предпосылка — один процесс. Readiness не проверяет число workers. Источники: store.py:99–108, queue.py, main.lifespan.

### 38. Известна ли реальная стоимость и SLA?

Нет. Есть actual requests/elapsed и heuristic estimated input tokens в J, но нет сохраненного bill/real usage для уверенного $-расчета и репрезентативных измерений SLA. Точное billed число прерванных задач также не восстановлено. Источники: result.usage, manifests, O-LLM token estimate.

### 39. Подтверждено ли общее улучшение после итераций?

Нет общего quality benchmark. Есть unit-подтверждение механизмов и один реальный повтор с полезным изменением P9, но осталась uncertain P15, не закончен retest других PDF. Ни процент точности, ни снижение общего FP/FN назвать достоверно нельзя. Источники: J/K/M, round-2 manifest.

### 40. Что должен получить следующий разработчик вместе с этим файлом?

Для проверки изложенных выводов — текущее незакоммиченное дерево/его snapshot, CSV/policy, frozen experiment code, manifests/results и соответствующие PDF. Один Git SHA main не содержит feature, а один result JSON не содержит бинарные картинки. Этот документ самодостаточно описывает архитектуру, но не заменяет исходники/данные для воспроизводимого запуска. Источники: паспорт, E, B.10, EXP.run.

## Вопросы, на которые текущее состояние не дает достоверного ответа

1. Каковы precision/recall/FP/FN на независимом корпусе и по каждому из 16 правил? Gold-разметки и соответствующих метрик нет.
2. Лучше ли native pipeline оригинального SlideGuard на одинаковых PDF/условиях/моделях? Парного контролируемого эксперимента нет.
3. Какой из вариантов guidance/correction устойчиво лучше на новых презентациях, а не только на разобранных кейсах? Второй корпус прерван, holdout отсутствует.
4. Исправились ли конечные решения Лопатенко, Головинского, Агарковой, Кукло и Барминой в v2? Их законченные вторые results отсутствуют.
5. Во что точно обошлись все запуски, включая прерванные, и сколько billed input/output tokens? Нет достаточных provider billing artifacts.
6. Каков полный production SLA/лимит памяти/CPU и поведение на максимально сложном PDF? Нет соответствующего нагрузочного исследования.
7. Какой runtime footprint и последствия hard cancellation у `to_thread` в аварийном shutdown? Отдельный stress/crash test не проведен.
8. Какие авторизационные/retention/vendor-data требования действуют для публичного многопользовательского deployment? В данном модуле они не определены полностью; user permission на прежние эксперименты не является общей продуктовой политикой.
9. Какую политику correction→pass, mixed confirmed+correction и частичной достаточности должен считать правильной продукт? Код показывает текущую асимметрию, но не содержит утвержденного решения для всех случаев.
10. Следует ли ошибка Summary запрещать уже рассчитанный normative score? Реализация запрещает, мотивирующего ADR нет.
11. Как калибровать equal weights/порог готовности/major-minor с экспертной оценкой? Веса заданы, независимой калибровки нет.
12. Как определять правильное агрегирование таблицы, если автор не задал weights/metric units/направление? Helper выполняет описательную арифметику, не восстанавливает неизвестную методологию.
13. Каков план/срок PPTX, OCR, PDF export, production cache, cross-rule consistency и NIR integration? Это пробелы/возможные следующие задачи, не подтвержденные roadmap-обязательства.
14. Какие historical reasons/авторы/точная последовательность всех незакоммиченных изменений? Git и две frozen копии не дают полной истории.
15. Сохраняется ли доступность/семантика `openai/gpt-6-luna` у провайдера после даты исследования? Это внешнее изменяемое состояние, локальная readiness его не проверяет.

Никакой из этих пробелов не заполнялся предположительными результатами. Платные проверки остановлены ранее по указанию пользователя и в ходе аудита не возобновлялись.
