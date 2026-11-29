# Зберігання та читання історії (завдання 4)

## Таблиця `readings`

Схема: `functions/migrate/schema.sql`. Її створює функція `cloudlab3-migrate`, яку Terraform викликає під час `apply` (`aws_lambda_invocation.migrate`) і повторно лише тоді, коли змінюється хеш `schema.sql`.

| Колонка | Тип | Що зберігає |
|---|---|---|
| `id` | `BIGSERIAL` PK | внутрішній ідентифікатор рядка |
| `sensor_id` | `TEXT NOT NULL` | `temp-001`, `hum-001`, `lux-001`, … |
| `sensor_type` | `TEXT NOT NULL`, `CHECK IN (...)` | `temperature` / `humidity` / `illumination` / `camera` |
| `value`, `unit` | `DOUBLE PRECISION`, `TEXT` | значення як прийшло від сенсора |
| `lat`, `lon` | `DOUBLE PRECISION` | координати |
| `measured_at` | `TIMESTAMPTZ NOT NULL` | час виміру (UTC, мс) |
| `status` | `TEXT`, `CHECK IN ('ok','out_of_range','anomaly','bad_unit')` | результат обробки |
| `normalized_value`, `normalized_unit` | `DOUBLE PRECISION`, `TEXT` | °F / частка / фут-свічки |
| `delta` | `DOUBLE PRECISION` | відхилення від попереднього нормального значення |
| `note` | `TEXT` | пояснення статусу |
| `object_key` | `TEXT` | ключ знімка в S3 (лише камера, бонус 7) |
| `message_id` | `TEXT NOT NULL` | `MessageId` SQS, з яким рядок записано |
| `processed_at` | `TIMESTAMPTZ DEFAULT now()` | коли записала функція |

Обмеження `readings_sensor_time_uq UNIQUE (sensor_id, measured_at)`.

## Одна таблиця з полем типу чи таблиця на кожен тип

Обрано **одну таблицю з полем `sensor_type`**.

| | Одна таблиця | Таблиця на тип |
|---|---|---|
| Запит history | один SQL для будь-якого сенсора | треба знати тип і вибрати таблицю (або `UNION`) |
| Новий тип сенсора | нове значення в `CHECK`, код запису не змінюється | нова таблиця, міграція, нова гілка запису |
| Запис пачки змішаних типів | один `INSERT` на пачку | кілька `INSERT` у різні таблиці |
| Індекси | один | по одному на таблицю |
| Специфічні поля типу | спільні колонки (`normalized_*`, `object_key`) частково порожні | кожна таблиця має лише свої колонки, строгі типи і `NOT NULL` |
| Дуже великі обсяги одного типу | таблиця росте для всіх; лікується партиціюванням за часом | кожну таблицю можна обслуговувати окремо |

У наших сенсорів однакова форма даних (число + одиниця + час + місце), і відрізняються вони лише правилами обробки. Тому одна таблиця простіша і не втрачає нічого суттєвого. Таблиці на тип мали б сенс, якби в типів були зовсім різні поля (наприклад, камера з десятком атрибутів зображення).

## Індекс для запитів за сенсором і часом

Запит history завжди має вигляд «один `sensor_id` + діапазон `measured_at` + сортування за часом від нових до старих + `LIMIT`». Для такого запиту ідеальний B-tree за `(sensor_id, measured_at)`: рівність по першій колонці, діапазон по другій, а `ORDER BY measured_at DESC` — це обхід індексу у зворотному напрямку без окремого сортування. `LIMIT` зупиняє обхід після N рядків.

Окремий індекс не потрібен: `UNIQUE (sensor_id, measured_at)` уже створює саме такий B-tree (`readings_sensor_time_uq`). Один індекс дає і ідемпотентність (`ON CONFLICT`), і швидке читання історії. Кожен додатковий індекс уповільнював би вставку, а запис тут найчастіша операція.

Перевірка (29.11.2026, 901 рядок):

