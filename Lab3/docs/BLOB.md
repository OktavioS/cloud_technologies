# Бінарні дані в об'єктному сховищі (бонус 7)

Четвертий тип сенсора — камера `cam-NNN`. Раз на 10–30 с вона робить знімок (JPEG до 1 МБ). Знімок іде **напряму в S3**, а в черзі й БД лише невелике повідомлення з ключем об'єкта.

## Послідовність

```mermaid
sequenceDiagram
    participant C as Камера (емулятор)
    participant G as API Gateway
    participant U as Lambda uploads
    participant S as S3 cloudlab3-snapshots
    participant Q as SQS
    participant P as Lambda processor
    participant DB as Aurora + DynamoDB
    participant H as Lambda history
    participant V as Клієнт / браузер

    C->>G: POST /uploads {sensor_id, content_type} + x-api-key
    G->>U: виклик
    U-->>C: 201 {object_key, upload.url, upload.fields (підпис, політика)}<br/>діє 5 хв, тільки цей ключ, JPEG ≤ 1 МБ
    C->>S: POST multipart (поля політики + файл), без x-api-key
    S-->>C: 204 (S3 перевірив підпис, тип і розмір)
    C->>G: POST /readings {sensor_type: camera, value: розмір, unit: bytes, object_key}
    G->>Q: SendMessage (як для будь-якого сенсора)
    Q->>P: пачка
    P->>S: HeadObject(object_key): чи є файл і який розмір
    P->>DB: рядок з object_key (без самого знімка)
    V->>G: GET /sensors/cam-001/history + x-api-key
    G->>H: виклик
    H->>DB: виміри з object_key
    H-->>V: [{..., object_key, image_url (presigned GET, 15 хв)}]
    V->>S: GET image_url
    S-->>V: JPEG
```

## Де це в коді

| Крок | Файл |
|---|---|
| Бакет: приватний (`public_access_block`), шифрування AES256, знімки видаляються через 7 днів, `force_destroy` для `terraform destroy` | `terraform/storage.tf` |
| `POST /uploads` → Lambda `cloudlab3-uploads`, `api_key_required = true` | `terraform/storage.tf` |
| Видача presigned POST: унікальний ключ `camera/<sensor>/<рік>/<міс>/<день>/<час>-<uuid>.jpg`, 300 с, `Content-Type = image/jpeg`, `content-length-range 1..1048576` | `functions/uploads/handler.py` |
| Камера: JPEG, `/uploads`, завантаження в S3, повідомлення в `/readings` | `emulator/emulator.py` (`snapshot`, `run_camera`) |
| Обробка: `HeadObject` → розмір; `missing_object`, якщо файлу немає; `out_of_range`, якщо > 1 МБ; `anomaly`, якщо розмір не збігається з повідомленням | `functions/processor/handler.py` (`object_size`), `rules.py` |
| `image_url` — presigned GET на 900 с для кожного запису з `object_key` (і з `source=sql`, і з `source=nosql`) | `functions/history/handler.py` (`add_image_urls`) |

Права: `uploads` може лише `s3:PutObject` у `camera/*` (з цим правом підписується посилання на завантаження); `processor` — `s3:GetObject` + `s3:ListBucket` (щоб відсутній файл давав 404, а не 403); `history` — `s3:GetObject` у `camera/*`. Публічного доступу до бакета немає.

## Перевірка (29.11.2026)

Емулятор 75 с з однією камерою:

```
12:46:07 cameras=1 every 10-30s upload_url=https://wnq6abnx7f.execute-api.eu-north-1.amazonaws.com/v1/uploads
12:46:11 camera cam-001 uploaded camera/cam-001/2026/11/29/124610-96c0048d5bca.jpg (397 KiB), message 446aa1c7-...
12:46:29 camera cam-001 uploaded camera/cam-001/2026/11/29/124628-96312d4af730.jpg (775 KiB), message 4871b25a-...
12:46:50 camera cam-001 uploaded camera/cam-001/2026/11/29/124650-7dda7751412e.jpg (359 KiB), message df0a699e-...
12:47:02 camera cam-001 uploaded camera/cam-001/2026/11/29/124702-bbc07d229140.jpg (390 KiB), message c3439c96-...
12:47:18 camera cam-001 uploaded camera/cam-001/2026/11/29/124718-a92f4160ab13.jpg (306 KiB), message 0d434598-...
12:47:22 DONE in 75s: sent=2250 ok=2250 errors=0 ... snapshots=5 (2.2 MiB) cam_errors=0
```

S3 (`aws s3 ls "s3://$BUCKET/camera/" --recursive`):

```
2026-11-29 14:46:12     406967 camera/cam-001/2026/11/29/124610-96c0048d5bca.jpg
2026-11-29 14:46:29     793725 camera/cam-001/2026/11/29/124628-96312d4af730.jpg
2026-11-29 14:46:51     367655 camera/cam-001/2026/11/29/124650-7dda7751412e.jpg
2026-11-29 14:47:03     398906 camera/cam-001/2026/11/29/124702-bbc07d229140.jpg
2026-11-29 14:47:19     313106 camera/cam-001/2026/11/29/124718-a92f4160ab13.jpg
```

Обробник (розмір з `HeadObject` збігся з повідомленням):

