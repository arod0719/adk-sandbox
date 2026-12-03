variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID for optional cloud deployment."
}

variable "region" {
  type        = string
  description = "Google Cloud region for Artifact Registry, Cloud Run, and Vertex AI."
  default     = "us-central1"
}

variable "service_name" {
  type        = string
  description = "Cloud Run service name for the Gaming Assistant."
  default     = "gaming-assistant"
}

variable "artifact_repo_id" {
  type        = string
  description = "Artifact Registry repository ID."
  default     = "gaming-assistant"
}

variable "image_tag" {
  type        = string
  description = "Container image tag to deploy."
  default     = "latest"
}

variable "fast_model" {
  type        = string
  description = "Primary Gemini model ID for routing, stats lookup, and schema scoring."
  default     = "gemini-4-hydrogen"
}

variable "pro_model" {
  type        = string
  description = "Primary Gemini model ID for strategic esports coaching plan synthesis."
  default     = "gemini-4-hydrogen"
}

variable "summarizer_model" {
  type        = string
  description = "Low-cost Gemini model ID for background event compaction summarization."
  default     = "gemini-3.5-flash-lite"
}
