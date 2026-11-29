resource "aws_s3_bucket" "snapshots" {
  bucket        = "${var.project}-snapshots-${data.aws_caller_identity.current.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "snapshots" {
  bucket                  = aws_s3_bucket.snapshots.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "snapshots" {
  bucket = aws_s3_bucket.snapshots.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "snapshots" {
  bucket = aws_s3_bucket.snapshots.id

  rule {
    id     = "expire-snapshots"
    status = "Enabled"

    filter {
      prefix = "camera/"
    }

    expiration {
      days = var.snapshot_retention_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "archive_file" "uploads" {
  type        = "zip"
  output_path = "${local.build_dir}/uploads.zip"

  source {
    content  = file("${local.functions_dir}/uploads/handler.py")
    filename = "handler.py"
  }
}

resource "aws_cloudwatch_log_group" "uploads" {
  name              = "/aws/lambda/${var.project}-uploads"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "uploads" {
  name               = "${var.project}-uploads"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "uploads" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.uploads.arn}:*"]
  }

  statement {
    sid       = "SignUploads"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.snapshots.arn}/camera/*"]
  }
}

resource "aws_iam_role_policy" "uploads" {
  name   = "uploads"
  role   = aws_iam_role.uploads.id
  policy = data.aws_iam_policy_document.uploads.json
}

resource "aws_lambda_function" "uploads" {
  function_name    = "${var.project}-uploads"
  role             = aws_iam_role.uploads.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.uploads.output_path
  source_code_hash = data.archive_file.uploads.output_base64sha256
  timeout          = 10
  memory_size      = 128

  environment {
    variables = {
      BUCKET                 = aws_s3_bucket.snapshots.bucket
      UPLOAD_URL_TTL_SECONDS = tostring(var.upload_url_ttl_seconds)
      MAX_UPLOAD_BYTES       = tostring(var.max_snapshot_bytes)
    }
  }

  depends_on = [aws_cloudwatch_log_group.uploads, aws_iam_role_policy.uploads]
}

resource "aws_lambda_permission" "uploads_apigw" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.uploads.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.main.execution_arn}/*/POST/uploads"
}

resource "aws_api_gateway_resource" "uploads" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "uploads"
}

resource "aws_api_gateway_method" "post_uploads" {
  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.uploads.id
  http_method      = "POST"
  authorization    = "NONE"
  api_key_required = true
}

resource "aws_api_gateway_integration" "post_uploads" {
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.uploads.id
  http_method             = aws_api_gateway_method.post_uploads.http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.uploads.invoke_arn
}
