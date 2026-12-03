# Optional Google Cloud reference Infrastructure as Code (Terraform).
# Local Raspberry Pi / homelab runs do NOT require deploying this stack.

terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ])

  runtime_sa_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

resource "google_project_service" "enabled" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "agent_images" {
  location      = var.region
  repository_id = var.artifact_repo_id
  description   = "Container images for the ADK Gaming Assistant service."
  format        = "DOCKER"

  depends_on = [google_project_service.enabled]
}

resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "ADK Gaming Assistant Runtime Service Account"
  description  = "Least-privilege identity for Cloud Run and Vertex AI Agent Engine runtime."
}

resource "google_project_iam_member" "runtime_roles" {
  for_each = local.runtime_sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_secret_manager_secret" "google_api_key" {
  secret_id = "google-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret" "rlstats_api_key" {
  secret_id = "rlstats-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_cloud_run_v2_service" "gaming_assistant" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}/${var.service_name}:${var.image_tag}"

      ports {
        container_port = 9999
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "USE_SECRET_MANAGER"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_LOGGING"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "true"
      }
      env {
        name  = "ADK_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "ADK_PRO_MODEL"
        value = var.pro_model
      }
      env {
        name  = "ADK_SUMMARIZER_MODEL"
        value = var.summarizer_model
      }
      env {
        name  = "ADK_FAST_THINKING_LEVEL"
        value = "MEDIUM"
      }
      env {
        name  = "ADK_DEEP_THINKING_LEVEL"
        value = "HIGH"
      }
      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.google_api_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "RLSTATS_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.rlstats_api_key.secret_id
            version = "latest"
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
          port = 9999
        }
      }

      liveness_probe {
        http_get {
          path = "/healthz"
          port = 9999
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_project_iam_member.runtime_roles,
  ]
}
