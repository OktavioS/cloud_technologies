locals {
  functions_dir = "${path.module}/../functions"
  build_dir     = "${path.module}/build"
}

data "archive_file" "migrate" {
  type        = "zip"
  output_path = "${local.build_dir}/migrate.zip"

  source {
    content  = file("${local.functions_dir}/common/db.py")
    filename = "db.py"
  }

  source {
    content  = file("${local.functions_dir}/migrate/handler.py")
    filename = "handler.py"
  }

  source {
    content  = file("${local.functions_dir}/migrate/schema.sql")
    filename = "schema.sql"
  }
}

data "archive_file" "processor" {
  type        = "zip"
  output_path = "${local.build_dir}/processor.zip"

  source {
    content  = file("${local.functions_dir}/common/db.py")
    filename = "db.py"
  }

  source {
    content  = file("${local.functions_dir}/processor/handler.py")
    filename = "handler.py"
  }

  source {
    content  = file("${local.functions_dir}/processor/rules.py")
    filename = "rules.py"
  }
}

resource "aws_cloudwatch_log_group" "migrate" {
  name              = "/aws/lambda/${var.project}-migrate"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "processor" {
  name              = "/aws/lambda/${var.project}-processor"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "migrate" {
  function_name    = "${var.project}-migrate"
  role             = aws_iam_role.migrate.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.migrate.output_path
  source_code_hash = data.archive_file.migrate.output_base64sha256
  timeout          = 120
  memory_size      = 128

  environment {
    variables = local.db_env
  }

  depends_on = [aws_cloudwatch_log_group.migrate, aws_iam_role_policy.migrate]
}

resource "aws_lambda_invocation" "migrate" {
  function_name = aws_lambda_function.migrate.function_name

  input = jsonencode({
    schema_sha256 = filesha256("${local.functions_dir}/migrate/schema.sql")
  })

  depends_on = [aws_rds_cluster_instance.main]
}

resource "aws_lambda_function" "processor" {
  function_name    = "${var.project}-processor"
  role             = aws_iam_role.processor.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.processor.output_path
  source_code_hash = data.archive_file.processor.output_base64sha256
  timeout          = var.processor_timeout_seconds
  memory_size      = 256

  environment {
    variables = merge(local.db_env, {
      LOG_EACH            = "true"
      RETRY_DELAY_SECONDS = tostring(var.retry_delay_seconds)
      RAW_TABLE           = aws_dynamodb_table.raw.name
      RAW_TTL_DAYS        = tostring(var.raw_ttl_days)
      BUCKET              = aws_s3_bucket.snapshots.bucket
    })
  }

  depends_on = [aws_cloudwatch_log_group.processor, aws_iam_role_policy.processor]
}

resource "aws_lambda_event_source_mapping" "processor" {
  event_source_arn                   = aws_sqs_queue.readings.arn
  function_name                      = aws_lambda_function.processor.arn
  batch_size                         = var.processor_batch_size
  maximum_batching_window_in_seconds = var.processor_batch_window_seconds
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.processor_max_concurrency
  }

  depends_on = [aws_lambda_invocation.migrate]
}
