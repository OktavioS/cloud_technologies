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
