output "ingest_url" {
  description = "Public receiver endpoint for the emulator (TARGET_URL)"
  value       = "${aws_api_gateway_stage.main.invoke_url}/readings"
}

output "api_key" {
  description = "Emulator access key (API_KEY), sent in the x-api-key header"
  value       = aws_api_gateway_api_key.emulator.value
  sensitive   = true
}

output "queue_url" {
  value = aws_sqs_queue.readings.id
}

output "dlq_url" {
  value = aws_sqs_queue.readings_dlq.id
}

output "db_cluster_arn" {
  value = aws_rds_cluster.main.arn
}

output "db_secret_arn" {
  value = local.db_secret_arn
}

output "db_name" {
  value = var.db_name
}

output "db_engine_version" {
  value = aws_rds_cluster.main.engine_version_actual
}

output "processor_log_group" {
  value = aws_cloudwatch_log_group.processor.name
}

output "history_url_example" {
  description = "History request template"
  value       = "${aws_api_gateway_stage.main.invoke_url}/sensors/temp-001/history?limit=5"
}

output "api_base_url" {
  value = aws_api_gateway_stage.main.invoke_url
}

output "raw_table" {
  value = aws_dynamodb_table.raw.name
}

output "upload_url" {
  description = "Endpoint that issues presigned snapshot upload URLs"
  value       = "${aws_api_gateway_stage.main.invoke_url}/uploads"
}

output "snapshots_bucket" {
  value = aws_s3_bucket.snapshots.bucket
}
