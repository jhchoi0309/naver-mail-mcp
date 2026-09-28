#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 PROJECT_ID" >&2
  exit 2
fi

project_id="$1"
region="${REGION:-asia-northeast3}"
service_account_name="naver-mail-mcp-runtime"
service_account="${service_account_name}@${project_id}.iam.gserviceaccount.com"

gcloud config set project "${project_id}"
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com

if ! gcloud artifacts repositories describe naver-mail-mcp --location="${region}" >/dev/null 2>&1; then
  gcloud artifacts repositories create naver-mail-mcp \
    --repository-format=docker \
    --location="${region}" \
    --description="NAVER Mail MCP container images"
fi

if ! gcloud iam service-accounts describe "${service_account}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${service_account_name}" \
    --display-name="NAVER Mail MCP runtime"
fi

for secret_name in naver-mail-email naver-mail-app-password; do
  if ! gcloud secrets describe "${secret_name}" >/dev/null 2>&1; then
    gcloud secrets create "${secret_name}" --replication-policy=automatic
  fi
  gcloud secrets add-iam-policy-binding "${secret_name}" \
    --member="serviceAccount:${service_account}" \
    --role="roles/secretmanager.secretAccessor" >/dev/null
done

echo "Created runtime identity and empty secret containers in ${project_id}/${region}."
echo "Add both secret values in the Google Cloud console; never pass them to this script."
