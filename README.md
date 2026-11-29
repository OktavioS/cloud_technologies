# Хмарні технології — лабораторні роботи (осінь 2026)

Один репозиторій для всіх лабораторних.

| Лаба | Тема | Папка | Статус |
|---|---|---|---|
| 1 | Розгортання застосунку в AWS: Docker, Terraform, ECS Fargate, RDS, ALB, CI/CD | [`Lab1/`](Lab1/) | здано |
| 2 | Автомасштабування, моніторинг, сповіщення, кешування (+ черга, ідемпотентність, розклад) | [`Lab1/`](Lab1/), звіти в [`Lab1/docs/`](Lab1/docs/) | здано |
| 3 | Обробка даних IoT-сенсорів безсерверно: API Gateway, SQS, Lambda, Aurora Serverless, DynamoDB, S3 | [`Lab3/`](Lab3/) | у роботі |

## Лаба 1 — коротко

**Застосунок:** Notes API — REST API для нотаток (Python, FastAPI + PostgreSQL), з документацією Swagger на `/docs`.

**Хмара:** AWS (`eu-north-1`) — ECR, RDS PostgreSQL у приватній підмережі, ECS Fargate за Application Load Balancer; уся інфраструктура в Terraform; автоматичний деплой через GitHub Actions з OIDC (без збережених ключів).

**Бонуси:** автентифікація JWT (401 без токена), моніторинг CloudWatch (дашборд + алерти на email), Swagger.

## Лаба 2 — коротко

За умовою Лаба 2 робиться **в тому самому Terraform-проєкті і репозиторії**, що й Лаба 1, тому її код — у `Lab1/`:

- **автомасштабування** ECS 1–4 задачі за CPU 60 %, **за розкладом** удень мінімум 2, уночі 1;
- **навантажувальний тест** k6 (1 запис + 9 читань, 3 фази, одна команда `.\loadtest\run.ps1`);
- **дашборд CloudWatch** (екземпляри, CPU, запити/хв, p95, 5xx, кеш, БД, черга) і **email-алерт** CPU > 70 % (лист ALARM і лист OK);
- **кеш cache-aside** у спільному Redis (TTL 30 с);
- **черга SQS** з обробником, що масштабується від довжини черги (`202 Accepted`), і **Idempotency-Key** у Redis на 24 год.

Опис, ендпоінти, архітектура і **повна інструкція з командами** (локальний запуск, деплой, перевірка кожної вимоги обох лаб, видалення) — у [`Lab1/README.md`](Lab1/README.md).

## Лаба 3 — коротко

Окремий проєкт і окремий Terraform-стан (умова: окремий каталог, без контейнерів з попередніх лаб):

- **емулятор** сенсорів температури, вологості, освітленості й камери (Docker);
- **API Gateway → SQS** без проміжної функції: ключ `x-api-key`, валідація JSON-схемою, `202` + `message_id`;
- **Lambda** обробляє чергу пачками, ідемпотентно пише в **Aurora PostgreSQL Serverless v2** (Data API, без VPC) і сирі дані в **DynamoDB**;
- `GET /sensors/{id}/history` з Aurora або DynamoDB; **DLQ** з алертом на пошту; знімки камери в **S3** через presigned URL.

Опис, адреса, команди й сценарій захисту — у [`Lab3/README.md`](Lab3/README.md).

## Структура репозиторію

```
.github/workflows/
  lab1-deploy.yml   — CI/CD (запускається лише при змінах коду в Lab1/)
Lab1/               — Лаби 1 і 2 (один проєкт)
  app/              — застосунок і обробник черги
  Dockerfile, compose.yaml
  terraform/        — уся інфраструктура AWS
  loadtest/         — сценарій k6 і скрипти запуску
  tests/            — тести ідемпотентності
  docs/             — звіти Лаби 2: AUTOSCALING, LOADTEST, ALERTS, CACHE, QUEUE, IDEMPOTENCY, SCHEDULE
  README.md         — повний опис і інструкція
Lab3/               — Лаба 3 (окремий проєкт)
  emulator/         — емулятор сенсорів і локальний приймач
  functions/        — код Lambda: processor, history, uploads, migrate
  terraform/        — уся інфраструктура AWS Лаби 3
  scripts/          — sql.ps1, dlq.ps1
  docs/             — ARCHITECTURE, INGEST, PROCESSING, DATA, DLQ, NOSQL, BLOB
  README.md         — опис, адреса, команди, сценарій захисту
```
