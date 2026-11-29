# Емулятор сенсорів (завдання 1)

Три типи сенсорів, у кожного своя вимірювана величина:

| Тип | ID | Величина | Одиниця | Норма |
|---|---|---|---|---|
| `temperature` | `temp-001…` | температура повітря | `°C` | ~21 |
| `humidity` | `hum-001…` | відносна вологість | `%` | ~45 |
| `illumination` | `lux-001…` | освітленість | `lx` | ~400 |

Значення змінюються плавно (випадкове блукання навколо норми). З імовірністю `ANOMALY_RATE` сенсор надсилає аномалію (120 °C, 140 %, 95 000 lx), щоб функції в хмарі мали що відсіювати.

Кожне повідомлення — окремий `POST` з заголовком `x-api-key`:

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

Кожні `REPORT_EVERY_SECONDS` емулятор пише в лог, скільки повідомлень надіслано, скільки прийнято, скільки помилок (4xx / 5xx / мережа) і з якою швидкістю. Наприкінці виводить підсумок. Код виходу 0, якщо помилок немає, інакше 1.

## Налаштування (змінні середовища)

| Змінна | За замовчуванням | Опис |
|---|---|---|
| `TARGET_URL` | — (обов'язкова) | повна адреса приймача, напр. `.../v1/readings` |
| `API_KEY` | — (обов'язкова) | ключ доступу, іде в заголовок `x-api-key` |
| `INTERVAL_MS` | `100` | інтервал між повідомленнями одного сенсора, 20–100 мс |
| `INTERVAL_MS_TEMPERATURE` / `_HUMIDITY` / `_ILLUMINATION` | = `INTERVAL_MS` | окремий інтервал для типу, 20–100 мс |
| `SENSORS_PER_TYPE` | `1` | скільки сенсорів кожного типу |
| `DURATION_SECONDS` | `300` | тривалість роботи, `0` — до Ctrl+C |
| `REPORT_EVERY_SECONDS` | `5` | як часто писати статистику |
| `ANOMALY_RATE` | `0.01` | частка аномальних значень |
| `BASE_LAT`, `BASE_LON` | Київ | центр, навколо якого розкидані сенсори |
| `CAMERA_COUNT` | `0` | скільки камер (бонус 7), 0–10 |
| `CAMERA_INTERVAL_MIN_S`, `CAMERA_INTERVAL_MAX_S` | `10`, `30` | пауза між знімками камери, с |
| `UPLOAD_URL` | `TARGET_URL` з `/uploads` замість `/readings` | де брати посилання для завантаження |

Ключ не зберігається в коді й образі: його передають тільки через змінні середовища або файл `.env`, який не потрапляє в git.

## Камера (бонус 7)

Камера `cam-NNN` раз на 10–30 с генерує JPEG до 1 МБ (випадковий шум з підписом сенсора й часу), а потім:

1. `POST /uploads` з `{"sensor_id": "cam-001", "content_type": "image/jpeg"}` → одноразове presigned-посилання на завантаження і `object_key`;
2. завантажує файл **прямо в S3** за цим посиланням (multipart POST, без ключа API);
3. `POST /readings` зі звичайним повідомленням: `sensor_type = "camera"`, `value` = розмір у байтах, `unit = "bytes"`, `object_key`.

Знімок не йде ні через чергу, ні через БД. Деталі — `docs/BLOB.md`.

Локально `local_receiver` імітує і `/uploads`, і S3:

```powershell
$env:CAMERA_COUNT="1"; $env:CAMERA_INTERVAL_MIN_S="3"; $env:CAMERA_INTERVAL_MAX_S="5"; docker compose up --build; Remove-Item Env:CAMERA_COUNT, Env:CAMERA_INTERVAL_MIN_S, Env:CAMERA_INTERVAL_MAX_S
```

## Локальна перевірка (без хмари)

`local_receiver/` — локальна заглушка приймача: так само перевіряє `x-api-key` (403), поля (400) і відповідає `202 {"message_id": ...}`.

```powershell
cd D:\univer\Cloud_Technologies\Lab3\emulator
docker compose up --build
```

Емулятор пропрацює 60 с і зупиниться. Лічильники приймача: http://localhost:8080/stats. Зупинити все: `docker compose down`.

Швидший режим (20 мс, по 2 сенсори кожного типу ≈ 300 повідомлень/с):

```powershell
$env:INTERVAL_MS="20"; $env:SENSORS_PER_TYPE="2"; docker compose up --build; Remove-Item Env:INTERVAL_MS, Env:SENSORS_PER_TYPE
```

## Запуск проти хмари

```powershell
cd D:\univer\Cloud_Technologies\Lab3\emulator
copy .env.example .env
notepad .env
docker build -t cloudlab3-emulator .
docker run --rm --env-file .env cloudlab3-emulator
```

У `.env` вписати `TARGET_URL` і `API_KEY` з `terraform output` (див. `Lab3/README.md`). Зупинити раніше — `Ctrl+C`.
