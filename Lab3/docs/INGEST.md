# Приймання даних у чергу (завдання 2)

## Як це працює

```
емулятор ──POST /v1/readings──▶ API Gateway (REST) ──SendMessage──▶ SQS cloudlab3-readings
            x-api-key             1. перевірка ключа (403)
                                  2. перевірка JSON-схеми (400)
                                  3. 202 + message_id
```

Окремої функції-приймача немає: API Gateway сам кладе тіло запиту в чергу (інтеграція типу `AWS` з SQS). Код: `terraform/api.tf`, роль із правом лише `sqs:SendMessage` на одну чергу: `terraform/iam.tf`.

| Що | Де в коді |
|---|---|
| Ендпоінт `POST /readings`, `api_key_required = true` | `aws_api_gateway_method.post_readings` |
| JSON-схема повідомлення | `local.reading_schema`, `aws_api_gateway_model.reading` |
| Перевірка тіла до інтеграції | `aws_api_gateway_request_validator.body` |
| Запис у SQS (`Action=SendMessage`, тіло без змін + атрибут `sensor_type`) | `aws_api_gateway_integration.post_readings` |
| 202 і `message_id` з відповіді SQS | `aws_api_gateway_integration_response.accepted` |
| Текст помилок 400 / 403 | `aws_api_gateway_gateway_response.*` |
| Ключ, ліміти 500 запитів/с (сплеск 1000), квота 2 млн/міс | `aws_api_gateway_api_key`, `aws_api_gateway_usage_plan` |

Ключ створює AWS. Він є тільки в стані Terraform (не в репо) і видається командою `terraform output -raw api_key`.

## Схема повідомлення

| Поле | Тип | Правило |
|---|---|---|
| `sensor_id` | string | `^[A-Za-z0-9_-]{1,64}$` |
| `sensor_type` | string | один з `temperature`, `humidity`, `illumination`, `camera` |
| `value` | number | число |
| `unit` | string | 1–16 символів |
| `location` | object | `lat` від −90 до 90, `lon` від −180 до 180, обидва обов'язкові |
| `measured_at` | string | ISO 8601 UTC: `YYYY-MM-DDTHH:MM:SS[.ffffff]Z` |
| `object_key` | string | необов'язкове, лише для камери (бонус 7) |

Обов'язкові всі поля, крім `object_key`. Зайві поля заборонені (`additionalProperties: false`).

Приклад (`docs/samples/valid.json`):

```json
{
  "sensor_id": "temp-001",
  "sensor_type": "temperature",
  "value": 21.37,
  "unit": "°C",
  "location": {"lat": 50.4632, "lon": 30.5011},
  "measured_at": "2026-11-29T11:19:16.323Z"
}
```

## Перевірка з curl (PowerShell)

```powershell
cd D:\univer\Cloud_Technologies\Lab3\terraform
$URL = terraform output -raw ingest_url
$KEY = terraform output -raw api_key
```

Без ключа → **403**:

```powershell
curl.exe -s -i -X POST $URL -H "Content-Type: application/json" --data-binary "@..\docs\samples\valid.json"
```
```
HTTP/1.1 403 Forbidden
x-amzn-ErrorType: ForbiddenException

{"message": "Forbidden: missing or invalid x-api-key"}
```

З ключем, правильне тіло → **202**:

```powershell
curl.exe -s -i -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\valid.json"
```
```
HTTP/1.1 202 Accepted

{"message_id": "f07cbff5-9464-4246-80b9-cd850cb5d35a"}
```

`message_id` — це `MessageId`, який повернула SQS.

З ключем, неправильне тіло (`docs/samples/invalid.json`: тип `wind`, `value` — рядок, `lat` = 200, немає `measured_at`) → **400**:

```powershell
curl.exe -s -i -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\invalid.json"
```
```
HTTP/1.1 400 Bad Request
x-amzn-ErrorType: BadRequestException

{"message": "Invalid request body", "errors": "[object has missing required properties ([\"measured_at\"])]"}
```

API Gateway повідомляє першу знайдену помилку схеми. У чергу таке повідомлення не потрапляє.

Емулятор проти хмари (29.11.2026, 30 с, 3 сенсори по 100 мс):

```
DONE in 30s: sent=900 ok=900 errors=0 (4xx=0 5xx=0 net=0) by_type={'temperature': 300, 'humidity': 300, 'illumination': 300}
```

## Чому приймач не обробляє дані сам

- **Швидка відповідь.** Сенсор чекає лише на запис у чергу (мілісекунди), а не на БД і розрахунки. Повільна чи зайнята БД не гальмує приймання.
- **Буфер під сплески.** Якщо сенсорів стане в 10 разів більше, черга накопичить повідомлення, а обробники розберуть їх зі своєю швидкістю. Без черги надлишок отримав би 5xx і дані зникли б.
- **Збій обробки не втрачає даних.** Помилка у функції чи недоступна БД → повідомлення лишається в черзі й буде повторене, а після 3 невдач іде в DLQ.
- **Розділення відповідальності.** Приймач тільки автентифікує, перевіряє формат і кладе в чергу. Логіку обробки можна змінювати й перерозгортати, не чіпаючи адреси і ключа, якими користуються сенсори.
- **Дешевше й простіше.** Без функції-приймача немає холодного старту і плати за виклики на кожне повідомлення. Валідацію схемою робить сам API Gateway.
