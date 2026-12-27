# Сокращение production-запроса Gameplay Author

## Текущая граница

Packet строится из canonical owners без повторного копирования numeric definitions и не меняет authored gameplay:

1. В карточках Author ссылки `consumerConstraint` и `projectionConstraints`
   ведут в `fieldGuide.consumerConstraints`. Одинаковые определения объединяются
   по точному JSON правил реестра. Метки `num1`, `num2` действуют внутри запроса.
   Если все параметры с одной повторяющейся ссылкой явно имеют `type: number`,
   это поле хранится в общем определении. Обе ссылки параметра проверяются
   до переноса поля. Разные или отсутствующие типы не обобщаются. Правило
   с собственным ключом `type` остаётся целиком в карточке. Значения `default`,
   `neutral`, `enum` и `const` сохраняются буквально. Полные machine/audit cards
   и `ParamSpec.consumer_value_error` сохраняются.
2. `sourceWireUnits` находится в динамической части после родителей. В нём только
   declared numeric wire paths, реально присутствующие в raw parent packets;
   полный namespace и `[]` сохраняются. Значения `0`, `null`, raw floats, tooltips
   и generated graphs не переписываются. Это фильтрация справочника имеющихся
   фактов; все Author capabilities остаются в статическом каталоге. Standalone
   guide и Gameplay Repair по-прежнему могут получать полный registry glossary.
3. Provider-only schema projection исключает `description` и `x-infini-*`
   annotations. Local schema и cards сохраняют эти сведения. Bounds, enums,
   required, references в local validator и все JSON assertions сохраняются.
   Поля JSON с такими именами внутри `properties`, `const` или `enum` не удаляются.
4. Required-only conditional с обязательным конечным selector объединяет enum
   значения с одинаковым required set. У spawn event десять branches становятся
   двумя, у pull три — двумя. Periodic по-прежнему требует non-null periodTicks;
   остальные events сохраняют optional semantics. Непроверенные композиции
   по-прежнему отклоняются provider projection.

Классификация — **Normalization формы prompt/provider transport с точной
эквивалентностью**, без преобразования authoritative gameplay/wire. Compiler,
receipts, C# DTO/executors, IDs, budgets и numeric domains не изменяются.

## Nullable inverse

Annotation removal и conditional grouping выполняются внутри общего
`core.provider_schema._provider_strict_projection`, который также использует
nullable inverse. Отдельная очистка только outgoing JSON была бы ошибкой:
inverse больше не распознал бы собственный optional wrapper и оставил `null`.
Gameplay Author/Repair явно включают удаление annotations; Visual сохраняет
свою прежнюю schema guidance. Inverse принимает два точных supported projections
(с annotations и без них), но не wrapper с изменёнными validation constraints.
Literal discriminators сохраняют выбор ветви даже при неверном соседнем
параметре. Singleton union также проверяет имеющийся literal discriminator;
неизвестная fn не выбирается лишь потому, что ответ является object.

`json_object/off` не превращает explicit null в omission. Array null, unknown
keys, required null и чужая schema wrapper не удаляются.

## Offline production capture

```bash
PYTHONPATH=generator python tools/diagnostics/measure_llm_request_sizes.py --out request-sizes.json
```

Скрипт блокирует network/LLM calls и захватывает actual production builders/Chat/Responses/Codex serializers. Он фиксирует SHA256 owners, settings и synthetic-fixture provenance. Размеры wire JSON — не billed tokens, latency, cache hit или качество ответа; optional baseline comparison выполняется через `--repo /path/to/base-checkout` без compatibility grammar в runtime.

### Эффект объединения числовых типов

На каталоге коммита `3f8c997084c9` сравнили исходный запрос и тот же запрос
только с изменением упаковки числовых правил. В обоих форматах освободилось
3 434 знака для контекста и 4 050 байт в теле Chat Completions. Досье измерено
в символах до HTTP-сериализации, тело POST — в байтах UTF-8 после неё.

| Родители | Досье | POST `json_object` | POST `json_schema` |
| --- | ---: | ---: | ---: |
| Mining Potion × 2, тест `test_literal_source_tooltip_context_fits_without_clipping` | 220 278 → 216 844 | 284 528 → 280 478 | 384 325 → 380 275 |
| Workbench и Blade, `vanilla_tool_fixture` | 170 506 → 167 072 | 186 606 → 182 556 | 286 403 → 282 353 |

У Workbench и Blade схема Author сохранила все 90 607 знаков компактного JSON.
Тело POST Gameplay Repair для отсутствующего `item_use.useStyle` совпало
побайтно в обоих режимах (32 074 и 58 909 байт соответственно). При расширении
реестра меняются и каталог, и схема, поэтому эти замеры относятся только
к указанному набору capabilities.

## Проверка

`test_author_request_compaction.py` проверяет точное раскрытие каждого numeric
profile, новые незнакомые правила, сохранение JSON literals и полный nullable
round-trip каждого capability witness. Существующие subscription boundary
controls проверяют event/period acceptance, unknown discriminators и invalid
neighbours; source-unit tests проверяют отсутствие преобразования raw facts и
независимость cache prefix от родителей. `on_use.summary` уточнён у registry
owner: emitting item_body отличается от binding action target.

Актуальные команды — [TESTING](../TESTING_RU.md). Offline serializers не доказывают model quality, native game-loop/GPU или MP; эти уровни проверяются отдельно.
