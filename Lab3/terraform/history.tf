data "archive_file" "history" {
  type        = "zip"
  output_path = "${local.build_dir}/history.zip"

  source {
    content  = file("${local.functions_dir}/common/db.py")
    filename = "db.py"
  }

  source {
    content  = file("${local.functions_dir}/history/handler.py")
    filename = "handler.py"
  }
}

resource "aws_cloudwatch_log_group" "history" {
  name              = "/aws/lambda/${var.project}-history"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "history" {
  name               = "${var.project}-history"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "history" {
  source_policy_documents = [data.aws_iam_policy_document.data_api.json]

  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.history.arn}:*"]
  }

  statement {
    sid       = "ReadRaw"
    actions   = ["dynamodb:Query"]
    resources = [aws_dynamodb_table.raw.arn]
  }

  statement {
    sid       = "SignImageUrls"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.snapshots.arn}/camera/*"]
  }
}

resource "aws_iam_role_policy" "history" {
  name   = "history"
  role   = aws_iam_role.history.id
  policy = data.aws_iam_policy_document.history.json
}

resource "aws_lambda_function" "history" {
  function_name    = "${var.project}-history"
  role             = aws_iam_role.history.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.history.output_path
  source_code_hash = data.archive_file.history.output_base64sha256
  timeout          = 28
  memory_size      = 256

  environment {
    variables = merge(local.db_env, {
      DB_RESUME_RETRIES = "9"
      RAW_TABLE             = aws_dynamodb_table.raw.name
      BUCKET                = aws_s3_bucket.snapshots.bucket
      IMAGE_URL_TTL_SECONDS = tostring(var.image_url_ttl_seconds)
    })
  }

  depends_on = [aws_cloudwatch_log_group.history, aws_iam_role_policy.history]
}

resource "aws_lambda_permission" "history_apigw" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.history.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.main.execution_arn}/*/GET/sensors/*/history"
}

resource "aws_api_gateway_resource" "sensors" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "sensors"
}

resource "aws_api_gateway_resource" "sensor" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.sensors.id
  path_part   = "{sensor_id}"
}

resource "aws_api_gateway_resource" "history" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.sensor.id
  path_part   = "history"
}

resource "aws_api_gateway_method" "get_history" {
  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.history.id
  http_method      = "GET"
  authorization    = "NONE"
  api_key_required = true

  request_parameters = {
    "method.request.path.sensor_id"    = true
    "method.request.querystring.from"  = false
    "method.request.querystring.to"    = false
    "method.request.querystring.source" = false
    "method.request.querystring.limit" = false
  }
}

resource "aws_api_gateway_integration" "get_history" {
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.history.id
  http_method             = aws_api_gateway_method.get_history.http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.history.invoke_arn
}
