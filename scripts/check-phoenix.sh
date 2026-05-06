#!/usr/bin/env bash
# Hit the Phoenix REST API to confirm spans are being ingested.
set -euo pipefail

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

PHOENIX_URL=$(aws cloudformation describe-stacks --region "$REGION" \
    --stack-name PhoenixCollector \
    --query "Stacks[0].Outputs[?OutputKey=='PhoenixUrl'].OutputValue" \
    --output text)

if [ -z "$PHOENIX_URL" ] || [ "$PHOENIX_URL" = "None" ]; then
    echo "ERROR: PhoenixCollector stack not deployed yet" >&2
    exit 1
fi

echo ">> Phoenix UI: $PHOENIX_URL"
echo ">> Project listing:"
curl -fsSL "$PHOENIX_URL/v1/projects" | python3 -m json.tool

echo
echo ">> Recent spans (default project):"
curl -fsSL "$PHOENIX_URL/v1/spans?limit=5" | python3 -m json.tool 2>/dev/null \
    || curl -fsSL "$PHOENIX_URL/v1/projects/default/spans?limit=5" | python3 -m json.tool
