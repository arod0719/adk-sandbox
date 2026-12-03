output "cloud_run_service_uri" {
  description = "Cloud Run v2 service URI."
  value       = google_cloud_run_v2_service.gaming_assistant.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Docker repository URL in Artifact Registry."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}"
}
