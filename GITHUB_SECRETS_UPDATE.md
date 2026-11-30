# GitHub Secrets — क्या बदलना है

**छोटा जवाब: सिर्फ़ एक।** `YOUTUBE_TOKEN_JSON`

---

## क्यों सिर्फ़ एक

`client_secret.json` (OAuth client की चाबी) और `token.json` (उस चाबी से बना पास) — दो अलग चीज़ें हैं।

- नया token मिलने पर **चाबी नहीं बदलती** — वही `403539844063-si4bbhf539fi1…` client
- सिर्फ़ **पास** नया बना है (नया refresh_token)

जाँचा गया: `token.json` का client_id और client_secret, `client_secret.json` से **बिल्कुल मेल खाते हैं**।
इसलिए `YOUTUBE_CLIENT_SECRET_JSON` को छूने की ज़रूरत नहीं।

---

## पूरी सूची

| # | Secret | बदलना है? |
|---|---|---|
| 1 | **`YOUTUBE_TOKEN_JSON`** | ✅ **हाँ — यही एक** |
| 2 | `YOUTUBE_CLIENT_SECRET_JSON` | ❌ नहीं (OAuth client वही है) |
| 3 | `OPENROUTER_API_KEY` / `_KEYS_EXTRA` | ❌ नहीं |
| 4 | `GEMINI_API_KEY` / `_KEYS_EXTRA` | ❌ नहीं |
| 5 | `GROQ_API_KEY` / `_KEYS_EXTRA` | ❌ नहीं |
| 6 | `MISTRAL_API_KEY`, `NVIDIA_API_KEY`, `OLLAMA_API_KEY` | ❌ नहीं |
| 7 | `PEXELS_API_KEY`, `PIXABAY_API_KEY`, `UNSPLASH_ACCESS_KEY`, `AGNES_API_KEY` | ❌ नहीं |
| 8 | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | ❌ नहीं |
| 9 | `HF_TOKEN`, `CF_API_TOKEN`, `CF_ACCOUNT_ID` | ❌ नहीं |
| 10 | `NEWSDATA_API_KEY`, `GNEWS_API_KEY` | ❌ नहीं |

**कुल 22 secrets अछूते रहेंगे।**

---

## कहाँ डालना है

`github.com/Rajaagri/YouTube-Automation-Windows` → **Settings** → **Secrets and variables** → **Actions** → `YOUTUBE_TOKEN_JSON` → **Update**

Value = `token.json` का पूरा content, **एक ही लाइन में** (929 अक्षर)।

---

## इससे कौन से workflows चलेंगे

टोकन इस्तेमाल करने वाले **6 workflows**:

1. `daily_shorts.yml` — Daily YouTube Shorts
2. `health.yml` — Channel Health & Weekly Repo
3. `youtube_check.yml` — YouTube token health
4. `long_video.yml` — Long-form Documentary
5. `long_thumbnail.yml` — Re-cut a film's thumbnail
6. `youtube_auth.yml` — one-time authorization

सभी पुराने (7-दिन वाले) टोकन से चल रहे थे — वह 7 दिसंबर को मर जाता। अब वे नए वाले से चलेंगे जिसकी कोई तारीख़ नहीं।

---

## दोबारा टोकन बनाना पड़े तो

स्क्रिप्ट खुद secret अपडेट कर सकती है — बस `GH_TOKEN` environment variable में PAT डाल दें, फिर:

```bash
python scripts/oauth_relay.py
```

रुकने की वजह पहले यही थी — PAT मरा हुआ था (`ghp_pbTNLZF…` → 401)। नया fine-grained PAT (repo Secrets: **Read and write**) बनाकर भेज दें, मैं एक कमांड में सब सेट कर दूँगा।
