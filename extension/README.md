# Salesforce Data Quality Manager - Chrome Extension (Manifest V3)

This Chrome Extension provides an in-browser quality inspection workbench for Salesforce users and administrators. It connects strictly to the local loopback backend (`127.0.0.1:8080`) using a cryptographically secure 256-bit session token.

## Security & Privacy Highlights
- **100% Local In-Memory Processing**: Zero customer PII or record snapshots are stored on disk or transmitted to external AI/cloud services.
- **256-bit Session Authentication**: Automatically provisions and authenticates requests to the local backend using an ephemeral `X-Extension-Session-Token`.
- **Zero DOM Scraping**: Strictly does not scrape or access session IDs, access tokens, cookies, or credentials from Salesforce pages.
- **URL Pattern Matching**: Best-effort detection of active Salesforce object (`/lightning/o/<Object>/list` or `/lightning/r/<Object>/<Id>/view`).
- **No Auto-Merge**: All duplicate resolution and cleanup operations require explicit human review and approval.

## Loading the Extension in Google Chrome

1. Open Google Chrome and navigate to:
   ```
   chrome://extensions
   ```
2. Enable **Developer mode** using the toggle in the top-right corner.
3. Click the **Load unpacked** button.
4. Select the extension directory:
   ```
   C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\extension
   ```
5. Pin the extension to your toolbar. Clicking the icon opens the quick popup or the sliding side panel workbench.