```
cam-001 2026-11-29T12:46:11.284Z 406967.0bytes = 397.4KiB -> ok
cam-001 2026-11-29T12:46:29.140Z 793725.0bytes = 775.1KiB -> ok
...
cam-001 2026-11-29T12:47:18.474Z 313106.0bytes = 305.8KiB -> ok
```

History камери:

```powershell
$h = Invoke-RestMethod "$BASE/sensors/cam-001/history?limit=3" -Headers @{"x-api-key"=$KEY}
$h | Format-Table measured_at, value, status, normalized_value, object_key
```
```
measured_at                 value status normalized_value object_key
2026-11-29T12:47:18.474Z 313106,0 ok                305,8 camera/cam-001/2026/11/29/124718-a92f4160ab13.jpg
2026-11-29T12:47:02.673Z 398906,0 ok                389,6 camera/cam-001/2026/11/29/124702-bbc07d229140.jpg
2026-11-29T12:46:50.820Z 367655,0 ok                359,0 camera/cam-001/2026/11/29/124650-7dda7751412e.jpg
```

`Start-Process $h[0].image_url` відкриває знімок за presigned-посиланням (у адресі видно `X-Amz-Algorithm`, `X-Amz-Credential`, …):

![Знімок за presigned URL](img/blob-snapshot.png)

Той самий об'єкт без підпису:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" "https://$BUCKET.s3.eu-north-1.amazonaws.com/$($h[0].object_key)"
403
```

## Чому бінарні дані не йдуть через чергу і БД

- **Ліміти.** Повідомлення SQS — максимум 1 МіБ (до серпня 2025 було 256 КіБ; у нашій черзі `max_message_size` за замовчуванням 256 КіБ). Бінарний JPEG у JSON треба кодувати в base64 (+33 %), тож знімок 1 МБ стає ~1.37 МБ і не вміщується навіть у максимум. Lambda отримує пачку подій до 6 МБ, тобто кілька знімків переповнять виклик, а Data API повертає до 1 МБ на запит. Для більших даних AWS сама радить той самий шаблон: файл в S3, у повідомленні — посилання (SQS Extended Client).
- **Ціна і швидкість.** Черга, Lambda й БД тарифікуються за кількість і час: мегабайт, прогнаний через API Gateway → SQS → Lambda → БД, коштує в рази більше і йде повільніше, ніж прямий запис в S3. Зберігання в S3 дешевше, ніж у БД.
- **БД для пошуку, а не для файлів.** Великі BLOB-и роздувають таблицю, бекапи, реплікацію й кеш сторінок, хоча шукати всередині JPEG за SQL ніхто не буде. У БД потрібні метадані (хто, коли, де, розмір, ключ), а файл — у сховищі, створеному для файлів.
- **Масштабування.** S3 приймає паралельні завантаження без жодного налаштування й без навантаження на наші функції. Функції обробляють лише маленькі повідомлення, як і для інших сенсорів.
- **Роздача.** Клієнт завантажує знімок прямо з S3 (CDN за потреби), а не через Lambda, яка мала б віддавати мегабайти через API Gateway (ліміт відповіді 10 МБ, таймаут 29 с).

## Що таке об'єктне сховище і presigned URL

**Об'єктне сховище** (Amazon S3) зберігає файли як об'єкти: ключ (повний «шлях», наприклад `camera/cam-001/2026/11/29/124718-a92f4160ab13.jpg`) + дані + метадані (розмір, тип, дата). Справжніх папок немає, лише префікси ключів. Доступ іде по HTTP (PUT/GET/HEAD/DELETE). Ємність практично не обмежена, дані зберігаються з високою надійністю (11 дев'яток), а оплата йде за обсяг і запити. Файли не редагують частково, лише перезаписують цілком.

**Presigned URL** — це звичайне посилання на S3, до якого додано підпис AWS Signature V4 (`X-Amz-Algorithm`, `X-Amz-Credential`, `X-Amz-Date`, `X-Amz-Expires`, `X-Amz-Signature`). Його створює той, хто має права на бакет (наша Lambda), своїм ключем, без звернення до S3. Хто має посилання, може зробити **рівно ту дію** (наприклад, GET цього одного об'єкта або завантаження в цей один ключ), **тільки до закінчення терміну** і з правами того, хто підписав. Ні ключі AWS, ні публічний доступ до бакета не потрібні.

У нас два види:
- **Presigned POST для завантаження** (`/uploads`). Крім підпису, містить політику з умовами: ключ має бути саме цей, `Content-Type = image/jpeg`, розмір від 1 байта до 1 МБ, термін 5 хв. Якщо щось не так, S3 відповідає помилкою (`EntityTooLarge`, `AccessDenied`) ще до збереження. Обрано POST, а не PUT, бо лише політика POST дозволяє обмежити розмір файлу.
- **Presigned GET для перегляду** (`image_url` у history). Діє 15 хв, після цього S3 відповідає `AccessDenied` / `Request has expired`. Тому history видає нове посилання при кожному запиті, а в БД зберігається тільки `object_key`.

«Одноразовість» посилання на завантаження забезпечує унікальний ключ із UUID: посилання дійсне лише для нього, лише 5 хв, і камера отримує нове перед кожним знімком. Повторне завантаження за тим самим посиланням просто перезапише той самий об'єкт, і інший файл ним не підмінити. Сувору одноразовість можна додати через presigned PUT з умовним записом `If-None-Match: *` (S3 відмовить, якщо об'єкт уже існує), але тоді політика не обмежує розмір.
