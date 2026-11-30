# GitHub Secrets — क्या बदला (✅ हो गया)

**जवाब: सिर्फ़ एक — `YOUTUBE_TOKEN_JSON`। अब हो चुका।**

---

## क्यों सिर्फ़ एक बदलना था

`client_secret.json` (OAuth client की **चाबी**) और `token.json` (उस चाबी से बना **पास**) — दो अलग चीज़ें हैं।

- नया token मिलने पर **चाबी नहीं बदलती** — वही `403539844063-si4bbhf539fi1…` client
- सिर्फ़ **पास** नया बना (नया `refresh_token`)

जाँचा गया: `token.json` का client_id और client_secret, `client_secret.json` से **बिल्कुल मेल खाते हैं**।

---

## क्या हुआ

| # | काम | नतीजा |
|---|---|---|
| 1 | PAT जाँचा (`github_pat_11B7I…`) | ✓ खाता `agrilearningpoint` |
| 2 | असली repo ढूँढा | `agrilearningpoint/yt-daily-shorts` (पुराना नाम गलत था) |
| 3 | `YOUTUBE_TOKEN_JSON` चढ़ाया | ✓ HTTP 204, `updated_at 2026-11-30T15:28:22Z` |
| 4 | बाक़ी 21 secrets | ✓ अछूते रहे |
| 5 | लोकल repo origin से मिलाया | `1221ead` → `fd72de5` (39 commits पीछे था) |
| 6 | token-सुरक्षा और token-death diagnosis | commit `a70df25` push |

---

## पूरी सूची

| # | Secret | बदला? |
|---|---|---|
| 1 | **`YOUTUBE_TOKEN_JSON`** | ✅ **हाँ — यही एक** |
| 2 | `YOUTUBE_CLIENT_SECRET_JSON` | ❌ नहीं (OAuth client वही है) |
| 3–21 | `OPENROUTER`, `GEMINI`, `GROQ`, `MISTRAL`, `NVIDIA`, `OLLAMA`, `PEXELS`, `PIXABAY`, `UNSPLASH`, `AGNES`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HF_TOKEN`, `CF_API_TOKEN`, `CF_ACCOUNT_ID`, `NEWSDATA`, `GNEWS` | ❌ नहीं |

---

## सबूत — यह काम करता है

### 1. GitHub Actions से (असली जाँच)

`YouTube token health` **#23** → **success**

```
CHANNEL: BHARAT KI SOCH UCBPnvtKby9YzQqD5C0Fqz8g public
✅ token healthy — publish, captions, playlists, comments all authorized
```

इससे पहले, **#22** (सुबह 03:45 UTC, मरा token) → **failure**
```
❌ REFRESH FAILED: {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
```

**वही workflow. वही secret का नाम. सिर्फ़ value बदली — अब पास।**

### 2. Google API से सीधे (write chain)

```
1. playlist बनाई       : HTTP 200 ✓
2. वीडियो जोड़ा        : HTTP 200 ✓
3. playlist मिटाई      : HTTP 204 ✓
```

### 3. पूरा pipeline (dry-run)

`dry-run news #85` → **success**, 13 मिनट में:

```
independent Video QA : approved=True, score=100.0, errors=[], warnings=[]
vision audit         : 12 judged, 0 rejected
render QA            : black_s=0, silence_s=0
agent wiring         : 20/20 stages ran
Publish gate         : APPROVED (13 checks, 0 warnings)
```

### 4. CI tests

`Automated Tests & Linting #103` (commit `a70df25`) → **success**

---

## पुराने failures — वजह एक ही थी

| Run | कब | वजह (लॉग से) |
|---|---|---|
| YouTube token health #22 | 03:45 UTC | `invalid_grant` |
| Channel Health #26 | 12:08 UTC | `OAuth refresh failed: invalid_grant: Token has been expired or revoked` |
| live news #84 | 04:13 UTC | `No valid YouTube credentials: ... invalid_grant` |

तीनों एक ही मरे टोकन से। नया डालते ही खत्म।

---

## commit `a70df25` में क्या है

1. **`_explain_dead_token()`** — अब मरा token कहेगा:
   ```
   OAuth refresh failed — the refresh token is DEAD, not a network problem.
   Cause: ... consent screen was in "Testing", so Google expires it after 7 days ...
   Fix: ... Audience -> PUBLISH APP ... then mint one new token ...
   ```
   पहले सिर्फ़ "OAuth refresh failed" आता था — नेटवर्क गड़बड़ी जैसा लगता था। इसीलिए आज 2 मिनट की पूरी वीडियो बनने के बाद पता चला कि upload नहीं हो सकता।

2. **`scripts/check_youtube_auth.py`** — `refresh_token_expires_in` जाँचने वाला प्रमाण-पत्र

3. **`.gitignore`** — `token.json.*` अब घेरा हुआ; `token.json.dead-backup` जैसी फ़ाइलें कभी stage नहीं होंगी *(यह असली खतरा था — पहले वे खुली थीं)*

4. **`TOKEN_FIX_GUIDE.md`, `UPLOAD_REPORT.md`, `scripts/make_and_upload.py`**

---

## ध्यान रखने की बात

आपने PAT चैट में भेजा था। यह अब `/home/user/.secrets/github_token` में सुरक्षित है और repo में कहीं नहीं है। फिर भी — काम हो जाने के बाद **GitHub → Settings → Developer settings → Personal access tokens** से इसे रद्द कर दें और नया बना लें। यह अच्छी आदत है, मजबूरी नहीं।
