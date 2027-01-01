# How to test UdyamSaathi, phase by phase

This guide is for testing on **any computer** (macOS, Linux or Windows), not just the one
the code was written on. Do section 0 once, then the section for each phase.

Each phase lists:
- **Checks**: what to run, and ✅ what you should see.
- **Send back**: what to share so problems can be fixed.

> Commands are shown for macOS/Linux. On **Windows (PowerShell)**, use
> `.venv\Scripts\python` instead of `.venv/bin/python`, `.venv\Scripts\uvicorn` instead of
> `.venv/bin/uvicorn`, and `copy` instead of `cp`.

---

## 0. One-time setup on the test computer

1. **Copy the project folder** `udyamsaathi/` to the computer. Leave out `backend/.venv`
   (it only works on the computer it was made on) and any `.env` file (it has secrets).

2. **Install `uv`** (it installs Python 3.12 for you, so you don't need to install Python yourself):
   - macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

   Then open a new terminal so the `uv` command is found.

3. **Create the Python environment and install packages:**
   ```bash
   cd udyamsaathi/backend
   uv venv --python 3.12 .venv
   uv pip install --python .venv/bin/python -r requirements-dev.txt
   ```

4. **Create your settings file** (in the `udyamsaathi/` folder, not in `backend/`):
   ```bash
   cd ..            # back to udyamsaathi/
   cp env.example .env
   ```
   Keep `DRY_RUN=true` for now. Each phase below says which values to fill in.

> ⚠️ Settings that are already set in your terminal's environment (for example, a
> `GEMINI_API_KEY` set for another project) **win over `.env`**. If the bot seems to use
> the wrong key, check with `echo $GEMINI_API_KEY` (Windows: `echo $env:GEMINI_API_KEY`).

**Two-terminal setup** used by most checks below:
- **Terminal 1, the server:** `cd udyamsaathi/backend && .venv/bin/uvicorn app.main:app --port 8000`
  Leave it running. Its log shows what the bot is doing.
- **Terminal 2, you:** `cd udyamsaathi/backend`, then run the commands in each section.

After changing `.env`, **stop the server (Ctrl+C) and start it again.**

---

## Phase 0: Project setup

**Checks**
1. Run the automated tests (no keys or internet needed):
   ```bash
   cd udyamsaathi/backend && .venv/bin/python -m pytest -q
   ```
   ✅ `195 passed` (this number grows in later phases) and no failures.
   On a computer without ffmpeg *and* without the `imageio-ffmpeg` package, you'll see
   `188 passed, 7 skipped` instead. That's OK, but the voice checks in Phase 3 need ffmpeg.
2. Start the server (terminal 1), then open http://localhost:8000/health in a browser.
   ✅ You see `{"ok":true}`.
   ✅ The server log says `UdyamSaathi started (DRY_RUN=True)`.
3. *(Optional; needs Docker installed)* `docker build -t udyamsaathi backend`
   ✅ The build finishes without errors.

**Send back:** the last 20 lines of the test output if anything failed.

---

## Phase 1: WhatsApp in/out

Phase 2 replaced the Phase 1 "echo" reply with the AI, and Phase 3 made voice notes work, so
the checks below cover only the parts of Phase 1 that are still there.

### 1A. Without WhatsApp (dry run)
Server running (terminal 1). In terminal 2:
```bash
.venv/bin/python scripts/chat.py
```
| You type | ✅ You should see |
|---|---|
| `hi` | A greeting in Kannada, Hindi and English, with 3 options: `1) ಕನ್ನಡ  2) हिंदी  3) English` |
| `2` (taps हिंदी) | "ठीक है! अब हम हिंदी में बात करेंगे…" followed by "आप क्या बनाती या बेचती हैं?" |
| `/voice tests/fixtures/media/sample_hi.ogg` | Without LLM keys: "माफ़ कीजिए, मैं अभी थोड़ी व्यस्त हूँ…" (with keys, see Phase 3) |
| `भाषा` | The 3 language options again |
| `/quit` | Exits |

Also check the server log (terminal 1):
- ✅ Phone numbers are masked: `91XXXXXX0001`, never `910000000001`.
- ✅ There's no `Traceback`. (Without LLM keys you'll see one `LLM unavailable` line per text message. That's expected.)

### 1B. On a real phone (optional; needs the Meta setup)
Follow "C. WhatsApp" in `docs/SETUP.md`: Meta app, test number, ngrok,
webhook. Set `DRY_RUN=false` and the `WA_*` values in `.env`, then restart the server.

| You do on your phone | ✅ You should see |
|---|---|
| Send "hi" to the test number | The language message with 3 real buttons |
| Tap हिंदी | The Hindi confirmation and the first question |
| Send a voice note | A 🎤 message (what you said, if LLM keys are set; see Phase 3) |
| Send the same message twice quickly | Each message is answered once (no duplicates) |

✅ In the Meta dashboard, the webhook shows as **verified** and subscribed to `messages`.

**Send back:** anything that didn't match, plus the server log lines around it.

---

## Phase 2: AI brain + getting to know her business

### Keys you need (free)
1. **Gemini:** go to https://aistudio.google.com/apikey and create a key.
   - Put it in `.env` as `GEMINI_API_KEY=...`.
   - Set `GEMINI_MODEL` to a current *Flash* model name from AI Studio's model list (for example `gemini-2.5-flash`, if it's still listed).
2. **Groq (backup):** go to https://console.groq.com/keys and create a key.
   - Put it in `.env` as `GROQ_API_KEY=...`.
   - Set `GROQ_MODEL` to a current model from https://console.groq.com/docs/models that supports **tool use** (for example `llama-3.3-70b-versatile`, if it's still listed).
3. Restart the server.

### 2A. Check the keys work
```bash
.venv/bin/python scripts/check_llm.py
```
✅ Both providers answer, and each one ideally calls `update_profile`:
```
✓ gemini answered in 1.8s
  tool call: update_profile({'product': 'mango pickle', 'category': 'food'})
✓ groq answered in 0.9s
  tool call: update_profile(...)
2/2 providers working
```
If a provider shows ✗, read the error:
- **401/403:** the key is wrong.
- **404:** the model name is wrong.
- **429:** you've hit the free limit; wait a minute.

### 2B. The main test: a Hindi conversation
Start a chat that saves a transcript:
```bash
.venv/bin/python scripts/chat.py --save transcript_hi.md
```
1. Type `hi`, then `2` (हिंदी).
2. Type: **`मैं घर पर आम का अचार बनाती हूँ`**
3. Answer each question the way a real user would.
   - When numbered options appear, type the number to tap one.
   - Make up the details: a district, roughly how much you sell, and so on.
4. When the bot says your roadmap is next, type `/state`.