```powershell
..\scripts\sql.ps1 "EXPLAIN SELECT * FROM readings WHERE sensor_id = 'temp-001' AND measured_at BETWEEN '2026-11-29 11:31:30+00' AND '2026-11-29 11:31:35+00' ORDER BY measured_at DESC LIMIT 3"
```
```
Limit  (cost=0.28..7.01 rows=3 width=185)
  ->  Index Scan Backward using readings_sensor_time_uq on readings  (cost=0.28..83.37 rows=37 width=185)
        Index Cond: ((sensor_id = 'temp-001'::text) AND (measured_at >= '2026-11-29 11:31:30+00'::timestamp with time zone) AND (measured_at <= '2026-11-29 11:31:35+00'::timestamp with time zone))
```

`Index Scan Backward` — PostgreSQL іде по індексу від найновішого запису, без вузла `Sort`, і зупиняється після 3 рядків (`Limit`). Обидві умови (сенсор і діапазон часу) перевіряються в самому індексі (`Index Cond`).

## `GET /sensors/{sensor_id}/history`

Функція `cloudlab3-history` (`functions/history/handler.py`) за тим самим API Gateway, що й приймач (`terraform/history.tf`, інтеграція `AWS_PROXY`). Потрібен той самий заголовок `x-api-key`.

| Параметр | Обов'язковий | За замовчуванням | Правило |
|---|---|---|---|
| `sensor_id` (шлях) | так | — | `^[A-Za-z0-9_-]{1,64}$` |
| `from` | ні | `to` − 24 год | ISO 8601; без часової зони вважається UTC |
| `to` | ні | зараз | ISO 8601; `from` ≤ `to` |
| `limit` | ні | 100 | 1–1000 |

Відповідь — масив вимірів від нових до старих. Неправильні параметри → `400 {"message": "..."}`, без ключа → `403`, немає даних → `200 []`.

SQL (параметризований, через Data API):

```sql
SELECT to_char(measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') AS measured_at,
       sensor_type, value, unit, lat, lon, status,
       normalized_value, normalized_unit, delta, note, object_key
FROM readings
WHERE sensor_id = :sensor_id AND measured_at >= :from_ts AND measured_at <= :to_ts
ORDER BY measured_at DESC
LIMIT :limit
```

Приклад (29.11.2026):

```powershell
curl.exe -s "$BASE/sensors/temp-001/history?from=2026-11-29T11:32:01Z&to=2026-11-29T11:32:02Z&limit=2" -H "x-api-key: $KEY"
```
```json
[
  {
    "measured_at": "2026-11-29T11:32:01.440Z",
    "sensor_type": "temperature",
    "value": 19.14,
    "unit": "°C",
    "location": {"lat": 50.411896, "lon": 30.495938},
    "status": "ok",
    "normalized_value": 66.45,
    "normalized_unit": "°F",
    "delta": -2.48,
    "note": null,
    "object_key": null
  },
  {
    "measured_at": "2026-11-29T11:32:01.340Z",
    "sensor_type": "temperature",
    "value": 120.0,
    "unit": "°C",
    "location": {"lat": 50.411896, "lon": 30.495938},
    "status": "out_of_range",
    "normalized_value": 248.0,
    "normalized_unit": "°F",
    "delta": 100.47,
    "note": "outside -40.0..60.0 °C",
    "object_key": null
  }
]
```

Новіший вимір іде першим. `delta` рахується від останнього `ok`-значення, тому після аномалії 120 °C нормальне 19.14 °C має `delta = -2.48`, а не −100. Ці 900 повідомлень розбирали 5 екземплярів паралельно і не по порядку (накопичена черга), тому «попереднє» — це найближче раніше `ok`-значення, яке вже було в БД на момент обробки, а не обов'язково сусіднє за часом.

Зручно в PowerShell таблицею:

```powershell
Invoke-RestMethod "$BASE/sensors/temp-001/history?limit=5" -Headers @{"x-api-key"=$KEY} | Format-Table measured_at, value, unit, status, note
```

Помилки (29.11.2026):

```
GET /v1/sensors/temp-001/history?limit=0           → 400 {"message": "'limit' must be between 1 and 1000"}
GET /v1/sensors/temp-001/history?limit=5 (без ключа) → 403 {"message": "Forbidden: missing or invalid x-api-key"}
```

## Як функції підключаються до БД

