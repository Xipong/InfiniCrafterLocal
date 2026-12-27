# Image/VFX asset lifecycle — текущий контракт

<a id="owners"></a>
## Канонический путь и владельцы

`Gameplay Author → Visual Director → VFX Director → image attempts → atomic PNG publication → delivery/cache → C#`.

Текстовых baseline-ролей по-прежнему три. Модель задаёт внешний вид, источники текстур, композицию и механику. Код выполняет техническую обработку и проверку; не выбирает оружейный архетип, stock-картинку, другую модель или новую механику.

| Объект | Единственный владелец |
|---|---|
| Принятые Visual/VFX requests | Канонические Visual DTO и `vfxManifest`; `pipelines/visual/assets.py` создаёт deep-copy план, не вторую truth source |
| Техническая image-попытка | `_execute_image_request` в `pipelines/images/stage.py` |
| Provider transport, seed, backend admission | Существующие backend adapters и `IMAGE_GENERATION_GATE` |
| Raw/stages/master/final/refit промежуточные файлы | Явный invocation/attempt `output_dir` |
| Публичный завершённый PNG | Общий атомарный publisher |
| PNG-потребность VFX slot | Read-only `vfx_png_dependencies` в существующем VFX contract owner |
| Пригодность результатов к delivery/cache | Existing delivery gate и world-storage admission |
| Descriptor/hash/length при передаче | Existing AssetSync |
| Загруженные GPU textures | `RuntimeSpriteCache`, включая deferred retirement |

Diagnostic manifest и `debug.visualAssetPlan` остаются наблюдениями; изменение этих отчётов не меняет фактический roster или разрешения.

Source owners: [executor](../../../generator/infini_local/pipelines/images/stage.py), [backend adapters](../../../generator/infini_local/pipelines/images/backends.py), [plan](../../../generator/infini_local/pipelines/visual/assets.py), [delivery](../../../generator/infini_local/pipelines/visual/delivery.py), [storage admission](../../../generator/infini_local/storage/world_storage.py), [AssetSync](../../../mod/InfiniCrafterLocal/Common/Services/Assets/GeneratedAssetSyncService.cs), [texture cache](../../../mod/InfiniCrafterLocal/Common/Services/Assets/RuntimeSpriteCache.cs).

## Запуск sd.cpp и выбор формата запроса

`core/images/config.py` читает настройки. `_sdcpp_config()` в `pipelines/images/backends.py` собирает параметры, включая папку и теги LoRA. `services/sdcpp_backend.py` формирует команду и запрос. `services/sdcpp_service.py` управляет процессом и ожиданием готовности. Явный статус загрузки останавливает проверку текущего списка адресов. Генератор ждёт готовности уже запущенного сервера в пределах таймаута запуска. Отмена крафта во время прогрева сохраняет запущенный процесс и исходный срок ожидания.

`INFINI_SDCPP_SERVER_TXT2IMG_PATHS` задаёт пути по порядку. Для каждого пути `INFINI_SDCPP_SERVER_PAYLOAD_STYLE=auto` разрешает последовательно `a1111`, `sdcpp` и `openai`. Явный формат ограничивает перебор. Каждая уникальная пара проверяется максимум один раз за попытку с общим дедлайном. Для форматов с seed значение одинаково в пределах попытки.

`services/sdcpp_routes.py` запоминает номер пути и формат после получения декодируемого изображения. Ключ в `CACHE_DIR/sdcpp-routes-v1` учитывает адрес, список путей, формат, модель, программу и режим запуска. При недоступной записи работает память процесса. Повреждённая запись игнорируется. Старый параллельный ответ не заменяет уже опубликованный результат более позднего запроса. Для диагностики `lastTxt2Img` показывает фактическое число POST за последнюю попытку. Поле `pathIndex` нумеруется с единицы.

При отказе выбранной пары генератор может проверить оставшиеся варианты. 401 и 403 останавливают работу. 429 передаётся исполнителю для ограниченного повтора. Ошибка скачивания уже выданной картинки не запускает перебор форматов. После сетевого сбоя повторяется последний промпт. Уточнение композиции возможно после получения изображения. При отмене параллельной генерации новые запросы и публикации прекращаются на ближайшей проверке отмены. Уже отправленный запрос может дождаться ответа или дедлайна.

