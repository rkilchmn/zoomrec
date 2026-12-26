#!/bin/bash

set -euo pipefail

usage() {
    echo "Usage: $0 <workflow-id> <step-to-skip>"
    echo "Available steps: transcribe custom upload"
    echo "Example:"
    echo "  $0 workflow-id transcribe"
    echo "  $0 workflow-id custom"
    echo "  $0 workflow-id upload"
}

# Validate input
if [ "$#" -ne 2 ]; then
    usage
    exit 1
fi

WORKFLOW_ID=$1
STEP=$2

case "$STEP" in
    transcribe|custom|upload) ;;
    *)
        usage >&2
        exit 1
        ;;
esac

TEMPORAL=(docker exec zoomrec_temporal temporal)
NAMESPACE=zoomrec-client

# Use the workflow task that scheduled this activity as the reset point.
EVENT_ID=$(
    "${TEMPORAL[@]}" workflow show --namespace "$NAMESPACE" --workflow-id "$WORKFLOW_ID" --output json |
        python3 -c '
import base64
import json
import sys

step = sys.argv[1]
for event in json.load(sys.stdin)["events"]:
    attributes = event.get("activityTaskScheduledEventAttributes", {})
    if attributes.get("activityType", {}).get("name") != "executePostprocessStep":
        continue
    payload = attributes["input"]["payloads"][0]["data"]
    if json.loads(base64.b64decode(payload)).get("step") == step:
        print(attributes["workflowTaskCompletedEventId"])
        break
else:
    sys.exit(f"No scheduled postprocessing activity found for {step!r}")
' "$STEP"
)

echo "Sending skip signal for step: $STEP"
"${TEMPORAL[@]}" workflow signal \
    --namespace "$NAMESPACE" \
    --workflow-id "$WORKFLOW_ID" \
    --name skipSteps \
    --input "[\"$STEP\"]"

echo "Resetting workflow at event $EVENT_ID"
"${TEMPORAL[@]}" workflow reset \
    --namespace "$NAMESPACE" \
    --workflow-id "$WORKFLOW_ID" \
    --event-id "$EVENT_ID" \
    --reason "Reset to before $STEP step"
