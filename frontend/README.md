# React UI shell

The shell displays the actual PDF selected by the user in the browser's built-in PDF
viewer and sends those same bytes to the local FastAPI adapter for scan metadata. It
does not load sample drawings or simulated detection records.

```powershell
npm install
npm run dev
```

The frontend expects the adapter at `http://127.0.0.1:8000`. Set
`VITE_UNIT_MATRIX_API` to change that address. This initial screen is the workspace
shell; dedicated page-selection and detection-review screens will be migrated separately.
