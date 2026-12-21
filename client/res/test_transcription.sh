#!/bin/sh
# test_transcription.sh — transcribe an mp3 or wav file using the Zoomrec whisper API.
# Usage: test_transcription.sh <mp3|wav>
#
# Sends the file as multipart/form-data field "file" to
# http://localhost:9876/api/v0/transcribe?task=transcribe (matches remote_faster_whisper).
# Prints the TranscriptionInfo summary plus every Segment text.



FILE="${1:?Usage: test_transcription.sh <mp3|wav>}"

if [ -z "$FILE" ]; then
    echo "Usage: $0 <mp3|wav>" >&2
    exit 1
fi

if [ ! -f "$FILE" ]; then
    echo "Error: file '$FILE' not found" >&2
    exit 1
fi

URL="http://localhost:9876/api/v0/transcribe?task=transcribe"

# Save raw response (NDJSON with one JSON object per line)
RESPONSE=$(mktemp)
curl -s --connect-timeout 5 --max-time 300 \
    -X POST "$URL" \
    -F "file=@${FILE}" \
    -o "$RESPONSE"

# Print TranscriptionInfo summary
python3 - "$RESPONSE" <<PYEOF
import json, sys
path = sys.argv[1]
with open(path) as fh:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if 'TranscriptionInfo' in obj:
            print("=== TranscriptionInfo ===")
            print(json.dumps(obj['TranscriptionInfo'], indent=2))
            break
PYEOF

# Print each Segment text
python3 - "$RESPONSE" <<PYEOF
import json, sys
path = sys.argv[1]
with open(path) as fh:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if 'Segment' in obj:
            seg = obj.get('Segment', {})
            print("--- Segment ---")
            print(seg.get('text', ''))
PYEOF

rm -f "$RESPONSE"
