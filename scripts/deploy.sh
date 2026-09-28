#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: OAUTH_ISSUER_URL=... OAUTH_JWKS_URL=... OAUTH_AUDIENCE=... ALLOWED_OAUTH_SUBJECT=... MAIL_PROFILE_ID=... $0 PROJECT_ID" >&2
  exit 2
fi

required=(OAUTH_ISSUER_URL OAUTH_JWKS_URL OAUTH_AUDIENCE ALLOWED_OAUTH_SUBJECT MAIL_PROFILE_ID)
for name in "${required[@]}"; do
  if [[ -z "${!name:-}" ]]; then
    echo "Missing non-secret configuration: ${name}" >&2
    exit 2
  fi
done

project_id="$1"
region="${REGION:-asia-northeast3}"
service="naver-mail-mcp"
service_account="naver-mail-mcp-runtime@${project_id}.iam.gserviceaccount.com"

gcloud config set project "${project_id}"

# First deploy privately so Cloud Run assigns its permanent URL without exposing an unprotected revision.
# Never replace an existing production service with the bootstrap configuration.
if ! gcloud run services describe "${service}" --region="${region}" >/dev/null 2>&1; then
  gcloud run deploy "${service}" \
    --source=. \
    --region="${region}" \
    --service-account="${service_account}" \
    --no-allow-unauthenticated \
    --set-env-vars="ENVIRONMENT=development" \
    --min=0 --max=2 --cpu=1 --memory=512Mi --concurrency=20 --timeout=60
fi

service_url="$(gcloud run services describe "${service}" --region="${region}" --format='value(status.url)')"
resource_url="${service_url}/mcp"
if [[ "${OAUTH_AUDIENCE}" != "${resource_url}" ]]; then
  echo "OAUTH_AUDIENCE must equal the assigned MCP resource URL: ${resource_url}" >&2
  echo "Update the authorization-server API/audience, then rerun this script." >&2
  exit 3
fi

gcloud run services update "${service}" \
  --region="${region}" \
  --service-account="${service_account}" \
  --set-env-vars="ENVIRONMENT=production,MCP_RESOURCE_URL=${resource_url},OAUTH_ISSUER_URL=${OAUTH_ISSUER_URL},OAUTH_JWKS_URL=${OAUTH_JWKS_URL},OAUTH_AUDIENCE=${OAUTH_AUDIENCE},OAUTH_REQUIRED_SCOPE=naver-mail.read,ALLOWED_OAUTH_SUBJECT=${ALLOWED_OAUTH_SUBJECT},MAIL_PROFILE_ID=${MAIL_PROFILE_ID},MAIL_PROFILE_NICKNAME=Personal NAVER Mail" \
  --set-secrets="NAVER_EMAIL=naver-mail-email:latest,NAVER_APP_PASSWORD=naver-mail-app-password:latest" \
  --min=0 --max=2 --cpu=1 --memory=512Mi --concurrency=20 --timeout=60

gcloud run services add-iam-policy-binding "${service}" \
  --region="${region}" \
  --member="allUsers" \
  --role="roles/run.invoker" >/dev/null

echo "MCP endpoint: ${resource_url}"
