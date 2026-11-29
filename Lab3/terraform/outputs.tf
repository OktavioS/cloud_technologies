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
