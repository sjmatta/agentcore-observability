#!/usr/bin/env bash
# Run a CW Logs Insights query against aws/spans to prove spans from this
# runtime are being ingested by AgentCore Observability.
set -euo pipefail

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
SERVICE="${1:-strands_demo_runtime.DEFAULT}"
WINDOW_MIN="${2:-30}"

START=$(($(date +%s) - WINDOW_MIN * 60))
END=$(date +%s)

echo ">> Querying aws/spans for service.name=$SERVICE (last ${WINDOW_MIN}m)"

QUERY_ID=$(aws logs start-query --region "$REGION" \
    --log-group-name aws/spans \
    --start-time "$START" --end-time "$END" \
    --query-string "fields @timestamp, name, attributes.\`gen_ai.system\`, attributes.\`gen_ai.operation.name\`, attributes.\`openinference.span.kind\`
| filter resource.attributes.\`service.name\` = '$SERVICE'
| sort @timestamp desc
| limit 20" \
    --query queryId --output text)

echo ">> queryId: $QUERY_ID"

# Poll until query finishes
until STATUS=$(aws logs get-query-results --region "$REGION" --query-id "$QUERY_ID" --query 'status' --output text); [ "$STATUS" = "Complete" ] || [ "$STATUS" = "Failed" ] || [ "$STATUS" = "Cancelled" ]; do
    sleep 1
done

echo ">> status: $STATUS"
aws logs get-query-results --region "$REGION" --query-id "$QUERY_ID" \
    --query 'results' --output json