<a id="attempts"></a>
## Одна попытка, private output и atomic publication

`maybe_generate_sprite` и `generate_visual_asset` сохраняют публичные интерфейсы и специфичные проекции, но используют один executor. Только он владеет budget, retry prompt, backend call, postprocess, validation/refit, принятием, публикацией и receipts. Одна попытка запрашивает один PNG для конкретного ассета и сразу передаёт его в postprocess. Item-проекция сохраняет raw/status/technical metrics и visual-soul; остальные роли возвращают результат для своих canonical DTO.

Приватный immutable request разделяет logical asset ID, audit role, processing role, canvas/topology и конечную publication policy. Result содержит committed path, raw path, technical score, final prompt, validation/attempt receipts и failure phase. Это технические структуры Python, не новый LLM output, asset registry, VM или система callbacks.

Иконка, отдельный PNG снаряда и слой экипировки получают один ориентир по цветам и материалам `itemPaletteReference` из принятой палитры предмета. У каждого остаются собственные описание, форма, цвета и точка хвата. Ассеты можно запекать параллельно. Маски и полосы VFX сохраняют свои указания по цвету, включая белые маски для окрашивания в игре. При сокращении палитры жёсткого спрайта полностью прозрачные пиксели внутри силуэта не расходуют лимит цветов.

В `visual.imagePrompt` и `visual.equipOverlayPrompt` остаются принятые описания. При повторном запекании и следующем крафте через эти поля не передаются инструкции предыдущему генератору. Фактический запрос доступен в `finalItemPrompt`, диагностике попытки и плане ассетов. Старые сохранения остаются без изменений.

Режим `prompt_only` сохраняет весь подготовленный запрос, включая выбранный стиль. При повторной генерации FLUX.2 Klein получает исходное описание с указанием конкретного дефекта PNG. Если байты даже не удалось декодировать, повтор уточняет фон и сохраняет композицию. Отрицательный промпт предмета общий для иконки, тел и экипировки. У ингредиентов VFX свои запросы. При техническом повторе Z-Image сохраняет буквальные детали рисунка, например сетку заклёпок 2×3. При нехватке места первым сокращается дополнительный текст повтора. Палитра и координаты кадра передаются один раз вне этого лимита.

У каждой invocation и попытки свой private `output_dir` в `images/worlds/<мир>/<предмет>/diagnostics`, вне индексируемой папки `final`. Этот путь явно передаётся backend/postprocess/stages/refit; module-global directories не переключаются. Backend gate не расширяется на CPU/postprocess/publication.

Backend logical IDs и retry suffixes, ComfyUI `{{SPRITE_ID}}`, authored prompts и seed policy не меняются ради изоляции файлов. У VFX сохраняется прежний nonce/digest, уже передававшийся backend. Custom ComfyUI workflow может сам выбирать remote SaveImage filenames: локальная изоляция не обещает изменить его remote storage.

Raw/stages остаются **private diagnostic files**, а не публичными ассетами. Их private каталог находится рядом с `final` внутри папки предмета; HTTP не обходит дерево картинок и не раздаёт диагностику. Конкретный путь и `retained_private` записываются в debug receipt. Принятый bake переносится в постоянное хранилище, а JSON receipt указывает на этот единственный финал. При включённых промежуточных этапах байтовый дубль `30_baked_final` также не остаётся. Raw, master и неудачные попытки сохраняются. Автоматическая очистка/квота диагностики не добавлена.

## Постоянное хранилище на каждом ПК

Встроенная Studio и игра используют один `<Main.SavePath>/InfiniCrafterLocal/images`. Native launcher передаёт уже выбранный image root в Studio; managed restart сохраняет его при запуске Python, даже если в `config.env` остался прежний standalone override. Внешний standalone-генератор по умолчанию использует `<INFINI_DATA_DIR или generator>/images`. Если standalone запущен на том же ПК и должен разделять файлы с игрой, укажи его `INFINI_IMAGE_DIR` равным `<Main.SavePath>/InfiniCrafterLocal/images`; при собственном другом расположении задай одинаковый `INFINI_IMAGE_DIR` обоим процессам.

Структура:

