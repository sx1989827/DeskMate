#!/usr/bin/env bash
# Runs before every start of deskmate.service (as root). If the SSM Parameter Store SecureString
# $DESKMATE_SSM_PARAM (default /deskmate/env) exists, its value becomes /opt/deskmate/.env, so keys
# are managed in AWS rather than on the disk by hand. Without the AWS CLI, permission or parameter,
# the existing .env is kept.
set -uo pipefail
PARAM="${DESKMATE_SSM_PARAM:-/deskmate/env}"
PASSWORD_PARAM="${DESKMATE_SSM_PASSWORD_PARAM:-/deskmate/password}"
ENV_FILE=/opt/deskmate/.env
command -v aws >/dev/null || { echo "fetch-env: no aws cli, keeping $ENV_FILE"; exit 0; }
REGION="${AWS_REGION:-$(TOKEN=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60'); \
  curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)}"
TMP="$(mktemp /opt/deskmate/.env.XXXXXX)"
if aws ssm get-parameter --region "$REGION" --name "$PARAM" --with-decryption \
     --query Parameter.Value --output text > "$TMP" 2>/tmp/fetch-env.err; then
  # The site's login password may live in its own SecureString ($PASSWORD_PARAM, default
  # /deskmate/password), so it can be changed without touching the API keys.
  if PW="$(aws ssm get-parameter --region "$REGION" --name "$PASSWORD_PARAM" --with-decryption \
           --query Parameter.Value --output text 2>/dev/null)" && [ -n "$PW" ]; then
    sed -i '/^DESKMATE_PASSWORD=/d' "$TMP"
    printf '\nDESKMATE_PASSWORD=%s\n' "$PW" >> "$TMP"
    echo "fetch-env: login password from $PASSWORD_PARAM"
  fi
  chown deskmate:deskmate "$TMP" && chmod 600 "$TMP" && mv "$TMP" "$ENV_FILE"
  echo "fetch-env: loaded $PARAM"
else
  rm -f "$TMP"
  echo "fetch-env: could not read $PARAM ($(head -c 200 /tmp/fetch-env.err)), keeping $ENV_FILE"
fi
exit 0
