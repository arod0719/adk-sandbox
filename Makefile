.PHONY: install-pi install-cloud run-ui adk-web adk-web-trace test eval eval-live deploy-agent-engine deploy-cloud-run

PYTHON ?= python3
GCP_PROJECT ?= your-gcp-project-id
GCP_REGION ?= us-central1

install-pi:
	$(PYTHON) -m pip install -r requirements.txt

install-cloud:
	$(PYTHON) -m pip install -r requirements.txt -r requirements-cloud.txt

run-ui:
	$(PYTHON) ui/server.py

adk-web:
	adk web --port 8000

adk-web-trace:
	adk web --port 8000 --trace_to_cloud

test:
	pytest -v

eval:
	adk eval gaming_assistant evals/gaming_assistant.evalset.json --config_file_path=evals/test_config.json

eval-live:
	RUN_LIVE_EVALS=1 pytest -v tests/test_evals.py

# Optional Google Cloud deployment reference commands (not required for homelab).
deploy-agent-engine:
	adk deploy agent_engine \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--trace_to_cloud \
		gaming_assistant

deploy-cloud-run:
	gcloud run deploy gaming-assistant \
		--source=. \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--port=9999 \
		--set-env-vars="USE_SECRET_MANAGER=true,ENABLE_CLOUD_TRACE=true,ENABLE_CLOUD_LOGGING=true,ENABLE_CLOUD_DLP=true" \
		--set-secrets="GOOGLE_API_KEY=google-api-key:latest,RLSTATS_API_KEY=rlstats-api-key:latest"
