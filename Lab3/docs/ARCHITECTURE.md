# Архітектура

Конвеєр обробки даних IoT-сенсорів без постійно запущених серверів: усе, крім емулятора, — керовані сервіси AWS, які оплачуються за виклик або за обсяг. Регіон `eu-north-1`, уся інфраструктура — `terraform/`.

## Схема

```mermaid
flowchart LR
    subgraph local["Ноутбук / Docker"]
        EM["Емулятор<br/>temp / hum / lux кожні 20–100 мс<br/>cam кожні 10–30 с"]
    end

    subgraph aws["AWS eu-north-1"]
        APIGW["API Gateway REST /v1<br/>x-api-key, usage plan,<br/>JSON-схема"]
        UP["λ uploads<br/>presigned POST"]
        S3[("S3<br/>cloudlab3-snapshots<br/>приватний, 7 днів")]
        Q[("SQS<br/>cloudlab3-readings")]
        DLQ[("SQS DLQ<br/>readings-dlq")]
        P["λ processor<br/>правила за типом,<br/>ідемпотентний запис"]
        DDB[("DynamoDB<br/>readings-raw<br/>PK sensor_id, SK measured_at")]
        AUR[("Aurora PostgreSQL<br/>Serverless v2 0–2 ACU<br/>таблиця readings")]
        H["λ history"]
        MIG["λ migrate<br/>схема при apply"]
        CW["CloudWatch Logs<br/>+ алерт DLQ → SNS → email"]
    end

    CLIENT["Клієнт / curl / браузер"]

    EM -- "1. POST /readings" --> APIGW
    EM -- "a. POST /uploads" --> APIGW
    APIGW -- "SendMessage<br/>(без Lambda)" --> Q
    APIGW --> UP
    UP -. "підписане посилання" .-> EM
    EM -- "b. JPEG напряму" --> S3
    Q -- "пачки до 25<br/>≤ 5 паралельно" --> P
    Q -- "після 3 невдач" --> DLQ
    P -- "PutItem<br/>attribute_not_exists" --> DDB
    P -- "Data API<br/>INSERT … ON CONFLICT DO NOTHING" --> AUR
    P -- "HeadObject" --> S3
    MIG -- "Data API" --> AUR
    CLIENT -- "GET /sensors/{id}/history" --> APIGW
    APIGW --> H
    H -- "Data API (source=sql)" --> AUR
    H -- "Query (source=nosql)" --> DDB
    H -. "presigned GET" .-> S3
    P --> CW
    DLQ --> CW
```

## Компоненти

| Компонент | Роль | Terraform | Код |
|---|---|---|---|
| Емулятор | 3 типи сенсорів + камера, лічильники відправлених і помилок; єдиний компонент поза AWS | — | `emulator/` |
| API Gateway (REST, стадія `v1`) | єдина публічна точка входу: перевірка `x-api-key`, ліміти (500 rps, сплеск 1000, 2 млн/міс), валідація JSON-схемою, маршрутизація | `api.tf`, `history.tf`, `storage.tf` | — |
| `POST /readings` → SQS | приймання без обробки: тіло повідомлення без змін іде в чергу, клієнту повертається 202 + `message_id` | `api.tf`, роль `apigw_sqs` в `iam.tf` | — |
| SQS `cloudlab3-readings` | буфер між прийманням і обробкою, доставка щонайменше один раз | `queue.tf` | — |
| SQS DLQ | повідомлення, які 3 рази не вдалося обробити; алерт `cloudlab3-dlq-not-empty` | `queue.tf`, `monitoring.tf` | `scripts/dlq.ps1` |
| λ `cloudlab3-processor` | розбір, правила за типом (діапазони, конвертація, відхилення, аномалії, перевірка знімка), запис у DynamoDB та Aurora, `batchItemFailures` | `functions.tf`, `iam.tf` | `functions/processor/` |
| DynamoDB `cloudlab3-readings-raw` | сирі виміри, PK `sensor_id`, SK `measured_at`, TTL 30 днів | `dynamodb.tf` | — |
| Aurora PostgreSQL Serverless v2 | оброблені виміри (`readings`), запити історії; приватні підмережі, доступ лише через Data API, пароль у Secrets Manager (керує RDS), засинає без запитів | `network.tf`, `database.tf` | `functions/migrate/schema.sql` |
| λ `cloudlab3-migrate` | створює та оновлює схему; Terraform викликає її, коли змінюється `schema.sql` | `functions.tf` | `functions/migrate/` |
| λ `cloudlab3-history` | `GET /sensors/{id}/history?from&to&limit&source`, від нових до старих; `image_url` для камери | `history.tf` | `functions/history/` |
| λ `cloudlab3-uploads` | `POST /uploads`: presigned POST у S3 на 5 хв, лише JPEG ≤ 1 МБ | `storage.tf` | `functions/uploads/` |
| S3 `cloudlab3-snapshots-<account>` | знімки камери; приватний, шифрований, видаляються через 7 днів | `storage.tf` | — |
| CloudWatch Logs + SNS | логи всіх функцій (7 днів), лист при появі повідомлень у DLQ | `functions.tf`, `monitoring.tf` | — |
| AWS Budgets | лист при 50 % фактичних і 100 % прогнозованих витрат від $10/міс | `budget.tf` | — |

## Шлях одного виміру

1. Емулятор → `POST /v1/readings` з `x-api-key`.
2. API Gateway перевіряє ключ (інакше 403) і схему (інакше 400), кладе тіло в SQS і повертає `202 {"message_id"}`. Тут немає ні коду, ні БД, тому відповідь швидка за будь-якого навантаження.
3. Lambda-сервіс опитує чергу і викликає `processor` пачками (до 25 повідомлень або 1 с, не більше 5 викликів паралельно).
4. `processor` записує сирий вимір у DynamoDB, застосовує правила і пише результат в Aurora одним `INSERT … ON CONFLICT DO NOTHING`. Повтор того самого виміру нічого не змінює.
5. Невдалі повідомлення повертаються в чергу через 5 с, а після 3-ї спроби переходять у DLQ (з листом на пошту).
6. Клієнт → `GET /v1/sensors/{id}/history` → `history` читає Aurora (або DynamoDB з `source=nosql`) і повертає масив від нових до старих.

## Безпека

- Немає секретів у коді, образі, репо чи змінних Terraform: пароль БД генерує і зберігає RDS (Secrets Manager), ключ API створює AWS (видно лише через `terraform output -raw api_key`). `terraform.tfvars`, `*.tfstate`, `.env` — у `.gitignore`.
- У кожної функції своя IAM-роль лише з потрібними діями на конкретних ресурсах (наприклад, `history` може тільки `dynamodb:Query` на одну таблицю).
- БД не має публічного ендпоінта й вхідних правил у security group. S3-бакет закритий (`public_access_block`), знімки доступні тільки за підписаними посиланнями.
- Усі дані зашифровані (Aurora `storage_encrypted`, DynamoDB SSE, S3 AES256, SQS SSE).

## Вартість

Без навантаження майже нічого не коштує: API Gateway, Lambda, SQS, DynamoDB on-demand і S3 тарифікуються за використання, Aurora засинає через 15 хв (0 ACU) і тоді оплачується лише зберігання. Під час демо (кілька хвилин, ~30 повідомлень/с) Aurora працює на 0.5–2 ACU. Після захисту — `terraform destroy`.
