# Лаба 3 — обробка даних IoT-сенсорів безсерверними технологіями

Умова: https://github.com/ovovchak/cloud_labs_2026/blob/main/lab3.md

Емулятор надсилає показники сенсорів (температура, вологість, освітленість, камера) на публічний ендпоінт. API Gateway кладе їх у чергу SQS, Lambda-функції обробляють і зберігають результат в Aurora PostgreSQL та сирі дані в DynamoDB, знімки камери лежать в S3. Окремий запит повертає історію сенсора. Постійно запущених серверів немає. Уся інфраструктура описана в Terraform, регіон `eu-north-1`.

Повна схема й роль кожного компонента: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

```
емулятор → API Gateway (x-api-key, схема) → SQS → λ processor → Aurora (оброблені) + DynamoDB (сирі)
                                             └→ DLQ після 3 невдач
камера → /uploads → presigned POST → S3;  повідомлення з object_key → той самий шлях
клієнт → GET /sensors/{id}/history → λ history → Aurora / DynamoDB (+ presigned GET на знімки)
```

## Публічна адреса

```
https://wnq6abnx7f.execute-api.eu-north-1.amazonaws.com/v1
```

| Метод | Шлях | Що робить |
|---|---|---|
| `POST` | `/readings` | вимір у чергу → `202 {"message_id"}` / `400` / `403` |
| `GET` | `/sensors/{sensor_id}/history?from&to&limit&source` | історія від нових до старих (`source=sql` за замовчуванням або `nosql`) |
| `POST` | `/uploads` | presigned POST для знімка камери в S3 |

Для всіх запитів потрібен заголовок `x-api-key` (`terraform output -raw api_key`). Після `terraform destroy` → `apply` адреса й ключ змінюються.

## Виконання вимог

| № | Завдання | Бали | Звіт |
|---|---|---|---|
| 1 | Емулятор сенсорів | 3 | [`emulator/README.md`](emulator/README.md) |
| 2 | Приймання в чергу | 2 | [`docs/INGEST.md`](docs/INGEST.md) |
| 3 | Обробка функціями | 3 | [`docs/PROCESSING.md`](docs/PROCESSING.md) |
| 4 | Зберігання та читання історії | 2 | [`docs/DATA.md`](docs/DATA.md) |
| 5* | Dead-letter queue | 1 | [`docs/DLQ.md`](docs/DLQ.md) |
| 6* | NoSQL-сховище сирих даних | 2 | [`docs/NOSQL.md`](docs/NOSQL.md) |
| 7* | Бінарні дані в S3 | 2 | [`docs/BLOB.md`](docs/BLOB.md) |

## Структура

```
Lab3/
  emulator/            емулятор (Dockerfile, compose.yaml, README) + local_receiver/ для перевірки без хмари
  functions/
    common/db.py       виклики RDS Data API (з очікуванням, поки БД прокидається)
    processor/         обробка черги: handler.py (розбір, запис, DLQ), rules.py (правила за типом)
    history/           GET /sensors/{id}/history
    uploads/           POST /uploads (presigned POST)
    migrate/           схема БД (schema.sql) і функція, що її застосовує
  terraform/           уся інфраструктура: api, queue, functions, history, storage, database, network,
                       dynamodb, iam, monitoring, budget, variables, outputs
  scripts/
    sql.ps1            SQL-запит до Aurora через Data API
    dlq.ps1            count | peek | redrive | purge для DLQ
  docs/                звіти за завданнями, ARCHITECTURE.md, samples/ (тіла запитів), img/
```

## Розгортання

Потрібні Terraform ≥ 1.6, AWS CLI (користувач `lab-admin`, регіон `eu-north-1`), Docker Desktop.

```powershell
cd D:\univer\Cloud_Technologies\Lab3\terraform
copy terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars
terraform init
terraform apply
```

У `terraform.tfvars` вписати лише `budget_email`. `apply` триває 10–15 хв (найдовше — Aurora). Після нього підтвердити підписку SNS з листа «AWS Notification - Subscription Confirmation».

Змінні для наступних команд (у кожному новому вікні PowerShell, з папки `terraform`):

```powershell
$KEY = terraform output -raw api_key
$URL = terraform output -raw ingest_url
$BASE = terraform output -raw api_base_url
$BUCKET = terraform output -raw snapshots_bucket
```

Емулятор:

```powershell
cd ..\emulator
docker build -t cloudlab3-emulator .
cd ..\terraform
docker run --rm -e TARGET_URL=$URL -e API_KEY=$KEY -e DURATION_SECONDS=300 -e CAMERA_COUNT=1 cloudlab3-emulator
```

## Сценарій захисту

Вікно 1, логи функції наживо:

```powershell
aws logs tail /aws/lambda/cloudlab3-processor --follow --since 1m
```

Вікно 2:

```powershell
docker run --rm -e TARGET_URL=$URL -e API_KEY=$KEY -e DURATION_SECONDS=300 -e CAMERA_COUNT=1 cloudlab3-emulator
```

Вікно 3, поки працює емулятор:

```powershell
..\scripts\sql.ps1 "SELECT sensor_type, status, count(*) AS n FROM readings GROUP BY 1, 2 ORDER BY 1, 2"
..\scripts\sql.ps1 "SELECT sensor_id, measured_at, value, unit, status, note FROM readings ORDER BY processed_at DESC LIMIT 10"
Invoke-RestMethod "$BASE/sensors/temp-001/history?limit=5" -Headers @{"x-api-key"=$KEY} | Format-Table measured_at, value, unit, status, note
Invoke-RestMethod "$BASE/sensors/temp-001/history?limit=5&source=nosql" -Headers @{"x-api-key"=$KEY} | Format-Table measured_at, value, unit, message_id
$h = Invoke-RestMethod "$BASE/sensors/cam-001/history?limit=1" -Headers @{"x-api-key"=$KEY}; Start-Process $h[0].image_url
```

Помилки й ідемпотентність:

```powershell
curl.exe -s -i -X POST $URL -H "Content-Type: application/json" --data-binary "@..\docs\samples\valid.json"
curl.exe -s -i -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\invalid.json"
curl.exe -s -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\valid.json"
curl.exe -s -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\bad-date.json"
..\scripts\dlq.ps1 count
..\scripts\dlq.ps1 peek
```

Очікується: 403 без ключа, 400 на невалідне тіло, `[duplicate, skipped]` у логах на повтор `valid.json`, бите повідомлення через ~15 с у DLQ.

## Видалення

```powershell
terraform destroy
terraform state list
```

`state list` має бути порожнім. Бакет S3 видаляється разом зі знімками (`force_destroy`).