```text
images/
  worlds/<имя мира>--<ID digest>/<имя предмета>--<ID digest>/
    .identity.json
    manifest.json
    final/item--<digest>.png
    final/runtime_projectile--<digest>.png
    diagnostics/<роль>-<попытка>/attempt-0/...
  .index/<digest имени wire-файла>.json
```

На Windows canonical root нормализуется в extended absolute path (`\\?\` либо `\\?\UNC\`); wire и относительный index не содержат этот технический prefix. Это снимает зависимость файлового I/O от стандартного MAX_PATH, но live Windows/PIL smoke остаётся отдельной проверкой. Unicode-имена ограничены по длине и безопасны для Windows; точные ID входят в digest, поэтому одинаковые имена, различия регистра и запрещённые символы не объединяют разные предметы. `.identity.json` хранит точные ID и актуальное имя. Переименование мира/предмета обновляет metadata, но не перемещает уже найденный каталог. Неизвестный каталог с совпавшим именем не перезаписывается.

Новые final PNG имеют читаемую роль и digest, учитывающий world/item/role, прежнюю exact publication identity и окончательные bytes. Значения backend logical IDs, seeds, prompts и VFX nonce не меняются. Внешний сетевой контракт остаётся basename + length + SHA-256, без абсолютного пути ПК: финальная delivery-проекция индексированных PNG отправляет basename. Индекс связывает его с относительным `final`-путём. C# читает и сертифицирует тот же локальный файл без HTTP-копии. У multiplayer-клиента и генератора на другом ПК есть собственное локальное хранилище; полученные байты проходят прежние length/SHA/PNG проверки.

Owners диска: `storage/image_store.py` и native `SharedImageStore`. Byte-range lock `.store.lock` сериализует файловые изменения между Python/C#. PNG записывается через уникальный `.part`, flush/fsync, atomic replace; alias публикуется только после PNG. Повреждённый indexed identity не разрешает выбрать shadow из старого cache. Диагностика никогда не индексируется как final.

### Admission файлов

Resolver обслуживает только indexed PNG в `final`, с совпадающими length/SHA и безопасным относительным путём. `diagnostics` не раздаётся. Неиндексированный файл, старый image root или прежний absolute path не создают нового alias и не запускают adoption. Старые каталоги и их неизвестные файлы не изменяются. Для резервной копии сохраняй весь image store вместе с `.index`, а не только PNG.

VFX ID сохраняется буквально, включая регистр. `Glow/glow` и `spark/spark_refit` не должны сталкиваться при case-insensitive sync/refit. Конечный ASCII digest учитывает exact identity и окончательные PNG bytes; raw ID не становится filename, новое содержимое не перезаписывает ранее распределённое имя. Это техническое именование, не дополнительная integrity authority.

<a id="failure"></a>
## Failure policy без скрытого artwork

Local filesystem/write/commit failure — `failed`, пустые public paths и failure phase; не повторный backend call, новый prompt или replacement. `_execute_image_request` различает configuration, backend, processing, validation, publication и projection. `IMAGE_BACKEND=off` возвращает `prompt_only`, не готовый PNG. Backend config error диагностируется до image attempts.

Ошибки внутри адаптера сохраняют причину через небольшой `ImageBackendError(category, retryable)`; отсутствующие URL/key/workflow дают `ImageBackendConfigurationError`, а не пустой результат `no_raw_image`. Недоступный sd.cpp сохраняет `last_start_error`; HTTP 401/403 и отказ исполнения ComfyUI терминальны, без повторного artwork/fallback. После существующего format/endpoint negotiation прочие HTTP-отказы сохраняют status и retryability: 408/429/5xx допускают прежний bounded retry, остальные отказы — нет. Attempt receipt содержит category/retryable/error; ошибки PNG/alpha остаются у своих технических validators.

Непригодное provider image content допускает существующий bounded technical retry (`max(1, SPRITE_RETRIES+1)` attempts), но `CodexError`, `ImageOutputIOError`, publication failure и OSError в processing/projection терминальны. Public DTO гидратируется только после commit; projection-tail failure не делает DTO пригодным и не тратит новую модельную попытку.

При fit-only refit исполнитель сохраняет приватный `refit-source/master.png` до финального уменьшения и берёт пиксели из него. Отдельный подкаталог не пересекается с именами logical assets: даже ID `refit-master` не может перезаписать retained master финальным bake. Область crop определяется прежней геометрией валидированного final и отображается в координаты master; уже потерявшие детали 7–8 пикселей не растягиваются повторно. Это явно lossy техническая normalization, не новая картинка, не выбор дизайна и не принудительная непрозрачность. Receipt `samplingSource=pre_bake_master` отличает её от совместимого low-resolution refit; существующие сохранённые PNG не переписываются. При аварийном minimal bake без master остаётся прежний путь с честным receipt. `vfx_strip` не сохраняет refit-master и по-прежнему не допускает refit.

Nonfatal validation может быть принята как `generated_warn_invalid`; допустимый technical refit не является новым дизайном. `vfx_strip` запрещает crop/recenter/rotation/silhouette-refit: keying/resize сохраняют full frame/UV. Late-warning recovery разрешён только в своей nonterminal publication policy, не превращает disk/VFX failure в успех.

Required authored PNG при ошибке блокирует delivery; stock mask, белый quad и Dust его не заменяют. Пока валидный PNG ещё загружается клиентом, соответствующий texture consumer временно молчит.

<a id="dependencies"></a>
## Одна PNG dependency projection и ready-domain

`vfx_png_dependencies` выводит именно выбранного producer по существующим DTO и renderer consumption. Она используется validation, delivery и cache admission; C# проверяет тот же invariant через canonical renderer predicate.

- `item` выбирает inventory image.
- `entity` требует того же exact entity с `baked_sprite` либо `reuse_item_icon`.
- `library` выбирает exact встроенную текстуру и не создаёт image job.
- `asset` ссылается на точный объявленный ingredient ID; несколько consumers не создают несколько jobs.
- Primitive/Dust/cue renderer не получает PNG requirement только из проигнорированного texture hint.

Некорректная ссылка становится exact selector-leaf error для прежнего frozen-first Repair. Код не меняет Visual mode, не выбирает inventory icon и не создаёт compensating artwork. Уже валидные поля, gameplay и Visual остаются frozen. При неизвестном target сначала исправляется его identity; зависимая диагностика не должна размораживать корректный selector по отсутствующему контексту.

Current nested texture selectors проверяются exact schema; неизвестные spellings и неподдерживаемые ветви отвергаются.

Material `{source,assetId}` требует пустой assetId при `item|entity`, точный declared ID при `asset`, exact library texture ID при `library`. Дубликаты IDs, dangling references и unused requests отвергаются; один ingredient request даёт одну job независимо от числа consumers. Null не означает отсутствие optional `assets`. Подробнее о layout/движении — [material contract](../../reference/presentation/VFX_MATERIAL_ELEMENTS_RU.md#assets).

Fresh requests требуют непустого prompt. Полный локальный cache сохраняет captions; network projection обнуляет обе строки prompt/negativePrompt и оставляет asset identity, размер/layout, render references и готовые технические metadata. Runtime admission принимает этот объявленный stripped-вид, не применяет к нему правило нового image-запроса. Storage/delivery отдельно проверяют готовность ассетов, даже если проверка промежуточного compiled wire допускает pending records. Полный C# `GeneratedItemData.FromJson` принимает каждый объявленный VFX-ассет только с непустым PNG-path и точным `spriteStatus=generated|generated_warn_invalid` — и с captions, и в stripped network-виде. `pending`, `skipped`, `not_required`, `failed`, `prompt_only`, иной регистр или произвольный status не означают готовность. Это admission metadata; реальные PNG bytes по-прежнему проверяет существующий AssetSync.

<a id="bytes"></a>
## Serving bytes и единственный texture owner

Delivery/cache проверяют безопасное PNG-имя и реальные файлы через тот же indexed final resolver, который обслуживает `/get_asset`, а не только существование произвольного локального пути. Проверяется весь непустой runtime PNG-roster, включая сохранённые overlay/entity/material entries: complete PNG, до 8 МиБ на файл, до 16 МиБ суммарно и не более 32 файлов. Необязательное отсутствие картинки отличается от присутствующего, но неготового пути.

`GeneratedAssetSyncService` сертифицирует canonical cache PNG/length/SHA на lifecycle boundary, proof живёт на существующем descriptor. `RuntimeSpriteCache.TryGet` предпочитает certified cache path local shadow **только** при непротиворечивой declared identity. Любой retained descriptor того же filename с другим length/hash отменяет priority независимо от registration order/proof; equal identities могут разделять proof. Без priority сохраняется прежний local-only путь. Descriptor-reference index обновляется на manifest replacement, validation/commit и disposal; Draw делает O(1) lookup и обычную length/mtime проверку без roster scan, PNG decode или SHA. Изменённые file stats/disposal отзывают priority; DTO paths/captions/network definition hash не переписываются.

Hydration использует тот же descriptor proof при неизменных path/length/mtime; 60 instances одного certified PNG не повторяют PNG/SHA body reads. `forceRetry`, changed stat/descriptor и world registry reload отзывают reuse. Полная проверка сравнивает stat до/после чтения и перед публикацией proof; это обычная freshness boundary, не защита от умышленной same-stat подмены. Server descriptors проверяют world, exact filename roster, authored selector, resolved source и stat; equal-size roster replacement не наследует старые файлы. Definition notify парсит bounded UTF-8 header/descriptors/chunk и отказывает truncated/unknown version до transfer mutation, не скрывая исключения runtime регистрации.

Player-save/NetReceive reference может hydrate/request/present canonical definition только после current-world проверки **входящего** reference. Literal world `0` сохраняет существующую identity-семантику. Registry записывает full current-schema local definitions в `generated_items/<SHA256(worldId)>/<SHA256(itemId)>.json`. Flat historical files и другие root caches не используются для восстановления.

Один normalized selected key используется lookup, catch/backoff и lifecycle invalidation, а не исходный alias. Load failure не открывает файл вновь до истечения backoff или explicit invalidation. Invalidation сразу прекращает выдачу stale texture; неизвестный key не создаёт запись.

`RuntimeSpriteCache` владеет GPU textures; AssetSync — подтверждёнными PNG bytes. Invalidation/LRU/Clear/Dispose отправляют заимствованные textures в одну очередь retirement **конкретного экземпляра кеша**. Callback в конце `Main.Update`, после текущего Draw, освобождает их безопасно: worker/download/unload не Dispose-ит ресурс, используемый SpriteBatch/DrawData. Повторный Dispose не воскрешает кеш и не освобождает twice.

При неизменном effective limit N resident ≤ N, resident + pending-retirement ≤ 2N. Исчерпание ownership budget временно запрещает новую load без stale result и missing/bad backoff; hot hits остаются, callback освобождает budget. Понижение лимита не освобождает уже заимствованное посреди Draw, поэтому ранее допущенный объём может сохраняться до безопасного retirement. PNG upload преобразует straight RGBA в premultiplied RGB только при cache insertion, не на каждом hit; alpha/PNG bytes/PCA-mask сохраняются. Ошибка readback/upload не публикует ресурс.

Debug snapshot сохраняет resident `TextureCount`/`EstimatedTextureBytes` и отдельно показывает `PendingRetirementCount`, `OwnedTextureCount` (resident + pending), `EstimatedOwnedTextureBytes` (RGBA estimate) и cumulative `CapacityRefusalCount`. Clear с нулевым resident count и pending > 0 означает deferred ownership, не утечку; чтение diagnostics не меняет retirement/admission policy.

<a id="configuration"></a>
## Где менять настройку, а не контракт

Полный живой inventory — [core/images/config.py](../../../generator/infini_local/core/images/config.py), [core/vfx/config.py](../../../generator/infini_local/core/vfx/config.py), [settings_schema.py](../../../generator/infini_local/desktop/settings_schema.py), [config registry](../../../contracts/config_registry.json) и [config example](../../../generator/config.example.env). Это не копия старой таблицы defaults/строк аудита.

- `INFINI_IMAGE_PARALLEL=1` включает параллельную генерацию по умолчанию; галочка в Studio → Изображения отключает её для локальных моделей с ограниченной видеопамятью. После сохранения нужен перезапуск сервера. При `0` backend gate всегда равен 1, независимо от сохранённого лимита. `INFINI_IMAGE_MAX_CONCURRENCY` задаёт лимит при включённой галочке, default 4, range 1..4; endpoint combine/multidev semaphores не заменяют его. Gate не охватывает CPU/postprocess/publication.
- `INFINI_VISUAL_ASSET_MODE` ограничивает materialization; обязательный authored asset, отключённый настройкой, не становится optional для delivery. Exact `assetMode`/Visual project выбирает Director, не старый GUI role toggle.
- Backend/model/seed и sd.cpp profile arguments остаются в adapters/config; настройка не разрешает скрытый provider switch. Для Codex OAuth см. [его operations guide](../../user/CODEX_IMAGE_OAUTH_RU.md).
- `core/images/contracts.py::image_backend_is_zimage` — один predicate для retry, prompt, payload и delivery diagnostics. Только `sdcpp`: `INFINI_ZIMAGE_PROMPT_CONTRACT=1/on` принудительно включает contract, `0/off` выключает, `auto` проверяет имя файла выбранной диффузионной модели. Учитываются активный режим сборки команды и явный `--diffusion-model`. Названия папок, VAE, LoRA и выключенный шаблон на выбор не влияют. Внешний сервер при этом не опрашивается. `INFINI_ZIMAGE_POSITIVE_ONLY` — отдельный выбор внутри активного Z-Image contract: `1` убирает negative channel, `0` сохраняет authored negative. У Flux/другого non-Z backend этот Z-Image флаг не очищает negative; OpenAI-shaped sd.cpp wrapper переносит negative в `Avoid:` positive prompt, поскольку отдельного канала у него нет.
- Sprite keyer/master/downscale/stage/retry knobs меняют техническую обработку, не authored grip, palette, event или gameplay. Transparency contracts — [Visual metadata](../../reference/presentation/VISUAL_PRESENTATION_METADATA.md#image-contract).

<a id="verification"></a>
## Проверка и границы

Регрессии покрывают последовательную role collision, overlapping requests при gate=1, точные backend IDs/seeds, реальную PNG-обработку и serving bytes, failure phases/cleanup, оба типа selectors, frozen Repair, storage refusal/quarantine и реальные C# DTO/texture consumers. Retained rendering проверяется отдельно на native FNA/GPU.

Offline provider responses и native fixture PNG являются явно ручными тестовыми данными. Эти проверки не означают live image-model quality, Terraria game-loop, двухклиентный MP или измеренное ускорение генерации. Ошибка диска больше не тратит дополнительные image requests, но обычная генерация всё ещё ограничена временем выбранного backend; FPS и latency улучшения без замеров не заявляются.

Текущие owners: `test_persistent_image_store.py`, `test_image_attempt_contracts.py`, `test_image_adapter_contracts.py`, `test_vfx_ingredient_generation_contracts.py`, `test_sprite_render_contracts.py`, `test_vfx_dependency_delivery_contracts.py`, `test_asset_transfer_cache_contracts.py`; C# — existing registered `EngineRuntimeChecks` partials. Команды и scope доказательства — [test owners](../TESTING_RU.md). Исторические предложения image flags не выдаются за текущие defects/coverage: [decision record](../../archive/VISUAL_AUDIT_HISTORY_RU.md#image-flags).

Настройка параллельности применяется после сохранения и перезапуска генератора (gate не меняется во время активных запросов). Существующий явно сохранённый `INFINI_IMAGE_MAX_CONCURRENCY=1` не повышается автоматически: старое значение по умолчанию неотличимо от осознанного ограничения VRAM. Для облака установите 2–4; новые конфигурации получают 4. Выключенная галочка также отключает перекрытие image-запросов с VFX Designer: сохраняется порядок Visual Director → VFX Designer → последовательные изображения. Отмена при неожиданном исключении снимает ещё не начатые задачи; уже отправленные HTTP-запросы завершаются в пределах существующих provider timeout, перед выходом worker-потоки присоединяются.

При включённой параллельности и лимите от 2 изображения Visual Director начинают генерироваться на изолированном snapshot уже во время VFX Director. Принятые VFX-запросы добавляются в тот же ограниченный batch; body/entity не запускаются повторно. При ошибке VFX уже отправленные облачные image calls могут завершиться и потратить квоту, но рецепт не публикуется. Время `08_visual_asset_generation` в таком режиме — оставшееся ожидание и проекция, а не полное время всех image calls; для анализа используются отдельные IMAGE traces.
