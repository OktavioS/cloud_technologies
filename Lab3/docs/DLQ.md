# Dead-letter queue (бонус 5)

## Налаштування

| Що | Значення | Де |
|---|---|---|
| Основна черга | `cloudlab3-readings`, visibility timeout 180 с | `terraform/queue.tf` |
| DLQ | `cloudlab3-readings-dlq`, зберігає 14 днів | `terraform/queue.tf` |
| Кількість спроб | `maxReceiveCount = 3` (`var.max_receive_count`) | `redrive_policy` основної черги |
| Хто може слати в DLQ | лише `cloudlab3-readings` | `aws_sqs_queue_redrive_allow_policy` |
| Повідомлення, які функція не змогла обробити | повертаються через `batchItemFailures` | `functions/processor/handler.py` |
| Пауза перед повтором | 5 с замість 180 с (`ChangeMessageVisibility`, `var.retry_delay_seconds`) | `retry_soon()` у `handler.py` |
| Алерт | `cloudlab3-dlq-not-empty`: у DLQ > 0 повідомлень → SNS → email | `terraform/monitoring.tf` |

Як це працює: щоразу, коли Lambda отримує повідомлення з черги, SQS збільшує його `ApproximateReceiveCount`. Якщо функція повертає його id у `batchItemFailures`, Lambda не видаляє повідомлення, і після visibility timeout воно знову стає доступним. Коли лічильник перевищує `maxReceiveCount = 3`, SQS не віддає повідомлення вчетверте, а переносить його в DLQ. Звідти його вже ніхто автоматично не читає: воно не губиться і не повторюється вічно.

Чому пауза 5 с: стандартна пауза дорівнює visibility timeout (180 с), тож бите повідомлення потрапило б у DLQ лише через 6–9 хв. Функція одразу скорочує видимість невдалих повідомлень до 5 с, і три спроби вкладаються приблизно в 15 с. Visibility timeout самої черги лишається 180 с, щоб повідомлення, які функція ще обробляє, не видавалися повторно.

Що вважається «не вдалося обробити»: тіло не JSON, немає обов'язкового поля, невідомий тип, нечислове значення, дата, якої не існує, або помилка запису саме цього рядка в БД. Значення поза діапазоном (`120 °C`) — не помилка: воно зберігається зі статусом `out_of_range`.

## Демо (29.11.2026)

Бите повідомлення `docs/samples/bad-date.json` має правильний формат (`measured_at` відповідає шаблону ISO 8601), тому API Gateway його приймає. Але такої дати не існує: 13-й місяць, 45-те число, 25:61.

```json
{"sensor_id": "temp-999", "sensor_type": "temperature", "value": 21.0, "unit": "°C",
 "location": {"lat": 50.45, "lon": 30.52}, "measured_at": "2026-13-45T25:61:00Z"}
```

Паралельно працював емулятор (3 сенсори × 100 мс, 60 с):

```powershell
docker run -d --name emu -e TARGET_URL=$URL -e API_KEY=$KEY -e DURATION_SECONDS=60 cloudlab3-emulator
curl.exe -s -i -X POST $URL -H "x-api-key: $KEY" -H "Content-Type: application/json" --data-binary "@..\docs\samples\bad-date.json"
```
```
HTTP/1.1 202 Accepted
{"message_id": "4c77b925-4f7a-419f-8af2-bd8ec121865a"}
```

Лог функції (`aws logs tail /aws/lambda/cloudlab3-processor --since 3m | Select-String "REJECT|failed=1"`):

```
12:23:28.222 REJECT message=4c77b925-... attempt=1 reason=ValueError: measured_at '2026-13-45T25:61:00Z' is not a real date/time
12:23:28.516 BATCH received=2 inserted=1 duplicates=0 failed=1 statuses={'ok': 1}
12:23:33.973 REJECT message=4c77b925-... attempt=2 reason=ValueError: ...
12:23:34.089 BATCH received=4 inserted=3 duplicates=0 failed=1 statuses={'ok': 3}
12:23:39.157 REJECT message=4c77b925-... attempt=3 reason=ValueError: ...
12:23:39.328 BATCH received=11 inserted=10 duplicates=0 failed=1 statuses={'ok': 10}
```

Три спроби з інтервалом ~5 с. У тих самих пачках нормальні повідомлення записалися (`inserted=1`, `3`, `10`): бите повідомлення не заблокувало пачку.

Черги (`scripts\dlq.ps1 count`):

```
cloudlab3-readings           visible=0      in_flight=16
cloudlab3-readings-dlq       visible=1      in_flight=0
```

(`in_flight=16` — повідомлення емулятора, які саме в цей момент обробляла функція.)

Вміст DLQ (`scripts\dlq.ps1 peek`):

```
MessageId    : 4c77b925-4f7a-419f-8af2-bd8ec121865a
ReceiveCount : 4
SentAt       : 14:23:26
Body         : { "sensor_id": "temp-999", ..., "measured_at": "2026-13-45T25:61:00Z" }
```

Той самий `MessageId`, що повернув API Gateway. `ReceiveCount` 4 = 3 спроби функції + перегляд з DLQ.

Емулятор у цей час: `DONE in 60s: sent=1800 ok=1800 errors=0`. У БД `SELECT count(*) FROM readings WHERE sensor_id = 'temp-999'` → `0`.

Лист від алерту прийшов о 14:27 (повідомлення потрапило в DLQ о 14:23:39). Лист `OK` о 14:24 — це початковий стан алерту одразу після `terraform apply`:

![Листи алерту DLQ](img/dlq-alarm-email.png)

## Хто і як розбирає DLQ

1. **Сповіщення.** Алерт `cloudlab3-dlq-not-empty` переходить в `ALARM`, щойно в DLQ з'являється хоч одне повідомлення, і SNS надсилає лист на пошту з `terraform.tfvars`. Коли DLQ спорожніє, приходить лист `OK`. Чергувати й вручну дивитися на чергу не треба.
2. **Причина.** Черговий інженер (у лабі — я) дивиться повідомлення і лог:
   ```powershell
   ..\scripts\dlq.ps1 peek
   aws logs tail /aws/lambda/cloudlab3-processor --since 1h | Select-String "REJECT|FAIL"
   ```
   `peek` читає повідомлення, не видаляючи їх (вони ховаються на 15 с і повертаються). У рядку `REJECT` записано причину й номер спроби.
3. **Рішення.**
   - Помилка в даних сенсора (як тут) — повідомлення не виправити, його лишають для аналізу і видаляють (`dlq.ps1 purge`) або воно саме зникне через 14 днів. Сенсор/прошивку виправляють окремо.
   - Помилка в нашому коді або тимчасова проблема (БД була недоступна, баг у правилах) — виправляють код, `terraform apply`, а потім повертають повідомлення в основну чергу: `dlq.ps1 redrive` (`aws sqs start-message-move-task`). Функція обробить їх заново, а ідемпотентність гарантує, що дублів не буде.
