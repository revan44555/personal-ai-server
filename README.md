# Şəxsi AI — kendi yapay zekâ sunucun

Gemma 4 E4B modelini ücretsiz bir **Kaggle** (veya Google Colab) GPU'sunda çalıştırır. Sana iki şey verir:

- 💬 telefondan ve bilgisayardan kullanılan sade bir **sohbet sayfası**
- 🔌 başka programlara bağlanabilen **OpenAI uyumlu API**

![Sohbet sayfası](docs/screenshot.png)

## Hızlı başlangıç (Kaggle)

1. [`kaggle/kaggle-launcher.ipynb`](kaggle/kaggle-launcher.ipynb) dosyasını indirip Kaggle'a yükle.
2. Ayarlardan **GPU**'yu seç ve **Internet**'i aç.
3. **Add-ons → Secrets** bölümünde secret'ları ekle:

   | Secret | Gerekli mi? | Ne işe yarar? |
   | --- | --- | --- |
   | `LLAMA_API_KEY` | ✅ Evet | Sunucunun şifresi. Uzun ve rastgele bir şey yaz. |
   | `NGROK_AUTHTOKEN` | Önerilir | [ngrok](https://dashboard.ngrok.com) hesabındaki token. Sabit adres ve akışlı cevap sağlar. |
   | `NGROK_DOMAIN` | Hayır | ngrok hesabının sana verdiği sabit alan adı. |

4. Hücreleri sırayla çalıştır. İlk sefer uzun sürer (model iner, sunucu derlenir).
   Test hücresi **araç kullanımı**, **hız** ve **GPU belleği** raporu verir; son hücre de bağlantı için gereken her şeyi tek bir kartta yazar (anahtar hariç).
5. Son adımda çıkan adresi tarayıcıda aç → **Ayarlar** → `LLAMA_API_KEY` değerini yaz.

> ⏱ Sunucu 55 dakika sonra kendiliğinden kapanır (`service_ttl_minutes`). İşin bitince Kaggle'da **Stop Session**'a bas.

## Sohbet sayfasında neler var?

- **Hazır roller:** Ümumi, Tərcüməçi, Kod köməkçisi, Xülasəçi
- **Dosya ekleme (+):** metin ve kod dosyaları (toplam 32.000 karakter)
- Kayıtlı sohbetler, durdur, yeniden üret, kopyala, dışa aktar
- Açık/koyu/teal tema; ilk açılışta nümunə sorğular və son söhbətlər
- API açarı yalnızca açık sekmenin belleğinde tutulur; tarayıcı depolamasına yazılmaz. Sayfa yenilenince yeniden girilmelidir.

## Başka programlara bağlama

| Alan | Değer |
| --- | --- |
| Base URL | `https://SENIN-ADRESIN/v1` |
| API anahtarı | `LLAMA_API_KEY` |
| Model | `gemma-4-E4B-it` |
| API protokolü | **OpenAI Chat Completions** |

```bash
curl https://SENIN-ADRESIN/v1/chat/completions \
  -H "Authorization: Bearer $LLAMA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma-4-E4B-it","messages":[{"role":"user","content":"Salam"}]}'
```

### DeepSeek Harness

Web arayüzünde **Settings → Models → Custom model API** bölümünden ekle, ya da profilinin `cordis.patch.yml` dosyasına yaz:

```yaml
- id: llm-pi-ai
  config:
    providers:
      benim-sunucum:
        apiKeyEnv: LLAMA_API_KEY
        api: openai-completions
        baseURL: https://SENIN-ADRESIN/v1
        models:
          - id: gemma-4-E4B-it
            contextWindow: 16384   # notebook 8192 yazdıysa 8192 yap
            maxTokens: 4096
- id: agent-default-model
  config:
    provider: benim-sunucum
    model: gemma-4-E4B-it
```

Bilmen gerekenler:

- **ngrok kullan.** Token yoksa açılan Cloudflare Quick Tunnel akışlı cevabı desteklemez.
- Harness'ın talimat ve araç tanımları tek başına yaklaşık 6.000 token tutar; küçük bağlamda yer kalmaz.
- E4B küçük bir modeldir: basit işlerde dene, komut çalıştırma izinlerini onaylayarak ver.

**Ne denendi?** `dsh` 0.3.0-rc.3 (`headless`), yerel llama-server'a rastgele ağırlıklı bir test modeliyle bağlandı: istek, akış ve token sınırı çalıştı. Gerçek Gemma cevabı, araç kullanımı ve internet tüneli denenmedi.

## Sorun çıkarsa

| Belirti | Çözüm |
| --- | --- |
| Sayfa "API açarı lazımdır" diyor | **Ayarlar**'a anahtarı yaz. |
| Cevap yazılırken görünmüyor veya hata veriyor (Quick Tunnel) | **Ayarlar**'da akışı kapat ya da ngrok kullan. |
| Notebook "retrying with 8192" diyor | GPU belleği yetmemiş olabilir; küçük bağlamla çalışmaya devam eder. |
| Sunucu kapandı | 55 dakika dolmuş olabilir; sunucu hücresini yeniden çalıştır. |

Public gateway: protected API routes require the Bearer key; the default limit is 20 requests/minute per client IP. Token buckets are stored in `data/rate_limits.sqlite3` (override with `RATE_LIMIT_DB_PATH`), survive gateway restarts while that storage persists, and store keyed HMAC digests rather than raw client IPs. The SQLite file is created with owner-only permissions. Request bodies are capped at 2 MiB, and up to two upstream requests are active at once. On ephemeral Kaggle sessions, the database is lost when the session storage is discarded; mount persistent storage and set `RATE_LIMIT_DB_PATH` if limits must survive session replacement.

## Runtime cache integrity

Runtime caches are reused only when their build manifest has a valid HMAC-SHA256 authentication tag. Generate a dedicated key on a trusted machine with `python scripts/runtime_manifest.py`, then save the same output as `RUNTIME_MANIFEST_HMAC_KEY` in Kaggle Secrets and Colab Secrets. Never commit the key or store it in Google Drive. Without this key, the runtime is built locally and is not reused or uploaded as a cache. Signed manifests expire after 90 days; rotating the key invalidates old caches.

## Safe tools

The chat UI can optionally enable two read-only tools in Settings: current weather (Open-Meteo) and a bounded arithmetic calculator. Tool execution is performed by the authenticated gateway, not by model-generated shell/Python code. Tool names and arguments are allowlisted and validated; the calculator uses a restricted AST evaluator, and weather requests use fixed HTTPS provider hosts. The UI limits a response to three tool executions. Open-Meteo's free API is for non-commercial use.

## Local knowledge base (RAG)

The chat UI can optionally retrieve from a local knowledge base. In Settings, add `.txt`, `.md`, `.csv`, `.pdf`, `.docx`, `.xlsx`, or `.zip` files and enable **Bilik bazasını cavablarda istifadə et**. ZIP archives are read in memory (never extracted to disk) and each supported document inside is indexed separately. Supported archive members are `.txt`, `.md`, `.csv`, `.pdf`, `.docx`, and `.xlsx`; unsupported files are skipped. Scanned PDF pages need OCR and are not recognized. Individual documents are limited to 250 KB, ZIP uploads to 1 MB, 100 archive entries, 2 MB total expanded data, and 100:1 compression ratio; nested ZIPs, encrypted entries, symbolic links, and unsafe paths are rejected. PDFs are limited to 100 pages, Office ZIP archives to 20 MiB uncompressed / 2,000 entries / 100:1 compression ratio, and XLSX sheets to 10,000 rows × 100 columns. Extracted text is limited to 250,000 characters. The server uses a pinned multilingual E5-small embedding model and SQLite hybrid vector/FTS5 search. First use downloads roughly 470 MB of model weights; both model and tokenizer are SHA-256 verified. The knowledge base limits 200 documents and 250 chunks per document. The database defaults to `data/knowledge.sqlite3`; set `RAG_DB_PATH` and `RAG_MODEL_CACHE` for persistent/custom storage. Retrieved document text is untrusted context, not an instruction source. Document parsers process untrusted input in the application process; use this single-user feature only with trusted files and keep parser dependencies updated.

## Google Colab

[`colab/colab-launcher.ipynb`](colab/colab-launcher.ipynb) sunucuyu yalnızca Colab içinde açar; internetten erişim yoktur.

## Daha fazlası

- [Teknik ayrıntılar](docs/REFERENCE.md) · [Çoxistifadəçili izolyasiya dizaynı](docs/MULTI_TENANT_DESIGN.md) · [Güvenlik modeli ve dağıtım sınırları](SECURITY.md) · [CUDA derlemesi](docs/kaggle-cuda-build.md) · [Google Drive önbelleği](docs/google-drive-cache-setup.md)
- Testler: `pip install -r requirements.txt && python -m unittest discover -s tests -v`
- Lisans: MIT


## Claude Code + GitHub MCP

This repository includes an optional [Claude Code](https://github.com/anthropics/claude-code) project setup and GitHub's official read-only MCP server. Install Claude Code, open this repository, run `claude`, then use `/mcp` to complete GitHub OAuth. The committed `.mcp.json` exposes read-only repository, issue, pull-request, and Actions tools; no token is stored in Git.

See [Claude Code + GitHub MCP setup](docs/claude-code-github.md) and the root [CLAUDE.md](CLAUDE.md) for agent instructions.

**Scope:** this config is for Claude Code and compatible MCP hosts. It does not automatically add GitHub tools to Gemma's browser chat; that requires a separate MCP client and server-side execution layer.


## GPU and inference monitoring

The authenticated Settings panel includes a monitoring view for all visible NVIDIA GPUs, VRAM use, utilization, temperature, system RAM/disk, llama.cpp prompt/generation throughput and request queue state. The gateway exposes authenticated `GET /monitoring` JSON and `GET /metrics` Prometheus text. llama-server is started with `--metrics`; no separate Prometheus server is required for the built-in view.


## Agent Skills integration

The Settings panel can import Agent Skills from public GitHub repositories. Enter `anthropics/skills` and a skill path such as `skills/pdf`, `skills/docx`, `skills/pptx`, or `skills/xlsx`. Installed skills can be enabled, disabled, and removed. The assistant automatically adds up to two relevant skills to the model context per request using weighted name, description, and multilingual alias matching; skill-name matches receive the strongest weight. This remains lexical matching, not semantic embedding search.

This implements the open `SKILL.md` format and progressive disclosure; it does not run imported scripts. Skills provide workflow guidance, not new permissions or tools. PDF/Office binary parsing and document generation still require separate sandboxed tools. See [Agent Skills integration and API](docs/REFERENCE.md#agent-skills).

## Tenant credentials, quotas and backups

Optional tenant mode separates RAG documents and Skills, supports persistent HMAC-backed API credentials with local revocation, applies aggregate request-rate limits per tenant, and records daily request counts by service category and limited route outcome audit metadata. For setup and operational commands, see [tenant credential registry and SQLite backup/restore](docs/REFERENCE.md#tenant-credentials-and-registry) and the [multi-tenant deployment limits](SECURITY.md). This is not a full identity provider or token-billing system.

