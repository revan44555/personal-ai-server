# Google Drive cache setup for Kaggle

The Kaggle launcher uses Google Drive API v3 with OAuth refresh-token authentication. It does not mount Drive or copy NVIDIA driver libraries. It stores only:
- the verified GGUF model, its SHA-256 sidecar, and source revision metadata;
- a tar archive of the verified llama.cpp runtime and its build manifest.

The cache is optional. If OAuth secrets are absent or Drive is unavailable, the notebook continues with Kaggle Input, Hugging Face download, and a local CUDA build.

## 1. Enable the Google Drive API

1. Open Google Cloud Console and create/select a project.
2. Enable **Google Drive API** for that project.
3. Configure the OAuth consent screen for your Google account.
4. Create an OAuth client ID. For the OAuth Playground flow, create a **Web application** client and add `https://developers.google.com/oauthplayground` as an authorized redirect URI.
5. If the consent screen is in Testing mode, add the Google account that owns the Drive as a test user. Google may expire refresh tokens issued to an External app in Testing after seven days; for persistent use, configure the consent screen appropriately and follow Google's current verification/publishing requirements.

## 2. Create a Drive refresh token

1. Open [Google OAuth 2.0 Playground](https://developers.google.com/oauthplayground).
2. Open its settings (gear icon), enable **Use your own OAuth credentials**, and enter the OAuth client ID and client secret from the previous step.
3. In Step 1, enter this scope: `https://www.googleapis.com/auth/drive.file`.
4. Authorize using the Google account where the cache should live.
5. Exchange the authorization code in Step 2 and copy the **refresh token**. Treat it like a password; do not paste it into notebook code, GitHub, or chat.

The `drive.file` scope limits the app to files it creates or files explicitly opened with it. The launcher creates its own cache folder and files.

## 3. Add Kaggle Secrets

In Kaggle, open the notebook's **Add-ons / Secrets** area and create these secrets (all three must be enabled for this notebook):

| Secret name | Value |
|---|---|
| `GOOGLE_DRIVE_CLIENT_ID` | OAuth client ID |
| `GOOGLE_DRIVE_CLIENT_SECRET` | OAuth client secret |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | OAuth refresh token |

Do not add the access token; the notebook exchanges the refresh token for a short-lived access token automatically.

## 4. Cache behavior

Drive folders are created automatically:

```text
My Drive/
└── personal-ai-server/
    ├── model-cache/
    │   ├── gemma-4-E4B-it-Q4_K_M.gguf
    │   ├── gemma-4-E4B-it-Q4_K_M.gguf.sha256
    │   └── model-source.json
    └── llama-runtime/
        └── llama-runtime-<llama-commit>-cuda-<toolkit>-sm-<architectures>.tar
```

On each run, the model cache is accepted only when its Hugging Face repository and resolved revision match and the model passes GGUF/size/SHA-256 validation. The runtime cache is accepted only when the llama.cpp commit, CUDA Toolkit version, GPU compute capabilities, required ELF files, and SHA-256 manifest match.

Large uploads use Drive resumable upload in chunks and print byte/percentage progress. A failed cache upload does not invalidate a model or runtime already working in the current Kaggle session. A missing, expired, corrupt, or incompatible cache falls back to the existing download/build path.

The host NVIDIA driver library (`libcuda.so.1`) is intentionally never cached. It must come from the active Kaggle GPU image.

## 5. First-run expectations

The first run still downloads/verifies the model and builds llama.cpp; it then uploads both cache artifacts to Drive. This can take time and consume Drive storage and upload bandwidth. Later sessions can restore the artifacts instead of repeating those steps.

Unit/static validation does not prove that Drive OAuth or Kaggle GPU execution works. The first real Kaggle run must confirm **Google Drive cache: CONNECTED**, then show either a cache hit or a successful cache upload.