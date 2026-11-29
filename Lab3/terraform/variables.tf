variable "region" {
  description = "AWS region"
  type        = string
  default     = "eu-north-1"
}

variable "project" {
  description = "Prefix for resource names"
  type        = string
  default     = "cloudlab3"
}

variable "budget_email" {
  description = "Email for budget alerts"
  type        = string
}

variable "budget_limit_usd" {
  description = "Monthly budget limit, USD"
  type        = string
  default     = "10"
}

variable "api_stage" {
  description = "API Gateway stage name"
  type        = string
  default     = "v1"
}

variable "api_rate_limit" {
  description = "Steady-state requests per second allowed for the API key"
  type        = number
  default     = 500
}

variable "api_burst_limit" {
  description = "Burst requests allowed for the API key"
  type        = number
  default     = 1000
}

variable "max_receive_count" {
  description = "Delivery attempts before a message moves to the DLQ"
  type        = number
  default     = 3
}

variable "processor_timeout_seconds" {
  description = "Timeout of the processing function; the queue visibility timeout is six times larger"
  type        = number
  default     = 30
}

variable "vpc_cidr" {
  description = "CIDR of the private network that holds the database"
  type        = string
  default     = "10.30.0.0/16"
}

variable "db_name" {
  description = "Database name"
  type        = string
  default     = "telemetry"
}

variable "db_engine_major" {
  description = "Aurora PostgreSQL major version; the latest minor version is used"
  type        = string
  default     = "16"
}

variable "db_min_acu" {
  description = "Minimum Aurora Serverless v2 capacity; 0 lets the database pause when idle"
  type        = number
  default     = 0
}

variable "db_max_acu" {
  description = "Maximum Aurora Serverless v2 capacity"
  type        = number
  default     = 2
}

variable "db_auto_pause_seconds" {
  description = "Idle seconds before the database pauses (only when db_min_acu = 0)"
  type        = number
  default     = 900
}

variable "processor_batch_size" {
  description = "Messages per processing invocation"
  type        = number
  default     = 25
}

variable "processor_batch_window_seconds" {
  description = "Seconds to collect a batch before invoking the processor"
  type        = number
  default     = 1
}

variable "processor_max_concurrency" {
  description = "Maximum concurrent processor invocations driven by the queue"
  type        = number
  default     = 5
}

variable "log_retention_days" {
  description = "Retention of function logs"
  type        = number
  default     = 7
}

variable "retry_delay_seconds" {
  description = "Seconds before a message the processor could not handle becomes visible again"
  type        = number
  default     = 5
}

variable "alert_email" {
  description = "Email for DLQ alerts; empty means budget_email"
  type        = string
  default     = ""
}

variable "raw_ttl_days" {
  description = "Days a raw reading stays in DynamoDB before TTL deletes it"
  type        = number
  default     = 30
}

variable "snapshot_retention_days" {
  description = "Days camera snapshots are kept in S3"
  type        = number
  default     = 7
}

variable "upload_url_ttl_seconds" {
  description = "Lifetime of a presigned upload URL"
  type        = number
  default     = 300
}

variable "image_url_ttl_seconds" {
  description = "Lifetime of presigned image URLs returned by the history request"
  type        = number
  default     = 900
}

variable "max_snapshot_bytes" {
  description = "Maximum snapshot size accepted by the presigned upload policy"
  type        = number
  default     = 1048576
}
