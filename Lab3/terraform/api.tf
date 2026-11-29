locals {
  sensor_types = ["temperature", "humidity", "illumination", "camera"]

  reading_schema = {
    "$schema"            = "http://json-schema.org/draft-04/schema#"
    title                = "Reading"
    type                 = "object"
    additionalProperties = false
    required             = ["sensor_id", "sensor_type", "value", "unit", "location", "measured_at"]
    properties = {
      sensor_id   = { type = "string", pattern = "^[A-Za-z0-9_-]{1,64}$" }
      sensor_type = { type = "string", enum = local.sensor_types }
      value       = { type = "number" }
      unit        = { type = "string", minLength = 1, maxLength = 16 }
      location = {
        type                 = "object"
        additionalProperties = false
        required             = ["lat", "lon"]
        properties = {
          lat = { type = "number", minimum = -90, maximum = 90 }
          lon = { type = "number", minimum = -180, maximum = 180 }
        }
      }
      measured_at = { type = "string", pattern = "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?Z$" }
      object_key  = { type = "string", minLength = 1, maxLength = 512 }
    }
  }
}

resource "aws_api_gateway_rest_api" "main" {
  name = "${var.project}-api"

  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

resource "aws_api_gateway_model" "reading" {
  rest_api_id  = aws_api_gateway_rest_api.main.id
  name         = "Reading"
  content_type = "application/json"
  schema       = jsonencode(local.reading_schema)
}

resource "aws_api_gateway_request_validator" "body" {
  rest_api_id           = aws_api_gateway_rest_api.main.id
  name                  = "body"
  validate_request_body = true
}

resource "aws_api_gateway_resource" "readings" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "readings"
}

resource "aws_api_gateway_method" "post_readings" {
  rest_api_id          = aws_api_gateway_rest_api.main.id
  resource_id          = aws_api_gateway_resource.readings.id
  http_method          = "POST"
  authorization        = "NONE"
  api_key_required     = true
  request_validator_id = aws_api_gateway_request_validator.body.id

  request_models = {
    "application/json" = aws_api_gateway_model.reading.name
  }
}

resource "aws_api_gateway_integration" "post_readings" {
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.readings.id
  http_method             = aws_api_gateway_method.post_readings.http_method
  type                    = "AWS"
  integration_http_method = "POST"
  uri                     = "arn:aws:apigateway:${var.region}:sqs:path/${data.aws_caller_identity.current.account_id}/${aws_sqs_queue.readings.name}"
  credentials             = aws_iam_role.apigw_sqs.arn
  passthrough_behavior    = "NEVER"

  request_parameters = {
    "integration.request.header.Content-Type" = "'application/x-www-form-urlencoded'"
    "integration.request.header.Accept"       = "'application/json'"
  }

  request_templates = {
    "application/json" = "Action=SendMessage&MessageBody=$util.urlEncode($input.body)&MessageAttribute.1.Name=sensor_type&MessageAttribute.1.Value.DataType=String&MessageAttribute.1.Value.StringValue=$util.urlEncode($input.path('$.sensor_type'))"
  }
}

resource "aws_api_gateway_method_response" "accepted" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  resource_id = aws_api_gateway_resource.readings.id
  http_method = aws_api_gateway_method.post_readings.http_method
  status_code = "202"
}

resource "aws_api_gateway_method_response" "error" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  resource_id = aws_api_gateway_resource.readings.id
  http_method = aws_api_gateway_method.post_readings.http_method
  status_code = "500"
}

resource "aws_api_gateway_integration_response" "accepted" {
  rest_api_id       = aws_api_gateway_rest_api.main.id
  resource_id       = aws_api_gateway_resource.readings.id
  http_method       = aws_api_gateway_method.post_readings.http_method
  status_code       = aws_api_gateway_method_response.accepted.status_code
  selection_pattern = "2\\d{2}"

  response_templates = {
    "application/json" = "{\"message_id\": \"$input.path('$.SendMessageResponse.SendMessageResult.MessageId')\"}"
  }

  depends_on = [aws_api_gateway_integration.post_readings]
}

resource "aws_api_gateway_integration_response" "error" {
  rest_api_id       = aws_api_gateway_rest_api.main.id
  resource_id       = aws_api_gateway_resource.readings.id
  http_method       = aws_api_gateway_method.post_readings.http_method
  status_code       = aws_api_gateway_method_response.error.status_code
  selection_pattern = "[45]\\d{2}"

  response_templates = {
    "application/json" = "{\"message\": \"Queue is unavailable\"}"
  }

  depends_on = [aws_api_gateway_integration.post_readings]
}

resource "aws_api_gateway_gateway_response" "bad_request_body" {
  rest_api_id   = aws_api_gateway_rest_api.main.id
  response_type = "BAD_REQUEST_BODY"
  status_code   = "400"

  response_templates = {
    "application/json" = "{\"message\": \"Invalid request body\", \"errors\": \"$context.error.validationErrorString\"}"
  }
}

resource "aws_api_gateway_gateway_response" "forbidden" {
  rest_api_id   = aws_api_gateway_rest_api.main.id
  response_type = "INVALID_API_KEY"
  status_code   = "403"

  response_templates = {
    "application/json" = "{\"message\": \"Forbidden: missing or invalid x-api-key\"}"
  }
}

resource "aws_api_gateway_deployment" "main" {
  rest_api_id = aws_api_gateway_rest_api.main.id

  triggers = {
    redeployment = sha1(jsonencode([
      aws_api_gateway_resource.readings,
      aws_api_gateway_method.post_readings,
      aws_api_gateway_integration.post_readings,
      aws_api_gateway_integration_response.accepted,
      aws_api_gateway_integration_response.error,
      aws_api_gateway_model.reading,
      aws_api_gateway_gateway_response.bad_request_body,
      aws_api_gateway_gateway_response.forbidden,
      aws_api_gateway_resource.history,
      aws_api_gateway_method.get_history,
      aws_api_gateway_integration.get_history,
      aws_api_gateway_resource.uploads,
      aws_api_gateway_method.post_uploads,
      aws_api_gateway_integration.post_uploads,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "main" {
  rest_api_id   = aws_api_gateway_rest_api.main.id
  deployment_id = aws_api_gateway_deployment.main.id
  stage_name    = var.api_stage
}

resource "aws_api_gateway_method_settings" "all" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.main.stage_name
  method_path = "*/*"

  settings {
    metrics_enabled        = true
    throttling_rate_limit  = var.api_rate_limit
    throttling_burst_limit = var.api_burst_limit
  }
}

resource "aws_api_gateway_api_key" "emulator" {
  name = "${var.project}-emulator"
}

resource "aws_api_gateway_usage_plan" "emulator" {
  name = "${var.project}-emulator"

  api_stages {
    api_id = aws_api_gateway_rest_api.main.id
    stage  = aws_api_gateway_stage.main.stage_name
  }

  throttle_settings {
    rate_limit  = var.api_rate_limit
    burst_limit = var.api_burst_limit
  }

  quota_settings {
    limit  = 2000000
    period = "MONTH"
  }
}

resource "aws_api_gateway_usage_plan_key" "emulator" {
  key_id        = aws_api_gateway_api_key.emulator.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.emulator.id
}