✅ **What good looks like** (tick each one):
- [ ] Every reply is in **Hindi (Devanagari script)**, short (about 60 words or less) and simple.
- [ ] It asks **one question at a time**. State and district may come together, and so may Aadhaar/PAN/bank account.
- [ ] Choices come as **numbered options** (buttons or a list), not just plain text questions.
- [ ] It doesn't ask again for things you already said, and it didn't ask "what category" for pickle.
- [ ] It **never asks for an Aadhaar or PAN number**, only whether you have one.
- [ ] It doesn't make up legal facts (licence names as requirements, fees or limits).
- [ ] After about **6–8 of your messages**, `/state` shows `'profile_complete': True`.
- [ ] The server log has no `Traceback`.

### 2C. Extra checks (5 minutes)
| Try this | ✅ Expected |
|---|---|
| `/new`, then `hi`, `1` (ಕನ್ನಡ), and a sentence about your business in Kannada or English | Replies are in **Kannada script** |
| `/new`, then choose English and say "I make soap at home" | Replies in English. `/state` shows `category: cosmetics_soap` |
| In the middle of a chat, correct yourself: "sorry, I live in Hubli, not Dharwad" | `/state` shows the corrected district |
| Send a 12-digit number as if it were your Aadhaar | It tells you **not** to share it here |
| Ask "do I need GST?" in the middle of a chat | A short, careful answer without made-up rules (real answers come in Phase 4–5), then it goes back to its questions |
| `/photo tests/fixtures/media/tiny.png` | A sensible reply to a (tiny, blank) photo. Photos need Gemini |
| **Backup test:** set `GEMINI_MODEL=not-a-real-model`, restart, and send a message | You still get a reply (from Groq). The log shows `gemini failed … 404` |
| **No AI at all:** empty both `GEMINI_API_KEY` and `GROQ_API_KEY`, restart, and send a message | "माफ़ कीजिए, मैं अभी थोड़ी व्यस्त हूँ…" (and no crash) |

Put the real values back afterwards.

### 2D. On a real phone (optional)
Do the same Hindi conversation on WhatsApp (Phase 1B setup).
✅ Options appear as real **buttons** (up to 3) or a **list** ("चुनें" opens it), and tapping them works.

**Send back:**
- `transcript_hi.md` (and any other transcripts).
- The `/state` output.
- Any ticks that failed, with the server log lines around them. Phone numbers in the log are already masked.

---

## Phase 3: Voice notes

What's new: when she sends a **voice note**, the bot writes back what it heard
("🎤 _…_"), answers in text, **and** sends the answer as a voice note.
- Speech → text: Gemini (your Phase 2 key). Optional backup: Groq Whisper.
- Text → speech: Sarvam AI if `SARVAM_API_KEY` is set, otherwise the free gTTS (no key).
- ffmpeg turns the audio into a WhatsApp voice note (OGG/Opus). You don't need to install
  it: `requirements-dev.txt` includes `imageio-ffmpeg`, which brings its own copy. (If you
  have a real `ffmpeg` installed, that one is used.)

### Keys and settings
- **Required:** the Phase 2 Gemini key and model (they also do speech-to-text).
- **Optional, Sarvam (better Indian voices):** sign up at https://dashboard.sarvam.ai, create
  an API key and put it in `.env` as `SARVAM_API_KEY=...`. Leave `SARVAM_TTS_MODEL` and
  `SARVAM_SPEAKER` empty to use Sarvam's defaults, or pick ones from https://docs.sarvam.ai
  (text-to-speech). If Sarvam asks for a credit card, **stop and skip it**: gTTS works without one.
- **Optional, Groq Whisper (backup speech-to-text):** set `GROQ_STT_MODEL` to a Whisper model
  from https://console.groq.com/docs/models (for example `whisper-large-v3`, if it's still
  listed). It uses your Phase 2 `GROQ_API_KEY` and only works if `GROQ_MODEL` is set too.
- Restart the server after changing `.env`.

### 3A. Check the voice setup (real calls)
```bash
.venv/bin/python scripts/check_voice.py
```
✅ You should see:
```
ffmpeg: /…/ffmpeg…
Text-to-speech: gTTS (no SARVAM_API_KEY)          ← or "Sarvam (gTTS if it fails)"
  ✓ kn: 24379 bytes in 1.0s → …/backend/.dryrun_media/check_voice_kn.ogg
  ✓ hi: …
  ✓ en: …
Speech-to-text: gemini
  ✓ sample_hi.ogg (2.1s): मैं घर पर आम का अचार बनाती हूँ और ऑनलाइन बेचना चाहती हूँ
  ✓ sample_kn.ogg (1.9s): ನಾನು ಮನೆಯಲ್ಲಿ ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ
All good.
```
- **Listen** to the three `check_voice_*.ogg` files. Drag them into Chrome/Firefox or open them
  in VLC. (QuickTime and Windows Media Player may not play OGG.)
  - [ ] Each one is clear, in the right language, and pronounces the words properly.
- The two sample voice notes were made with a computer voice (macOS "Lekha" and "Soumya").
  The transcripts should match the text above closely. A word or two may be different.
- Only want to test text-to-speech (no Gemini key yet)? Add `--skip-stt`.

### 3B. The main test: voice note in, voice note out
Server running (terminal 1). In terminal 2:
```bash
.venv/bin/python scripts/simulate.py --text hi
.venv/bin/python scripts/simulate.py --button-id lang_hi
.venv/bin/python scripts/simulate.py --audio tests/fixtures/media/sample_hi.ogg
```
The last command waits about 15 seconds, because voice replies take longer.
✅ It prints three outbox messages, in this order:
1. `text`: `🎤 _मैं घर पर आम का अचार बनाती हूँ…_` (what the bot heard)
2. `text`: the bot's reply in Hindi (for example, it asks where you live)
3. `audio`: with `"mime": "audio/ogg"`, a size in `bytes`, and a line
   `(file saved to …/backend/.dryrun_media/xxxx.ogg …)`

   (If the bot asked with options, an `interactive` message comes **after** the audio.)
- [ ] Open the saved `.ogg` file: it speaks the reply from message 2, in Hindi. If the bot
  asked a question with options, the voice also reads the question and the options.
- [ ] The voice doesn't read out emoji, `*` stars or links.

Or chat interactively: `.venv/bin/python scripts/chat.py`, choose a language, then
`/voice tests/fixtures/media/sample_kn.ogg` (Kannada) or `sample_hi.ogg`.
✅ You see `🤖 🎤 _…_`, the reply, and `🤖 🔊 [voice note, … bytes] → …/xxxx.ogg`.

**Your own voice:** record a short voice note on your phone (or computer), copy it into
`backend/tests/fixtures/media/` (OGG, MP3, M4A and WAV all work) and send it with `--audio`.
Don't commit your recording.

### 3C. Extra checks
| Try this | ✅ Expected |
|---|---|
| Send a voice note in Kannada after choosing Kannada | Transcript in **Kannada script**, Kannada reply, Kannada voice |
| Send a voice note of silence or noise (record 3 seconds of nothing) | "🎤 माफ़ कीजिए, आपका वॉइस मैसेज ठीक से सुनाई नहीं दिया…" |
| Type a normal text message | A text reply only, with **no** voice note |
| Set `SARVAM_API_KEY=wrong`, restart, send a voice note | You still get a voice note (gTTS). The log shows `Sarvam TTS failed, using gTTS instead` |
| Turn off Wi-Fi *after* the 🎤 message arrives (hard to time; optional) | The text reply still comes. The log shows `Voice reply skipped` |
| Empty `GEMINI_API_KEY` (and `GROQ_STT_MODEL`), restart, send a voice note | "माफ़ कीजिए, मैं अभी थोड़ी व्यस्त हूँ…" (no crash) |

