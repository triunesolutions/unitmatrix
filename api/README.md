# Local API adapter

This first-step adapter calls the existing Python PDF workflows and keeps uploaded PDF
bytes in process memory for the lifetime of the local API process. It is not durable
project storage and is not configured for network exposure.

From the repository root, install this isolated API dependency set and start it on the
loopback interface:

```powershell
python -m pip install -r api/requirements.txt
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

The upload endpoint accepts the raw `application/pdf` body and `X-File-Name` header.
Floor Plan and Unit Label page selections use separate endpoints and request payloads.