```
Lambda (поза VPC) ──HTTPS, IAM підпис──▶ RDS Data API ──▶ Aurora PostgreSQL Serverless v2 (приватні підмережі)
                    rds-data:ExecuteStatement          бере логін/пароль з секрету Secrets Manager
```

- Aurora лежить у двох приватних підмережах (`terraform/network.tf`) без інтернет-шлюзу. Її security group не має жодного вхідного правила, тож мережевого доступу до порту 5432 немає ні з інтернету, ні з Lambda.
- Увімкнено **RDS Data API** (`enable_http_endpoint = true` у `terraform/database.tf`). Функція не відкриває TCP-з'єднання з PostgreSQL, а робить HTTPS-виклик `rds-data:ExecuteStatement` з boto3 (`functions/common/db.py`). Драйвер PostgreSQL у пакеті функції не потрібен.
- Пароль генерує і зберігає сам RDS у Secrets Manager (`manage_master_user_password = true`). У коді, змінних Terraform, стані чи репо його немає. Функція отримує тільки ARN секрету й кластера (`DB_SECRET_ARN`, `DB_CLUSTER_ARN`), а IAM-роль дозволяє `rds-data:ExecuteStatement` на цей кластер і `secretsmanager:GetSecretValue` на цей секрет (`terraform/iam.tf`).
- Тому функціям **не потрібен VPC**. Не потрібні ENI, NAT для доступу до SQS/CloudWatch, VPC-ендпоінти, і немає додаткової затримки холодного старту від підключення до VPC.
- БД масштабується від 0 до 2 ACU і засинає через 15 хв простою (`db_min_acu = 0`, `db_auto_pause_seconds = 900`). Перший запит після сну отримує `DatabaseResumingException`. `db.execute` повторює його кожні 2.5 с, поки БД прокидається (~15 с). `scripts/sql.ps1` робить так само.

Ціна такого підходу: кожен запит — це HTTP-виклик (десятки мілісекунд замість кількох для готового з'єднання), відповідь обмежена 1 МБ, а Data API не підтримує деяких можливостей PostgreSQL (наприклад, `LISTEN/NOTIFY`, `COPY`). Для пачок по 25 рядків і коротких запитів історії це не має значення.

## Чому одночасні з'єднання — обмеження для serverless-функцій

У звичайного сервера (контейнера з Лаб 1–2) є один процес і пул на 5–20 з'єднань, спільний для всіх запитів. У Lambda кожен паралельний екземпляр — окреме середовище з власною пам'яттю, і пулу між ними немає:

- **Кількість з'єднань = кількість екземплярів.** Під навантаженням Lambda за секунди піднімає сотні екземплярів, і кожен відкриває своє з'єднання. У PostgreSQL `max_connections` обмежений пам'яттю (кожне з'єднання — окремий серверний процес), тож БД починає відмовляти (`too many connections`) або витрачає пам'ять на з'єднання замість кешу.
- **«Завислі» з'єднання.** Екземпляр, що простоює, заморожується, але його з'єднання лишається відкритим, поки його не закриє таймаут. Вони займають слоти, хоча нічого не роблять.
- **Холодний старт дорожчає.** Кожен новий екземпляр проходить TCP + TLS + автентифікацію, а це додаткові десятки-сотні мілісекунд.
- **Повтори посилюють проблему.** Помилка з'єднання → повідомлення повертається в чергу → нові виклики → ще більше спроб підключитися.

Як це вирішують:

| Спосіб | Як допомагає | У нашому проєкті |
|---|---|---|
| Data API (HTTP замість з'єднань) | з'єднаннями керує AWS, функція їх не тримає | **так**, основне рішення |
| Обмеження паралельності | менше екземплярів → менше одночасних запитів до БД | **так**, `maximum_concurrency = 5` у event source mapping |
| Пачки | одна вставка на 25 повідомлень замість 25 вставок | **так**, `batch_size = 25` + multi-row `INSERT` |
| RDS Proxy | пул з'єднань між Lambda і БД, повторне використання з'єднань | ні: платний і потребує VPC; Data API закриває ту саму проблему |
| З'єднання поза обробником | одне з'єднання на екземпляр, а не на кожен виклик | неактуально з Data API |
| NoSQL з HTTP-доступом (DynamoDB) | з'єднань немає взагалі | бонус 6 |