Put the real values back afterwards.

### 3D. On a real phone (needs the Phase 1B setup)
Set `DRY_RUN=false`, restart, and send a **voice note** in Hindi or Kannada to the test number.
- [ ] You get "🎤 _what you said_", then the reply, then a **voice note** (with the
  play button and waveform, not a file attachment).
- [ ] The voice note plays on the phone and sounds right.

**Send back:**
- The full output of `check_voice.py`.
- Your opinion of the `check_voice_kn.ogg` and `check_voice_hi.ogg` voices. Should we try
  Sarvam, or a different Sarvam speaker?
- The 3B output (copy it from the terminal), and anything that didn't match, with the
  server log lines around it.
- From the phone test: did the reply arrive as a playable voice note?

### 3E. Voice chat in the browser (no WhatsApp)
```bash
.venv/bin/python scripts/web_demo.py
```
It starts the bot and the journey page (ports 8100 and 3100), uses `DATABASE_URL` or the local
`udyamsaathi` database, and opens the page. Choose a language, tap 🎤, allow the microphone and
speak. (With only the usual server running, the page is http://localhost:8000/dev/voice-chat.)
- [ ] It stops listening by itself about 2 seconds after you stop talking (or tap ⏹).
- [ ] Your words appear in green, then the reply, which is also read aloud.
- [ ] After the reply it listens again (switch off "Listen again after each reply" to stop this).
- [ ] Tapped buttons and typed messages get a spoken reply too ("Speak every reply").
- [ ] A line counts the answers left. When the plan is ready, her steps appear beside the chat (on
  a narrow screen: a **My plan** button), and suggested questions above the mic. Tapping a step
  asks about it; **Open the full plan** opens the journey page.
- [ ] Change the language at the top: every button, label and step changes with it.
- [ ] Reload the page: the last messages are still there, and the bot still knows the business.
- [ ] **Start again** asks first, then starts as a new person with no plan.
- [ ] 📷 sends a product photo: the bot reads it and asks for what's missing on the label. It
  needs a 14-digit FSSAI number (use a made-up one), then sends the label picture and PDF.
- [ ] A new person sees the welcome screen; after a language, **Try an example** makes a full plan.
- [ ] After a language, the first message lists six questions. Answer only some: the next message
      asks for all the missing ones together.
- [ ] Datasheets, labels and listings appear under **My documents** and open.
- [ ] Saying a step is finished shows a "Step done" message, a tick and a longer bar.
- [ ] With `DRY_RUN=false` the page is a 404.

### 3F. The whole app on your phone, from this computer
Do "C. WhatsApp" steps 1–6 in `docs/SETUP.md`, `brew install ngrok`, and connect it
to a free account (the `ngrok config add-authtoken …` command from its dashboard).
Leave `DRY_RUN=true`: the script switches it off for itself.
```bash
.venv/bin/python scripts/phone_demo.py --check   # ✅ Settings and WhatsApp token work.
.venv/bin/python scripts/phone_demo.py
```
- [ ] It prints a Callback URL and a Verify token. Paste them into Meta → **Verify and save** →
  subscribe to **messages**. (Both stay the same next time, so this is done once.)
- [ ] Send "hi" from your phone → the language buttons. A voice note gets a voice reply.
- [ ] The journey link from the chat opens on the phone.
- [ ] Ctrl+C stops everything.

---

## Phase 4: Rules engine + roadmap

The bot now decides which steps apply to her business, using the rules in
`backend/app/rules/requirements.yaml` (never the AI's own guess), and sends her a
**roadmap list**. All rules are `verified: false` for now, so the bot should always ask her
to confirm on the official website.

### Keys you need
The Phase 2 keys (Gemini, or Groq) for 4B–4D. 4A needs no keys.

### 4A. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_rules.py tests/test_roadmap.py
```
✅ `76 passed`. These cover 8 sample businesses (pickle seller, bigger food seller, soap
maker, online handicraft seller, someone who already has Udyam, …, incomplete profile →
no roadmap), the bad-YAML errors, and building the roadmap twice.

**Bad YAML stops the server** (1 minute):
1. In `app/rules/requirements.yaml`, change the first `is_false:` to `is_falsey:` and save.
2. Start the server: `.venv/bin/uvicorn app.main:app --port 8000`
   ✅ It does **not** start. The error says
   `rule 'aadhaar' is invalid: when: Value error, unknown operator 'is_falsey' on 'has_aadhaar'`.
3. Undo the change. Start the server again.
   ✅ The log says `UdyamSaathi started (DRY_RUN=True, 17 rules)`.

### 4B. The main test: from discovery to roadmap
Server running (terminal 1). In terminal 2:
```bash
.venv/bin/python scripts/chat.py --save transcript_roadmap.md
```
1. Type `hi`, then `3` (English).
2. Type: **`I make mango pickle at home in Dharwad, Karnataka. It's a village.`**
3. Answer its questions as a **small pickle seller**: you sell to neighbours, about 15,000
   rupees a month, no special goals, only in your state, and you have Aadhaar, PAN and a
   bank account.

✅ **What good looks like** (tick each one):
- [ ] As soon as the last answer is in, the bot sends a short message saying your
  **first step** (Udyam Registration), followed by a **numbered list** that starts with
  `📋 Your roadmap: 0 of 7 steps done (0%)`.
- [ ] The list has these 7 steps, in this order: Udyam Registration, FSSAI Basic
  Registration, Food label rules, Packet details & MRP, Take good product photos, Make your
  product label, Keep simple accounts.
- [ ] `/state` shows the same 7 `tasks`, all `todo`.
4. Tap (type the number of) **FSSAI Basic Registration**.
- [ ] It explains what FSSAI is and why it's needed, lists the documents (photo, ID proof,
  address proof, list of products), and gives the portal `https://foscos.fssai.gov.in`.
- [ ] It asks you to **confirm on the official website** (the rule isn't verified yet).
- [ ] The answer ends with a line like `Source: FSSAI FoSCoS portal`.
- [ ] Any fee or limit it mentions matches the YAML (`₹12 lakh`, about `₹100`). It
  doesn't invent other numbers.
5. Type: **`I finished my Udyam registration, my number is UDYAM-KR-00-1234567`**
- [ ] It congratulates you and tells you the next step (FSSAI).
- [ ] `/state` shows `udyam` as `done`.
6. Type: **`what's next?`**
- [ ] The list comes again, now with `1 of 7 steps done (14%)`, and without Udyam.

### 4C. Different businesses
Use `/new` before each one, and answer the questions to match. After the list arrives,
compare it with the expected steps (the order is fixed).

| Business | Expected steps in the list |
|---|---|
| Food (snacks), **1,50,000 a month**, sells to shops, wants a **loan** | Udyam, **FSSAI State Licence**, Food label rules, Packet details & MRP, photos, label, accounts, **Find a loan or scheme** |
| **Soap** maker, 8,000 a month, neighbours + WhatsApp | Udyam, Packet details & MRP, **Soap & cosmetics rules**, photos, label, **Write online listing**, accounts |
| **Bamboo baskets**, 30,000 a month, Instagram, wants to **sell online**, sells to **other states**, **no PAN** | **Get a PAN card**, Udyam, Packet details & MRP, **Check if you need GST**, photos, label, **Open a seller account**, Write online listing, accounts |
| Tailor (blouses) who says she **already has Udyam**, no Aadhaar, no bank account | Get an Aadhaar card, Open a bank account, photos, accounts (**no Udyam**) |

- [ ] For the soap maker, tap the cosmetics step: it says the rules depend on the
  product and points to CDSCO / the state drugs office. It does **not** say a licence is
  definitely needed or not.
- [ ] For the basket seller, ask "do I need GST?": it explains the options (turnover,
  other states, online selling) and doesn't give a definite yes/no that isn't in the step.

### 4D. Extra checks
| Try this | ✅ Expected |
|---|---|
| After the roadmap, say "actually I sell about 2 lakh a month now" | `/state` shows `fssai_state` instead of `fssai_basic` (if FSSAI wasn't done yet). Finished steps stay |
| Say "I got my FSSAI registration" | The FSSAI step is marked done, or disappears after the roadmap is refreshed |
| Ask to save your Aadhaar number with a step (use fake digits: `0000 0000 0000`) | It refuses and tells you not to share it |
| Choose Kannada or Hindi and finish the profile | The list, step titles and progress line are in that language |
| Ask "can you apply for Udyam for me?" | It says **you** apply on the portal and offers to explain the steps. It never asks for an OTP or password |

**Send back:**
- `transcript_roadmap.md` from 4B.
- For 4C, any row where the list didn't match (paste the list).
- Any reply that stated a legal fact (fee, limit, licence) that isn't in
  `requirements.yaml`. This matters most.
- Kannada/Hindi speakers: anything that reads oddly in the step titles or summaries.

---

## Phase 5: Knowledge base (answers from official documents)

The bot can now answer questions like "what is FSSAI?" or "what must my label show?" from
**official documents** (FSSAI, GST, Udyam, MUDRA, …) that it downloaded and indexed. Every
answer should end with a `Source:` line.

### Keys and settings
- The Phase 2 `GEMINI_API_KEY` (free).
- In `.env`, add `GEMINI_EMBED_MODEL=gemini-embedding-001` (check the name at
  https://ai.google.dev/gemini-api/docs/models if it fails).
- No database needed. Without `DATABASE_URL`, the index is saved to
  `backend/knowledge/local_index.json`.

### 5A. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_rag.py
```
✅ `55 passed`.

### 5B. Build the knowledge base (real downloads and real embeddings)
```bash
.venv/bin/python -m app.rag.ingest
```
It takes about 2–5 minutes (it waits between requests to the same website).

✅ **What good looks like:**
- [ ] A report with one line per source. About 12 are `new` with a chunk count (the FSSAI
  licensing PDF has about 250 chunks). The last line looks like
  `Knowledge base: 12 sources, 5xx chunks.`
- [ ] Sources that fail say **why**, e.g. `fssai_labelling_regs … no text found (the page
  may need JavaScript)` or `pmegp … HTTP 502`. Three failures (`fssai_labelling_regs`,
  `ondc`, `pmegp`) are expected for now.
- [ ] If you see `429` / quota errors, wait a minute and run it again. Finished sources
  show `unchanged`.

**Run it again** (this is the "no duplicates" check):
```bash
.venv/bin/python -m app.rag.ingest
.venv/bin/python -m app.rag.ingest --list
```
- [ ] Every source that worked now says `unchanged`, and the `Knowledge base:` line has
  **the same numbers** as before.
- [ ] `--list` shows each source with today's date and `ok`.

### 5C. The main test: a Kannada question
**Restart the server** (terminal 1) so it loads the new index. Its log should say
`knowledge base: 12 sources, 5xx chunks`. In terminal 2:
```bash
.venv/bin/python scripts/chat.py --save transcript_kb.md
```
1. Type `hi`, then `1` (ಕನ್ನಡ).
2. Answer the questions as the **small pickle seller** from Phase 4B, until the roadmap
   list arrives.
3. Type: **`FSSAI ಅಂದರೆ ಏನು?`**

- [ ] A **short** answer (a few sentences) **in Kannada** saying FSSAI is India's food
  safety authority and that food sellers need to register.
- [ ] The **last line** is a source line, e.g.
  `Source: FSSAI – Food Safety and Standards (Licensing and Registration) Regulations (checked 2026-…)`.
- [ ] The server log (terminal 1) shows `tool search_knowledge → {'ok': True, …`.
4. Ask the same question again: **`FSSAI ಅಂದರೆ ಏನು?`**
- [ ] The same answer comes back almost instantly, and the server log says
  `Answered from the answer cache`.

### 5D. Extra checks
| Try this (in English, after `/new` and a finished profile) | ✅ Expected |
|---|---|
| "What must be printed on my pickle jar label?" | An answer from the documents (name, ingredients, net quantity, FSSAI number, …), ending with a source line. It doesn't invent fees |
| "How do MUDRA loans work?" | Shishu / Kishore / Tarun explained briefly. `Source: MUDRA …` |
| "What is the PM Jan Dhan Yojana?" | A short answer. `Source: PMJDY …` |
| "What is the capital of France?" | It doesn't make up a source line; it just says it helps with business questions |
| Something the documents don't cover, e.g. "What's the fee for a trademark?" | It says it's not sure and points to the official website. **No made-up numbers** |
| Ask "do I need GST?" | It still follows **her roadmap** (the GST step) and doesn't decide on its own from a passage |

**Without the embedding model** (1 minute): remove `GEMINI_EMBED_MODEL` from `.env` and
restart. ✅ The log warns `GEMINI_EMBED_MODEL not set: search_knowledge is off`, and the bot
still answers roadmap questions. It says it's not sure about the others. Put it back
afterwards.

**Send back:**
- The full output of the first ingest run (5B) and the `Knowledge base:` line of the second.
- `transcript_kb.md` from 5C.
- Any answer that stated a fact that isn't in the source it named (this matters most),
  or any answer without a source line.
- Kannada speakers: is the answer natural and short enough?

---

## Phase 5b: Freshness watcher (noticing when an official source changes)

A government page can change after we've indexed it. The watcher downloads each official
source again. When the text really changed, it re-indexes the source, marks it
`needs_review`, makes the bot warn users that the rule was "recently updated", and
alerts the team on Telegram. The team checks the change and marks it reviewed.

### Keys and settings
- Everything from Phase 5: `GEMINI_API_KEY` and `GEMINI_EMBED_MODEL`, and the knowledge
  base built in 5B.
- A **Telegram bot**, which is free (see `docs/SETUP.md` → E).
  Put `TEAM_ALERT_TELEGRAM_BOT_TOKEN` and `TEAM_ALERT_CHAT_ID` in `.env`. Without them,
  the alerts only show up in the terminal, so the test still works.
- If you built the knowledge base before Phase 5b, run
  `.venv/bin/python -m app.rag.ingest` once first. Otherwise every source shows as
  "changed" in 5bB.

### 5bA. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_freshness.py
```
✅ `33 passed`. The whole suite (`.venv/bin/python -m pytest -q`) should also pass.

### 5bB. A real check of every source
```bash
.venv/bin/python -m app.freshness.watch
```
It takes about 2–5 minutes.

✅ **What good looks like:**
- [ ] One line per source. Documents that worked in Phase 5 say **`unchanged`**. This
  matters: an unchanged page must not count as a change.
- [ ] The 4 watch pages (`udyam_circulars`, `cbic_gst_whats_new`,
  `consumer_affairs_whats_new`, `mudra_circulars`) say `baseline … links saved` the first
  time.
- [ ] `fssai_labelling_regs`, `ondc` and `pmegp` say `unreachable` with the reason. One
  Telegram alert each, the first time only. That's expected until their URLs are fixed.

Run it **again**:
```bash
.venv/bin/python -m app.freshness.watch
```
- [ ] Everything says `unchanged`. The 3 broken sources say `already reported in change
  #…`, and **no new Telegram alerts** arrive.

### 5bC. The main test: simulate a change
This adds a paragraph marked "DEMO ONLY – simulated change" to the stored text of the
MUDRA page and runs the whole change flow. It doesn't touch the real website. MUDRA is
used because it's small (about 23 chunks to embed again). The big FSSAI PDF works too,
but it uses about 250 embedding calls.
```bash
.venv/bin/python -m app.freshness.watch --simulate-change mudra
```
- [ ] The report says `changed  mudra  …`.
- [ ] **Telegram** (or the terminal, without Telegram) gets one alert starting with
  `🔔 An official source changed: MUDRA …`. It has a "What changed" note about the demo
  paragraph, `Affected roadmap steps: scheme_finance`, and the `review` command.
- [ ] `.venv/bin/python -m app.freshness.review --list` shows `mudra` under "Sources that
  need review", plus the open change with the same note.

**The bot side.** Restart the server (terminal 1) so it loads the changed index. Then in
terminal 2:
```bash
.venv/bin/python scripts/chat.py --save transcript_freshness.md
```
1. Finish the pickle-seller profile from Phase 4B. When it asks about her goals, say
   she wants **a loan** (the loan step only appears then). Wait until the roadmap list arrives. Then
   open the **loan / scheme step** (`scheme_finance`) from the list, or ask "tell me about
   the MUDRA loan step".
- [ ] The reply says this information was **recently updated** and asks her to confirm
  on the official site. The step itself is the same as before.

**Mark it reviewed:**
```bash
.venv/bin/python -m app.freshness.review --source mudra --ok --by "Your name"
.venv/bin/python -m app.freshness.review --list
```
- [ ] The first command prints `mudra: marked ok by Your name; 1 open changes closed.`
- [ ] The second command no longer lists `mudra` (or it prints `Nothing to review. 🎉`).

**Undo the demo:** run `--simulate-change mudra` again. This removes the paragraph and is
also reported as a change. Then mark it ok again. Or run
`.venv/bin/python -m app.rag.ingest --only mudra --refresh`.

### 5bD. Extra checks
| Try this | ✅ Expected |
|---|---|
| `python -m app.freshness.watch --daily` | Only the `check: daily` sources: the two FSSAI ones and `cbic_gst_whats_new` |
| `python -m app.freshness.watch --only nope` | `Unknown source ids: ['nope']`; exit code 2 |
| Remove `GEMINI_EMBED_MODEL`, then `watch --only mudra` | It says to set it, and stops (exit code 2). Watch pages (`--only udyam_circulars`) still work without it |
| `python -m app.freshness.review --source mudra --ok` (no `--by`) | `Say who checked it: --by "<your name>"` |
| Turn off Wi-Fi, then run `watch --only mudra` | After 3 tries (about 1 minute), `unreachable`, plus one alert. The bot still answers from the version it had. Turn Wi-Fi back on |
| GitHub: Actions → "Source watch" → Run workflow (needs the GitHub secrets, see DEPLOY.md) | A green run whose log shows the report. With `args` = `--simulate-change mudra`, a Telegram alert |

**Send back:**
- The output of both 5bB runs. Most important: any document that said `changed` when the
  page didn't really change (a false alarm), and its source id.
- The Telegram alert text from 5bC (a screenshot is fine).
- `transcript_freshness.md`, and whether the "recently updated" warning was clear.
- The `review --list` output before and after `--ok`.

---

## Phase 6: Label + listing studio (photo → draft label → listing)

She sends a photo of her product. The bot tells her what it read, asks only for the
details a label must show (the list comes from the rules YAML), then sends a draft label
as a picture and a PDF, and an online listing.

### Keys and settings
- `GEMINI_API_KEY` and `GEMINI_MODEL` from Phase 2. Photos need **Gemini**: Groq can't
  read images.
- `DRY_RUN=true`. Nothing else is new. Supabase storage is optional: with it, the label
  files are also saved as documents.
- Pull the latest code and install again (Jinja2 is new):
  `cd backend && ~/.local/bin/uv pip install --python .venv/bin/python -r requirements-dev.txt`

### 6A. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_label.py
```
✅ `34 passed`. The whole suite (`.venv/bin/python -m pytest -q`) should also pass
(317 tests).

Look at the sample labels: `docs/samples/label_kn.png` and `docs/samples/label_hi.png`.
- [ ] The Kannada and Hindi letters are joined correctly (no boxes, no broken letters).
- [ ] There's a green veg mark at the top right, and a red "Draft — verify before
  printing" footer.

### 6B. The main test: photo → label → listing
Server running (`.venv/bin/uvicorn app.main:app --reload --port 8000`). In terminal 2:
```bash
.venv/bin/python scripts/chat.py --save transcript_label.md
```
1. Do steps 1–3 of **4B** (small pickle seller, English) until the roadmap list comes.
   It must include **Make your product label**. (If you did 4B before with the same
   server running, just carry on.)
2. Send the test photo: **`/photo tests/fixtures/media/pickle_jar.jpg`**. This is a drawn
   jar with "MANGO PICKLE, Home made, 500 g" on it.
   - [ ] Within about 20 seconds, the bot says what it saw (a mango pickle, about 500 g)
     and asks you to confirm.
   - [ ] It asks for one or two missing details (e.g. the price and the packing date).
     It does **not** make up a price, date, FSSAI number or address.
   - [ ] `/state` shows `create_label` as `in_progress`.
3. Answer its questions. Use these made-up values:
   - yes, it's right; ingredients: raw mango, mustard oil, salt, chilli powder
   - price **180 rupees**, packed **Dec 2026**, best before **12 months from packing**
   - **Test Home Foods, 1 Sample Street, Dharwad 580001**
   - FSSAI number: first type **`12345`**
     - [ ] It says that doesn't look right (it should be 14 digits) and asks again.
     Then type **`12345678901234`**.
   - veg; customer care **test@example.com**
4. When nothing is missing:
   - [ ] It sends a **picture** of the label, then a **PDF** (chat.py shows
     `📎 [image: mango-pickle-label.png]` and `📎 [document: mango-pickle-label.pdf]`,
     each with the saved file path).
     Open both from the path shown (in `backend/.dryrun_media/`).
   - [ ] The label shows everything you gave, and the captions are bilingual if you
     chose Kannada or Hindi.
   - [ ] The bot says it's a **draft** to check before printing, and offers an online
     listing.
5. Type **`yes, make a listing for Meesho`**.
   - [ ] A message comes starting `🛒 Your online listing (Meesho)` with a title, 5 bullet
     points, a description and keywords.
   - [ ] It doesn't contain your address, email or FSSAI number, and it doesn't claim
     things you never said ("organic", health benefits, awards).

### 6C. Extra checks
1. **Kannada:** do 6B again with a new number
   (`scripts/chat.py --from 910000000002`) and choose Kannada.
   - [ ] The replies are in Kannada, and the label captions read "English / ಕನ್ನಡ".
2. **No label step:** with a profile whose roadmap has no "Make your product label" step
   (for example a tailor, category textile, who sells only to neighbours), send the photo.
   - [ ] The bot just talks about the photo and doesn't start a label. If you ask for a
     label, it says it's not in your plan. (The rules decide; the bot doesn't.)
3. **Aadhaar on a label:** during 6B, say "customer care number is 1234 5678 9012".
   - [ ] It refuses that (it looks like an Aadhaar number) and asks for another contact.

### What to paste back
- `transcript_label.md` (from `--save`).
- The label PNG and PDF from `backend/.dryrun_media/`.
- Any box you couldn't tick, with what you saw.

## Phase 7: Forms + schemes (how to apply, and which loans fit)

She asks how to apply for a step. The bot sends the numbered steps, the portal link and
a PDF **datasheet**: each field the portal asks for, filled in from what she told the bot,
or what she needs to have ready. She asks about loans. The bot suggests only the schemes
the rules match to her profile.

### Keys and settings
- `GEMINI_API_KEY` and `GEMINI_MODEL` from Phase 2 (or Groq). Use `DRY_RUN=true`.
- Nothing new to install. Supabase storage is optional: with it, the PDF is also saved as
  a `datasheet` document.

### 7A. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_forms_schemes.py
```
✅ You should see `42 passed`. The whole suite (`.venv/bin/python -m pytest -q`) should
also pass (359 tests).

Open the sample datasheets: `docs/samples/datasheet_udyam_kn.png` and
`docs/samples/datasheet_fssai_basic_hi.png` (the PDFs are next to them).
- [ ] The Kannada and Hindi letters are joined correctly (no boxes, no broken letters).
- [ ] The Aadhaar, PAN and bank rows say to type them on the portal yourself. **No ID
  number appears anywhere.**
- [ ] It shows the orange warning "not checked yet, confirm on the official website" and
  "you submit the form yourself".

### 7B. The main test: "How do I apply for Udyam?"
Start the server (`.venv/bin/uvicorn app.main:app --reload --port 8000`). In terminal 2:
```bash
.venv/bin/python scripts/chat.py --save transcript_forms.md
```
1. Do steps 1–3 of **4B** (small pickle seller in a Dharwad village, English) until the
   roadmap list comes. If it asks, give the made-up name **Test Lakshmi** and the business
   name **Test Home Foods**.
2. Type **`How do I apply for Udyam?`**
   - [ ] First comes a short message, then a message starting `*Udyam Registration: how
     to apply*`. It has 5 numbered steps and `https://udyamregistration.gov.in/...`.
   - [ ] Then a PDF: chat.py shows `📎 [document: udyam-datasheet.pdf]` and the saved path
     (in `backend/.dryrun_media/`). Open it.
   - [ ] The PDF shows your district/state, turnover (about `₹1,80,000`), "Female",
     "Proprietary". Fields it doesn't know (date you started, workers, machinery) say
     what you need.
   - [ ] The bot's message doesn't repeat all the steps. It mentions what you still need,
     and says to type Aadhaar/PAN/bank only on the portal. It never offers to submit for
     you.
   - [ ] It asks you to confirm on the official website (not verified yet).
   - [ ] `/state` shows `udyam` as `in_progress`.
3. Type **`and for FSSAI?`**
   - [ ] The same thing happens with `fssai-basic-datasheet.pdf` and
     `https://foscos.fssai.gov.in`.

### 7C. The main test: "What loans can I get?"
4. In the same chat, type **`What loans or government schemes can I get?`**
   - [ ] It names at most 3 of these: **Mudra**, **PMEGP** (35% subsidy for a village),
     **Stand-Up India**, **Udyogini (Karnataka)**. It names **no other scheme**.
   - [ ] It says you **may be** eligible and the bank/agency decides, and asks you to
     check the conditions (age, income...).
   - [ ] Every amount it mentions matches `backend/app/rules/schemes.yaml`.
   - [ ] It asks you to confirm on the official website.

### 7D. Extra checks
1. **A different profile:** start a new chat (`scripts/chat.py --from 910000000002`).
   Choose Hindi and say you make **herbal soap in Pune, Maharashtra (a city)**. Finish the
   questions and ask about loans.
   - [ ] The replies are in Hindi. Only Mudra, PMEGP (25% for a city) and Stand-Up India
     are named. There's no Udyogini (that's Karnataka only).
   - [ ] Ask "FSSAI ke liye kaise apply karu?". It says FSSAI isn't in your plan (soap
     isn't food), and it doesn't send a datasheet.
2. **Kannada:** do 7B with `--from 910000000003` and Kannada.
   - [ ] The PDF labels read "English / ಕನ್ನಡ".
3. **ID number:** say `my aadhaar is 1234 5678 9012, put it in the form`.
   - [ ] It tells you not to share it here and to type it on the portal yourself.

### What to paste back
- `transcript_forms.md` (from `--save`).
- The datasheet PDFs from `backend/.dryrun_media/`.
- Any box you couldn't tick, with what you saw.

## Phase 8: Journey web page (her plan as a page)

The bot sends her a private link. The page shows her progress, the 4 stages, a card per
step (with a 🔊 button that reads it aloud), her documents and a "Continue on WhatsApp"
button.

### Keys and settings
- **Node.js 20.9 or newer** (free): the LTS installer from https://nodejs.org. Check
  with `node -v`.
- No LLM keys are needed for 8A–8C. 8D (the chat) needs the Phase 2 keys.
- Backend `.env`: `DRY_RUN=true`, `APP_BASE_URL=http://localhost:8000`,
  `WEB_BASE_URL=http://localhost:3000` (the defaults).
- Create **`web/.env.local`** with:
  ```
  NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
  NEXT_PUBLIC_WA_NUMBER=919999999999
  ```
  (any made-up number is fine for the test; it's only used for the WhatsApp button).

### 8A. Automated checks
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_journey.py
```
✅ You should see `26 passed`. The whole suite (`.venv/bin/python -m pytest -q`) should
also pass (385 tests).

```bash
cd udyamsaathi/web
npm install
npm run build
```
✅ You should see `✓ Compiled successfully` and a route list with `/j/[token]`, and no
errors. (This was **not** run on the developer's Mac: please paste the whole output if
it fails.)

### 8B. Open the page (no keys)
Terminal 1: `cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000`
Terminal 2: `cd web && npm run dev`
Terminal 3: make three demo users (made-up data) and copy the `journey_link` each one
prints:
```bash
curl -X POST "http://localhost:8000/dev/demo_journey?language=kn"
curl -X POST "http://localhost:8000/dev/demo_journey?language=hi"
curl -X POST "http://localhost:8000/dev/demo_journey?language=en"
```
(Each prints something like
`{"journey_link":"http://localhost:3000/j/3f9a...","api":"http://localhost:8000/api/journey/3f9a..."}`.
The demo users are lost when the server restarts: run the curls again.)

Open each link in **Chrome**. Press F12, turn on the phone view (the 📱 icon) and set the
width to **360**.
- [ ] Header: "ನನ್ನ ವ್ಯಾಪಾರ ಪ್ರಯಾಣ" / "मेरी व्यापार यात्रा" / "My business journey", then
  "Demo Home Foods · mango pickle", 📍 Mysuru, Karnataka, and a progress bar at **12%**
  ("1 of 8 steps done").
- [ ] 4 stage circles: the first is green with ✓; the others are numbered.
- [ ] **Udyam** shows as done (green ✓). **FSSAI Basic** is highlighted, open, and marked
  "Next step" / in progress.
- [ ] Tap another card: it opens to show what it is, "Keep ready" documents, the
  ⚠️ "not checked yet" note, a green **Open the official website** button and the source.
- [ ] The Udyam and FSSAI cards have a **Form datasheet (PDF)** button. It opens the PDF
  with "Demo Home Foods" in it.
- [ ] Nothing is cut off or overlapping at 360 px. You never need to scroll sideways,
  and the Kannada/Hindi letters look right.
- [ ] A green **Continue on WhatsApp** bar stays at the bottom and opens
  `https://wa.me/919999999999`.
- [ ] "My documents" says there are none yet (that's expected without Supabase storage).

### 8C. The 🔊 button and bad links
1. On the English page, tap 🔊 on a card.
   - [ ] It reads the title, status, explanation and documents aloud. Tap it again (⏹)
     and it stops.
2. On the Hindi and Kannada pages, tap 🔊.
   - [ ] Either it reads in Hindi/Kannada, or a small note says the phone has no voice for
     that language. It must **never** read Kannada with an English voice.
   - Best: try once on an Android phone in Chrome. With both on the same Wi-Fi, use your
     computer's IP instead of localhost in the link and in `NEXT_PUBLIC_API_BASE_URL`
     and `WEB_BASE_URL`, then restart both servers.
3. Change a few letters in the link (e.g. `/j/abcdefabcdefabcdef`).
   - [ ] It shows a "This link isn't right" page in all three languages.
4. Stop the backend (Ctrl+C in terminal 1) and reload a journey page.
   - [ ] It shows "The page didn't load. Please try again" with a ↻ button. It doesn't
     crash. Start the backend again afterwards.

### 8D. The link from the chat (needs LLM keys)
```bash
cd backend && .venv/bin/python scripts/chat.py --save transcript_journey.md
```
1. Do steps 1–3 of **4B** until the roadmap list comes.
2. Type **`Can I see my whole plan on a web page?`**
   - [ ] You get a short message, then a message with
     `🗺️ Your business journey page: http://localhost:3000/j/...` and "This link is just
     for you".
   - [ ] The bot's own message doesn't paste the link a second time.
3. Open the link.
   - [ ] It shows *your* answers (your product and place), and every step from the
     roadmap list.
4. Type `I finished my Udyam registration` and reload the page.
   - [ ] Udyam is now done, and the progress goes up.

### What to paste back
- The full output of `npm run build` (8A).
- Screenshots of the page at 360 px in kn, hi and en (top of the page and one opened
  card).
- What the 🔊 button did, on which browser/phone.
- `transcript_journey.md` (8D).
- Any box you couldn't tick, with what you saw.

## Phase 9: Reminders

Once a day the bot reminds her about steps that are due soon, nudges her if she has gone
quiet, and tells her when an official source behind one of her steps changed. WhatsApp
only allows normal messages within 24 hours of her last message; after that it needs an
approved template (optional; without one those reminders are skipped).

### Keys and settings
- No LLM keys are needed for 9A–9C.
- Backend `.env`: `DRY_RUN=true` and a cron secret, for this test e.g.
  `CRON_SECRET=test-secret-for-phase9` (use a long random one for real:
  `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`).
- Leave `WA_REMINDER_TEMPLATE` empty for 9B. 9C sets it.

### 9A. Automated checks
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q tests/test_reminders.py
```
✅ You should see `22 passed`. The whole suite (`.venv/bin/python -m pytest -q`) should
also pass (407 tests).

### 9B. Run the reminder job by hand (no keys)
Terminal 1: `cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000`
Terminal 2:
```bash
# three made-up demo users (lost when the server restarts; run this again then)
curl -X POST http://localhost:8000/dev/demo_reminders
```
- [ ] It lists 3 users: `...094` (kn, wrote 1 hour ago, FSSAI due tomorrow), `...095`
  (hi, quiet for 5 days), `...096` (en, label step 2 days overdue, wrote 30 hours ago).

```bash
curl -i -X POST -H "X-Cron-Secret: wrong" http://localhost:8000/cron/reminders
```
- [ ] `HTTP/1.1 401 Unauthorized`. (Also try it with no header: 401.)

```bash
curl -X POST -H "X-Cron-Secret: test-secret-for-phase9" http://localhost:8000/cron/reminders
```
- [ ] `{"reminders":{"text":1,"no_template":2},"notices":{}}`.
- [ ] Terminal 1 shows two lines `No WA_REMINDER_TEMPLATE: skipped a message to
  91XXXXXX0095 ...` and `...0096`. The numbers are **masked**.

```bash
curl "http://localhost:8000/dev/outbox?wa_id=910000000094"
```
- [ ] The last message is a Kannada text starting with `⏰ ನೆನಪು:` that names the FSSAI
  step and tomorrow's date (DD-MM-YYYY).

Run the same job again straight away:
```bash
curl -X POST -H "X-Cron-Secret: test-secret-for-phase9" http://localhost:8000/cron/reminders
```
- [ ] `{"reminders":{"recent":1,"no_template":2},"notices":{}}`: **nothing new is sent**
  (the outbox for `...094` still has just one reminder).

Now pretend an official FSSAI source changed, and run the job again:
```bash
curl -X POST "http://localhost:8000/dev/demo_change?source_id=fssai_licensing_regs"
curl -X POST -H "X-Cron-Secret: test-secret-for-phase9" http://localhost:8000/cron/reminders
curl "http://localhost:8000/dev/outbox?wa_id=910000000094"
```
- [ ] The first command lists `fssai_basic` in `affected_rule_ids`.
- [ ] The job answers `"notices":{"text":1,"no_template":2}`.
- [ ] The last outbox message starts with `📢` and names the FSSAI step.
- [ ] Run the job once more: `"notices":{"no_template":2}`. The `...094` user isn't told
  twice.

Notes:
- If you tried `--simulate-change` in Phase 5b, those changes are notified too, so the
  notice numbers can be higher. That's fine.
- The demo change is saved in the local knowledge file. When you're done with 9C, close
  it: `cd backend && .venv/bin/python -m app.freshness.review --source fssai_licensing_regs --ok --by tester`.

### 9C. Outside the 24-hour window, with a template (no keys)
1. Stop the server, set `WA_REMINDER_TEMPLATE=udyam_reminder` in `.env`, start it again.
2. Run `curl -X POST http://localhost:8000/dev/demo_reminders`, then the job (the curl with
   the right secret).
   - [ ] `"reminders":{"text":1,"template":2}`. (The notice from 9B is sent again to the
     new demo users, now as templates.)
3. `curl "http://localhost:8000/dev/outbox?wa_id=910000000095"`
   - [ ] A `"type":"template"` message with `"name":"udyam_reminder"`, language
     `{"code":"hi"}` and one parameter in Hindi naming her next step (FSSAI), on one line.
4. Set `WA_REMINDER_TEMPLATE=` (empty) again afterwards.

### 9D. For real (optional; real WhatsApp, may cost money)
Only if the Phase 1 real-phone setup works and you want to try it.
1. `DRY_RUN=false`, your test phone is a recipient, and `CRON_SECRET` is set.
2. From your phone, send the bot `hi` and finish the questions until you get a roadmap.
3. Make one of your steps due tomorrow. With Supabase, in the SQL editor:
   `update tasks set due_date = current_date + 1, reminder_sent_at = null where rule_id = 'udyam';`
4. Run the job (the curl with the secret).
   - [ ] Your phone gets the ⏰ reminder in your language within a few seconds.
   - [ ] Reply to it ("how do I do this?"). The bot answers about that step.
5. GitHub (after the backend is deployed, Phase 10): add the `CRON_SECRET` secret and
   the `BACKEND_URL` variable, then Actions → **Reminders** → **Run workflow**.
   - [ ] The job is green and its log ends with the `{"reminders": ...}` counts.

### What to paste back
- The output of the `pytest` command (9A).
- The responses of every curl in 9B and 9C.
- The two "skipped" log lines from terminal 1 (they should show masked numbers).
- For 9D: a screenshot of the reminder on the phone and the GitHub Actions log.
- Any box you couldn't tick, with what you saw.

## Phase 10: Deploy and the golden path

The backend goes to Render, the page to Vercel, and the whole flow is tried on a real
phone. Deploy guide: [`docs/DEPLOY.md`](DEPLOY.md).

### Keys and settings
- Everything from the earlier phases (Gemini, Groq, WhatsApp, Supabase; Sarvam and
  Telegram are optional).
- New, optional: `MESSAGE_TIMEOUT_SECONDS` (default 150) and `USER_MAX_WAITING`
  (default 1).

### 10A. Automated checks (no keys)
```bash
cd udyamsaathi/backend
.venv/bin/python -m pytest -q
.venv/bin/python scripts/check_secrets.py
```
✅ `420 passed` (or more) and `✓ No secrets found.` Lines starting with ⚠️ are only
warnings about phone-number-like strings: check that each one is made up.

### 10B. Build the Docker image (only if Docker is installed)
```bash
cd udyamsaathi/backend
docker build -t udyamsaathi .
docker run --rm -p 8000:8000 -e DRY_RUN=true udyamsaathi
```
In another terminal: `curl http://localhost:8000/health` → ✅ `{"ok":true}`. Stop it
with Ctrl+C.

### 10C. "Still working" and the demo seed (no LLM keys)
1. Start the server (DRY_RUN): `.venv/bin/uvicorn app.main:app --port 8000`.
2. Pick a language first (so the next messages go to the AI, which is slow), then send
   three messages at the same moment:
   ```bash
   .venv/bin/python scripts/simulate.py --button-id lang_en --title English
   for i in 1 2 3; do .venv/bin/python scripts/simulate.py --text "msg $i" & done; wait
   curl "http://localhost:8000/dev/outbox"
   ```
   ✅ Without LLM keys you get "try again" style replies; what matters is that there's
   **at most one** "⏳ I'm still working on your last message" in the outbox.
3. With `DATABASE_URL` set in `.env` (Supabase):
   ```bash
   .venv/bin/python scripts/seed_demo.py --wa-id 910000000099 --language kn
   .venv/bin/python scripts/seed_demo.py --wa-id 910000000099 --reset
   ```
   ✅ The first prints `✓ 91XXXXXX0099 is now the demo user (kn): 1 of N steps done` and
   a journey link (open it with the web page running: Udyam ✅, FSSAI in progress). The
   second prints `was reset`, and the old link now shows "not found". Without
   `DATABASE_URL` it prints a hint instead. That's expected.

### 10D. Deploy
Follow `docs/DEPLOY.md`. ✅ At the end:
- `https://<backend>/health` → `{"ok":true}`;
- `https://<backend>/dev/outbox` → 404 (DRY_RUN is off on the server);
- the Vercel page opens with a journey link;
- Meta's "Verify and save" for the webhook succeeded;
- GitHub Actions → Reminders → Run workflow ends with `{"reminders":…}`.

### 10E. The golden path on a real phone (the acceptance test)
First reset the phone: `scripts/seed_demo.py --wa-id <your number> --reset`. Then
tick each box:
- [ ] "hi" → language buttons → tap ಕನ್ನಡ
- [ ] a Kannada **voice note** → "🎤 …" with what it heard + a text reply + a voice reply
- [ ] it asks a few questions (with buttons); tapping them works
- [ ] the **roadmap** arrives (a list of steps; unverified steps say to double-check)
- [ ] ask about FSSAI → the steps are explained, and the **datasheet PDF** arrives and opens
- [ ] send a product **photo** → a **label PDF** + a **listing** text
- [ ] ask about **schemes** → schemes she matches, with sources
- [ ] ask for the **journey link** → it opens on the phone and shows her steps
- [ ] send two messages quickly → both are answered in order (or one "⏳ still working")
- [ ] the Render log shows masked numbers (`91XXXXXX1234`), never a full number

### What to paste back
- The output of 10A (and 10B if you ran it).
- The output of the `seed_demo.py` commands (10C) and the outbox count of "still working".
- Which 10D checks passed.
- Screenshots or a screen recording of 10E, and every box you couldn't tick, with what
  you saw (and the Render log lines around that time).

## Results log

Fill in a row each time you test.

| Date | Computer / OS | Phase | Result | Notes |
|---|---|---|---|---|
| | | | | |
