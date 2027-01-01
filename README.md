# UdyamSaathi (उद्यमसाथी)

**A voice-first AI co-founder that helps small entrepreneurs in India, starting with women,
turn a home business into a registered, market-ready one.**

She talks about her work in Hindi, Kannada or English. UdyamSaathi works out which
registrations she needs, prepares her form details, designs a draft product label and finds
loans and schemes she may be able to get.

## The problem

Someone who makes pickle at home and wants to sell it online has to deal with Udyam, FSSAI,
GST, labelling rules and loan schemes. The information is spread over many government sites,
mostly in formal English, and it is hard to know which parts apply to her.

## What it does

| Step | What she does | What she gets |
|---|---|---|
| **Talk** | Describes her business once, by voice or text | Her answers are understood and saved |
| **Plan** | Nothing more | A step-by-step plan: Start → Rules → Sell → Grow |
| **Apply** | Asks "How do I apply for Udyam?" | The steps, the official link and a PDF with her details in form order |
| **Sell** | Sends a photo of her product | A draft label (picture and PDF) and an online listing |
| **Grow** | Asks "Which loan can I get?" | Schemes matched to her business |
| **Keep going** | Says "My registration is done" | The step is ticked and the next one is explained |

<img src="docs/samples/label_hi.png" alt="A draft label for mango pickle in English and Hindi" width="420">

*A draft label made by the app, with made-up details. More samples are in [`docs/samples`](docs/samples).*

## What makes it trustworthy

- **Rules decide, AI explains.** A rules engine chooses the registrations and schemes from
  [readable YAML files](backend/app/rules). The AI never decides which licence applies.
- **Official sources.** Questions are answered from a knowledge base of official documents,
  and the answer names its source and when it was checked.
- **Honest about what isn't checked.** A rule that no person has verified yet tells her to
  confirm it on the official site.
- **She stays in control.** The app never logs in to a government portal or submits a form.
- **Private by design.** Aadhaar, PAN and bank numbers are never filled in on her forms. Phone
  numbers are masked in logs.

## How it works

```mermaid
flowchart LR
    U[Voice, text or photo] --> P[Message pipeline<br/>FastAPI]
    P --> S[Speech to text<br/>Gemini]
    S --> A[AI agent<br/>Gemini]
    A --> R[Rules engine<br/>licences and schemes]
    A --> K[Knowledge search<br/>official documents]
    A --> D[Labels, listings<br/>and form PDFs]
    R --> DB[(PostgreSQL<br/>+ pgvector)]
    K --> DB
    A --> O[Reply in text and voice]
    DB --> J[Plan page<br/>Next.js]
```

| Part | Technology |
|---|---|
| Backend | Python 3.12, FastAPI |
| Conversation, speech to text, photos | Google Gemini |
| Spoken replies | Google text-to-speech (gTTS) |
| Knowledge search | Gemini embeddings, PostgreSQL with pgvector |
| Labels and PDFs | PyMuPDF |
| Plan page | Next.js, Tailwind CSS |

## Run it on your computer

You need [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org) 20.9 or newer, and a
free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey). These commands
are for macOS and Linux.

```bash
git clone https://github.com/hritika1011/udyamsaathi.git
cd udyamsaathi
cp env.example .env
```

Open `.env` and fill in `GEMINI_API_KEY` and `GEMINI_MODEL` (a current Flash model). Then:

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python scripts/web_demo.py
```

When it says **READY**, open <http://localhost:8100/dev/voice-chat>, allow the microphone and
choose a language.

- **Without a database**, everything works but chats are forgotten when the app stops. To keep
  them, create a PostgreSQL database with pgvector, load
  [`backend/db/schema.sql`](backend/db/schema.sql) and set `DATABASE_URL` in `.env`.
- **For answers from official documents**, also set `GEMINI_EMBED_MODEL`, then run
  `.venv/bin/python -m app.rag.ingest` once.

Run the tests (they need no keys or internet):

```bash
.venv/bin/python -m pytest -q
```

`test_repo_has_no_secrets` fails on purpose while a `.env` file is in the folder. It is a
reminder never to share that file.

## Where things are

| Folder | What's inside |
|---|---|
| [`backend/app/agent`](backend/app/agent) | The AI agent, its instructions and tools |
| [`backend/app/rules`](backend/app/rules) | Licence, form and scheme rules |
| [`backend/app/rag`](backend/app/rag) | Knowledge base and search |
| [`backend/app/voice`](backend/app/voice) | Speech and the voice chat page |
| [`backend/app/content`](backend/app/content) | Labels and online listings |
| [`web`](web) | The plan page |
| [`docs`](docs) | [Setup](docs/SETUP.md), [testing](docs/TESTING.md), [deployment](docs/DEPLOY.md) and [sources](docs/KNOWLEDGE_SOURCES.md) |

## Current status

This is a hackathon prototype.

- It runs as a web app. WhatsApp support is in the code, but it isn't part of this demo.
- All 17 rules, and the forms and schemes, still need checking by an expert, so the app asks
  users to confirm details on the official sites.
- Some scheme details, and the Hindi and Kannada wording, are currently written for women.

**Next:** expert-checked rules, support for more entrepreneurs and languages, and WhatsApp.
